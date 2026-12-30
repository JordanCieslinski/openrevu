"""Operations on the open document for the interface. No Qt.

Markups are remembered as (page, xref) and looked up again for every use: undo, redo, save and a failed
step all reopen the document, which invalidates any Markup object.
"""
from __future__ import annotations

import math

import pymupdf as fitz

from openrevu import markup_meta, markup_shapes, turn
from openrevu._util import undo_step
from openrevu.core import PARENT_KEY, STATUSES, TEXT_MARKUP_TYPES, Document, Markup, _now, _xget, cloud_points
from openrevu.geometry import ellipse_points
from openrevu.scale_setup import describe, is_calibrated
from openrevu.selection import group_id

from . import textbox

DRAG_TOOLS = {"pen", "rectangle", "ellipse", "line", "arrow", "cloud", "highlight", "text"}
CLICK_TOOLS = {"polygon", "area", "perimeter"}            # a point per click
TWO_POINT = {"line", "arrow", "length", "calibrate"}
POINTING = {"pan", "select", "textSelect"}                # tools that draw nothing
# placed once, then back to Pan; measuring, counting and the pen are used over and over
ONCE = {"text", "callout", "note", "highlight", "rectangle", "ellipse", "line", "arrow", "cloud", "polygon", "stamp"}
TOOLS = {"note", "callout", "count", "stamp"} | POINTING | DRAG_TOOLS | CLICK_TOOLS | TWO_POINT
# tools whose points snap to the drawing (the callout's only for its tip)
SNAPPING = {"rectangle", "ellipse", "line", "arrow", "cloud", "polygon", "callout", "length", "area", "perimeter",
            "count", "calibrate"}
HANDLES = ((0, 0), (.5, 0), (1, 0), (1, .5), (1, 1), (.5, 1), (0, 1), (0, .5))
NUDGE = 14.0                                              # how far a duplicate lands from its original


class Drawing(Document):
    """The open document. The engine lays two things along the unturned page: a measurement's label, and a highlight
    of bare paper, which then has its round ends on the long sides. Here both are upright on a turned page. Done
    here so the classic application's files stay as they were."""

    def _markup_text(self, pno, rect, kind, color):
        page = self._page(pno)
        area = self._ru(pno, rect)
        if not page.rotation or any(fitz.Rect(w[:4]).intersects(area) for w in page.get_text("words")):
            return super()._markup_text(pno, rect, kind, color)
        quad = fitz.Rect(rect).normalize().quad * page.derotation_matrix      # corners as seen
        a = getattr(page, f"add_{kind}_annot")(quads=[quad])
        a.set_colors(stroke=color)
        a.set_info(title=self.author, **_now(), subject=kind.title())
        a.update()
        return a

    def _label(self, pno, center, text, color, parent):
        super()._label(pno, center, text, color, parent)
        page = self._page(pno)
        if page.rotation:
            label = page.load_annot(page.annot_xrefs()[-1][0])           # the one just added
            label.set_rotation(page.rotation)
            label.update()


def markups(doc, pno):
    return doc.markups(page_no=pno)


def _wrapped(doc, pno, xrefs):
    """{xref: Markup} for the wanted annotations of a page. Far cheaper than wrapping every markup on it."""
    page = doc._page(pno)
    return {a.xref: Markup(a, pno, page, doc) for a in markup_meta.page_annots(page) if a.xref in xrefs}


def find(doc, pno, xref):
    if not 0 <= pno < doc.page_count:
        return None
    return _wrapped(doc, pno, {xref}).get(xref)


def selected(doc, selection):
    """The Markup of every (page, xref) still in the document, in selection order."""
    wanted: dict = {}
    for pno, xref in selection:
        if 0 <= pno < doc.page_count:
            wanted.setdefault(pno, set()).add(xref)
    by_page = {pno: _wrapped(doc, pno, xrefs) for pno, xrefs in wanted.items()}
    return [m for m in (by_page.get(p, {}).get(x) for p, x in selection) if m is not None]


def with_group(doc, pno, xref):
    """The markup and everything grouped with it, as (page, xref)."""
    items = markups(doc, pno)
    me = next((m for m in items if m.xref == xref), None)
    group = me and group_id(me)
    if not group:
        return [(pno, xref)] if me else []
    return [(pno, m.xref) for m in items if m.xref != xref and group_id(m) == group] + [(pno, xref)]


