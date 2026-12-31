"""Qt-free core: PDF markup, scale calibration, takeoff, undo/redo."""
from __future__ import annotations

import base64
import contextlib
import csv
import datetime
import getpass
import json
import math
import os
import re
import sys
import tempfile
import weakref
from dataclasses import dataclass
from typing import BinaryIO

import pymupdf as fitz  # PyMuPDF

from ._util import mutates as _mutates, undo_step
from . import markup_meta, markup_shapes, pdfmeasure, geometry, turn
from .filesafety import FileChangedError, PasswordRequired, fingerprint, staged_save
from .pages import PageOps
from .sheets import SheetOps

TAG = "OpenRevu"
UNITS = {"mm": 25.4, "cm": 2.54, "m": 0.0254, "in": 1.0, "ft": 1 / 12.0, "yd": 1 / 36.0}
STATUSES = ["", "Accepted", "Rejected", "Cancelled", "Completed", "Reviewed"]
MEASURE_KEY, STATUS_KEY, PARENT_KEY = "OR_Measure", "OR_Status", "OR_Parent"
VERTEX_TYPES = {"Line", "PolyLine", "Polygon", "Ink"}
RECT_TYPES = {"Square", "Circle", "FreeText", "Text", "Stamp", "FileAttachment"}
TEXT_MARKUP_TYPES = {"Highlight", "Underline", "StrikeOut", "Squiggly"}  # move-only (quad points)
DEPTH_KEY = "OR_Depth"
CUSTOM_KEY = "OR_Custom"
COLUMN_TYPES = ("text", "number", "choice", "check", "date")
BASE_COLUMNS = ("Page", "Subject", "Type", "Author", "Status", "Comment", "Value")
RECREATABLE_KINDS = {"Square", "Circle", "Line", "PolyLine", "Polygon", "Ink", "FreeText", "Text"}  # can be copied / saved as tools
RESIZABLE_MEASURES = {"length", "perimeter", "area", "volume", "diameter", "radius", "angle"}
RADIUS_LINE, CUTOUT = "Radius line", "Cutout"


@dataclass
class Scale:
    """Maps PDF points to real-world units: real = unit_per_pt * points."""
    unit: str = "ft"
    unit_per_pt: float = 1 / 72 / 12  # 1 pt == 1/72 in, i.e. 1:1 paper

    def __post_init__(self):
        if self.unit not in UNITS or not math.isfinite(self.unit_per_pt) or self.unit_per_pt <= 0:
            raise ValueError("invalid scale")

    @classmethod
    def from_calibration(cls, p1, p2, real_length: float, unit: str) -> "Scale":
        d = math.dist(p1, p2)
        if d <= 0 or real_length <= 0:
            raise ValueError("calibration needs two distinct points and a positive length")
        if unit not in UNITS:
            raise ValueError(f"unknown unit {unit!r}")
        return cls(unit, real_length / d)

    @classmethod
    def from_ratio(cls, paper_in: float, real: float, unit: str) -> "Scale":
        """e.g. 1/4 in on paper = 1 ft real: from_ratio(0.25, 1, 'ft')."""
        if paper_in <= 0 or real <= 0 or unit not in UNITS:
            raise ValueError("invalid ratio")
        return cls(unit, real / (paper_in * 72))

    def length(self, pts) -> float:
        return sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) * self.unit_per_pt

    def area(self, pts) -> float:
        return polygon_area(pts) * self.unit_per_pt ** 2

    def to_dict(self):
        return {"unit": self.unit, "unit_per_pt": self.unit_per_pt}

    @classmethod
    def from_dict(cls, d) -> "Scale":
        return cls(d["unit"], float(d["unit_per_pt"]))

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, s: str) -> "Scale":
        return cls.from_dict(json.loads(s))


def polygon_area(pts) -> float:
    """Shoelace formula, absolute value."""
    pts = list(pts)
    if len(pts) < 3:
        return 0.0
    s = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


def angle_deg(a, b, c) -> float:
    """Angle at vertex b between rays b->a and b->c, degrees in [0, 180]."""
    v1, v2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
    n = math.hypot(*v1) * math.hypot(*v2)
    if n == 0:
        raise ValueError("degenerate angle")
    return math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / n))))


def cloud_points(rect: fitz.Rect, arc: float = 14.0, steps: int = 6):
    """Closed polyline of outward scallops around rect (revision cloud)."""
    r = fitz.Rect(rect).normalize()
    corners = [r.tl, r.tr, r.br, r.bl, r.tl]
    pts = []
    for a, b in zip(corners, corners[1:]):
        n = max(1, round(math.dist(a, b) / arc))
        dx, dy = (b.x - a.x) / n, (b.y - a.y) / n
        nx, ny = dy, -dx
        for i in range(n):
            sx, sy = a.x + dx * i, a.y + dy * i
            for k in range(steps):
                t = k / steps
                bulge = math.sin(math.pi * t) * 0.35
                pts.append((sx + dx * t + nx * bulge, sy + dy * t + ny * bulge))
    pts.append(pts[0])
    return pts


STYLES = ("decimal", "feet-inches")
FRACTIONS = (2, 4, 8, 16, 32, 64)


def feet_inches(inches: float, denominator: int = 16) -> str:
    """Architectural length, rounded to the nearest 1/denominator inch: 150.5 -> 12' 6 1/2\"."""
    if denominator not in FRACTIONS:
        raise ValueError(f"the fraction must be one of {FRACTIONS}")
    sign = "-" if inches < 0 else ""
    units = round(abs(inches) * denominator)            # whole number of 1/denominator inches
    whole, frac = divmod(units, denominator)
    feet, inch = divmod(whole, 12)
    if frac:
        g = math.gcd(frac, denominator)
        inch_text = f"{inch} {frac // g}/{denominator // g}" if inch else f"{frac // g}/{denominator // g}"
    else:
        inch_text = str(inch)
    if feet and not (inch or frac):
        return f"{sign}{feet}'"
    return f"{sign}{feet}' {inch_text}\"" if feet else f"{sign}{inch_text}\""


_MARKS = {"′": "'", "’": "'", "‘": "'", "″": '"', "”": '"', "“": '"'}
_FRACTION = r"(?:\d+[\s-]+\d+/\d+|\d+/\d+|\d+(?:\.\d*)?|\.\d+)"
_FEET = re.compile(rf"(?:({_FRACTION})\s*(?:'|ft\.?|feet|foot))?[\s-]*(?:({_FRACTION})\s*(?:\"|''|in\.?|inch(?:es)?)?)?", re.I)
_PLAIN = re.compile(rf"({_FRACTION})\s*(mm|cm|m|yd)?", re.I)


def _number(text: str) -> float:
    whole = 0.0
    parts = re.split(r"[\s-]+", text.strip())
    if len(parts) == 2:
        whole = float(parts.pop(0))
    top, _, bottom = parts[0].partition("/")
    if bottom and not float(bottom):
        raise ValueError("a fraction cannot be divided by zero")
    return whole + float(top) / float(bottom or 1)


def parse_length(text: str, unit: str) -> float:
    """A typed length in `unit`: 12'-6", 6 1/2", 12.5 (already in `unit`), 3.5 m, 800mm, 2 yd."""
    t = str(text).strip()
    for mark, plain in _MARKS.items():
        t = t.replace(mark, plain)
    error = ValueError(f"{str(text).strip()!r} is not a length; type it like 12'6\", 12.5, 3.5m or 800mm")
    plain = _PLAIN.fullmatch(t)
    if plain:
        value = _number(plain[1]) * (UNITS[unit] / UNITS[plain[2].lower()] if plain[2] else 1)
    else:
        m = _FEET.fullmatch(t)
        if not m or not any(m.groups()) or not re.search(r"['\"a-z]", t, re.I):
            raise error
        inches = 12 * _number(m[1] or "0") + _number(m[2] or "0")
        value = inches * UNITS[unit]
    if not math.isfinite(value) or value <= 0:
        raise ValueError("a length must be more than zero")
    return value


def format_value(kind: str, val: float, unit: str, style: str = "decimal", denominator: int = 16) -> str:
    """Human-readable measurement, e.g. 'area' 12.5 'ft' -> '12.50 ft²'.
    With style='feet-inches', lengths in feet or inches read like 12' 6 1/2\"."""
    suffix = {"area": "²", "volume": "³"}.get(kind, "")
    if kind == "angle":
        return f"{val:.1f}°"
    if kind == "count":
        return f"{val:g} ea"
    if style == "feet-inches" and kind in ("length", "perimeter", "diameter", "radius") and unit in ("ft", "in"):
        return feet_inches(val * (12 if unit == "ft" else 1), denominator)
    return f"{val:.2f} {unit}{suffix}"


def _xget(doc, xref, key):
    t, v = doc.xref_get_key(xref, key)
    return None if t == "null" else v


def _pdf_scale(pair):
    if pair:
        try:
            return Scale(*pair)
        except ValueError:
            pass
    return None


