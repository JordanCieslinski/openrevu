"""Rectangles, ellipses, text boxes, stamps and pictures turned to any angle. Qt-free.

The markup stays what it is. Its appearance is drawn upright, by the same code as always, and then turned with the
/Matrix of the appearance, which every PDF viewer follows; /Rect becomes the bounds of the turned drawing. OR_Turn
keeps the angle (degrees clockwise) and what the upright markup was: centre, size, /Matrix and /RD. `lift` puts that
back and `lay` turns it again, so editing always works on the upright markup and nothing drifts. Every
Annot.update() does both (markup_shapes).
"""
from __future__ import annotations

from contextlib import contextmanager
from math import cos, dist, isfinite, radians, sin

import pymupdf as fitz

KEY = "OR_Turn"          # [angle cx cy w h  a b c d e f  left top right bottom], PDF coordinates
SPIN = "OR_Spin"         # lines and shapes made of points: [angle, middle turned about x y, middle afterwards x y]
_VERTEX = ("Line", "PolyLine", "Polygon", "Ink")
BOXED = ("Square", "Circle", "FreeText", "Stamp")


def turned(point, centre, degrees):
    """Clockwise on screen (y down)."""
    a, x, y = radians(degrees), point[0] - centre[0], point[1] - centre[1]
    return centre[0] + x * cos(a) - y * sin(a), centre[1] + x * sin(a) + y * cos(a)


def _numbers(doc, xref, key):
    kind, value = doc.xref_get_key(xref, key)
    if kind != "array":
        return None
    try:
        out = [float(v) for v in value.strip("[]").split()[:16]]
    except ValueError:
        return None
    return out if all(map(isfinite, out)) else None


def _put(doc, xref, key, values):
    doc.xref_set_key(xref, key, "null" if values is None else
                     "[%s]" % " ".join(f"{v:.8f}".rstrip("0").rstrip(".") for v in values))


def _form(doc, xref):
    kind, value = doc.xref_get_key(xref, "AP/N")
    return int(value.split()[0]) if kind == "xref" else None


def _state(doc, xref):
    s = _numbers(doc, xref, KEY)
    return s if s and len(s) == 15 and s[3] > 0 and s[4] > 0 else None