def family(m):
    """The markup and its children (label, cut-outs, radius line).

    As Markup._children_markups, but in one pass over the page: that one looks every annotation up again."""
    keys = (str(m.xref), f"{m.xref} 0 R")
    return [m, *(Markup(a, m.page_no, m._page, m.d) for a in markup_meta.page_annots(m._page)
                 if _xget(m.d.doc, a.xref, PARENT_KEY) in keys)]


def areas(items):
    """{page: [rectangles]} covering the markups and their children, for redrawing."""
    out: dict = {}
    for m in items:
        for part in family(m):
            out.setdefault(m.page_no, []).append(tuple(part.rect))
    return out


def merge(*many):
    out: dict = {}
    for one in many:
        for pno, rects in one.items():
            out.setdefault(pno, []).extend(rects)
    return out


def hit(doc, pno, point, tol):
    m = doc.markup_at(pno, point, tol)
    if m is None or m.kind == "Widget":
        return None
    return m.xref


def inside(doc, pno, rect):
    """Markups the dragged rectangle touches."""
    from openrevu.selection import touches
    box = fitz.Rect(rect).normalize()
    return [(pno, m.xref) for m in markups(doc, pno) if touches(box, m)]


def outline(tool, pts):
    """The line to preview for a tool and its points (visual coordinates): (points, closed)."""
    if len(pts) < 2:
        return list(pts), False
    if tool in ("rectangle", "highlight", "text", "callout", "cloud", "ellipse"):
        r = fitz.Rect(pts[0], pts[-1]).normalize()
        if tool == "cloud" and r.width > 1 and r.height > 1:
            return cloud_points(r), True
        if tool == "ellipse":
            return ellipse_points(r, 72), True
        return [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)], True
    return list(pts), tool in ("polygon", "area", "perimeter") and len(pts) > 2


def running_value(doc, pno, tool, pts):
    """The text shown beside the pointer while measuring."""
    if len(pts) < 2 or tool not in ("length", "area", "perimeter", "calibrate"):
        return ""
    sc = doc.scale_at(pno, pts)
    if tool == "calibrate":
        return f"{math.dist(pts[0], pts[-1]) / 72:.2f} in on paper"
    if tool == "length":
        text = doc.fmt("length", sc.length(pts), sc.unit)
    elif tool == "area" and len(pts) > 2:
        text = doc.fmt("area", sc.area(pts), sc.unit)
    elif tool == "perimeter":
        text = doc.fmt("perimeter", sc.length(pts + pts[:1] if len(pts) > 2 else pts), sc.unit)
    else:
        text = doc.fmt("length", sc.length(pts), sc.unit)
    return text if is_calibrated(doc, pno) else f"{text} (scale not set)"


def enough(tool, pts) -> bool:
    if tool in ("note", "count"):
        return len(pts) >= 1
    if tool == "pen":
        return len(pts) >= 2
    if tool in ("polygon", "area"):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return len(pts) >= 3 and (max(xs) - min(xs)) * (max(ys) - min(ys)) > 4
    if tool == "perimeter":
        return len(pts) >= 3
    if len(pts) < 2:
        return False
    if tool in TWO_POINT:
        return math.dist(pts[0], pts[-1]) > 2
    r = fitz.Rect(pts[0], pts[-1]).normalize()
    return r.width > 3 and r.height > 3


