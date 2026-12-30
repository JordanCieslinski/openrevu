"""Snapping: the corners, crossings, middles and lines of a drawing, and the points of the markups on it.

Reading the lines of a dense sheet takes a second, so the helper process does it (`pack`) and sends plain bytes;
the interface looks points up in them with numpy (`PageSnap`). No Qt here.
"""
from __future__ import annotations

import math

import numpy as np

from openrevu import markup_meta, turn
from openrevu.core import PARENT_KEY, Markup, _xget
from openrevu.geometry import SnapIndex

CELL = 48                # points, as SnapIndex buckets them
CROWD = 96               # segments paired for crossings, the nearest first
TIE = 0.15               # of the radius: how much nearer a crossing must be to beat a line's end


def pack(page) -> tuple:
    """The line segments of a page, as bytes: (segments, long ones, cell keys, cell ends, cell members)."""
    index = SnapIndex(page)
    number: dict = {}                       # a segment is listed by every cell it passes, and stored once
    segments: list = []

    def numbers(items):
        out = []
        for s in items:
            n = number.get(s)
            if n is None:
                n = number[s] = len(segments)
                segments.append((*s[0], *s[1]))
            out.append(n)
        return out

    long = numbers(index.long)
    keys, ends, members = [], [], []
    for key, items in index.cells.items():
        keys.append(key)
        members += numbers(items)
        ends.append(len(members))
    return (np.asarray(segments, np.float64).tobytes(), np.asarray(long, np.int32).tobytes(),
            np.asarray(keys, np.int32).tobytes(), np.asarray(ends, np.int32).tobytes(),
            np.asarray(members, np.int32).tobytes())


def _nearest(points, pt, radius):
    """(distance, point) of the nearest of an (n, 2) array within the radius, or None."""
    if not len(points):
        return None
    d = np.hypot(points[:, 0] - pt[0], points[:, 1] - pt[1])
    i = int(np.argmin(d))
    return (float(d[i]), (float(points[i, 0]), float(points[i, 1]))) if d[i] <= radius else None


def _crossings(a, b):
    """Where the segments a[i]-b[i] cross one another."""
    i, j = np.triu_indices(len(a), 1)
    u, v = b[i] - a[i], b[j] - a[j]
    w = a[j] - a[i]
    det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    keep = det != 0
    i, u, v, w, det = i[keep], u[keep], v[keep], w[keep], det[keep]
    t = (w[:, 0] * v[:, 1] - w[:, 1] * v[:, 0]) / det
    s = (w[:, 0] * u[:, 1] - w[:, 1] * u[:, 0]) / det
    keep = (t >= 0) & (t <= 1) & (s >= 0) & (s <= 1)
    return a[i[keep]] + t[keep, None] * u[keep]


class PageSnap:
    def __init__(self, data):
        segments, long, keys, ends, members = data
        self.segments = np.frombuffer(segments, np.float64).reshape(-1, 4)
        self.long = np.frombuffer(long, np.int32)
        self.members = np.frombuffer(members, np.int32)
        ends = np.frombuffer(ends, np.int32).tolist()
        keys = np.frombuffer(keys, np.int32).reshape(-1, 2).tolist()
        self.cells = {(x, y): (start, end) for (x, y), start, end in zip(keys, [0, *ends], ends)}

    def nearest(self, pt, radius, line_radius):
        """(point, kind) to snap to, or None. Ends and corners ("end") and crossings ("cross") first, then the
        middle of a segment ("mid"), and last the nearest point on a line ("line")."""
        x, y = pt
        parts = [self.long]
        for i in range(math.floor((x - radius) / CELL), math.floor((x + radius) / CELL) + 1):
            for j in range(math.floor((y - radius) / CELL), math.floor((y + radius) / CELL) + 1):
                held = self.cells.get((i, j))
                if held:
                    parts.append(self.members[held[0]:held[1]])
        found = np.concatenate(parts)
        if not len(found):
            return None
        s = self.segments[np.unique(found)]
        a, b = s[:, :2], s[:, 2:]
        along = b - a
        length = (along * along).sum(1)
        t = np.clip(((np.array(pt) - a) * along).sum(1) / np.where(length, length, 1), 0, 1)
        on = a + t[:, None] * along
        away = np.hypot(on[:, 0] - x, on[:, 1] - y)
        near = away <= radius
        if not near.any():
            return None
        a, b, on, away, length = a[near], b[near], on[near], away[near], length[near]
        end = _nearest(np.concatenate((a, b)), pt, radius)
        order = np.argsort(away)[:CROWD]               # bounds the work on dense hatching
        cross = _nearest(_crossings(a[order], b[order]), pt, radius)
        if cross and (not end or cross[0] < end[0] - TIE * radius):
            return cross[1], "cross"
        if end:
            return end[1], "end"
        real = length > 0                              # the ends of a curve have no length, so no middle
        middle = _nearest((a[real] + b[real]) / 2, pt, radius)
        if middle:
            return middle[1], "mid"
        line = _nearest(on[real], pt, line_radius)
        return (line[1], "line") if line else None


