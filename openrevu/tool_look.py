"""What a Tool Chest tool looks like: the canvas tool that draws it, giving new markups its look, resizing it to a
drawing scale, and the thumbnail drawn from the real markup."""
from __future__ import annotations

import copy
import json
import math
from contextlib import contextmanager

import pymupdf as fitz
from PyQt5 import QtWidgets

from . import markup_shapes as ms, quantities, turn
from ._util import undo_step
from .core import PARENT_KEY, UNITS, Document, Markup, Scale, _xget

_MEASURE_TOOLS = {"count": "Count", "length": "Length", "perimeter": "Perimeter", "volume": "Volume",
                  "diameter": "Diameter", "angle": "Angle"}
_SHAPE_TOOLS = {"cloud": "PolyCloud", "cloudplus": "CloudPlus", "arc": "Arc", "dimension": "Dimension",
                "highlighter": "Highlighter"}
_KIND_TOOLS = {"Square": "Rectangle", "Circle": "Ellipse", "Polygon": "Polygon", "Ink": "Pen", "FreeText": "Text",
               "Text": "Note", "Highlight": "Highlight", "Underline": "Underline", "StrikeOut": "Strikeout",
               "Squiggly": "Squiggly"}


def _shape_type(data):
    shape = data.get("shape")
    draw = shape.get("draw") if isinstance(shape, dict) else None
    return draw.get("t") if isinstance(draw, dict) else None


def canvas_tool(data) -> str | None:
    """The drawing tool that makes a markup like this one, or None if the tool can only place a copy."""
    kind, measure = data.get("kind"), data.get("measurement")
    if data.get("parts"):
        return None
    if measure:
        if measure == "area":
            return "EllipseArea" if kind == "Circle" else "Area"
        if measure == "radius":
            return "Radius" if kind == "Circle" else "Radius3"
        qty = data.get("qty")
        if measure == "length" and isinstance(qty, dict) and qty.get("main") == "wall area":
            return "WallArea"
        if measure == "length" and kind == "PolyLine":
            return "Polylength"
        return _MEASURE_TOOLS.get(measure)
    if _shape_type(data) in _SHAPE_TOOLS:
        return _SHAPE_TOOLS[_shape_type(data)]
    if _shape_type(data) in ("cloudbox", "leader"):
        return None
    if kind == "Line":
        return "Arrow" if data.get("arrow") or any(data.get("ends") or ()) else "Line"
    if kind == "PolyLine":
        v = data.get("vertices") or []
        # the Cloud tool draws a closed polyline of scallops, six points to each
        cloud = len(v) > 24 and (len(v) - 1) % 6 == 0 and math.dist(v[0], v[-1]) < 1e-3
        return "Cloud" if cloud else "Polyline"
    return _KIND_TOOLS.get(kind)


def look_key(data) -> str:
    """Equal for two tools that differ only in where and how large they are."""
    if data.get("parts"):
        return json.dumps([look_key(p) for p in data["parts"]])
    geometry = ("rect", "vertices", "quads", "edge", "cutouts", "inset", "shape", "mode", "number")
    look = {k: v for k, v in data.items() if k not in geometry}
    shape = data.get("shape")
    if isinstance(shape, dict):
        draw = shape.get("draw") or {}
        look["shape"] = [draw.get("t"), draw.get("hatch"), draw.get("font"), shape.get("size")]
    if data.get("kind") == "Stamp":
        look["size"] = [round(data["rect"][2] - data["rect"][0]), round(data["rect"][3] - data["rect"][1])]
    return json.dumps(look, sort_keys=True, default=str)


# ---------- drawing with a tool's look ----------
def _scratch(data, margin=12.0):
    """A blank page holding the tool's markups. Returns (document, markups)."""
    from .toolchest import place_tool
    r = fitz.Rect(data["rect"])
    d = Document()
    d.doc.new_page(width=max(r.width, 1) + 2 * margin, height=max(r.height, 1) + 2 * margin)
    return d, place_tool(d, 0, (margin, margin), data)


_NOT_MARKUPS = (1, 16, 19)          # link, popup and widget annotations


def _xrefs(doc, pno) -> list:
    """The annotations of a page, without reading each one: a drawing tool must stay quick on a full page."""
    return [x[0] for x in doc._page(pno).annot_xrefs() if x[1] not in _NOT_MARKUPS]


def find_markups(doc, pno, xrefs) -> list:
    """The markups among these xrefs (not their labels or replies), as Document.markups would give them."""
    page = doc._page(pno)
    return [Markup(page.load_annot(x), pno, page, doc) for x in xrefs
            if not (_xget(doc.doc, x, PARENT_KEY) or _xget(doc.doc, x, "IRT"))]


def _find(doc, pno, xref):
    return find_markups(doc, pno, [xref])[0]