def create(doc, tool, pno, pts, text="", defaults=None):
    """Add the markup a tool draws, as one undo step. `defaults` are the properties the person chose for new
    markups of this type. Returns (xref of the markup, areas to redraw)."""
    pts = [(float(p[0]), float(p[1])) for p in pts]
    rect = fitz.Rect(pts[0], pts[-1]).normalize()
    before = {m.xref for m in doc.markups(page_no=pno, include_children=True)}
    with undo_step(doc, label=f"add_{tool}"):
        if tool == "pen":
            a = doc.add_freehand(pno, pts)
        elif tool == "rectangle":
            a = doc.add_rect(pno, rect)
        elif tool == "ellipse":
            a = doc.add_ellipse(pno, rect)
        elif tool in ("line", "arrow"):
            a = doc.add_line(pno, pts[0], pts[-1], arrow=tool == "arrow")
        elif tool == "cloud":
            a = doc.add_cloud(pno, rect)
        elif tool == "polygon":
            a = doc.add_polygon(pno, pts)
        elif tool == "highlight":
            a = doc.add_highlight(pno, rect)
        elif tool == "text":
            a = doc.add_text(pno, rect, text)
        elif tool == "callout":                                # pts: tip, then the box
            box = fitz.Rect(pts[1], pts[-1]).normalize()
            a = doc.add_callout(pno, box, text, pts[0])
            line = [m.xref for m in doc.markups(page_no=pno) if m.xref not in before and m.xref != a.xref]
            markup_shapes._new_group(doc.doc, [a.xref, *line])     # the box and its leader move together
        elif tool == "note":
            a = doc.add_note(pno, pts[0], text)
        elif tool == "length":
            a = doc.add_length(pno, [pts[0], pts[-1]])[0]
        elif tool == "area":
            a = doc.add_area(pno, pts)[0]
        elif tool == "perimeter":
            a = doc.add_perimeter(pno, pts)[0]
        elif tool == "count":
            a = doc.add_count(pno, pts[0])
        else:
            raise ValueError(f"unknown tool {tool}")
        xref = a.xref
        leader = next((m for m in doc.markups(page_no=pno)
                       if m.xref not in before and m.kind == "Line"), None) if tool == "callout" else None
        if tool in ("text", "callout"):
            textbox.adopt(find(doc, pno, xref))
        _apply_defaults(doc, pno, xref, leader and leader.xref, defaults or {})
        if tool in ("text", "callout"):
            textbox.fit(find(doc, pno, xref))              # grown if what was typed does not fit
            if leader:
                textbox.attach(find(doc, pno, xref), find(doc, pno, leader.xref))
    new = [m for m in doc.markups(page_no=pno, include_children=True) if m.xref not in before]
    return xref, {pno: [tuple(m.rect) for m in new]}


TEXT_COLOURS = {"highlight": (1, 1, 0), "underline": (0, 0.6, 0), "strikeout": (1, 0, 0)}


def mark_text(doc, kind, pno, quads, defaults=None):
    """A highlight, underline or strikeout over lines of text, one markup and one undo step. `quads` are in
    visual coordinates, corners as the text reads (upper left, upper right, lower left, lower right)."""
    colour = TEXT_COLOURS[kind]
    with undo_step(doc, label=f"add_{kind}"):
        page = doc._page(pno)
        turned = [fitz.Quad(*(fitz.Point(p) * page.derotation_matrix for p in quad)) for quad in quads]
        a = getattr(page, f"add_{kind}_annot")(quads=turned)
        a.set_colors(stroke=colour)
        a.set_info(title=doc.author, **_now(), subject=kind.title())
        a.update()
        rect = tuple(a.rect * page.rotation_matrix)
        xref = a.xref
        _apply_defaults(doc, pno, xref, None, defaults or {})
    return xref, {pno: [rect]}


PROPERTIES = ("color", "fill", "width", "opacity", "fontsize")


def _apply_defaults(doc, pno, xref, leader, defaults):
    for name in PROPERTIES:
        value = defaults.get(name)
        if value is None or (name == "fill" and not value and not textbox.is_box(find(doc, pno, xref))):
            continue
        for target in (xref, leader):
            m = target and find(doc, pno, target)
            if m and _applies(m, name) and not _same(_current(m, name), value):
                _set(m, name, value)


def type_of(m) -> str:
    """What kind of markup this is, by the tool that draws it. The name on it can be changed; this cannot."""
    measured = m.measurement()
    if measured:
        return measured[0]
    kind = m.kind
    if kind == "FreeText":
        grouped = [other for other in markups(m.d, m.page_no) if other.kind == "Line"]
        return "callout" if any(textbox.is_leader(line, m) for line in grouped) else "text"
    if kind == "Line":
        return "arrow" if any(m.annot.line_ends or ()) else "line"
    return {"Square": "rectangle", "Circle": "ellipse", "PolyLine": "cloud", "Polygon": "polygon", "Ink": "pen",
            "Text": "note", "Highlight": "highlight", "Underline": "underline", "StrikeOut": "strikeout"}.get(kind, "")


def defaults_of(m):
    """The properties of a markup that new ones of its type would take."""
    out = {name: _current(m, name) for name in PROPERTIES if _applies(m, name)}
    if not 0 <= out.get("opacity", 1) <= 1:
        out["opacity"] = 1.0
    return out


def _applies(m, name) -> bool:
    kind = m.kind
    if name == "fontsize":
        return textbox.is_box(m)
    if name == "fill":
        return kind in ("Square", "Circle", "Polygon", "FreeText")
    if name == "width":
        return kind not in TEXT_MARKUP_TYPES and kind not in ("FreeText", "Text", "Stamp")
    return True


