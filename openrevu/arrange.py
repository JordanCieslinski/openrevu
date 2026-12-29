"""Multiply, offset, rotate and same size. No Qt. Each command is one undo step; points are visual page points."""
from __future__ import annotations

from math import cos, dist, hypot, radians, sin

import pymupdf as fitz

from . import markup_shapes
from ._util import undo_step
from .core import RESIZABLE_MEASURES, TEXT_MARKUP_TYPES
from .geometry import crosses, intersection, on_or_inside, self_crossing
from .selection import group_id
from .toolchest import snapshot

MAX_COPIES = 500
_VERTEX = ("Line", "PolyLine", "Polygon", "Ink")
_CLOUD_PLUS = ("cloudplus", "cloudbox", "leader")


def _spec(m):
    return (markup_shapes.read(m.d.doc, m.xref) or {}).get("t")


def _measure(m):
    found = m.measurement()
    return found[0] if found else None


def _raw_points(m):
    return [p for st in m.points() for p in st] if m.kind == "Ink" else m.points()


def extent(m) -> fitz.Rect:
    """The drawn size: the vertices of a line, the inside of a rectangle's border, otherwise the annotation."""
    if m.kind in _VERTEX:
        pts = _raw_points(m)
        return fitz.Rect(min(p[0] for p in pts), min(p[1] for p in pts),
                         max(p[0] for p in pts), max(p[1] for p in pts))
    if m.kind in ("Square", "Circle"):
        left, top, right, bottom = m._rd()
        if left or top or right or bottom:
            inner = m.d._ru(m.page_no, m.rect) + (left, top, -right, -bottom)
            return m.d._rv(m.page_no, inner)
    return m.rect


def _union(rects):
    box = None
    for r in rects:
        box = fitz.Rect(r) if box is None else fitz.Rect(min(box.x0, r.x0), min(box.y0, r.y0),
                                                         max(box.x1, r.x1), max(box.y1, r.y1))
    return box


# ---------- multiply ----------
def multiply(doc, items, rows, columns, gap_x=0.0, gap_y=0.0):
    """Copies in a grid to the right of and below the selection. Returns (copies made, markups that cannot be copied)."""
    from .markup_edit import paste_many
    items = list(items)
    if not items or rows < 1 or columns < 1 or rows * columns < 2:
        raise ValueError("choose at least two rows or two columns")
    pno = items[0].page_no
    copied, failed = [], 0
    for m in markup_shapes.without_parts(items):
        try:
            copied.append({"data": snapshot(m), "page": pno, "group": group_id(m) if len(items) > 1 else None})
        except (ValueError, TypeError, OverflowError, RuntimeError):
            failed += 1
    if not copied:
        raise ValueError("these markups cannot be copied")
    if (rows * columns - 1) * len(copied) > MAX_COPIES:
        raise ValueError(f"that would be more than {MAX_COPIES} copies")
    box = _union(extent(m) for m in items)
    made = 0
    with undo_step(doc):
        for row in range(rows):
            for column in range(columns):
                if row or column:
                    offset = (column * (box.width + gap_x), row * (box.height + gap_y))
                    made += paste_many(doc, {"items": copied}, pno, offset)[0]
    return made, failed


# ---------- offset ----------
def offset_points(points, closed, distance, side):
    """A parallel copy of a line. side +1: outward for a closed shape, above (or left of) an open one; -1 the other."""
    pts = [p for i, p in enumerate(points) if not i or dist(p, points[i - 1]) > 1e-6]
    if closed and len(pts) > 1 and dist(pts[0], pts[-1]) <= 1e-6:
        pts.pop()
    if len(pts) < (3 if closed else 2):
        raise ValueError("this markup has no length to offset")
    edges = list(zip(pts, pts[1:] + pts[:1] if closed else pts[1:]))

    def normal(a, b):
        n = hypot(b[0] - a[0], b[1] - a[1])
        return (a[1] - b[1]) / n, (b[0] - a[0]) / n

    normals = [normal(a, b) for a, b in edges]
    if closed:          # with y down, this normal points inward when the shoelace sum is positive
        turn = sum(a[0] * b[1] - b[0] * a[1] for a, b in edges)
        sign = -side if turn > 0 else side
    else:
        x, y = normals[0]
        up = y < -1e-9 or (abs(y) <= 1e-9 and x < 0)
        sign = side if up else -side
    out = []
    for i, p in enumerate(pts):
        near = [normals[k % len(normals)] for k in (i - 1, i)] if closed else \
            [normals[k] for k in (i - 1, i) if 0 <= k < len(normals)]
        a, b = near[0], near[-1]
        k = 1 + a[0] * b[0] + a[1] * b[1]
        if k < 0.05:
            raise ValueError("a corner is too sharp to offset")
        if len(near) == 1:
            out.append((p[0] + sign * distance * a[0], p[1] + sign * distance * a[1]))
        else:
            out.append((p[0] + sign * distance * (a[0] + b[0]) / k, p[1] + sign * distance * (a[1] + b[1]) / k))
    new = list(zip(out, out[1:] + out[:1] if closed else out[1:]))
    collapsed = any((b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) <= 0
                    for (a, b), (c, d) in zip(edges, new))
    crossed = self_crossing(out) if closed else any(intersection(new[i], new[j]) is not None
                                                    for i in range(len(new)) for j in range(i + 2, len(new)))
    if collapsed or crossed:
        raise ValueError("that distance is too large for this shape: the copy would fold over itself")
    return out