def clean(value) -> float:
    """An angle from a file, a field or a clipboard as 0 to 360; 0 for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        return 0.0
    a = round(value % 360, 4)
    return 0.0 if a >= 360 else a


def angle_of(doc, xref) -> float:
    s = _state(doc, xref)
    return clean(s[0]) if s else 0.0


def angle(m) -> float:
    """Degrees clockwise the markup is turned from upright; 0 for lines and shapes made of points."""
    return angle_of(m.d.doc, m.xref)


def _upright_rect(doc, xref, s):
    """The upright /Rect. If something else moved the markup, it goes along."""
    now = fitz.Rect(_numbers(doc, xref, "Rect") or (0, 0, 0, 0)).normalize()
    centre = ((now.x0 + now.x1) / 2, (now.y0 + now.y1) / 2)
    if dist(centre, s[1:3]) < 0.01:
        centre = s[1:3]
    (cx, cy), w, h = centre, s[3], s[4]
    return fitz.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def lift(doc, xref) -> float:
    """Make a turned markup upright, ready to be drawn or changed. Returns the angle to lay again (0: none)."""
    s = _state(doc, xref)
    if s is None:
        return 0.0
    form = _form(doc, xref)
    _put(doc, xref, "Rect", _upright_rect(doc, xref, s))
    if form:
        _put(doc, form, "Matrix", s[5:11])
    _put(doc, xref, "RD", s[11:15] if any(s[11:15]) else None)
    doc.xref_set_key(xref, KEY, "null")
    return clean(s[0])


def lay(doc, xref, degrees):
    """Turn an upright markup by `degrees` about its middle."""
    degrees = clean(degrees)
    form = _form(doc, xref)
    if not degrees or not form:
        return
    rect = fitz.Rect(_numbers(doc, xref, "Rect")).normalize()
    box = fitz.Rect(_numbers(doc, form, "BBox") or (0, 0, 1, 1)).normalize()
    matrix = fitz.Matrix(*(_numbers(doc, form, "Matrix") or (1, 0, 0, 1, 0, 0)))
    shown = (box.quad * matrix).rect
    if rect.is_empty or shown.is_empty:
        return
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    c, s = round(cos(radians(degrees)), 12), round(sin(radians(degrees)), 12)
    fit = fitz.Matrix(rect.width / shown.width, 0, 0, rect.height / shown.height,          # as a viewer would
                      rect.x0 - shown.x0 * rect.width / shown.width, rect.y0 - shown.y0 * rect.height / shown.height)
    spin = fitz.Matrix(1, 0, 0, 1, -cx, -cy) * fitz.Matrix(c, -s, s, c, 0, 0) * fitz.Matrix(1, 0, 0, 1, cx, cy)
    new = matrix * fit * spin
    rd = _numbers(doc, xref, "RD")
    _put(doc, xref, KEY, [degrees, cx, cy, rect.width, rect.height, *matrix, *(rd if rd and len(rd) == 4 else (0,) * 4)])
    _put(doc, form, "Matrix", new)
    _put(doc, xref, "Rect", (box.quad * new).rect)
    _put(doc, xref, "RD", None)


def own_drawing(doc, xref):
    """Before the first turn: give the markup an appearance that no other markup shares."""
    form = _form(doc, xref)
    if form and not angle_of(doc, xref):
        new = doc.get_new_xref()
        doc.update_object(new, "<<>>")
        doc.xref_copy(form, new)
        doc.xref_set_key(xref, "AP/N", f"{new} 0 R")


# --- lines and shapes made of points --------------------------------------------------------------------------------
def spin(m) -> float:
    """How far the points of a markup have been turned since it was drawn."""
    s = _numbers(m.d.doc, m.xref, SPIN)
    return clean(s[0]) if s and len(s) == 5 else 0.0


def pivot(m, middle):
    """What to turn a shape of points about, given its middle now. While nothing else has moved it, the same point as
    last time, so that turning back and forth does not let it wander."""
    s = _numbers(m.d.doc, m.xref, SPIN)
    return tuple(s[1:3]) if s and len(s) == 5 and dist(s[3:5], middle) < 0.01 else middle


def note_spin(m, degrees, about=(0, 0), middle=(0, 0)):
    degrees = clean(degrees)
    _put(m.d.doc, m.xref, SPIN, [degrees, *about, *middle] if degrees else None)


# --- as seen on the page -------------------------------------------------------------------------------------------
def padding(m) -> tuple:
    """The /RD of a turned markup, as it is when upright."""
    s = _state(m.d.doc, m.xref)
    return tuple(s[11:15]) if s else (0.0, 0.0, 0.0, 0.0)


def box(m, inner=False) -> fitz.Rect:
    """The markup as it is when upright, in visual coordinates. `inner` leaves out the border padding (/RD) of a
    rectangle or ellipse, which gives the size of the shape."""
    s = _state(m.d.doc, m.xref)
    if s is None:
        return m._inner() if inner and m.kind in ("Square", "Circle") else m.rect
    r = _upright_rect(m.d.doc, m.xref, s)
    if inner:
        left, top, right, bottom = s[11:15]
        r = fitz.Rect(r.x0 + left, r.y0 + bottom, r.x1 - right, r.y1 - top)
    crop, high = m._page.cropbox, m._page.mediabox.height
    top = m._page.mediabox.y0 + high - crop.y0
    return m.d._rv(m.page_no, fitz.Rect(r.x0 - crop.x0, top - r.y1, r.x1 - crop.x0, top - r.y0))


def corners(m, inner=False, grow=0.0) -> list:
    """The four corners of the turned outline (top left, top right, bottom right, bottom left when upright)."""
    r = box(m, inner) + (-grow, -grow, grow, grow)
    centre = ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    by = angle(m)
    return [turned(tuple(p), centre, by) for p in (r.tl, r.tr, r.br, r.bl)]


def bounds(points) -> fitz.Rect:
    return fitz.Rect(min(p[0] for p in points), min(p[1] for p in points),
                     max(p[0] for p in points), max(p[1] for p in points))


def centre(m):
    r = box(m)
    return (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2


def holds(m, point, tol=0.0) -> bool:
    """Is the point inside the turned outline?"""
    r = box(m)
    x, y = turned(point, ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2), -angle(m))
    return r.x0 - tol <= x <= r.x1 + tol and r.y0 - tol <= y <= r.y1 + tol


# --- changing ------------------------------------------------------------------------------------------------------
def turn_points(m, centre, degrees):
    """Rewrite every vertex of a line-like markup, turned about `centre` (visual coordinates)."""
    d, pno, page = m.d, m.page_no, m._page
    crop, height = page.cropbox, page.mediabox.height

    def raw(points):
        out = []
        for p in points:
            u = d._tu(pno, turned(tuple(d._tv(pno, p)), centre, degrees))
            out.append(f"{u.x + crop.x0:.6f} {height - u.y - crop.y0:.6f}")
        return " ".join(out)

    annot = m.annot
    vertices = annot.vertices
    if m.kind == "Ink":
        d.doc.xref_set_key(m.xref, "InkList", "[" + "".join(f"[{raw(st)}]" for st in vertices) + "]")
    else:
        d.doc.xref_set_key(m.xref, "L" if m.kind == "Line" else "Vertices", f"[{raw(vertices)}]")
    annot.update()


@contextmanager
def upright(m, own_axes=True):
    """Change a turned markup as if it were upright (inside an undo step). With `own_axes`, what grows or shrinks
    does so along the markup's own sides, so its far corner stays put; without, a change of place is taken as it is."""
    doc, x = m.d.doc, m.xref
    if not angle(m):
        yield 0.0
        return
    pivot = centre(m)
    holes = [c for c in m._children_markups() if c.kind in _VERTEX and c.subject != "Label"] if own_axes else []
    by = lift(doc, x)
    for hole in holes:
        turn_points(hole, pivot, -by)
    before = fitz.Rect(_numbers(doc, x, "Rect"))
    yield by
    for hole in holes:
        turn_points(hole, pivot, by)
    if own_axes:                        # the middle moved in the upright frame: turn that movement too
        r = fitz.Rect(_numbers(doc, x, "Rect"))
        dx, dy = (r.x0 + r.x1 - before.x0 - before.x1) / 2, (r.y0 + r.y1 - before.y0 - before.y1) / 2
        tx, ty = turned((dx, dy), (0, 0), -by)          # PDF coordinates have y up
        _put(doc, x, "Rect", r + (tx - dx, ty - dy, tx - dx, ty - dy))
    lay(doc, x, by)


@contextmanager
def peek(m):
    """Read a turned markup as it is upright, then put back exactly what was there. Yields the angle."""
    doc, x = m.d.doc, m.xref
    by = angle(m)
    if not by:
        yield 0.0
        return
    form = _form(doc, x)
    held = [(n, k, doc.xref_get_key(n, k)[1]) for n, keys in ((x, ("Rect", "RD", KEY)), (form, ("Matrix",))) if n
            for k in keys]
    lift(doc, x)
    try:
        yield by
    finally:
        for n, key, value in held:
            doc.xref_set_key(n, key, value)


def place(m, middle, degrees):
    """Move the middle of a boxed markup to `middle` (visual coordinates) and turn it to `degrees`."""
    d, doc, x = m.d, m.d.doc, m.xref
    now = centre(m)
    own_drawing(doc, x)
    lift(doc, x)
    a, b = d._tu(m.page_no, now), d._tu(m.page_no, middle)
    dx, dy = b.x - a.x, a.y - b.y
    if abs(dx) > 1e-4 or abs(dy) > 1e-4:
        r = fitz.Rect(_numbers(doc, x, "Rect"))
        _put(doc, x, "Rect", r + (dx, dy, dx, dy))
    lay(doc, x, degrees)