def can_resize(m) -> str:
    """'box', 'points' or '' (move only)."""
    if m.kind in TEXT_MARKUP_TYPES or m.kind == "Text" or turn.angle(m):
        return ""
    measured = m.measurement()
    if measured and measured[0] in ("count", "radius"):
        return ""
    if m.kind in ("Line", "Polygon") or (m.kind == "PolyLine" and m.subject != "Cloud"):
        if len(m.points()) <= 24 and (markup_shapes.read(m.d.doc, m.xref) or {}).get("t") is None:
            return "points"
        return "box"
    return "box" if m.kind in ("Square", "Circle", "FreeText", "Ink", "PolyLine", "Stamp") else ""


def resized(rect, handle, dx, dy, keep=2.0):
    """`rect` with the edges of a handle (index into HANDLES) moved by (dx, dy), never inside out."""
    x0, y0, x1, y1 = rect
    hx, hy = HANDLES[handle]
    if hx == 0:
        x0 = min(x0 + dx, x1 - keep)
    elif hx == 1:
        x1 = max(x1 + dx, x0 + keep)
    if hy == 0:
        y0 = min(y0 + dy, y1 - keep)
    elif hy == 1:
        y1 = max(y1 + dy, y0 + keep)
    return x0, y0, x1, y1


def proportional(was, now, handle):
    """`now`, the rectangle `was` pulled at a handle, with the proportions of `was`; the opposite side stays."""
    width, height = was[2] - was[0], was[3] - was[1]
    hx, hy = HANDLES[handle]
    fx, fy = (now[2] - now[0]) / width, (now[3] - now[1]) / height
    scale = fy if hx == .5 else fx if hy == .5 else max(fx, fy)
    w, h = width * scale, height * scale
    x = now[2] - w if hx == 0 else now[0] if hx == 1 else (was[0] + was[2] - w) / 2
    y = now[3] - h if hy == 0 else now[1] if hy == 1 else (was[1] + was[3] - h) / 2
    return x, y, x + w, y + h


def move(doc, selection, dx, dy):
    items = selected(doc, selection)
    before = areas(items)
    with undo_step(doc, label="move"):
        for m in selected(doc, selection):
            m.move(dx, dy)
    return merge(before, areas(selected(doc, selection)))


def resize(doc, pno, xref, rect):
    m = find(doc, pno, xref)
    before = areas([m])
    with undo_step(doc, label="resize"):
        find(doc, pno, xref).resize(rect)
    return merge(before, areas([find(doc, pno, xref)]))


def resize_text(doc, pno, xref, rect, size, leader=0, handle=(1, 1)):
    """Give a text box a new rectangle and font size, as one undo step; the leader of a callout follows."""
    before = areas(selected(doc, [(pno, x) for x in (xref, leader) if x]))
    with undo_step(doc, label="resize"):
        textbox.adopt(find(doc, pno, xref))
        if abs(textbox.style(find(doc, pno, xref))[0] - size) > 1e-4:
            markup_shapes.format_text(find(doc, pno, xref), size=size)
        textbox.fit(find(doc, pno, xref), rect, handle)
        if leader:
            textbox.attach(find(doc, pno, xref), find(doc, pno, leader))
    return merge(before, areas(selected(doc, [(pno, x) for x in (xref, leader) if x])))


def reshape(doc, pno, xref, points):
    m = find(doc, pno, xref)
    before = areas([m])
    with undo_step(doc, label="reshape"):
        find(doc, pno, xref).reshape(points)
    return merge(before, areas([find(doc, pno, xref)]))


def delete(doc, selection):
    before = areas(selected(doc, selection))
    with undo_step(doc, label="delete"):
        for pno, xref in selection:
            m = find(doc, pno, xref)
            if m is not None:
                doc.delete(m)
    return before