class Markup:
    """A PDF annotation plus OpenRevu metadata (measurement, status, replies)."""

    def __init__(self, annot: fitz.Annot, page_no: int, page: fitz.Page, d: "Document"):
        self._annot, self.page_no, self._page, self.d = annot, page_no, page, d  # keep page alive
        self._gen = d.generation
        self._xref = annot.xref

    @property
    def annot(self) -> fitz.Annot:
        if self._gen != self.d.generation:  # underlying document was reopened (undo/redo): avoid a native crash
            raise RuntimeError("stale markup: re-fetch it from Document.markups()")
        return self._annot

    @property
    def xref(self) -> int:
        return self._xref

    @property
    def kind(self) -> str:
        return self.annot.type[1]

    @property
    def subject(self) -> str:
        return self.annot.info.get("subject", "")

    @property
    def comment(self) -> str:
        return self.annot.info.get("content", "")

    @property
    def author(self) -> str:
        return self.annot.info.get("title", "")

    @property
    def date(self) -> str:
        return self.annot.info.get("modDate", "") or self.annot.info.get("creationDate", "")

    @property
    def rect(self) -> fitz.Rect:
        """Bounding box in visual page coordinates."""
        return self.d._rv(self.page_no, self.annot.rect)

    @property
    def status(self) -> str:
        v = _xget(self.d.doc, self.xref, STATUS_KEY)
        return v or ""

    def measurement(self):
        """(kind, value, unit) if this is a measurement markup, else None."""
        v = _xget(self.d.doc, self.xref, MEASURE_KEY)
        if v:  # Keep OpenRevu's recorded value until the user explicitly recalculates.
            kind, val, unit = v.split(":", 2)
            return kind, float(val), unit
        doc = self.d.doc
        kind = pdfmeasure.intent(doc, self.xref, self.kind)
        if not kind:
            return None
        pts = self.points()
        if len(pts) < (3 if kind == 'area' else 2):
            return None
        if _xget(doc, self.xref, 'Measure') is not None:
            sc = _pdf_scale(pdfmeasure.measure(doc, pdfmeasure.key(doc, self.xref, 'Measure')))
            if sc is None:  # Never substitute another scale for an unsupported format.
                return None
        else:
            sc = self.d.scale_at(self.page_no, pts)
            if sc == Scale() and self.page_no not in self.d.page_scales:
                return None
        return kind, sc.area(pts) if kind == 'area' else sc.length(pts), sc.unit

    def custom(self) -> dict:
        """Values of the custom columns that are set on this markup."""
        v = _xget(self.d.doc, self.xref, CUSTOM_KEY)
        if not v:
            return {}
        try:
            return json.loads(base64.b64decode(v).decode("utf-8"))
        except (ValueError, TypeError):
            return {}

    def set_custom(self, name: str, value) -> None:
        """Set a custom column value. An empty value clears it. Numbers and choices are checked."""
        col = next((c for c in self.d.columns if c["name"] == name), None)
        if col is None:
            raise KeyError(f"no custom column named {name!r}")
        value = column_value(col, value)
        self._edit()
        vals = {k: v for k, v in self.custom().items() if k != name}
        if value is not None:
            vals[name] = value
        enc = base64.b64encode(json.dumps(vals, ensure_ascii=False).encode("utf-8")).decode("ascii")
        self.d.doc.xref_set_key(self.xref, CUSTOM_KEY, f"({enc})" if vals else "null")

    def replies(self):
        out = []
        for a in self._page.annots() or []:
            if _xget(self.d.doc, a.xref, "IRT") == f"{self.xref} 0 R":
                out.append((a.info.get("title", ""), a.info.get("content", "")))
        return out

    # --- editing (each checkpoints for undo) ---
    @property
    def is_cutout(self) -> bool:
        """A hole in an area or volume measurement (a child of it)."""
        return (self.kind == "Polygon" and _xget(self.d.doc, self.xref, PARENT_KEY) is not None
                and self.subject == CUTOUT)

    def parent(self):
        """The markup a cut-out or label belongs to, or None."""
        ref = _xget(self.d.doc, self.xref, PARENT_KEY)
        if ref is None:
            return None
        xref = int(ref.split()[0])
        return next((Markup(a, self.page_no, self._page, self.d) for a in self._page.annots() or []
                     if a.xref == xref), None)

    def cutouts(self):
        return [c for c in self._children_markups() if c.kind == "Polygon" and c.subject == CUTOUT]

    def outline(self):
        """The corners of an area or volume (an ellipse as a polygon), in visual coordinates."""
        if self.kind == "Circle":
            points = geometry.ellipse_points(self._inner())
            by = turn.angle(self)
            if not by:
                return points
            middle = turn.centre(self)
            return [turn.turned(p, middle, by) for p in points]
        return self.points()

    def _inner(self):
        """The drawn rectangle of a Square or Circle: annot.rect also holds the border padding. Of a turned one,
        the rectangle it is when upright."""
        if turn.angle(self):
            return turn.box(self, inner=True)
        a, (l, t, r, b) = self.annot.rect, self._rd()
        return self.d._rv(self.page_no, fitz.Rect(a.x0 + l, a.y0 + t, a.x1 - r, a.y1 - b))

    def net_area(self, children=None) -> float:
        """Area on the paper in pt², less the cut-outs."""
        if children is None:
            children = self._children_markups()
        if self.kind == "Circle":
            r = self._inner()
            gross = math.pi / 4 * r.width * r.height
        else:
            gross = polygon_area(self.points())
        return gross - sum(polygon_area(c.points()) for c in children if c.subject == CUTOUT)

    def radius_geometry(self):
        """(centre, a point on the curve) of a radius measurement, in visual coordinates."""
        if self.kind == "Circle":
            r = self._inner()
            c = ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
            line = next((m for m in self._children_markups() if m.subject == RADIUS_LINE), None)
            end = line.points()[-1] if line else (r.x1, c[1])
            n = math.dist(c, end) or 1
            return c, (c[0] + (end[0] - c[0]) * r.width / 2 / n, c[1] + (end[1] - c[1]) * r.width / 2 / n)
        a, through, b = self.points()
        return geometry.circle_through(a, through, b)[0], through

    def _radius_ends(self):
        """The radius line as drawn: from the centre, or from the page edge if the centre is off the page."""
        c, p = self.radius_geometry()
        page = self._page.rect
        t = 1.0
        for v, w, low, high in ((p[0], c[0], page.x0, page.x1), (p[1], c[1], page.y0, page.y1)):
            if w < low <= v:
                t = min(t, (v - low) / (v - w))
            elif w > high >= v:
                t = min(t, (high - v) / (w - v))
        return (p[0] + (c[0] - p[0]) * t, p[1] + (c[1] - p[1]) * t), p

    def _draw_radius(self, children=None):
        """(Re)draw the radius line in the colour and width of its circle or arc."""
        ends = self._radius_ends()
        for child in (self._children_markups() if children is None else children):
            if child.subject == RADIUS_LINE:
                self._page.delete_annot(child.annot)
        a = self._page.add_line_annot(*self.d._tus(self.page_no, ends))
        a.set_colors(stroke=tuple(self.annot.colors.get("stroke") or (0, 0.4, 1)))
        a.set_border(width=self.annot.border.get("width", 1.5))
        a.set_opacity(self.annot.opacity)
        a.set_info(title=self.d.author, subject=RADIUS_LINE)
        a.update()
        self.d.doc.xref_set_key(a.xref, PARENT_KEY, f"{self.xref} 0 R")

    def check_unlocked(self):
        if markup_shapes.is_locked(self):
            raise ValueError("this markup is locked; unlock it first")

    def _edit(self):
        self.check_unlocked()
        self.d.checkpoint()

    def set_colors(self, stroke=None, fill=None):
        self.check_unlocked()  # outside the undo step: a refusal must not reload the document
        with undo_step(self.d):
            self._edit()
            if self.kind == "FreeText":  # there /C is the background and the text colour lives in /DA
                if fill is not None:
                    markup_shapes._set_colour(self.d.doc, self.xref, "C", fill)
                self.annot.update(text_color=stroke)
            else:
                kw = {}
                if stroke is not None:
                    kw["stroke"] = stroke
                if fill is not None:
                    kw["fill"] = fill
                self.annot.set_colors(**kw)
                self.annot.update()
            markup_shapes.propagate(self, stroke=stroke)

    def set_width(self, w):
        self.check_unlocked()  # outside the undo step: a refusal must not reload the document
        with undo_step(self.d):
            self._edit()
            self.annot.set_border(width=w)
            self.annot.update()
            markup_shapes.propagate(self, width=w)

    def set_opacity(self, o):
        self.check_unlocked()  # outside the undo step: a refusal must not reload the document
        with undo_step(self.d):
            self._edit()
            self.annot.set_opacity(o)
            self.annot.update()
            markup_shapes.propagate(self, opacity=o)

    def set_subject(self, s):
        if self.is_cutout:
            raise ValueError("a cutout has no subject of its own")
        self._edit()
        self.annot.set_info(subject=s)
        self.annot.update()

    def set_comment(self, c):
        self.check_unlocked()  # outside the undo step: a refusal must not reload the document
        with undo_step(self.d):
            self._edit()
            self.annot.set_info(content=c)
            self.annot.update()
            markup_shapes.sync_text(self)

    def set_status(self, s, *, any_name=False):
        """`any_name` takes a status that this document does not list (from a peer or an imported file)."""
        if s not in STATUSES and s not in markup_meta.status_names(self.d) and not any_name:
            raise ValueError(f"unknown status {s!r}")
        self.d.checkpoint()  # review status is not an edit of a locked markup
        markup_meta.set_string(self.d.doc, self.xref, STATUS_KEY, s)

    def reshape(self, points):
        """Replace the vertices (visual coordinates) of a line, polyline or polygon markup."""
        from .geometry import write_vertices
        self.check_unlocked()
        if self.is_cutout:
            raise ValueError("a cutout cannot be reshaped; delete it and draw it again")
        points = list(points)
        kind = (markup_shapes.read(self.d.doc, self.xref) or {}).get("t")
        if kind == "arc" and len(points) != 3:
            raise ValueError("an arc has exactly three points: start, a point on the curve, and end")
        if kind == "leader" and markup_shapes._cloud_part(self, "cloudplus"):
            # a grouped leader is derived from its cloud and box: move the point where it meets the cloud
            return markup_shapes.set_callout(markup_shapes._cloud_part(self, "cloudplus"), anchor=points[-1])
        with undo_step(self.d):
            write_vertices(self, points)

    def _children(self):
        # Older documents used bare numbers. New links are real PDF references
        # so garbage collection can renumber parents without orphaning children.
        keys = (str(self.xref), f"{self.xref} 0 R")
        return [a for a in self._page.annots() or []
                if _xget(self.d.doc, a.xref, PARENT_KEY) in keys]

    def points(self):
        """Geometry in visual coordinates: list of points; for Ink, list of strokes."""
        v, pn = self.annot.vertices, self.page_no
        if self.kind == "Ink":
            return [[tuple(self.d._tv(pn, p)) for p in st] for st in v]
        return [tuple(self.d._tv(pn, p)) for p in v or []]

    def _check_transformable(self, resize=False):
        self.check_unlocked()
        if self.is_cutout:
            raise ValueError("a cutout cannot be moved or resized by itself; delete it and draw it again")
        k = self.kind
        if k in TEXT_MARKUP_TYPES:
            if resize:
                raise ValueError("text markups follow their text; move them instead of resizing")
        elif k not in VERTEX_TYPES and k not in RECT_TYPES:
            raise ValueError(f"cannot move or resize {k} markups")

    def move(self, dx, dy):
        """Move by (dx, dy) in visual coordinates."""
        self._check_transformable()
        self._edit()
        with turn.upright(self, own_axes=False):
            self._apply(self.d._ru(self.page_no, self.rect + (dx, dy, dx, dy)))

    def resize(self, new_rect):
        """Resize to new_rect (visual coordinates; of a turned markup, as it is when upright, see turn.box).
        Measurements are re-measured."""
        self._check_transformable(resize=True)
        m = self.measurement()
        if m and m[0] not in RESIZABLE_MEASURES:
            raise ValueError("a count marker has a fixed size; move it instead" if m[0] == "count"
                             else "this measurement cannot be resized; delete it and measure again")
        old = self.annot.rect
        if old.width == 0 or old.height == 0:
            raise ValueError("degenerate markup")
        if m and m[0] == "radius":                    # stays a circle
            new, was = fitz.Rect(new_rect), self.rect
            f = max(new.width / was.width, new.height / was.height)
            new_rect = fitz.Rect(new.x0, new.y0, new.x0 + was.width * f, new.y0 + was.height * f)
        self._edit()
        with turn.upright(self):
            self._apply(self.d._ru(self.page_no, new_rect))
        if m:
            self._remeasure(m[0])

    def _children_markups(self):
        return [Markup(c, self.page_no, self._page, self.d) for c in self._children()]

    def _rd(self):
        if turn.angle(self):                          # kept with the angle while the markup is turned
            return turn.padding(self)
        rd = _xget(self.d.doc, self.xref, "RD")
        return tuple(float(v) for v in rd.strip("[]").split()) if rd else (0.0, 0.0, 0.0, 0.0)

    def _label_center(self, kind):
        """Where the measurement label goes (visual coordinates)."""
        if kind == "radius":
            (cx, cy), (px, py) = self.radius_geometry()
            r = math.dist((cx, cy), (px, py)) or 1
            ux, uy = (px - cx) / r, (py - cy) / r
            v = self.measurement()                     # half the label's box, as _label draws it
            half = 3.1 * len("R " + self.d.fmt(*v)) + 4 if v else 30
            off = abs(ux) * half + abs(uy) * 8 + 4     # from a point to the box's centre, clear of the point
            if self.kind != "Circle":
                return px + ux * off, py + uy * off    # just outside the curve
            far = -off if r > 2 * off else -(r + off)  # opposite the radius line; outside a small circle
            return cx + ux * far, cy + uy * far
        if self.kind == "Circle":
            vr = self.rect
            return ((vr.x0 + vr.x1) / 2, (vr.y0 + vr.y1) / 2)
        if kind == "length":
            from .measure_extend import path
            pts = path(self)
            if len(pts) == 4:                          # the middle of the line where it is drawn
                return ((pts[1][0] + pts[2][0]) / 2, (pts[1][1] + pts[2][1]) / 2)
        pts = self.points()
        if kind == "angle":
            return pts[1]
        if kind == "length" and len(pts) > 2:
            return pts[len(pts) // 2]
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))

    def _redraw_label(self, kind, val, unit, children=None):
        """Replace the label of this measurement. Does nothing if it has no label."""
        if children is None:
            children = self._children_markups()
        labels = [c.annot for c in children if c.subject == "Label"]
        if not labels:
            return
        for c in labels:
            self._page.delete_annot(c)
        from .quantities import label_text
        color = tuple(self.annot.colors.get("stroke") or (0, 0.4, 1))   # the label has the colour of its markup
        self.d._label(self.page_no, self._label_center(kind), label_text(self), color, self)

    def _relabel(self, kind):
        """Redraw the label from the stored value. The value itself is never changed."""
        k, val, unit = self.measurement()
        self._redraw_label(k, val, unit)

    def _remeasure(self, kind, children=None, *, recalibrate=False):
        """After resizing or recalibrating, update value, unit and label together from geometry."""
        d, pno = self.d, self.page_no
        if not recalibrate and not _xget(d.doc, self.xref, MEASURE_KEY):
            return  # imported measurements use live geometry and their own scale
        if children is None:
            children = self._children_markups()
        if kind == "radius":
            centre, edge = self.radius_geometry()
            sc = d.scale_at(pno, [centre if self.kind == "Circle" else edge])
            val = sc.unit_per_pt * math.dist(centre, edge)
        elif self.kind == "Circle":
            vr = self._inner()
            w, h = vr.width, vr.height
            sc = d.scale_at(pno, [vr.tl, vr.br])
            if kind == "diameter":
                val = sc.unit_per_pt * w
            else:
                cut = sum(sc.area(c.points()) for c in children if c.subject == CUTOUT)
                val = math.pi / 4 * w * h * sc.unit_per_pt ** 2 - cut
        else:
            pts = self.points()
            sc = d.scale_at(pno, pts)
            if kind == "length":
                val = sc.length(pts)
            elif kind == "perimeter":
                val = sc.length(pts + pts[:1])
            elif kind == "angle":
                val = angle_deg(*pts)
            else:
                cut = sum(sc.area(c.points()) for c in children if c.subject == "Cutout")
                val = sc.area(pts) - cut
                if kind == "volume":
                    # Depth is a real-world length, not a distance on paper. Keep
                    # that length fixed even when the calibration changes units.
                    old_unit = self.measurement()[2]
                    depth = float(_xget(d.doc, self.xref, DEPTH_KEY) or 0)
                    if old_unit not in UNITS or not math.isfinite(depth) or depth <= 0:
                        raise ValueError("cannot remeasure volume without a valid depth and unit")
                    if old_unit != sc.unit:
                        depth *= UNITS[sc.unit] / UNITS[old_unit]
                        d.doc.xref_set_key(self.xref, DEPTH_KEY, repr(depth))
                    val *= depth
        unit = "deg" if kind == "angle" else sc.unit
        d.doc.xref_set_key(self.xref, MEASURE_KEY, f"({kind}:{val:.10g}:{unit})")
        if kind in ('area', 'length') and pdfmeasure.intent(d.doc, self.xref, self.kind) == kind:
            pdfmeasure.mark_measurement(d.doc, self.xref, self.kind, kind, unit, sc.unit_per_pt)
        if kind == "radius":
            self._draw_radius(children)
        self._redraw_label(kind, val, unit, children)

    def _apply(self, new_u: fitz.Rect, children=True):
        """Map the annotation's current (API-space) bbox onto new_u, scaling vertices accordingly."""
        a, page, doc = self.annot, self._page, self.d.doc
        old, outer_old = a.rect, a.rect
        if self.kind in TEXT_MARKUP_TYPES:
            rawq = _xget(doc, self.xref, "QuadPoints")
            nums = [float(v) for v in rawq.strip("[]").split()]
            ddx, ddy = new_u.x0 - old.x0, -(new_u.y0 - old.y0)  # PDF y axis points up
            moved = [v + (ddx if i % 2 == 0 else ddy) for i, v in enumerate(nums)]
            doc.xref_set_key(self.xref, "QuadPoints", "[" + " ".join(f"{v:g}" for v in moved) + "]")
            a.update()
            return
        if self.kind in VERTEX_TYPES and (markup_shapes.read(doc, self.xref) or {}).get("t") != "arc":
            # a.rect is the vertex bbox plus stroke padding: scale the vertices' own bbox, keep the padding
            pts = [p for st in a.vertices for p in st] if self.kind == "Ink" else a.vertices
            vb = fitz.Rect(min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
            pad = (vb.x0 - old.x0, vb.y0 - old.y0, old.x1 - vb.x1, old.y1 - vb.y1)
            new_vb = fitz.Rect(new_u.x0 + pad[0], new_u.y0 + pad[1], new_u.x1 - pad[2], new_u.y1 - pad[3])
            old, new_u = vb, new_vb
        if self.kind in ("Square", "Circle"):  # annot.rect includes the /RD border padding; set_rect wants the inner rect
            l, t, r_, b_ = self._rd()
            old = fitz.Rect(old.x0 + l, old.y0 + t, old.x1 - r_, old.y1 - b_)
            new_u = fitz.Rect(new_u.x0 + l, new_u.y0 + t, new_u.x1 - r_, new_u.y1 - b_)
        sx = new_u.width / old.width if old.width else 1.0
        sy = new_u.height / old.height if old.height else 1.0
        f = lambda p: (new_u.x0 + (p[0] - old.x0) * sx, new_u.y0 + (p[1] - old.y0) * sy)  # noqa: E731
        raw = lambda pts: " ".join(f"{x + page.cropbox.x0:g} {page.mediabox.height - (y + page.cropbox.y0):g}"  # noqa: E731
                                   for x, y in pts)
        if self.kind == "Stamp":
            # Only the rectangle: the artwork is scaled into it. set_rect and update would have MuPDF draw a standard
            # stamp over one made by another program.
            doc.xref_set_key(self.xref, "Rect", f"[{raw([(new_u.x0, new_u.y1), (new_u.x1, new_u.y0)])}]")
        else:
            if self.kind in VERTEX_TYPES:
                self._write_vertices(f)
            else:
                a.set_rect(new_u)
            a.update()
        if children:
            dxu, dyu = new_u.x0 - old.x0, new_u.y0 - old.y0  # translation is identical for padded and inner boxes
            for c in self._children():
                m = Markup(c, self.page_no, page, self.d)
                if m.kind == "Polygon" and m.subject == CUTOUT or m.subject == RADIUS_LINE:
                    m._write_vertices(f)          # cut-outs and radius lines follow: same move and same scaling
                elif math.isclose(sx, 1, abs_tol=1e-6) and math.isclose(sy, 1, abs_tol=1e-6):
                    m._apply(fitz.Rect(c.rect.x0 + dxu, c.rect.y0 + dyu, c.rect.x1 + dxu, c.rect.y1 + dyu), children=False)

    def _write_vertices(self, f):
        """Rewrite the geometry of a line, polyline, polygon, or pen markup with every point mapped through f
        (f works in the annotation API space; see Document._tu)."""
        a, page, doc = self.annot, self._page, self.d.doc
        raw = lambda pts: " ".join(f"{x + page.cropbox.x0:g} {page.mediabox.height - (y + page.cropbox.y0):g}"  # noqa: E731
                                   for x, y in pts)
        v = a.vertices
        if self.kind == "Ink":
            doc.xref_set_key(self.xref, "InkList", "[" + "".join("[" + raw([f(p) for p in st]) + "]" for st in v) + "]")
        elif self.kind == "Line":
            doc.xref_set_key(self.xref, "L", "[" + raw([f(p) for p in v]) + "]")
        else:
            doc.xref_set_key(self.xref, "Vertices", "[" + raw([f(p) for p in v]) + "]")
        a.update()

    @property
    def can_copy(self) -> bool:
        """True if this markup can be copied or saved as a tool (stamps, text markups and measurements cannot)."""
        return self.kind in RECREATABLE_KINDS and not self.measurement()

    def to_dict(self):
        """Serialisable description (for tool chest / copy-paste)."""
        a = self.annot
        c = a.colors
        if self.kind == "FreeText":  # stroke is the text colour and fill the background, as add_from_dict reads them
            c = {"stroke": list(markup_shapes._da(self.d.doc, self.xref)[1]), "fill": c.get("stroke") or None}
        pts = self.points()
        d = {
            "kind": self.kind, "subject": self.subject, "comment": self.comment,
            "stroke": c.get("stroke"), "fill": c.get("fill"), "width": a.border.get("width", 1),
            "opacity": a.opacity, "rect": list(self.rect),
            "vertices": [[list(p) for p in st] for st in pts] if self.kind == "Ink"
            else ([list(p) for p in pts] if pts else None),
            "arrow": bool(a.line_ends and a.line_ends[1] == fitz.PDF_ANNOT_LE_CLOSED_ARROW)
            if self.kind == "Line" else False,
        }
        shape = markup_shapes.extras(self)
        if shape:
            d["shape"] = shape
        return d


class Document(markup_shapes.ShapeOps, SheetOps, PageOps):

    def __init__(self, path: str | None = None, password: str | None = None):
        self.doc = self._open(path) if path else fitz.open()
        self.path = self._loaded_path = os.fspath(path) if path else None
        self.suggested_path = None
        self._disk, self.signed = fingerprint(self.doc.stream) if path else (None, False)
        # Encrypt/P is present even when the PDF opens with an empty user password.
        kind, value = self.doc.xref_get_key(-1, 'Encrypt/P')
        self._permissions = int(value) if kind == 'int' else None
        self._encrypt = self.doc.xref_get_key(-1, 'Encrypt')
        required = bool(self.doc.needs_pass)
        auth = self.doc.authenticate(password) if password and (required or self._permissions is not None) else 0
        if required and not auth:
            self.doc.close()
            raise PasswordRequired("password required or incorrect")
        if (required or self._encrypt[0] != 'null') and self._permissions is None:
            self.doc.close()
            raise ValueError('Cannot safely preserve this PDF’s encryption permissions.')
        self._password = password if required else None
        self._owner_pw = password if auth & 4 else None
        self._owner_only = required and auth == 4
        self.credential_notice = ''
        self.author = getpass.getuser()
        self._depth = 0
        self.generation = 0
        self._pcache: dict[int, fitz.Page] = {}
        self.revision = 0            # counts changes, so caches know when to rebuild
        self._link_doc, self._link_rev = None, -1
        self.viewports: list = []
        self.unit_style, self.fraction = "decimal", 16
        self.columns: list = []   # custom Markups List columns: {"name", "type", "choices"[, "values", "default"]}
        self.hidden = None        # markup_meta.HideView while markups are hidden on screen
        self._undo: list[bytes | BinaryIO] = []
        self._redo: list[bytes | BinaryIO] = []
        self._undo_names, self._redo_names, self._step_label = [], [], None       # a name for each step in the two stacks
        weakref.finalize(self, self._release_history, self._undo, self._redo)
        self._prior_scales = None
        self.modified = False
        self.default_scale, self.page_scales = self._load_scales()

    @staticmethod
    def _open(path: str) -> fitz.Document:
        """Open from memory so the file is never locked (Windows refuses to replace/overwrite open files)."""
        with open(path, "rb") as f:
            return fitz.open("pdf", f.read())

    def _page(self, pno: int) -> fitz.Page:
        """Page object kept alive (annotations returned by add_* are only valid while their page is)."""
        pg = self._pcache.get(pno)
        if pg is None:
            pg = self._pcache[pno] = self.doc[pno]
        return pg

    def _invalidate_pages(self):
        """Call after anything that renumbers/replaces pages or reopens the document."""
        self._pcache = {}
        self._vp_state = None
        self._prior_scales = None
        self.revision += 1
        self.generation += 1

    # --- coordinate spaces ---
    # PyMuPDF annotation/text APIs use unrotated, cropbox-origin, y-down coordinates; the UI and the public
    # OpenRevu API use *visual* coordinates (what is drawn). These convert at the boundary.
    def _tu(self, pno, p):
        return fitz.Point(p) * self._page(pno).derotation_matrix

    def _tv(self, pno, p):
        return fitz.Point(p) * self._page(pno).rotation_matrix

    def _tus(self, pno, pts):
        return [tuple(self._tu(pno, p)) for p in pts]

    def _ru(self, pno, r):
        return fitz.Rect(r).normalize() * self._page(pno).derotation_matrix

    def _rv(self, pno, r):
        return fitz.Rect(r) * self._page(pno).rotation_matrix

    # --- undo / redo ---
    MAX_UNDO = 30

    MAX_UNDO_BYTES = 64 * 1024 * 1024  # retained bytes across BOTH stacks; one transient PDF during serialization

    def _history_snapshot(self):
        data = self._snapshot()  # applies the same encryption as recovery, before any disk I/O
        used = sum(len(s) for s in self._undo + self._redo if isinstance(s, bytes))
        if used + len(data) <= self.MAX_UNDO_BYTES:
            return data
        # Private, anonymous where possible, OS-deleted on close (even on process exit).
        spill = tempfile.TemporaryFile()
        try:
            spill.write(data)
            spill.flush()
        except Exception:
            spill.close()
            raise
        return spill

    @staticmethod
    def _discard(snapshot):
        if not isinstance(snapshot, bytes):
            snapshot.close()

    @staticmethod
    def _release_history(*stacks):
        for stack in stacks:
            while stack:
                Document._discard(stack.pop())

    def clear_history(self):
        """Release both stacks, including any temporary files, immediately."""
        self._release_history(self._undo, self._redo)
        self._undo_names.clear()
        self._redo_names.clear()
        self._prior_scales = None

    def _record(self, snapshot, name=None):
        self.revision += 1
        self._undo.append(snapshot)
        self._undo_names.append(name or "change")
        while len(self._undo) > self.MAX_UNDO:
            self._discard(self._undo.pop(0))
            self._undo_names.pop(0)
        while self._redo:
            self._discard(self._redo.pop())
        self._redo_names.clear()
        self.modified = True

    def checkpoint(self):
        if not self._depth:
            caller = sys._getframe(1)
            if caller.f_code.co_name == "_edit":
                caller = caller.f_back
            self._record(self._history_snapshot(), caller.f_code.co_name)
            self._prior_scales = None

    def _reopen(self, data):
        if not isinstance(data, bytes):
            data.seek(0)
            data = data.read()
        # Don't abandon the current PDF if reading a spill or authenticating fails.
        replacement = fitz.open("pdf", data)
        credential = self._owner_pw or self._password
        if (replacement.needs_pass or credential) and not replacement.authenticate(credential or ""):
            replacement.close()
            raise PermissionError("cannot unlock undo snapshot")
        self._invalidate_pages()
        self.doc.close()
        self.doc = replacement
        encryption = replacement.xref_get_key(-1, 'Encrypt')
        if self._permissions is not None and self._encrypt != encryption and (self._owner_only or not self._owner_pw):
            unknown = 'user' if self._owner_only else 'owner'
            self.credential_notice = (f'This snapshot was re-encrypted. The original {unknown} password '
                                      'may no longer work. PDF permission flags are preserved.')
        self._encrypt = encryption
        self.default_scale, self.page_scales = self._load_scales()

    def jump(self, steps: int) -> bool:
        """Go `steps` back (negative) or forward in the history at once. False if there is nothing that way."""
        source, names, destination, to_names = self._undo, self._undo_names, self._redo, self._redo_names
        if steps > 0:
            source, names, destination, to_names = destination, to_names, source, names
        steps = min(abs(steps), len(source))
        if not steps:
            return False
        held = self._history_snapshot()
        try:
            self._reopen(source[-steps])
        except Exception:
            self._discard(held)
            raise
        for _ in range(steps):              # the states passed over move to the other stack
            destination.append(held)
            to_names.append(names.pop())
            held = source.pop()
        self._discard(held)
        self.modified = True
        return True

    def undo(self) -> bool:
        return self.jump(-1)

    def redo(self) -> bool:
        return self.jump(1)

    def _snapshot(self) -> bytes:
        self._store_scales()
        return self._dump()

    def lock(self) -> str:
        """What the PDF is protected against, in words ("changes and printing"), or "" if nothing is."""
        if self._permissions is None:
            return ""
        names = [name for bit, name in ((fitz.PDF_PERM_MODIFY, "changes"), (fitz.PDF_PERM_ANNOTATE, "comments"),
                                        (fitz.PDF_PERM_PRINT, "printing"), (fitz.PDF_PERM_COPY, "copying"))
                 if not self._permissions & bit]
        if self._password:
            names.append("opening without the password")
        rest = fitz.PDF_PERM_FORM | fitz.PDF_PERM_ASSEMBLE | fitz.PDF_PERM_PRINT_HQ
        if not names and self._permissions & rest != rest:
            names = ["some changes"]
        return " and ".join(filter(None, (", ".join(names[:-1]), names[-1]))) if names else ""

    def unlock(self):
        """Take the password and the restrictions off the open document. The file keeps them until it is saved."""
        if self._permissions is None:
            return
        # the old document is dropped: a plain export leaves it with a cipher that does not match its trailer
        data = self.doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE)
        plain = fitz.open("pdf", data)
        if plain.needs_pass or plain.xref_get_key(-1, "Encrypt")[0] != "null" or plain.page_count != self.doc.page_count:
            plain.close()
            raise ValueError("the protection could not be taken off")
        self._invalidate_pages()
        self.doc.close()
        self.doc = plain
        self.clear_history()                # its steps are locked copies
        self._password = self._owner_pw = self._permissions = None
        self._owner_only, self._encrypt, self.credential_notice = False, ("null", "null"), ""
        self.modified = True

    def _encryption_kwargs(self, *, same_document=False) -> dict:
        """Keep the original encryption dictionary when possible. A separately built PDF
        cannot inherit unknown credentials: generate those independently, never derive
        an owner password from the user password or publish it as a user password.
        """
        import secrets
        if self._permissions is None:
            return {}
        if same_document:
            # MuPDF's plaintext/derived exports can remove or replace the live
            # trailer entry while leaving the original cipher active. KEEP must
            # pair it with its own encryption dictionary or the output is corrupt.
            if self.doc.xref_get_key(-1, 'Encrypt') != self._encrypt:
                self.doc.xref_set_key(-1, 'Encrypt', self._encrypt[1])
            return dict(encryption=fitz.PDF_ENCRYPT_KEEP)
        user = secrets.token_urlsafe(24) if self._owner_only else self._password or ''
        return dict(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=user,
                    owner_pw=self._owner_pw or secrets.token_urlsafe(24), permissions=self._permissions)

    def _dump(self) -> bytes:
        """Serialize for the undo history; protected documents never leave plaintext copies in memory."""
        return self.doc.tobytes(**self._encryption_kwargs(same_document=True))

    # --- scales (default + per page), persisted in PDF keywords ---
    def _load_scales(self):
        self._vp_state = None
        (default, pages, self.viewports, self.unit_style, self.fraction, self.columns,
         self.default_scale_explicit) = self._read_scales(self.doc)
        self.status_list = markup_meta.read_statuses(self.doc, TAG)
        return default, pages

    @staticmethod
    def _read_scales(doc):
        default, pages, details = Scale(), {}, []
        style, fraction, columns = 'decimal', 16, []
        legacy_default = explicit = False
        kw = (doc.metadata or {}).get("keywords") or ""
        for part in kw.split(";"):
            if part.startswith(TAG + "-scales="):
                try:
                    d = json.loads(part.split("=", 1)[1])
                    details = [(int(v['page']), fitz.Rect(v['rect']), Scale.from_dict(v['scale']))
                               for v in d.get('viewports', [])]
                    style, fraction = d.get('style', 'decimal'), int(d.get('fraction', 16))
                    columns = list(d.get('columns', []))
                    default = Scale.from_dict(d['default'])
                    pages = {int(k): Scale.from_dict(v) for k, v in d.get('pages', {}).items()}
                    # Legacy OpenRevu kept page overrides here. The fork instead
                    # stores them only in /VP, even when the default is calibrated.
                    explicit = d.get('defaultCalibrated', default != Scale()) is True
                    legacy_default = 'pages' in d and explicit
                    if d.get('vpImported'):  # do not resurrect a removed viewport on undo or reopen
                        return default, pages, details, style, fraction, columns, explicit
                    break
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    continue
        # Revu page scales use an unnamed visual-page box at (0,0); detail
        # boxes are in PDF user space. Also accept an ordinary full-page box.
        native = {p for p, _, _ in details}
        for p in range(len(doc)):
            for bbox, pair, marked, named in pdfmeasure.page_viewports(doc, p):
                sc = _pdf_scale(pair)
                if sc is None:
                    continue
                pg = doc[p]
                r = bbox * pdfmeasure.pdf_to_visual(pg)
                if not named and (r.contains(pg.rect) or max(abs(a - b) for a, b in zip(bbox, pg.rect)) < .01):
                    inherits = marked and sc.unit == default.unit and math.isclose(
                        sc.unit_per_pt, default.unit_per_pt, rel_tol=1e-6)
                    if not legacy_default and not inherits:
                        pages.setdefault(p, sc)
                elif p not in native:
                    details.append((p, r, sc))
        return default, pages, details, style, fraction, columns, explicit

    def _settings_blob(self, pages=None) -> dict:
        """The document settings that are stored in the PDF. With `pages` (a list of page indexes), only those pages
        are kept, renumbered 0, 1, 2... (used when pages are written to a new file)."""
        keep = {p: i for i, p in enumerate(pages)} if pages is not None else None
        remap = (lambda p: p) if keep is None else (lambda p: keep[p])
        return {"default": self.default_scale.to_dict(), "vpImported": True,
                "defaultCalibrated": self.default_scale_explicit,
                "pages": {str(remap(k)): v.to_dict() for k, v in self.page_scales.items() if keep is None or k in keep},
                "viewports": [{"page": remap(p), "rect": list(r), "scale": sc.to_dict()} for p, r, sc in self.viewports
                              if keep is None or p in keep],
                "style": self.unit_style, "fraction": self.fraction, "columns": self.columns,
                **({} if self.status_list is None else {"statuses": self.status_list})}

    def _write_settings(self, target: fitz.Document, pages=None):
        """Store the settings in the keywords of `target` (this document, or a new file made from some of its pages)."""
        md = dict(target.metadata or {})
        kw = [p for p in (md.get("keywords") or "").split(";") if p and not p.startswith(TAG + "-scale")]
        # the keywords are split at semicolons, so none may stand in a name
        blob = json.dumps(self._settings_blob(pages)).replace(";", "\\u003b")
        kw.append(f"{TAG}-scales={blob}")
        md["keywords"] = ";".join(kw)
        target.set_metadata(md)
        if target is not self.doc:
            from .quantities import copy_document_units
            copy_document_units(self.doc, target)
        # Undo checkpoints also write settings. Don't reload every page on each pen stroke.
        state = repr((len(target), self.default_scale, self.default_scale_explicit, self.page_scales, self.viewports))
        if target is self.doc and self._vp_state == state:
            return
        by_page = {}
        for p, rect, sc in self.viewports:
            by_page.setdefault(p, []).append((rect, sc))
        for i, p in enumerate(range(len(target)) if pages is None else pages):
            default = p not in self.page_scales
            sc = self.scale_for(p)
            page = None
            if not default or self.default_scale_explicit:
                page = (target[i].rect, (sc.unit, sc.unit_per_pt), default, False)
            details = []
            if p in by_page:
                inv = ~pdfmeasure.pdf_to_visual(target[i])
                details = [(r * inv, (s.unit, s.unit_per_pt), False, True) for r, s in by_page[p]]
            pdfmeasure.set_page_viewports(target, i, page, details)
        if target is self.doc:
            self._vp_state = state

    def _store_scales(self):
        self._write_settings(self.doc)

    @property
    def scale(self) -> Scale:
        return self.default_scale

    def scale_for(self, pno: int) -> Scale:
        return self.page_scales.get(pno, self.default_scale)

    def fmt(self, kind: str, val: float, unit: str) -> str:
        """Format a measurement with this document's unit style."""
        from .quantities import fmt
        return fmt(self, kind, val, unit)

    @_mutates
    def set_unit_style(self, style: str = "decimal", fraction: int = 16) -> int:
        """Choose how lengths in feet or inches are shown. Existing labels are redrawn. Returns the number redrawn."""
        if style not in STYLES:
            raise ValueError(f"style must be one of {STYLES}")
        if fraction not in FRACTIONS:
            raise ValueError(f"the fraction must be one of {FRACTIONS}")
        self.unit_style, self.fraction = style, fraction
        n = 0
        for m in self.markups():
            r = m.measurement()
            if r and r[0] != "count" and any(c.info.get("subject") == "Label" for c in m._children()):
                m._relabel(r[0])          # only the text changes: a takeoff value is never recomputed by a display setting
                n += 1
        return n

    @_mutates
    def add_column(self, name: str, type: str = "text", choices=(), default=""):
        """Add a custom column to the Markups List. A choice may carry a number: "Paint=1.5"."""
        name = (name or "").strip()
        if not name:
            raise ValueError("the column needs a name")
        if name in BASE_COLUMNS or any(c["name"] == name for c in self.columns):
            raise ValueError(f"a column named {name!r} already exists")
        if type not in COLUMN_TYPES:
            raise ValueError(f"the column type must be one of {COLUMN_TYPES}")
        self.columns.append(make_column(name, type, choices, default))

    @_mutates
    def set_column(self, name: str, choices=(), default=""):
        """Change the choices and the default value of a custom column. Stored values stay."""
        col = next((c for c in self.columns if c["name"] == name), None)
        if col is None or col["type"] == "formula":
            raise KeyError(name)
        self.columns = [make_column(name, col["type"], choices, default) if c is col else c for c in self.columns]

    @_mutates
    def remove_column(self, name: str):
        """Remove a custom column and the values stored in it."""
        if not any(c["name"] == name for c in self.columns):
            raise KeyError(name)
        self.columns = [c for c in self.columns if c["name"] != name]
        for m in self.markups():
            vals = m.custom()
            if name in vals:
                del vals[name]
                enc = base64.b64encode(json.dumps(vals, ensure_ascii=False).encode("utf-8")).decode("ascii")
                self.doc.xref_set_key(m.xref, CUSTOM_KEY, f"({enc})" if vals else "null")

    def column_totals(self, name: str) -> dict:
        """Sum of a number column, per subject: {subject: total}."""
        from .takeoff_model import values
        col = next((c for c in self.columns if c["name"] == name), None)
        if col is None or col["type"] != "number":
            raise ValueError(f"{name!r} is not a number column")
        out: dict = {}
        for m in self.markups():
            v = values(m).get(name)
            if v is not None:
                out[m.subject] = out.get(m.subject, 0.0) + v
        return out

    @staticmethod
    def _scale_at(pno, center, default, overrides, viewports):
        for p, r, sc in reversed(viewports):
            if p == pno and r.contains(center):
                return sc
        return overrides.get(pno, default)

    def scale_at(self, pno: int, pts) -> Scale:
        """Scale at the centroid of pts: last matching viewport, else page scale."""
        center = fitz.Point(self._centroid(list(pts)))
        return self._scale_at(pno, center, self.default_scale, self.page_scales, self.viewports)

    def _remember_scales(self):
        # Only the immediately following recalculation can join this edit. A new
        # edit, save or undo clears this context, not a read (e.g. a GUI prompt).
        self._prior_scales = self.default_scale, self.page_scales.copy(), self.viewports.copy()

    def _measurements_with_children(self, pages):
        # Index children once per page before redrawing any labels. A page with
        # hundreds of takeoffs should not require hundreds of annotation scans.
        for pno in pages:
            page = self.doc[pno]
            parents, children = [], {}
            for a in page.annots() or []:
                parent = _xget(self.doc, a.xref, PARENT_KEY)
                if parent:
                    key = parent.removesuffix(" 0 R")  # also accept legacy bare xrefs
                    children.setdefault(key, []).append(Markup(a, pno, page, self))
                elif (_xget(self.doc, a.xref, MEASURE_KEY) or _xget(self.doc, a.xref, 'IT')) and not _xget(self.doc, a.xref, 'IRT'):
                    parents.append(Markup(a, pno, page, self))
            for m in parents:
                yield m, children.get(str(m.xref), ())

    def recalculate_measurements(self, pages=None) -> int:
        """Recompute scaled measurements and their labels, returning the number recalculated.

        Immediately after set_scale/add_viewport/remove_viewport, join that undo step
        and only touch measurements whose effective scale changed. Otherwise this
        is an independent refresh of the requested pages (default: all). Prefer
        recalculate=True on the setter for atomic rollback of both operations.
        """
        selected = range(self.page_count) if pages is None else sorted(set(pages))
        self._check(selected)
        prior = self._prior_scales
        with undo_step(self, merge=prior is not None):
            self._prior_scales = None
            count = 0
            for m, children in self._measurements_with_children(selected):
                measure = m.measurement()
                if not measure or measure[0] not in RESIZABLE_MEASURES or measure[0] == "angle":
                    continue
                if prior is not None:
                    pts = [turn.box(m).tl, turn.box(m).br] if m.kind == "Circle" else m.points()
                    if measure[0] == "radius" and m.kind != "Circle":
                        pts = pts[1:2]           # an arc takes the scale at its middle point
                    center = fitz.Point(self._centroid(pts))
                    if self._scale_at(m.page_no, center, *prior) == self.scale_at(m.page_no, pts):
                        continue  # another viewport or page override still controls this markup
                m._remeasure(measure[0], children, recalibrate=True)
                count += 1
            return count

    @_mutates
    def add_viewport(self, pno: int, rect, scale: Scale, *, recalculate=False):
        """Give a region of a page its own scale (e.g. a detail drawn at a different scale)."""
        self._check([pno])
        r = fitz.Rect(rect).normalize()
        if r.is_empty:
            raise ValueError("viewport must have an area")
        self._remember_scales()
        self.viewports.append((pno, r, scale))
        if recalculate:
            self.recalculate_measurements([pno])

    @_mutates
    def remove_viewport(self, index: int, *, recalculate=False):
        self._remember_scales()
        pno, _, _ = self.viewports.pop(index)
        if recalculate:
            self.recalculate_measurements([pno])

    @_mutates
    def set_scale(self, scale: Scale, page: int | None = None, pages=None, reset_pages: bool = False, *, recalculate=False):
        """Set the default scale, or the scale of one page / a list of pages.
        reset_pages=True also clears every per-page override (apply to all pages).
        Keep existing measurements unless recalculate=True is explicitly selected."""
        selected = list(pages) if pages is not None else ([page] if page is not None else None)
        if selected is not None:
            self._check(selected)
        self._remember_scales()
        if reset_pages:
            self.page_scales = {}
        if selected is not None:
            for p in selected:
                self.page_scales[p] = scale
        else:
            self.default_scale = scale
            self.default_scale_explicit = True
        if recalculate:
            self.recalculate_measurements(None if reset_pages else selected)

    @property
    def page_count(self) -> int:
        return len(self.doc)

    # --- markup creation ---
    def _finish(self, a, color, width, subject, fill=None, opacity=1.0, measure=None, content=""):
        a.set_colors(stroke=color, fill=fill)
        a.set_border(width=width)
        a.set_opacity(opacity)
        a.set_info(title=self.author, **_now(), subject=subject, content=content)
        a.update()
        if measure:
            self.doc.xref_set_key(a.xref, MEASURE_KEY, f"({measure})")
        return a

    @_mutates
    def add_rect(self, pno, rect, color=(1, 0, 0), width=1.5, fill=None, opacity=1.0):
        return self._finish(self._page(pno).add_rect_annot(self._ru(pno, rect)), color, width, "Rectangle", fill=fill, opacity=opacity)

    @_mutates
    def add_ellipse(self, pno, rect, color=(1, 0, 0), width=1.5, fill=None, opacity=1.0):
        return self._finish(self._page(pno).add_circle_annot(self._ru(pno, rect)), color, width, "Ellipse", fill=fill, opacity=opacity)

    @_mutates
    def add_line(self, pno, p1, p2, color=(1, 0, 0), width=1.5, arrow=False):
        a = self._page(pno).add_line_annot(self._tu(pno, p1), self._tu(pno, p2))
        if arrow:
            a.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
        return self._finish(a, color, width, "Arrow" if arrow else "Line")

    @_mutates
    def add_polyline(self, pno, pts, color=(1, 0, 0), width=1.5):
        return self._finish(self._page(pno).add_polyline_annot(self._tus(pno, pts)), color, width, "Polyline")

    @_mutates
    def add_polygon(self, pno, pts, color=(1, 0, 0), width=1.5, fill=None, opacity=1.0):
        return self._finish(self._page(pno).add_polygon_annot(self._tus(pno, pts)), color, width, "Polygon", fill=fill, opacity=opacity)

    @_mutates
    def add_freehand(self, pno, pts, color=(1, 0, 0), width=2):
        return self._finish(self._page(pno).add_ink_annot([self._tus(pno, pts)]), color, width, "Pen")

    @_mutates
    def add_cloud(self, pno, rect, color=(1, 0, 0), width=1.5):
        return self._finish(self._page(pno).add_polyline_annot(self._tus(pno, cloud_points(rect))), color, width, "Cloud")

    def _markup_text(self, pno, rect, kind, color):
        page, ru = self._page(pno), self._ru(pno, rect)
        words = [w for w in page.get_text("words") if fitz.Rect(w[:4]).intersects(ru)]
        quads = [fitz.Rect(w[:4]).quad for w in words] or [ru.quad]
        a = getattr(page, f"add_{kind}_annot")(quads=quads)
        a.set_colors(stroke=color)
        a.set_info(title=self.author, **_now(), subject=kind.title())
        a.update()
        return a

    @_mutates
    def add_highlight(self, pno, rect, color=(1, 1, 0)):
        return self._markup_text(pno, rect, "highlight", color)

    @_mutates
    def add_underline(self, pno, rect, color=(0, 0.6, 0)):
        return self._markup_text(pno, rect, "underline", color)

    @_mutates
    def add_strikeout(self, pno, rect, color=(1, 0, 0)):
        return self._markup_text(pno, rect, "strikeout", color)

    @_mutates
    def add_squiggly(self, pno, rect, color=(1, 0, 0)):
        return self._markup_text(pno, rect, "squiggly", color)

    @_mutates
    def add_text(self, pno, rect, text, color=(1, 0, 0), fontsize=12, fill=(1, 1, 1)):
        a = self._page(pno).add_freetext_annot(self._ru(pno, rect), text, fontsize=fontsize, text_color=color, fill_color=fill,
                                               rotate=self._page(pno).rotation)
        a.set_info(title=self.author, **_now(), subject="Text")
        a.update()
        return a

    @_mutates
    def add_callout(self, pno, rect, text, tip, color=(1, 0, 0), fontsize=11):
        """Text box with a leader line to `tip` (a callout)."""
        a = self._page(pno).add_freetext_annot(self._ru(pno, rect), text, fontsize=fontsize, text_color=color, fill_color=(1, 1, 1),
                                               rotate=self._page(pno).rotation)
        a.set_info(title=self.author, **_now(), subject="Callout")
        a.update()
        r = fitz.Rect(rect)
        c = fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
        self.add_line(pno, c, tip, color, 1.0, arrow=True)
        return a

    @_mutates
    def add_note(self, pno, point, text):
        a = self._page(pno).add_text_annot(self._tu(pno, point), text)
        a.set_info(title=self.author, **_now(), subject="Note", content=text)
        a.update()
        return a

    @_mutates
    def add_reply(self, markup: Markup, text):
        pg = markup._page
        r = markup.annot.rect
        a = pg.add_text_annot((r.x1, r.y0), text)
        a.set_info(title=self.author, **_now(), subject="Reply", content=text)
        a.update()
        self.doc.xref_set_key(a.xref, "IRT", f"{markup.xref} 0 R")
        return a

    @_mutates
    def add_stamp(self, pno, rect, text="APPROVED", color=(0, 0.5, 0), date=True):
        """Custom text stamp rendered to an image (name + date line like Revu dynamic stamps)."""
        r = fitz.Rect(rect)
        lines = [text] + ([f"{self.author}  {_today()}"] if date else [])
        src = fitz.open()
        w, h = 400, 120 if date else 80
        sp = src.new_page(width=w, height=h)
        sp.draw_rect(fitz.Rect(3, 3, w - 3, h - 3), color=color, width=4)
        sp.insert_textbox(fitz.Rect(8, 6, w - 8, h * (0.62 if date else 1)), lines[0],
                          fontsize=38 if date else 40, fontname="hebo", color=color, align=1)
        if date:
            sp.insert_textbox(fitz.Rect(8, h * 0.66, w - 8, h - 4), lines[1], fontsize=18, color=color, align=1)
        sp.set_rotation((360 - self._page(pno).rotation) % 360)  # pre-rotate so it displays upright on rotated pages
        a = self._page(pno).add_stamp_annot(self._ru(pno, r), stamp=sp.get_pixmap(dpi=144))
        a.set_info(title=self.author, **_now(), subject="Stamp", content=text)
        a.update()
        return a

    @_mutates
    def add_image_stamp(self, pno, rect, image_path, subject="Image"):
        a = self._page(pno).add_stamp_annot(self._ru(pno, rect), stamp=image_path)
        turned = self._page(pno).rotation
        if turned:                                  # MuPDF keeps the proportions of an unturned page: size it here
            r, pix = fitz.Rect(rect).normalize(), fitz.Pixmap(os.fspath(image_path))
            f = min(r.width / pix.width, r.height / pix.height)
            x, y = (r.x0 + r.x1 - pix.width * f) / 2, (r.y0 + r.y1 - pix.height * f) / 2
            a.set_rect(self._ru(pno, (x, y, x + pix.width * f, y + pix.height * f)))
        a.set_info(title=self.author, **_now(), subject=subject)
        a.update()
        from .pictures import upright
        upright(self.doc, a.xref, turned)
        return a

    @_mutates
    def add_from_dict(self, pno, d, offset=(0, 0)):
        """Recreate a markup from Markup.to_dict() at an offset (paste / tool chest)."""
        dx, dy = offset
        k, page = d["kind"], self._page(pno)
        col = tuple(d["stroke"]) if d.get("stroke") else None
        fill = tuple(d["fill"]) if d.get("fill") else None
        r = self._ru(pno, fitz.Rect(d["rect"]) + (dx, dy, dx, dy))
        sh = lambda pts: self._tus(pno, [(p[0] + dx, p[1] + dy) for p in pts])  # noqa: E731
        if k == "Square":
            a = page.add_rect_annot(r)
        elif k == "Circle":
            a = page.add_circle_annot(r)
        elif k == "Line":
            a = page.add_line_annot(*sh(d["vertices"]))
            if d.get("arrow"):
                a.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
        elif k == "PolyLine":
            a = page.add_polyline_annot(sh(d["vertices"]))
        elif k == "Polygon":
            a = page.add_polygon_annot(sh(d["vertices"]))
        elif k == "Ink":
            a = page.add_ink_annot([sh(st) for st in d["vertices"]])
        elif k == "FreeText":
            a = page.add_freetext_annot(r, d["comment"], fontsize=12, text_color=col or (1, 0, 0), fill_color=fill or (1, 1, 1),
                                        rotate=page.rotation)
        elif k == "Text":
            a = page.add_text_annot(r.tl, d["comment"])
        else:
            raise ValueError(f"cannot recreate {k} markups")
        if k not in ("FreeText", "Text"):
            a.set_colors(stroke=col, fill=fill)
            a.set_border(width=d.get("width", 1))
            a.set_opacity(d.get("opacity", 1))
        a.set_info(title=self.author, **_now(), subject=d.get("subject", ""), content=d.get("comment", ""))
        a.update()
        if "shape" in d:
            markup_shapes.restore(self, pno, a, d, offset)
            markup_shapes.restore_cloud_plus(self, pno, a, d, offset)
        return a

    # --- measurements (takeoff) ---
    def _label(self, pno, center, text, color, parent):
        from .measure_label import draw
        if draw(self, pno, center, text, color, parent):     # a label whose look was chosen
            return
        lines = text.split("\n")
        w, h = 6.2 * max(map(len, lines)) + 8, 8 + 6 * (len(lines) - 1)
        r = fitz.Rect(center[0] - w / 2, center[1] - h, center[0] + w / 2, center[1] + h)
        a = self._page(pno).add_freetext_annot(self._ru(pno, r), text, fontsize=10, text_color=color, fill_color=(1, 1, 1))
        a.set_info(title=self.author, **_now(), subject="Label")
        a.update()
        self.doc.xref_set_key(a.xref, PARENT_KEY, f"{parent.xref} 0 R")

    def _label_for(self, pno, center, annot, color):
        """Label a new measurement with its value as the document shows it."""
        from .quantities import label_text
        self._label(pno, center, label_text(Markup(annot, pno, self._page(pno), self)), color, annot)

    @staticmethod
    def _centroid(pts):
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))

    @_mutates
    def add_length(self, pno, pts, color=(0, 0.4, 1), label=True, subject="Length"):
        pts = [tuple(p) for p in pts]
        sc = self.scale_at(pno, pts)
        v = sc.length(pts)
        pg = self._page(pno)
        up = self._tus(pno, pts)
        a = pg.add_polyline_annot(up) if len(pts) > 2 else pg.add_line_annot(*up)
        self._finish(a, color, 1.5, subject, measure=f"length:{v:.10g}:{sc.unit}")
        pdfmeasure.mark_measurement(self.doc, a.xref, a.type[1], 'length', sc.unit, sc.unit_per_pt)
        if label:
            mid = pts[len(pts) // 2] if len(pts) > 2 else self._centroid(pts)
            self._label_for(pno, mid, a, color)
        return a, v

    @_mutates
    def add_perimeter(self, pno, pts, color=(0, 0.4, 1), label=True, subject="Perimeter"):
        pts = [tuple(p) for p in pts]
        sc = self.scale_at(pno, pts)
        v = sc.length(pts + pts[:1])
        a = self._page(pno).add_polygon_annot(self._tus(pno, pts))
        self._finish(a, color, 1.5, subject, measure=f"perimeter:{v:.10g}:{sc.unit}")
        if label:
            self._label_for(pno, self._centroid(pts), a, color)
        return a, v

    @_mutates
    def add_area(self, pno, pts, color=(0, 0.6, 0.2), label=True, subject="Area", cutouts=(), depth=None):
        """Polygon area minus cutouts. If depth is given (real units) a volume is recorded instead."""
        pts = [tuple(p) for p in pts]
        sc = self.scale_at(pno, pts)
        v = sc.area(pts) - sum(sc.area(c) for c in cutouts)
        if v < 0:
            raise ValueError("cutouts exceed the area")
        kind, unit = "area", sc.unit
        if depth is not None:
            if not math.isfinite(depth) or depth <= 0:
                raise ValueError("depth must be positive")
            v, kind = v * depth, "volume"
        a = self._page(pno).add_polygon_annot(self._tus(pno, pts))
        self._finish(a, color, 1.5, subject, fill=color, opacity=0.25, measure=f"{kind}:{v:.10g}:{unit}")
        if depth is not None:
            self.doc.xref_set_key(a.xref, DEPTH_KEY, repr(float(depth)))
        elif not cutouts:
            pdfmeasure.mark_measurement(self.doc, a.xref, 'Polygon', 'area', sc.unit, sc.unit_per_pt)
        for c in cutouts:
            self._cutout_annot(pno, c, a.xref)
        if label:
            self._label_for(pno, self._centroid(pts), a, color)
        return a, v

    def _cutout_annot(self, pno, pts, parent):
        a = self._page(pno).add_polygon_annot(self._tus(pno, pts))
        self._finish(a, (0.5, 0.5, 0.5), 1, CUTOUT, fill=(1, 1, 1), opacity=0.8)
        self.doc.xref_set_key(a.xref, PARENT_KEY, f"{parent} 0 R")
        return a

    def area_at(self, pno, point):
        """The topmost area or volume measurement whose outline holds the point, or None."""
        for m in reversed(self.markups(page_no=pno)):
            r = m.measurement()
            if r and r[0] in ("area", "volume") and geometry.on_or_inside(point, m.outline()) >= 0:
                return m
        return None

    def add_cutout(self, parent: Markup, pts):
        """Cut the polygon pts out of an area or volume measurement. Returns the cut-out annotation."""
        r = parent.measurement()
        if not r or r[0] not in ("area", "volume"):
            raise ValueError("a cutout needs an area or volume measurement")
        parent.check_unlocked()
        pts = [tuple(map(float, p)) for p in pts]
        if len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1e-5:
            pts.pop()
        if len(pts) < 3 or polygon_area(pts) < 1:
            raise ValueError("a cutout needs an area")
        if geometry.self_crossing(pts):
            raise ValueError("the edges of the cutout cross each other")
        geometry.check_cutouts(parent.outline(), [pts])
        holes = [c.points() for c in parent.cutouts()]
        geometry.check_cutout(parent.outline(), pts, holes)
        old = parent.net_area()
        if old - polygon_area(pts) <= max(old * 1e-6, .5):
            raise ValueError("a cutout cannot remove the whole area")
        with undo_step(self):
            a = self._cutout_annot(parent.page_no, pts, parent.xref)
            self._rescale_net(parent, r, old)
        return a

    def _rescale_net(self, m, measured, old_net):
        """After a cut-out came or went: the quantity changes in proportion to the net area, so a value kept from an
        earlier scale (and a volume's depth) stay as they were."""
        kind, val, unit = measured
        children = m._children_markups()
        net = m.net_area(children)
        val *= net / old_net
        self.doc.xref_set_key(m.xref, MEASURE_KEY, f"({kind}:{val:.10g}:{unit})")
        if kind == "area" and m.kind == "Polygon":   # other viewers must not show the area without its holes
            if any(c.subject == CUTOUT for c in children):
                for k in ("IT", "MeasurementTypes"):
                    self.doc.xref_set_key(m.xref, k, "null")
            else:
                pdfmeasure.mark_measurement(self.doc, m.xref, "Polygon", "area", unit, math.sqrt(val / net))
        m._redraw_label(kind, val, unit, children)

    def add_radius(self, pno, centre, edge, color=(0, 0.4, 1), label=True, subject="Radius"):
        """Circle around `centre` through `edge`; records its radius."""
        rad = math.dist(centre, edge)
        if rad < 1:              # outside the undo step, like every refusal here: nothing is reloaded
            raise ValueError("the circle is too small; click the centre, then a point on the circle")
        sc = self.scale_at(pno, [centre])
        v = rad * sc.unit_per_pt
        with undo_step(self):
            a = self._page(pno).add_circle_annot(self._ru(pno, fitz.Rect(centre[0] - rad, centre[1] - rad,
                                                                         centre[0] + rad, centre[1] + rad)))
            self._finish(a, color, 1.5, subject, measure=f"radius:{v:.10g}:{sc.unit}")
            line = self._page(pno).add_line_annot(*self._tus(pno, [centre, edge]))   # holds the direction
            line.set_info(subject=RADIUS_LINE)
            line.update()
            self.doc.xref_set_key(line.xref, PARENT_KEY, f"{a.xref} 0 R")
            return self._finish_radius(pno, a, v, sc.unit, label), v

    def add_radius_arc(self, pno, start, through, end, color=(0, 0.4, 1), label=True, subject="Radius"):
        """The arc through three points; records its radius."""
        rad = geometry.circle_through(start, through, end)[1]
        sc = self.scale_at(pno, [through])
        v = rad * sc.unit_per_pt
        with undo_step(self):
            a = self.add_arc(pno, start, through, end, color, 1.5)
            a.set_info(subject=subject)
            a.update()
            self.doc.xref_set_key(a.xref, MEASURE_KEY, f"(radius:{v:.10g}:{sc.unit})")
            return self._finish_radius(pno, a, v, sc.unit, label), v

    def _finish_radius(self, pno, a, v, unit, label):
        m = Markup(a, pno, self._page(pno), self)
        m._draw_radius()
        if label:
            self._label_for(pno, m._label_center("radius"), a, m.annot.colors["stroke"])
        return a

    def region_polygon(self, pno, point, max_px=4000, threshold=200):
        """Dynamic-Fill-style: boundary (and obstacles) of the enclosed open area around `point`.
        Returns (outer_polygon, [hole_polygons]) in visual page coordinates. Needs numpy + scipy."""
        try:
            import numpy as np
            import scipy.ndimage  # noqa: F401  (checked here so a missing scipy becomes a clear error)
            from .fill import find_region
        except ImportError as e:
            raise RuntimeError("region fill needs numpy and scipy: pip install openrevu[fill]") from e
        pg = self._page(pno)
        z = min(4.0, max_px / max(pg.rect.width, pg.rect.height))
        pix = pg.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY, annots=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        outer, holes = find_region(arr > threshold, (int(point[0] * z), int(point[1] * z)), min_hole=max(30, int(z * z * 4)),
                                   tol=max(1.0, z * 0.5))
        conv = lambda ring: [((x + 0.5) / z, (y + 0.5) / z) for x, y in ring]  # noqa: E731
        return conv(outer), [conv(h) for h in holes]

    @_mutates
    def add_fill_area(self, pno, point, **kw):
        """Measure the room around `point`: area of the enclosed region minus obstacles (columns etc.)."""
        outer, holes = self.region_polygon(pno, point)
        return self.add_area(pno, outer, cutouts=holes, subject=kw.pop("subject", "Fill Area"), **kw)

    @_mutates
    def add_rect_area(self, pno, rect, **kw):
        r = fitz.Rect(rect).normalize()
        return self.add_area(pno, [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)], **kw)

    @_mutates
    def add_ellipse_area(self, pno, rect, color=(0, 0.6, 0.2), label=True, subject="Area", cutouts=()):
        r = fitz.Rect(rect).normalize()
        sc = self.scale_at(pno, [tuple(r.tl), tuple(r.br)])
        v = math.pi * (r.width / 2) * (r.height / 2) * sc.unit_per_pt ** 2 - sum(sc.area(c) for c in cutouts)
        if v < 0:
            raise ValueError("cutouts exceed the area")
        a = self._page(pno).add_circle_annot(self._ru(pno, r))
        self._finish(a, color, 1.5, subject, fill=color, opacity=0.25, measure=f"area:{v:.10g}:{sc.unit}")
        for c in cutouts:
            self._cutout_annot(pno, c, a.xref)
        if label:
            self._label_for(pno, self._centroid([tuple(r.tl), tuple(r.br)]), a, color)
        return a, v

    @_mutates
    def add_diameter(self, pno, p1, p2, color=(0, 0.4, 1), label=True, subject="Diameter"):
        """Circle through the diameter p1-p2; records the diameter length."""
        c = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
        rad = math.dist(p1, p2) / 2
        sc = self.scale_at(pno, [p1, p2])
        v = math.dist(p1, p2) * sc.unit_per_pt
        a = self._page(pno).add_circle_annot(self._ru(pno, fitz.Rect(c[0] - rad, c[1] - rad, c[0] + rad, c[1] + rad)))
        self._finish(a, color, 1.5, subject, measure=f"diameter:{v:.10g}:{sc.unit}")
        if label:
            self._label_for(pno, c, a, color)
        return a, v

    @_mutates
    def add_angle(self, pno, a_, b_, c_, color=(0, 0.4, 1), label=True, subject="Angle"):
        deg = angle_deg(a_, b_, c_)
        a = self._page(pno).add_polyline_annot(self._tus(pno, [a_, b_, c_]))
        self._finish(a, color, 1.5, subject, measure=f"angle:{deg:.10g}:deg")
        if label:
            self._label(pno, b_, f"{deg:.1f}°", color, a)
        return a, deg

    @_mutates
    def add_count(self, pno, point, color=(0.8, 0, 0.8), group="Count", symbol="circle", size=None, art=None):
        from .counting import add_mark
        return add_mark(self, pno, point, color, group, symbol, size, art=art)

    # --- querying / editing ---
    def markups(self, include_children=False, *, page_no=None):
        out = []
        pages = enumerate(self.doc) if page_no is None else [(page_no, self._page(page_no))]
        for pno, page in pages:
            for a in markup_meta.page_annots(page):
                if a.type[1] in ("Popup", "Link", "Widget"):
                    continue
                if not include_children and (_xget(self.doc, a.xref, PARENT_KEY) or _xget(self.doc, a.xref, "IRT")):
                    continue
                out.append(Markup(a, pno, page, self))
        return out

    def markup_at(self, pno, point, tol=4):
        """Topmost markup on page whose bounds contain the point (for selection)."""
        pt = fitz.Point(point)
        hits = [m for m in self.markups(page_no=pno) if (m.rect + (-tol, -tol, tol, tol)).contains(pt)
                and (not turn.angle(m) or turn.holds(m, point, tol))]
        hits = [m for m in hits if markup_shapes.near_dimension(m, point, tol)]
        if self.hidden:
            unseen = self.hidden.xrefs(pno)
            hits = [m for m in hits if m.xref not in unseen]
        # Space boundaries often enclose the whole drawing. Prefer the markup inside.
        for m in reversed(hits):
            if not _xget(self.doc, m.xref, 'OR_Space'):
                return m
        return hits[-1] if hits else None

    def delete(self, markup: Markup):
        markup.check_unlocked()  # before the checkpoint, so a refusal leaves handles usable
        if markup.is_cutout:
            parent = markup.parent()
            measured = parent and parent.measurement()
            if measured:
                old = parent.net_area()
                with undo_step(self):
                    markup._page.delete_annot(markup.annot)
                    self._rescale_net(parent, measured, old)
                return
        self._delete(markup)

    @_mutates
    def _delete(self, markup: Markup):
        for c in markup._children():
            markup._page.delete_annot(c)
        for a in markup._page.annots() or []:
            if _xget(self.doc, a.xref, "IRT") == f"{markup.xref} 0 R":
                markup._page.delete_annot(a)
        markup._page.delete_annot(markup.annot)

    def takeoff(self, markups=None):
        """{(kind, unit): total} over all measurement markups."""
        from .quantities import reported
        totals: dict = {}
        for m in self.markups() if markups is None else markups:
            r = reported(m)
            if r:
                totals[(r[0], r[2])] = totals.get((r[0], r[2]), 0.0) + r[1]
        return totals

    def takeoff_by_subject(self, markups=None):
        """{(subject, kind, unit): (count_of_items, total)} — a measurement summary."""
        from .quantities import reported
        out: dict = {}
        for m in self.markups() if markups is None else markups:
            r = reported(m)
            if r:
                n, t = out.get((m.subject, r[0], r[2]), (0, 0.0))
                out[(m.subject, r[0], r[2])] = (n + 1, t + r[1])
        return out

    def export_csv(self, path):
        from .takeoff_model import unit_text, values
        from .quantities import column_text, extra_columns, reported
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            items = markup_shapes.without_parts(self.markups())
            extra, found = extra_columns(items, self)
            w.writerow(["page", "type", "subject", "author", "status", "comment", "replies", "measure", "value", "unit"]
                       + [c["name"] for c in self.columns] + extra)
            for m in items:
                r = reported(m)
                more = found.get((m.page_no, m.xref), {})
                cv = values(m)
                w.writerow([m.page_no + 1, m.kind, m.subject, m.author, m.status, m.comment,
                            " | ".join(f"{a}: {t}" for a, t in m.replies()),
                            r[0] if r else "", f"{r[1]:.4f}" if r else "", unit_text(r[0], r[2], self) if r else ""]
                           + [cv.get(c["name"], "") for c in self.columns] + [column_text(more.get(h)) for h in extra])

    def export_summary_csv(self, path):
        from .takeoff_model import unit_text
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["subject", "measure", "items", "total", "unit"])
            for (s, k, u), (n, t) in sorted(self.takeoff_by_subject().items()):
                w.writerow([s, k, n, f"{t:.4f}", unit_text(k, u, self)])

    def render(self, pno, zoom=1.0, clip=None, *, everything=False) -> fitz.Pixmap:
        """Draw a page. Hidden markups are left out unless `everything` is set."""
        with self.hidden.applied(pno) if self.hidden and not everything else contextlib.nullcontext():
            return self._page(pno).get_pixmap(matrix=fitz.Matrix(zoom, zoom), annots=True, clip=clip)

    def save(self, path=None, *, force=False, **opts):
        """Atomically save, preserving encryption. Changed, missing or signed targets raise
        FileChangedError. Pass that exception as force to approve only that version, or
        force=True to deliberately replace the current version without a prompt.
        """
        from .takeoff_model import render_legends
        path = path or self.path
        if path is None:
            raise ValueError("no path")
        path = os.fspath(path)
        credential = self._owner_pw or self._password
        changing = 'encryption' in opts and opts['encryption'] != fitz.PDF_ENCRYPT_KEEP
        replacement = None
        try:
            with staged_save(path, self.path or self.suggested_path, self._disk, force, self.credential_notice) as tmp:
                render_legends(self)
                self._store_scales()
                keep = self._encryption_kwargs(same_document=True)
                kw = {"garbage": 3, "deflate": True, **keep, **opts}
                # Garbage collection renumbers xrefs even if replace subsequently fails.
                # Compact a disposable copy, not the PDF that backs the live canvas.
                with fitz.open('pdf', self.doc.tobytes(**keep)) as work:
                    if work.needs_pass and not work.authenticate(credential or ''):
                        raise PermissionError('Cannot unlock temporary PDF.')
                    work.save(tmp, **kw)
                replacement = Document(tmp, (kw.get('user_pw') or kw.get('owner_pw')) if changing else credential)
                if not changing and (replacement._permissions != self._permissions or
                                     bool(replacement._password) != bool(self._password)):
                    raise PermissionError('Cannot preserve PDF encryption and permissions; original not replaced.')
        except Exception:
            if replacement is not None:
                replacement.doc.close()
            raise
        self._invalidate_pages()
        self.doc.close()
        self.doc = replacement.doc
        self.path = self._loaded_path = path
        self._disk, self.signed = replacement._disk, replacement.signed
        self._encrypt = replacement._encrypt
        self.credential_notice = ''
        if changing:
            self.clear_history()
            self._password, self._owner_pw = replacement._password, replacement._owner_pw
            self._permissions, self._owner_only = replacement._permissions, replacement._owner_only
        self.modified = False
        self._prior_scales = None


