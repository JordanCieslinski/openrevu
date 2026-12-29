"""Flip markups horizontally or vertically as they appear on screen. Qt-free.

Shapes are mirrored. Text, stamps and notes only change place, so they stay readable. Image markups are mirrored.
A measurement keeps its value: mirroring changes no length, area or angle."""
from __future__ import annotations

import re
from math import dist

import pymupdf as fitz

from . import markup_shapes, turn

_VERTEX = ("Line", "PolyLine", "Polygon", "Ink")
_MOVABLE = ("Square", "Circle", "FreeText", "Stamp", "Text", "FileAttachment")


def can_flip(m) -> bool:
    return m.kind in _VERTEX or m.kind in _MOVABLE


def changes(items) -> bool:
    """Whether flipping these would show: one rectangle, text box or text stamp only stays where it is."""
    if len(items) > 1:
        return any(map(can_flip, items))
    return any(m.kind in _VERTEX or m.subject in ("Image", "Callout") or _has_leader(m) or
               m.kind in ("Square", "Circle") and turn.angle(m) for m in items)


def _has_leader(m):
    """A callout made by another program: one FreeText with its leader in /CL."""
    return m.kind == "FreeText" and m.d.doc.xref_get_key(m.xref, "CL")[0] == "array"


def with_leader(items):
    """(items, box) for one of the app's callouts picked alone: its text box and arrow are two markups, and it
    flips as one by putting the arrow on the other side of the box, which stays where it is."""
    if len(items) != 1:
        return items, None
    m = items[0]
    if m.kind == "FreeText" and m.subject == "Callout":
        box, others = m.rect, [x for x in m.d.markups(page_no=m.page_no) if x.kind == "Line"]
    elif m.kind == "Line":
        box, others = None, [x for x in m.d.markups(page_no=m.page_no) if x.kind == "FreeText" and x.subject == "Callout"]
    else:
        return items, None
    for other in others:
        text, line = (m, other) if box is not None else (other, m)
        r = text.rect
        if dist(line.points()[0], ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)) < 1:
            return (text, line), r
    return items, None


def _extent(m):
    if m.kind in _VERTEX:
        pts = [p for st in m.points() for p in st] if m.kind == "Ink" else m.points()
        return fitz.Rect(min(p[0] for p in pts), min(p[1] for p in pts),
                         max(p[0] for p in pts), max(p[1] for p in pts))
    return m.rect