def duplicate(doc, selection):
    """Copies placed a little down and right. Returns (new selection, areas, how many could not be copied)."""
    made, skipped, groups, changed = [], 0, {}, []
    with undo_step(doc, label="duplicate"):
        for m in selected(doc, selection):
            pno, group = m.page_no, group_id(m)
            before = {x.xref for x in doc.markups(page_no=pno, include_children=True)}
            measured = m.measurement()
            colour = tuple(m.annot.colors.get("stroke") or (0, 0.4, 1))
            if m.can_copy:
                xref = doc.add_from_dict(pno, m.to_dict(), (NUDGE, NUDGE)).xref
            elif measured and measured[0] in ("length", "area", "perimeter") and not m.cutouts():
                pts = [(p[0] + NUDGE, p[1] + NUDGE) for p in m.points()]
                add = getattr(doc, "add_" + measured[0])
                xref = add(pno, pts, color=colour, subject=m.subject)[0].xref
            elif measured and measured[0] == "count":
                centre = (m.rect.tl + m.rect.br) / 2
                xref = doc.add_count(pno, (centre.x + NUDGE, centre.y + NUDGE), colour, m.subject).xref
            else:
                skipped += 1
                continue
            if group:
                groups.setdefault(group, []).append(xref)
            made.append((pno, xref))
            changed.append((pno, before))
        for xrefs in groups.values():
            markup_shapes._new_group(doc.doc, xrefs)
    out: dict = {}
    for pno, before in changed:
        out.setdefault(pno, []).extend(tuple(m.rect) for m in doc.markups(page_no=pno, include_children=True)
                                       if m.xref not in before)
    return made, out, skipped


def _colour_of(m):
    if m.kind == "FreeText":
        return list(markup_shapes._da(m.d.doc, m.xref)[1])
    return list(m.annot.colors.get("stroke") or m.annot.colors.get("fill") or ())


def _fill_of(m):
    if m.kind == "FreeText":                # PyMuPDF reports a text box's ground as its stroke colour
        return list(markup_shapes._colour(m.d.doc, m.xref, "C") or ())
    return list(m.annot.colors.get("fill") or ())


def set_property(doc, selection, name, value):
    """Change one property of everything selected, as one undo step. Returns areas to redraw, or None if the
    value was already there. A change to the text or its size makes a box larger when it needs to be."""
    items = selected(doc, selection)
    callout = textbox.one_box(items)
    if callout and name in ("subject", "comment", "author"):
        items = [callout[0]]                                # the leader has no words of its own
    if name == "fontsize":
        items = [m for m in items if textbox.is_box(m)]
    if not items or all(_same(_current(m, name), value) for m in items):
        return None
    wanted = [(m.page_no, m.xref) for m in items]
    refit = []                                              # (page, box, leader)
    if name in ("comment", "fontsize"):
        for m in items:
            if textbox.is_box(m):
                leader = next((x for p, x in with_group(doc, m.page_no, m.xref)
                               if x != m.xref and textbox.is_leader(find(doc, p, x), m)), 0)
                refit.append((m.page_no, m.xref, leader))
    changed = wanted + [(p, leader) for p, _, leader in refit if leader]
    before = areas(selected(doc, changed))
    with undo_step(doc, label=f"set_{name}"):
        for pno, xref, _ in refit:
            textbox.adopt(find(doc, pno, xref))
        for m in selected(doc, wanted):
            _set(m, name, value)
        for pno, xref, leader in refit:
            textbox.fit(find(doc, pno, xref))
            if leader:
                textbox.attach(find(doc, pno, xref), find(doc, pno, leader))
    return merge(before, areas(selected(doc, changed)))


def _set(m, name, value):
    measured = m.measurement()
    if name == "subject":
        m.set_subject(value)
    elif name == "comment":
        m.set_comment(value)
    elif name == "status":
        m.set_status(value)
    elif name == "author":
        m._edit()
        m.annot.set_info(title=value)
        m.annot.update()
    elif name == "color" and textbox.is_box(m):
        textbox.adopt(m)
        markup_shapes.format_text(m, color=tuple(value))
    elif name == "color":
        filled = measured and m.annot.colors.get("fill")
        m.set_colors(stroke=tuple(value), fill=tuple(value) if filled else None)
        if measured:
            m._relabel(measured[0])
    elif name == "fill" and textbox.is_box(m):
        textbox.adopt(m)
        markup_shapes.format_text(m, fill=tuple(value))
    elif name == "fill":
        m.set_colors(fill=tuple(value))
    elif name == "width":
        m.set_width(float(value))
    elif name == "opacity":
        m.set_opacity(float(value))
    elif name == "fontsize":
        markup_shapes.format_text(m, size=float(value))
    else:
        raise ValueError(f"unknown property {name}")


def _same(a, b) -> bool:
    """Equal, allowing for the single precision a PDF number comes back with."""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-4
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _current(m, name):
    if name in ("subject", "comment", "status", "author"):
        return getattr(m, name)
    if name == "color":
        return _colour_of(m)
    if name == "fill":
        return _fill_of(m)
    if name == "width":
        return m.annot.border.get("width", 1)
    if name == "opacity":
        return m.annot.opacity
    if name == "fontsize":
        return textbox.style(m)[0] if textbox.is_box(m) else None
    return None


