"""Count marks: their symbols and sizes, and finding them again. No Qt.

A mark is an ordinary filled PDF circle or polygon (so every viewer shows it) with the measurement count:1:ea.
OR_Count records the symbol, the size in points and, for numbered marks, the number. A mark can also show a stamp
or picture (symbol "stamp", count_art).
"""
from __future__ import annotations

import math

import pymupdf as fitz

from . import count_art
from .core import MEASURE_KEY, PARENT_KEY, _xget

KEY = "OR_Count"
COLOR = (0.8, 0, 0.8)
MIN_SIZE, MAX_SIZE, SIZE = 4, 72, 10


def _star():
    pts = []
    for i in range(10):
        a, r = math.radians(-90 + 36 * i), 1 if i % 2 == 0 else .45
        pts.append((r * math.cos(a), r * math.sin(a)))
    xs, ys = zip(*pts)
    return [(2 * (x - min(xs)) / (max(xs) - min(xs)) - 1, 2 * (y - min(ys)) / (max(ys) - min(ys)) - 1) for x, y in pts]


# outlines in a box from -1 to 1 that they fill, so the middle of a mark is the middle of its bounds
_T = .35
SHAPES = {
    "square": [(-1, -1), (1, -1), (1, 1), (-1, 1)],
    "diamond": [(0, -1), (1, 0), (0, 1), (-1, 0)],
    "triangle": [(0, -1), (1, 1), (-1, 1)],
    "star": _star(),
    "check": [(-1, .1), (-.6, -.3), (-.25, .05), (.6, -1), (1, -.6), (-.25, 1)],
    "cross": [(-1, -1 + _T), (-1 + _T, -1), (0, -_T), (1 - _T, -1), (1, -1 + _T), (_T, 0),
              (1, 1 - _T), (1 - _T, 1), (0, _T), (-1 + _T, 1), (-1, 1 - _T), (-_T, 0)],
}
SYMBOLS = ["circle", *SHAPES, "number"]
STAMP, STAMP_SIZE = "stamp", 48          # not in SYMBOLS: it needs a drawing as well


def spec(m) -> dict:
    """{'symbol', 'size', 'number'} of a count mark; marks from before symbols are circles."""
    value = _xget(m.d.doc, m.xref, KEY)
    out = {"symbol": "circle", "size": SIZE, "number": 0}
    try:
        symbol, size, number = value.split(":")
        if symbol in SYMBOLS or symbol == STAMP:
            out = {"symbol": symbol, "size": float(size), "number": int(number)}
    except (AttributeError, ValueError):
        pass
    return out


def add_mark(doc, pno, point, color=COLOR, group="Count", symbol="circle", size=None, number=None, art=None):
    """One count mark centred on the point. Call through Document.add_count. `art` (count_art.make) goes with the
    symbol "stamp"."""
    if symbol not in SYMBOLS and not (symbol == STAMP and art):
        raise ValueError(f"the symbol must be one of {SYMBOLS}")
    size = float(size or {"number": 14, STAMP: STAMP_SIZE}.get(symbol, SIZE))
    if not MIN_SIZE <= size <= MAX_SIZE:
        raise ValueError(f"the size is {MIN_SIZE} to {MAX_SIZE} points")
    x, y, h = point[0], point[1], size / 2
    page = doc._page(pno)
    if symbol == STAMP:
        a = count_art.add(doc, pno, (x, y), size, art)
        a.set_info(title=doc.author, subject=group, creationDate=fitz.get_pdf_now(), modDate=fitz.get_pdf_now())
        a.update()
        doc.doc.xref_set_key(a.xref, "C", "[%g %g %g]" % tuple(color))      # the colour of the count, for resuming
        doc.doc.xref_set_key(a.xref, MEASURE_KEY, "(count:1:ea)")
    elif symbol in SHAPES:
        a = page.add_polygon_annot(doc._tus(pno, [(x + h * px, y + h * py) for px, py in SHAPES[symbol]]))
        doc._finish(a, color, 1, group, fill=color, measure="count:1:ea")
    else:
        a = page.add_circle_annot(doc._ru(pno, fitz.Rect(x - h, y - h, x + h, y + h)))
        doc._finish(a, color, 1.5, group, fill=color if symbol == "circle" else (1, 1, 1), measure="count:1:ea")
    if symbol == "number":
        number = number or next_number(doc, group)
    if symbol != "circle" or size != SIZE:
        doc.doc.xref_set_key(a.xref, KEY, f"({symbol}:{size:g}:{number or 0})")
    if symbol == "number":
        xref = a.xref
        _number_label(doc, pno, (x, y), size, str(number), color, xref)
        a = next(n for n in doc._page(pno).annots() if n.xref == xref)
    return a


def _number_label(doc, pno, centre, size, text, color, parent):
    font = size * (.62 if len(text) < 3 else .45)
    w = max(size, .6 * font * len(text) + 3)
    r = fitz.Rect(centre[0] - w / 2, centre[1] - font * .75, centre[0] + w / 2, centre[1] + font * .75)
    a = doc._page(pno).add_freetext_annot(doc._ru(pno, r), text, fontsize=font, text_color=color, align=1)
    a.set_info(title=doc.author, subject="Label")
    a.update(rotate=doc._page(pno).rotation)
    doc.doc.xref_set_key(a.xref, PARENT_KEY, f"{parent} 0 R")


def counts(doc, markups=None):
    """The count marks of the document (or of `markups`)."""
    for m in doc.markups() if markups is None else markups:
        r = m.measurement()
        if r and r[0] == "count":
            yield m


def next_number(doc, group) -> int:
    return 1 + max((spec(m)["number"] for m in counts(doc) if m.subject == group), default=0)


def total(doc, group) -> int:
    return round(sum(m.measurement()[1] for m in counts(doc) if m.subject == group))


def mark_at(doc, pno, point, tol=1):
    """The topmost count mark under the point, or None."""
    p = fitz.Point(point)
    for m in reversed(doc.markups(page_no=pno)):
        if (m.rect + (-tol, -tol, tol, tol)).contains(p):
            r = m.measurement()
            if r and r[0] == "count":
                return m
    return None