def offset_refusal(m):
    """Why `m` cannot be offset, or None."""
    if m.is_cutout or m.kind not in ("Line", "PolyLine", "Polygon", "Square"):
        return "Offset works on lines, polylines, polygons and rectangles."
    if _spec(m) not in (None, "dimension") or (m.kind == "PolyLine" and m.subject == "Cloud"):
        return "Offset does not work on arcs, clouds or freehand drawing."
    if _measure(m) in ("count", "radius", "angle", "diameter"):
        return "Offset does not work on this kind of measurement."
    return None


def offset(doc, items, distance, side):
    """A parallel copy of each markup at `distance` points. Returns the new xrefs."""
    for m in items:
        reason = offset_refusal(m)
        if reason:
            raise ValueError(reason)
    made = []
    with undo_step(doc):
        for m in items:
            pno = m.page_no
            xref = markup_shapes.paste_xref(doc, pno, snapshot(m), (0, 0))
            new = next(x for x in doc.markups(page_no=pno) if x.xref == xref)
            if markup_shapes.is_locked(new):
                markup_shapes.set_locked(new, False)
            if new.kind == "Square":
                inner = extent(new)
                if side < 0 and min(inner.width, inner.height) <= 2 * distance + 1:
                    raise ValueError("that distance is too large for this rectangle")
                grow = side * distance
                new.resize(new.rect + (-grow, -grow, grow, grow))
            else:
                outline = offset_points(m.points(), m.kind == "Polygon", distance, side)
                for hole in new._children_markups():
                    if hole.is_cutout and (crosses(hole.points(), outline) or
                                           any(on_or_inside(p, outline) < 0 for p in hole.points())):
                        raise ValueError("that distance would leave a cutout outside the shape")
                new.reshape(outline)
            made.append(xref)
    return made


# ---------- rotate ----------
def rotate_refusal(m, degrees=None):
    """Why `m` cannot be turned by this angle (None: by any angle), or None."""
    if markup_shapes.is_locked(m):
        return "A locked markup cannot be rotated."
    if m.is_cutout or _spec(m) in _CLOUD_PLUS or _measure(m) == "count":
        return "Cutouts, Cloud+ and count marks cannot be rotated."
    if m.kind in _VERTEX:
        return None
    if m.kind in ("Square", "Circle"):
        r = extent(m)
        if m.kind == "Circle" and abs(r.width - r.height) < .01:
            return None
        if degrees is not None and degrees % 90 == 0:
            return None
        return "A rectangle or ellipse stays upright in a PDF: it turns by 90, 180 or 270 degrees only."
    return "Text, stamps, notes, images and text highlighting cannot be rotated."


def turned(point, centre, degrees):
    """Clockwise on screen."""
    a, x, y = radians(degrees), point[0] - centre[0], point[1] - centre[1]
    return centre[0] + x * cos(a) - y * sin(a), centre[1] + x * sin(a) + y * cos(a)


def centre_of(items):
    box = _union(extent(m) for m in items)
    return (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2


def _write_turned(m, centre, degrees):
    """Rewrite every vertex of a line-like markup, turned."""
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
    if m.kind == "PolyLine" and any(annot.line_ends):
        # as markup_style does: PyMuPDF's update draws a second pair of endpoints over MuPDF's own
        annot._update_appearance(opacity=annot.opacity, blend_mode=annot.blendmode, fill_color=annot.colors["fill"])
        if annot.border["dashes"]:
            annot._setAP(annot._getAP().replace(b"\nS\n", b"\nS\n[] 0 d\n", 1))
        markup_shapes.rebuild(annot)
    else:
        annot.update()


def rotate(doc, items, degrees):
    """Turn the markups clockwise about the middle of the selection."""
    items = list(items)
    degrees = degrees % 360
    for m in items:
        reason = rotate_refusal(m, degrees)
        if reason:
            raise ValueError(reason)
    if not items or min(degrees, 360 - degrees) < 1e-6:
        return
    centre = centre_of(items)
    with undo_step(doc):
        for m in items:
            kind = _measure(m)
            children = m._children_markups()
            if m.kind in _VERTEX:
                _write_turned(m, centre, degrees)
            else:
                r = m.rect
                cx, cy = turned(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2), centre, degrees)
                w, h = (r.height, r.width) if degrees % 180 == 90 else (r.width, r.height)
                m._apply(m.d._ru(m.page_no, fitz.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)),
                         children=False)
            for c in children:
                if c.subject != "Label" and c.kind in _VERTEX:      # cutouts and radius lines turn too
                    _write_turned(c, centre, degrees)
            if kind:
                m._remeasure(kind)


# ---------- same size ----------
def size_refusal(m):
    if m.is_cutout or m.kind in TEXT_MARKUP_TYPES or m.kind == "Text":
        return True
    kind = _measure(m)
    return kind is not None and (kind not in RESIZABLE_MEASURES or kind in ("angle", "radius"))


def same_size(doc, items, how):
    """Give the others the width, height or both ("size") of the last selected markup, about their own middles.
    Returns (changed, left as they were)."""
    items = markup_shapes.without_parts(items)
    if len(items) < 2:
        raise ValueError("select at least two markups; the last one clicked gives the size")
    *others, primary = items
    want = extent(primary)
    changes, skipped = [], 0
    for m in others:
        have = None if size_refusal(m) else extent(m)
        if have is None:
            skipped += 1
            continue
        dw = want.width - have.width if how in ("width", "size") and have.width > .01 and want.width > .01 else 0
        dh = want.height - have.height if how in ("height", "size") and have.height > .01 and want.height > .01 else 0
        if abs(dw) > 1e-4 or abs(dh) > 1e-4:
            changes.append((m, m.rect + (-dw / 2, -dh / 2, dw / 2, dh / 2)))
        else:
            skipped += 1
    if changes:
        with undo_step(doc):
            for m, rect in changes:
                m.resize(rect)
    return len(changes), skipped