KINDS = {"Square": "Rectangle", "Circle": "Ellipse", "Ink": "Pen", "FreeText": "Text", "Text": "Note",
         "PolyLine": "Polyline"}


def title(m):
    measured = m.measurement()
    if measured:
        return measured[0].capitalize()
    subject = m.subject
    if subject in ("Cloud", "Arrow", "Line", "Callout", "Highlight", "Note"):
        return subject
    return KINDS.get(m.kind, m.kind)


def value_text(m):
    measured = m.measurement()
    return m.d.fmt(*measured) if measured else ""


def info(doc, selection):
    """What the inspector shows, or {} with nothing selected."""
    items = selected(doc, selection)
    if not items:
        return {}
    callout = textbox.one_box(items)
    m = callout[0] if callout else items[-1]
    kind, measured = m.kind, m.measurement()
    one = len(items) == 1 or callout is not None
    detail = ""
    if one and measured and measured[0] == "area":
        pts = m.outline()
        sc = doc.scale_at(m.page_no, pts)
        detail = "Perimeter " + doc.fmt("perimeter", sc.length(pts + pts[:1]), sc.unit)
    subject = m.subject
    opacity = m.annot.opacity
    width = m.annot.border.get("width", -1)
    return {
        "count": len(items),
        "one": one,                            # a callout is one thing to the reader, two markups in the file
        "kind": title(m) if one else f"{len(items)} markups",
        "fontSize": next((textbox.style(x)[0] for x in [m, *reversed(items)] if textbox.is_box(x)), 0),
        "sizes": list(textbox.SIZES),
        "canDefault": one and bool(type_of(m)),
        "value": value_text(m) if one else "",
        "detail": detail,
        "subject": subject if one else "",
        "color": _colour_of(m),
        "fill": _fill_of(m),
        "hasFill": kind in ("Square", "Circle", "Polygon", "FreeText"),
        "hasWidth": kind not in TEXT_MARKUP_TYPES and kind not in ("FreeText", "Text", "Stamp"),
        "width": width if width is not None and width >= 0 else 1.0,
        "opacity": opacity if 0 <= opacity <= 1 else 1.0,
        "status": m.status,
        "statuses": sorted(set(STATUSES) | set(markup_meta.status_names(doc)), key=lambda s: (s != "", s)),
        "comment": m.comment if one else "",
        "author": m.author if one else "",
        "isText": kind == "FreeText" or kind == "Text",
    }


def scale_text(doc, pno):
    if not is_calibrated(doc, pno):
        return "Scale not set"
    text = describe(doc.scale_for(pno))
    return text.split(" · ", 1)[-1]


def rows(doc):
    """Every markup as a row of the markups list."""
    out = []
    for pno in range(doc.page_count):
        for m in markup_shapes.without_parts(markups(doc, pno)):
            name = m.subject or title(m)
            if m.kind == "FreeText" and m.comment:
                name = " ".join(m.comment.split())
            out.append({"key": f"{pno}:{m.xref}", "page": pno, "xref": m.xref, "name": name, "kind": title(m),
                        "value": value_text(m), "color": _colour_of(m), "status": m.status})
    return out


def totals(doc):
    return [{"name": kind.capitalize(), "value": doc.fmt(kind, value, unit)}
            for (kind, unit), value in sorted(doc.takeoff().items())]


def markup_matches(doc, query, limit=40):
    needle = " ".join(query.split()).casefold()
    out = []
    for row in rows(doc):
        m = find(doc, row["page"], row["xref"])
        text = " ".join((m.subject, m.comment, row["value"], row["kind"]))
        if needle in " ".join(text.split()).casefold():
            out.append(row)
            if len(out) >= limit:
                break
    return out


# --- copies --------------------------------------------------------------------------------------------------------
def save_copy(doc, path, *, flatten=False, force=False):
    """Write a copy (optionally with the markups flattened into the pages) and leave the open document as it is."""
    import os
    import tempfile

    from openrevu import flattening
    from openrevu.core import Document

    credential = doc._owner_pw or doc._password
    with tempfile.TemporaryDirectory(prefix="openrevu-") as folder:
        source = os.path.join(folder, "copy.pdf")
        with open(source, "wb") as f:
            f.write(doc._snapshot())              # keeps the encryption of the original
        copy = Document(source, credential)
        try:
            if flatten:
                flattening.flatten(copy)
            copy.save(path, force=force)
        finally:
            copy.clear_history()
            copy.doc.close()