class Flip:
    """Call for each markup of `items`, inside one undo step."""

    def __init__(self, items, horizontal):
        self.horizontal = horizontal
        boxes = [_extent(m) for m in items if can_flip(m)]       # a turned markup: the bounds of its outline
        if not boxes:
            raise ValueError("these markups cannot be flipped (highlights and underlines follow their text)")
        axis = (0, 2) if horizontal else (1, 3)
        self.total = min(b[axis[0]] for b in boxes) + max(b[axis[1]] for b in boxes)

    def point(self, p):
        return (self.total - p[0], p[1]) if self.horizontal else (p[0], self.total - p[1])

    def _api(self, m):
        """The mirror in the coordinates of the annotation API."""
        return lambda p: tuple(m.d._tu(m.page_no, self.point(tuple(m.d._tv(m.page_no, p)))))

    def _moved(self, m):
        """Its rectangle, moved to the mirrored place but not turned over."""
        r = m.rect
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        x, y = self.point((cx, cy))
        return r + (x - cx, y - cy, x - cx, y - cy)

    def _sideways(self, m):
        """True if a horizontal flip on screen mirrors x in the page's own coordinates."""
        return (m._page.rotation % 180 == 0) == self.horizontal

    def __call__(self, m):
        if not can_flip(m):
            return
        spec = markup_shapes.read(m.d.doc, m.xref) or {}
        children = m._children_markups()
        if spec.get("t") == "leader" and markup_shapes._cloud_part(m, "cloudplus"):
            return                                        # it is drawn again from the cloud and its box
        if m.kind in _VERTEX:
            if "at" in spec:                              # where the Cloud+ leader meets the cloud
                at = list(spec["at"])
                i = 0 if self._sideways(m) else 1
                at[i] = 1 - at[i]
                markup_shapes._write(m.d.doc, m.xref, {**spec, "at": at})
            by = turn.spin(m)
            m._write_vertices(self._api(m))
            if by:
                turn.note_spin(m, -by)              # mirrored: it leans the other way
        elif turn.angle(m):
            self._turned(m)
        elif _has_leader(m):
            self._callout(m)
        else:
            if m.kind == "Stamp" and m.subject == "Image":
                self._mirror_art(m)
            m._apply(m.d._ru(m.page_no, self._moved(m)), children=False)
        for c in children:                                # cut-outs are mirrored, labels only move
            if c.kind == "Polygon" and c.subject == "Cutout":
                c._write_vertices(self._api(c))
            else:
                c._apply(c.d._ru(c.page_no, self._moved(c)), children=False)
        if spec.get("t") in ("cloudplus", "cloudbox"):
            m.annot.update()

    def _turned(self, m):
        """A turned markup goes to the mirrored place. A shape or picture that is mirrored leans the other way."""
        by, mirrored = turn.angle(m), m.kind in ("Square", "Circle") or m.kind == "Stamp" and m.subject == "Image"
        middle = self.point(turn.centre(m))
        if m.kind == "Stamp" and m.subject == "Image":
            with turn.upright(m):
                self._mirror_art(m)
        turn.place(m, middle, -by if mirrored else by)

    def _callout(self, m):
        """A /CL callout from another program: mirror the box and its leader in place of the whole rectangle."""
        doc, x = m.d.doc, m.xref
        page = m._page
        mirrored = self._moved_pdf(m, page)
        i = 0 if self._sideways(m) else 1
        numbers = lambda key: [float(v) for v in doc.xref_get_key(x, key)[1].strip("[]").split()]  # noqa: E731
        rect = fitz.Rect(numbers("Rect"))
        total = mirrored[i] + mirrored[i + 2]             # twice the axis, in PDF coordinates
        axis = total / 2
        line = numbers("CL")
        line = [2 * axis - v if k % 2 == i else v for k, v in enumerate(line)]
        new = list(rect)
        new[i], new[i + 2] = 2 * axis - rect[i + 2], 2 * axis - rect[i]
        doc.xref_set_key(x, "CL", "[%s]" % " ".join(f"{v:.4f}" for v in line))
        doc.xref_set_key(x, "Rect", "[%s]" % " ".join(f"{v:.4f}" for v in new))
        if doc.xref_get_key(x, "RD")[0] == "array":       # left top right bottom
            rd = numbers("RD")
            a, b = (0, 2) if i == 0 else (1, 3)
            rd[a], rd[b] = rd[b], rd[a]
            doc.xref_set_key(x, "RD", "[%s]" % " ".join(f"{v:.4f}" for v in rd))
        m.annot.update()

    def _moved_pdf(self, m, page):
        """The axis of the flip as a zero-width rectangle in PDF coordinates."""
        half = self.total / 2
        p = (half, 0) if self.horizontal else (0, half)
        u = fitz.Point(m.d._tu(m.page_no, p)) * ~page.transformation_matrix
        return (u.x, u.y, u.x, u.y)

    def _mirror_art(self, m):
        """Turn the picture of an image markup over, by wrapping what is in its image slot."""
        doc, x = m.d.doc, m.xref
        ap = int(doc.xref_get_key(x, "AP/N")[1].split()[0])
        slot = doc.xref_get_key(ap, "Resources/XObject/I")
        if slot[0] != "xref":
            return
        matrix = [float(v) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(ap, "Matrix")[1])]
        turned = len(matrix) == 6 and abs(matrix[1]) > abs(matrix[0])
        mirror = (-1, 0, 0, 1, 1, 0) if self._sideways(m) != turned else (1, 0, 0, -1, 0, 1)
        r = m.annot.rect
        n = markup_shapes._form(doc, int(slot[1].split()[0]), (r.width, r.height), mirror)
        doc.xref_set_key(ap, "Resources/XObject/I", f"{n} 0 R")
