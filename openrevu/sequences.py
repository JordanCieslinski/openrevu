"""Numbered labels (A-101, A-102 ...): each is a text box that remembers its prefix and number. No Qt.

The next number is worked out from the document itself, so undo, saving and reopening cannot lose count."""
from __future__ import annotations

import json
from dataclasses import dataclass

import pymupdf as fitz

from . import markup_meta, markup_shapes, turn
from ._util import undo_step

KEY = "OR_Seq"
SIZE = 12
LIMIT = 10 ** 9


@dataclass(frozen=True)
class Numbering:
    prefix: str = ""
    start: int = 1
    step: int = 1
    digits: int = 1

    def __post_init__(self):
        if not (isinstance(self.prefix, str) and len(self.prefix) <= 40 and self.prefix.isprintable()):
            raise ValueError("the prefix is up to 40 characters on one line")
        if not (all(type(v) is int for v in (self.start, self.step, self.digits)) and abs(self.start) < LIMIT
                and 0 < abs(self.step) < LIMIT and 1 <= self.digits <= 12):
            raise ValueError("the step cannot be 0, and there are 1 to 12 digits")

    def text(self, n) -> str:
        return f"{self.prefix}{'-' if n < 0 else ''}{abs(n):0{self.digits}d}"


def read(m):
    """(prefix, number) of a numbered label, or None."""
    kind, value = m.d.doc.xref_get_key(m.xref, KEY)
    if kind != "string":
        return None
    try:
        data = json.loads(value)
        prefix, n = data["p"], data["n"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    return (prefix, n) if isinstance(prefix, str) and type(n) is int and abs(n) < LIMIT * 2 else None


def next_number(doc, numbering) -> int:
    used = [found[1] for m in doc.markups() if m.kind == "FreeText" for found in [read(m)]
            if found and found[0] == numbering.prefix]
    if not used:
        return numbering.start
    if numbering.step > 0:
        return max(numbering.start, max(used) + numbering.step)
    return min(numbering.start, min(used) + numbering.step)


def _box(text, point):
    width = fitz.get_text_length(text, fontsize=SIZE) + 10
    return fitz.Rect(point[0], point[1], point[0] + width, point[1] + SIZE * 1.6)


def _mark(doc, xref, numbering, n):
    markup_meta.set_string(doc.doc, xref, KEY, json.dumps({"p": numbering.prefix, "n": n}))


def place(doc, pno, point, numbering, color=(1, 0, 0)) -> str:
    """The next label with its top left corner at `point`. Returns its text."""
    with undo_step(doc):
        n = next_number(doc, numbering)
        text = numbering.text(n)
        a = doc.add_text(pno, _box(text, point), text, color)
        a.set_info(subject="Sequence", content=text)
        a.update()
        _mark(doc, a.xref, numbering, n)
    return text


def renumber(doc, items, numbering):
    """Number the labels among `items` again in reading order: by page, then row, then left to right."""
    found = [m for m in items if m.kind == "FreeText" and read(m)]
    if not found:
        raise ValueError("select the numbered labels to renumber")
    if any(map(markup_shapes.is_locked, found)):
        raise ValueError("a locked markup cannot be renumbered")
    found.sort(key=lambda m: (m.page_no, round((m.rect.y0 + m.rect.y1) / 2 / SIZE), m.rect.x0))
    with undo_step(doc):
        for i, m in enumerate(found):
            n = numbering.start + i * numbering.step
            text = numbering.text(n)
            _mark(doc, m.xref, numbering, n)
            rect = turn.box(m)
            m.set_comment(text)
            width = _box(text, (0, 0)).width
            if width > rect.width:
                m.resize(fitz.Rect(rect.x0, rect.y0, rect.x0 + width, rect.y1))
    return len(found)
