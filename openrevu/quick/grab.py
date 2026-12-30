"""Whether the pointer is on a markup itself. Pan moves a selected markup only when the drag starts on it, so
that the drawing inside a large outline, or under a slanted line's box, can still be dragged. No Qt."""
from __future__ import annotations

import pymupdf as fitz

from openrevu import measure_extend, turn
from openrevu.geometry import ellipse_points, on_or_inside
from openrevu.markup_shapes import _near


def on(m, point, tol) -> bool:
    """On the line or outline of `m`, inside it when it is filled, or on its measurement label."""
    p = fitz.Point(point)
    if any(c.subject == "Label" and (c.rect + (-tol, -tol, tol, tol)).contains(p) for c in m._children_markups()):
        return True
    if turn.angle(m):
        return turn.holds(m, point, tol)
    kind, reach = m.kind, tol + max(m.annot.border.get("width") or 0, 0) / 2
    filled = bool(m.annot.colors.get("fill"))
    if kind == "Ink":
        return any(_near(point, stroke, reach) for stroke in m.points())
    if kind in ("Line", "PolyLine", "Polygon"):
        pts = drawn_path(m)
        if kind == "Polygon":
            if filled and on_or_inside(point, pts) >= 0:
                return True
            pts = pts + pts[:1]
        return _near(point, pts, reach)
    r = m.rect
    if kind in ("Square", "Circle"):
        if filled:
            return (r + (-reach, -reach, reach, reach)).contains(p)
        pts = ellipse_points(r, 72) if kind == "Circle" else [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)]
        return _near(point, pts + pts[:1], reach)
    return (r + (-tol, -tol, tol, tol)).contains(p)


def drawn_path(m):
    """The points the line of a markup runs through, an extended length's included."""
    return [tuple(q) for q in (measure_extend.path(m) if m.kind == "Line" else m.points())]