def apply(doc, pno, xrefs, data):
    """Give the markups just made (their xrefs) the look of the tool `data`. Call inside an undo step."""
    scratch, made = _scratch(data)
    source = ms.whole(made[0])
    style = ms._style(source)
    text = ms.text_format(source) if _shape_type(data) == "cloudplus" else None
    targets = ms.without_parts(find_markups(doc, pno, xrefs))
    for x in [m.xref for m in targets]:
        m = _find(doc, pno, x)
        inner = None
        if m.kind == "Circle":                       # a new line width must not change what was measured
            inner = m._inner()
        ms._paint(m, style)
        m = _find(doc, pno, x)
        if inner is not None:
            with turn.upright(m, own_axes=False):
                m.annot.set_rect(doc._ru(pno, inner))
                m.annot.update()
        if data.get("subject"):
            m.annot.set_info(subject=data["subject"])
        if text:
            ms.format_text(m, **{k: text[k] for k in ("font", "bold", "italic", "size") if k in text})
        measured = _find(doc, pno, x)
        value = measured.measurement()
        if value and "measurement" in data:
            qty = quantities.clean(data.get("qty"))
            qty.pop("openings_sq_in", None)          # openings belong to the one wall they were counted on
            if qty and value[0] == data["measurement"]:
                doc.doc.xref_set_key(x, quantities.KEY, quantities._encode(qty))
            if not data.get("label", True):
                for child in measured._children_markups():
                    if child.subject == "Label":
                        measured._page.delete_annot(child.annot)
            elif value[0] != "count":
                measured._relabel(value[0])
            if value[0] == "radius":
                measured._draw_radius()
        for col in doc.columns:
            name = col["name"]
            v = data.get("custom", {}).get(name)
            if v is not None and data.get("column_types", {}).get(name) == col["type"] \
                    and (col["type"] != "choice" or v in col["choices"]):
                _find(doc, pno, x).set_custom(name, v)


class ToolLooks:
    """Mixed into Canvas. Needs doc, look, field_mode, invalidate and the made and changed signals."""

    @contextmanager
    def _making(self, pno):
        """Around whatever a drawing tool creates on a page: give it the look of the armed tool, in the same undo step,
        and report it."""
        look = self.look
        before = set(_xrefs(self.doc, pno))
        yield
        new = [m.xref for m in find_markups(self.doc, pno, [x for x in _xrefs(self.doc, pno) if x not in before])]
        if not new:
            return
        if look:
            try:
                with undo_step(self.doc, merge=True):
                    apply(self.doc, pno, new, look)
            except (ValueError, IndexError, RuntimeError, KeyError) as e:
                self.status.emit(f"The markup was made without the look of the tool: {e}")
            self.invalidate([pno])
            self.changed.emit()
        self.made.emit(pno, new)

    def _keys_free(self) -> bool:
        """A number key is for the Tool Chest: nothing is being typed or drawn."""
        focus = QtWidgets.QApplication.focusWidget()
        return focus in (None, self, self.viewport()) and not (self.drawing() or self.field_mode or self._mode)


def depth_for(data, unit, default):
    """The depth of a volume tool in the units of the page it is drawn on."""
    if data and data.get("measurement") == "volume":
        return data["depth"] * UNITS[unit] / UNITS[data["unit"]]
    height = quantities.clean((data or {}).get("qty")).get("depth_in")
    if height and canvas_tool(data) == "WallArea":
        return height * UNITS[unit]
    return default


# ---------- drawing scales ----------
def scale_factor(doc, pno, at, scale: Scale):
    """How much larger a tool drawn at `scale` must be at `at` on the page. None if the page has no scale there."""
    here = doc.scale_at(pno, [at])
    if here == Scale() and pno not in doc.page_scales:
        return None
    return (scale.unit_per_pt / UNITS[scale.unit]) / (here.unit_per_pt / UNITS[here.unit])


def scaled(data, factor, origin=None) -> dict:
    """A copy of the tool `factor` times as large. Line widths, text and count symbols keep their size."""
    if not 1e-3 <= factor <= 1e3:
        raise ValueError("the scale of this page is too different from the scale of the tool set")
    d = copy.deepcopy(data)
    origin = origin or d["rect"][:2]

    def point(p):
        return [origin[0] + (p[0] - origin[0]) * factor, origin[1] + (p[1] - origin[1]) * factor]

    def box(r):
        return [*point(r[:2]), *point(r[2:])]

    def moved(r):
        x, y = point(r[:2])
        return [x, y, x + r[2] - r[0], y + r[3] - r[1]]

    if d.get("parts"):
        d["rect"] = box(d["rect"])
        d["parts"] = [scaled(p, factor, origin) for p in d["parts"]]
        return d
    r, inset = d["rect"], d.get("inset")
    if d.get("measurement") == "count" or d["kind"] in ("FreeText", "Text"):
        d["rect"] = moved(r)
    elif inset:                                     # the border padding does not grow
        l, t, rr, b = inset
        x0, y0 = point((r[0] + l, r[1] + t))
        x1, y1 = point((r[2] - rr, r[3] - b))
        d["rect"] = [x0 - l, y0 - t, x1 + rr, y1 + b]
    else:
        d["rect"] = box(r)
    if d.get("vertices"):
        d["vertices"] = [[point(p) for p in v] for v in d["vertices"]] if d["kind"] == "Ink" \
            else [point(p) for p in d["vertices"]]
    if d.get("quads"):
        d["quads"] = [point(p) for p in d["quads"]]
    if d.get("edge"):
        d["edge"] = point(d["edge"])
    if d.get("cutouts"):
        d["cutouts"] = [[point(p) for p in h] for h in d["cutouts"]]
    shape = d.get("shape")
    if isinstance(shape, dict) and isinstance(shape.get("box"), dict):
        shape["box"]["rect"] = moved(shape["box"]["rect"])
    return d


# ---------- thumbnails ----------
def render(data, width: int, height: int, ratio: float = 1.0) -> fitz.Pixmap:
    """The tool's own markups on a white page, fitted into width x height pixels (times `ratio` for sharp screens)."""
    d, made = _scratch(data, margin=8.0)
    box = fitz.Rect()
    for m in d.markups(page_no=0):
        box |= m.rect
    page = d.doc[0]
    box = (box + (-2, -2, 2, 2)) & page.rect
    zoom = min(width / box.width, height / box.height, 3.0) * ratio
    return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=box, alpha=False)