def make_column(name: str, type: str, choices=(), default="") -> dict:
    """A custom column record. Raises ValueError for unusable choices or default."""
    col = {"name": name, "type": type, "choices": []}
    if type == "choice":
        numbers = {}
        for c in choices:
            label, sep, number = c.strip().rpartition("=")
            try:
                value = float(number) if sep and label.strip() else None
            except ValueError:
                value = None
            label = label.strip() if value is not None and math.isfinite(value) else c.strip()
            if label and label not in col["choices"]:
                col["choices"].append(label)
                if value is not None and math.isfinite(value):
                    numbers[label] = value
        if not col["choices"]:
            raise ValueError("a choice column needs at least one choice")
        if numbers:
            col["values"] = numbers
    default = column_value(col, default.strip() if isinstance(default, str) else default)
    if default is not None:
        col["default"] = default
    return col


def column_value(col: dict, value):
    """`value` as stored for this column, None when empty. Raises ValueError when it does not fit."""
    name, kind = col["name"], col["type"]
    if value in (None, ""):
        return None
    if kind == "number":
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name!r} needs a number, not {value!r}") from None
    elif kind == "choice":
        if value not in col["choices"]:
            raise ValueError(f"{value!r} is not one of {col['choices']}")
    elif kind == "check":
        word = str(value).strip().lower()
        if word not in ("yes", "no", "true", "false", "1", "0"):
            raise ValueError(f"{name!r} is a checkmark: use Yes or No")
        value = "Yes" if word in ("yes", "true", "1") else "No"
    elif kind == "date":
        try:
            value = datetime.date.fromisoformat(str(value).strip()).isoformat()
        except ValueError:
            raise ValueError(f"{name!r} needs a date as YYYY-MM-DD, not {value!r}") from None
    else:
        value = str(value)
    return value


def _now() -> dict:
    """Creation and change dates for a new markup."""
    stamp = fitz.get_pdf_now()
    return {"creationDate": stamp, "modDate": stamp}


def _today() -> str:
    return datetime.date.today().isoformat()

