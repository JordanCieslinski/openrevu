"""Propose form fields from what a page shows: underscores, lines and boxes near labels. Qt-free.

`find` only looks; `create` makes the chosen ones through forms.add_field, as one undo step."""
from __future__ import annotations

import re
from typing import NamedTuple

import pymupdf as fitz

from . import forms
from ._util import undo_step

MAX_DRAWN, MAX_WORDS, MAX_FOUND, HEIGHT = 20_000, 20_000, 500, 15
_SIGN = re.compile(r"\b(signature|sign here|signed|sign)\b|^by\s*:", re.I)


class Proposal(NamedTuple):
    kind: str              # "text", "checkbox" or "signature"
    rect: tuple            # as the page is seen
    name: str
    label: str


def _page_parts(d, pno):
    """(words, underscore runs, horizontal lines, boxes) in the coordinates the page is seen in."""
    page = d._page(pno)
    turn = page.rotation_matrix
    words, runs = [], []
    data = fitz.TextPage(page.get_displaylist(annots=0).get_textpage()).extractRAWDICT()
    for block in data["blocks"]:
        for line in block.get("lines", ()):
            word, run = None, None
            for char in (c for span in line["spans"] for c in span["chars"]):
                r, c = fitz.Rect(char["bbox"]), char["c"]
                if c == "_":
                    run = [run[0] | r, run[1] + 1] if run else [r, 1]
                    if run[1] == 4:
                        runs.append(run)
                    elif run[1] > 4:
                        runs[-1] = run
                else:
                    run = None
                if c.isspace() or c == "_":
                    word = None
                elif word and r.x0 - word[0].x1 < 2:
                    word[0] |= r
                    word[1] += c
                else:
                    word = [r, c]
                    words.append(word)
            if len(words) > MAX_WORDS:
                raise ValueError("This page has too much text to look for fields.")
    drawn = page.get_drawings()
    if sum(len(p["items"]) for p in drawn) > MAX_DRAWN:
        raise ValueError("This page has too many lines to look for fields.")
    lines, boxes = [], []
    for path in drawn:
        segments = []
        for item in path["items"]:
            if item[0] == "re":
                boxes.append((item[1] * turn).normalize())
            elif item[0] == "qu":
                boxes.append((item[1].rect * turn).normalize())
            elif item[0] == "l":
                segments.append((item[1] * turn, item[2] * turn))
        flat = [fitz.Rect(min(a.x, b.x), a.y, max(a.x, b.x), a.y) for a, b in segments if abs(a.y - b.y) < 0.7]
        upright = [a for a, b in segments if abs(a.x - b.x) < 0.7]
        if len(flat) == 2 and len(upright) == 2:                    # a box drawn as four lines
            box = fitz.Rect(flat[0].x0, min(r.y0 for r in flat), flat[0].x1, max(r.y0 for r in flat))
            boxes.append(box)
        else:
            lines += flat
    for b in list(boxes):
        if b.height < 2.5:                                          # a line drawn as a thin rectangle
            boxes.remove(b)
            lines.append(fitz.Rect(b.x0, b.y1, b.x1, b.y1))
    return words, [r for r, _n in runs], lines, boxes


def _label(rect, words):
    """The words that name a place: on its left, else just above or below."""
    mid = (rect.y0 + rect.y1) / 2
    def row(of):
        return abs((of.y0 + of.y1) / 2 - mid) < max(of.height, 10) * 0.8
    left = sorted((w for w in words if row(w[0]) and rect.x0 - 160 < w[0].x1 <= rect.x0 + 3), key=lambda w: -w[0].x1)
    chosen, edge = [], rect.x0
    for w in left:
        if edge - w[0].x1 > (60 if not chosen else 12):
            break
        chosen.insert(0, w[1])
        edge = w[0].x0
    if not chosen:
        for low, high in ((rect.y0 - 16, rect.y0 + 2), (rect.y1 - 2, rect.y1 + 14)):
            near = [w for w in words if low <= (w[0].y0 + w[0].y1) / 2 <= high
                    and w[0].x1 > rect.x0 - 2 and w[0].x0 < rect.x0 + min(rect.width, 90)]
            if near:
                chosen = [w[1] for w in sorted(near, key=lambda w: w[0].x0)]
                break
    return " ".join(chosen)[:80]


def _name(label, kind):
    return "_".join(re.findall(r"\w+", label))[:40] or {"text": "Text", "checkbox": "Check", "signature": "Signature"}[kind]


def find(d, pno):
    """[Proposal] for one page, top to bottom."""
    d._check([pno])
    words, runs, lines, boxes = _page_parts(d, pno)
    page = d._page(pno).rect
    taken = [fitz.Rect(f.rect) for f in forms.fields(d, pno)]
    found = []

    def covered(r):
        small = lambda o: (r & o).width * (r & o).height > 0.3 * min(r.width * r.height, o.width * o.height)
        return any(small(o) for o in taken if r.intersects(o))

    def add(kind, r, label):
        if len(found) < MAX_FOUND and r.width >= 6 and r.height >= 6 and not covered(r) and page.intersects(r):
            taken.append(r)
            found.append(Proposal(kind, tuple(r), _name(label, kind), label))

    def empty(r):
        inner = r + (1.5, 1.5, -1.5, -1.5)
        return not any(inner.intersects(w[0]) for w in words)

    def writing(r, label):
        kind = "signature" if _SIGN.search(label) else "text"
        if kind == "signature":
            r = fitz.Rect(r.x0, r.y1 - max(r.height, 24), r.x1, r.y1)
        add(kind, r, label)

    for r in runs:
        writing(fitz.Rect(r.x0, r.y1 - HEIGHT, r.x1, r.y1), _label(r, words))
    for b in sorted(boxes, key=lambda b: b.width * b.height):
        if not empty(b):
            continue
        if 6 <= b.width <= 22 and 6 <= b.height <= 22 and abs(b.width - b.height) <= 3:
            right = sorted((w for w in words if abs((w[0].y0 + w[0].y1) / 2 - (b.y0 + b.y1) / 2) < 9
                            and -2 <= w[0].x0 - b.x1 < 140), key=lambda w: w[0].x0)
            add("checkbox", b, " ".join(w[1] for w in right[:4]) or _label(b, words))
        elif 30 <= b.width and 10 <= b.height <= 60 and b.width < page.width * 0.95:
            label = _label(b, words)
            if label:
                writing(fitz.Rect(b) + (1, 1, -1, -1), label)
    for line in lines:
        if not 36 <= line.width <= page.width * 0.9:
            continue
        y = line.y0
        if any(abs(y - b.y0) < 1.5 or abs(y - b.y1) < 1.5 for b in boxes if b.x0 - 2 <= line.x0 and line.x1 <= b.x1 + 2):
            continue
        r = fitz.Rect(line.x0, y - HEIGHT, line.x1, y - 0.5)
        if not empty(r):                                            # underlined text, a table row
            continue
        label = _label(r, words)
        if label:
            writing(r, label)
    return sorted(found, key=lambda p: (round(p.rect[1] / 6), p.rect[0]))


def create(d, pno, proposals):
    """Make the fields. One undo step. Returns how many."""
    if not proposals:
        return 0
    with undo_step(d, label="Create form fields"):
        for p in proposals:
            forms.add_field(d, pno, p.rect, forms.unique_name(d, p.name), p.kind)
    return len(proposals)
