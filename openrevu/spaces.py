"""Spaces as real outlines: making and naming them, what each holds and how they nest. No Qt.

A space is a Polygon (or, from earlier versions, a Square) with OR_Space. Its name is the comment and its number
is OR_Number. It is not a measurement, so it is never counted in a takeoff."""
from __future__ import annotations

import re

import pymupdf as fitz

from . import geometry, markup_shapes, quantities
from ._util import undo_step
from .core import UNITS, _xget, polygon_area
from .takeoff_model import interior_point, is_space, space_outline, spaces

COLOR = (0, .52, .52)
NUMBER_KEY = "OR_Number"


def number_of(m) -> str:
    return _xget(m.d.doc, m.xref, NUMBER_KEY) or ""


def title(m) -> str:
    return f"{number_of(m)} {m.comment}".strip()


def add_space_polygon(doc, page, pts, name, number="", color=COLOR):
    """A space with this outline (page points). Returns the annotation."""
    pts = [tuple(map(float, p)) for p in pts]
    name, number = name.strip(), number.strip()
    if len(pts) < 3 or polygon_area(pts) < 9 or not name:
        raise ValueError("Draw an outline and enter a space name")
    with undo_step(doc):
        a = doc.add_polygon(page, pts, color, 1)
        a.set_info(subject="Space", content=name)
        a.set_border(width=1, dashes=[5, 3])
        a.update()
        doc.doc.xref_set_key(a.xref, "OR_Space", "true")
        if number:
            doc.doc.xref_set_key(a.xref, NUMBER_KEY, fitz.get_pdf_str(number))
    return a


def change(m, *, name=None, number=None, color=None):
    """Rename, renumber or recolour a space, as one undo step."""
    m.check_unlocked()
    if name is not None and not name.strip():
        raise ValueError("Enter a space name")
    doc = m.d
    with undo_step(doc):
        if number is not None:
            doc.doc.xref_set_key(m.xref, NUMBER_KEY,
                                 fitz.get_pdf_str(number.strip()) if number.strip() else "null")
        a = m.annot
        if name is not None:
            a.set_info(content=name.strip())
        if color is not None:
            a.set_colors(stroke=color)
        a.update()


def next_name(doc) -> str:
    used = {m.comment for m in doc.markups() if is_space(m)}
    n = 1
    while f"Room {n}" in used:
        n += 1
    return f"Room {n}"


_NUMBER = re.compile(r"[A-Z]{0,2}-?\d{1,4}[A-Z]?(\.\d+)?")
_NOT_A_NAME = re.compile(r"""['"=:%°]|\d\s*(mm|cm|ft|sf|sq|m²|ft²)\b|^\d+[x×]\d+""", re.I)


def name_from_text(doc, pno, outline):
    """(name, number) read from the text printed inside an outline; either may be empty."""
    page = doc._page(pno)
    others = [o for o, *_ in spaces(doc).get(pno, ())
              if polygon_area(o) < polygon_area(outline) * .95 and geometry.on_or_inside(interior_point(o), outline) > 0]
    lines: dict = {}
    # the page's own text only (not that of markups), already where it is seen
    printed = fitz.TextPage(page.get_displaylist(annots=False).get_textpage())
    for x0, y0, x1, y1, word, block, line, _ in printed.extractWORDS():
        c = ((x0 + x1) / 2, (y0 + y1) / 2)
        if geometry.on_or_inside(c, outline) > 0 and not any(geometry.on_or_inside(c, o) > 0 for o in others):
            lines.setdefault((block, line), []).append((word, c))
    middle = interior_point(outline)
    names, numbers = [], []
    for words in lines.values():
        words_ = [w for w, _ in words]
        at = (sum(c[0] for _, c in words) / len(words), sum(c[1] for _, c in words) / len(words))
        far = (at[0] - middle[0]) ** 2 + (at[1] - middle[1]) ** 2
        for w in list(words_):
            if _NUMBER.fullmatch(w) and any(ch.isdigit() for ch in w):
                numbers.append((far, w, at))
                words_.remove(w)
        text = " ".join(words_).strip()
        if sum(ch.isalpha() for ch in text) >= 2 and len(text) <= 60 and not _NOT_A_NAME.search(text):
            names.append((far, text, at))
    name = min(names) if names else None
    # the number printed nearest the name belongs to it
    ref = name[2] if name else middle
    number = min(numbers, key=lambda n: (n[2][0] - ref[0]) ** 2 + (n[2][1] - ref[1]) ** 2) if numbers else None
    return name[1] if name else "", number[1] if number else ""


def area_text(m) -> str:
    """The floor area of a space in the document's units."""
    pts = space_outline(m)
    sc = m.d.scale_at(m.page_no, pts)
    value, unit = sc.area(pts), sc.unit
    chosen = quantities.document_units(m.d).get("area")
    if chosen and unit in UNITS:
        value, unit = quantities.convert(value, unit, chosen, 2), chosen
    return quantities.fmt(m.d, "area", value, unit)


def tree(doc, markups=None):
    """Spaces nested by containment: [(space, [child nodes], [markups directly in it])], in page order."""
    every = list(doc.markups()) if markups is None else list(markups)
    index = spaces(doc, every)
    nodes, byref, tops = {}, {}, []
    for m in every:
        if is_space(m):
            nodes[m.page_no, m.xref] = (m, [], [])
    for pno, entries in index.items():
        for i, (outline, _, area, xref) in enumerate(entries):          # smallest first
            at = interior_point(outline)
            parent = next((x for o, _, a, x in entries[i + 1:] if a > area and geometry.on_or_inside(at, o) > 0), None)
            (nodes[pno, parent][1] if parent else tops).append(nodes[pno, xref])
    for m in markup_shapes.without_parts(every):
        if is_space(m) or m.subject == "Label" or _xget(doc.doc, m.xref, "OR_Table"):
            continue
        at = interior_point(m)
        xref = next((x for o, _, _, x in index.get(m.page_no, ()) if geometry.on_or_inside(at, o) >= 0), None)
        if xref:
            nodes[m.page_no, xref][2].append(m)
    tops.sort(key=lambda n: (n[0].page_no, n[0].rect.y0, n[0].rect.x0))
    return tops