def _bounds(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def vertex_bounds(m):
    """(x0, y0, x1, y1) around the points of a shape made of them, or None. Resizing one stretches these."""
    return _bounds(m.points()) if m.kind in ("PolyLine", "Line", "Polygon") else None


def base_rect(m):
    """(x0, y0, x1, y1) of what a rectangle-like markup draws: its annotation box is larger."""
    if m.kind in ("PolyLine", "Line", "Polygon"):
        pts = m.points()
        # every sixth point of a cloud lies on its rectangle, the others bulge out
        return _bounds(pts[::6] if m.subject == "Cloud" else pts)
    r = m.rect
    if m.kind in ("Square", "Circle"):
        left, top, right, bottom = m._rd()
        if left or top or right or bottom:
            r = m.d._rv(m.page_no, m.d._ru(m.page_no, r) + (left, top, -right, -bottom))
    return r.x0, r.y0, r.x1, r.y1


def _corners(m):
    """The points of a markup worth snapping to."""
    if m.kind in ("Ink", "Text"):
        return []                                   # a pen stroke has no corners, a note no size
    if (m.measurement() or ("",))[0] == "count":
        r = m.rect
        return [((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)]
    if m.kind in ("Line", "Polygon", "PolyLine") and m.subject != "Cloud":
        return m.points()
    if turn.angle(m):
        return turn.corners(m, inner=True)
    x0, y0, x1, y1 = base_rect(m)
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


class MarkupPoints:
    """The corners, ends and vertices of the markups of one page. Working them out is slow, so a markup's are only
    read once the pointer is inside its box."""

    def __init__(self, doc, pno):
        self.doc, self.pno = doc, pno
        self.page = doc._page(pno)
        turned = self.page.rotation_matrix
        xrefs, boxes = [], []
        for a in markup_meta.page_annots(self.page):
            xrefs.append(a.xref)
            boxes.append(tuple(a.rect * turned))
        self.xrefs = xrefs
        self.boxes = np.asarray(boxes, np.float64).reshape(-1, 4)
        self.points: dict = {}                      # xref -> (n, 2) array

    def _read(self, xref):
        a = self.page.load_annot(xref)
        points = []
        if not (a.type[1] in ("Popup", "Link", "Widget") or _xget(self.doc.doc, xref, PARENT_KEY)
                or _xget(self.doc.doc, xref, "IRT")):           # labels and replies are not shapes
            try:
                points = _corners(Markup(a, self.pno, self.page, self.doc))
            except (ValueError, RuntimeError):      # a damaged markup from another program
                pass
        return np.asarray(points, np.float64).reshape(-1, 2)

    def nearest(self, pt, radius, excluded=0):
        """(distance, point) or None; `excluded` is the markup being dragged."""
        x, y = pt
        box = self.boxes
        inside = ((box[:, 0] - radius <= x) & (x <= box[:, 2] + radius)
                  & (box[:, 1] - radius <= y) & (y <= box[:, 3] + radius))
        near = []
        for i in np.flatnonzero(inside):
            xref = self.xrefs[i]
            if xref == excluded:
                continue
            if xref not in self.points:
                self.points[xref] = self._read(xref)
            near.append(self.points[xref])
        return _nearest(np.concatenate(near), pt, radius) if near else None
