"""What can be done to whole pages, without a window: for the interface, and for tools that drive it. No Qt.

Every function that changes the document is one undo step. Page numbers count from 0; `after=-1` means at the start.
On the document an open window shows, call them through `Backend.edit_pages` so that the screen follows.
"""
from __future__ import annotations

import os

import pymupdf as fitz

from openrevu import flattening, page_clip, stamp_library
from openrevu._util import undo_step
from openrevu.core import Document
from openrevu.sheets import read_record, write_record

from . import images, stamp_art

KEEP_ONE = "A PDF must keep at least one page."
PAGE_SIZES = (("Letter  8.5 × 11 in", 612, 792), ("Tabloid  11 × 17 in", 792, 1224),   # portrait, in points
              ("Arch C  18 × 24 in", 1296, 1728), ("Arch D  24 × 36 in", 1728, 2592),
              ("Arch E1  30 × 42 in", 2160, 3024), ("A4  210 × 297 mm", 595, 842),
              ("A3  297 × 420 mm", 842, 1191), ("A1  594 × 841 mm", 1684, 2384))
STAMP_MARGIN = 36.0                    # from the edge of the paper to a stamp put on many pages, in points
SMALLEST, LARGEST = 3.0, 14400.0       # the sides a PDF page can have, in points


def _kept(doc, pnos) -> list[int]:
    pnos = sorted(set(pnos))
    if len(pnos) >= doc.page_count:
        raise ValueError(KEEP_ONE)
    return pnos


def markup_count(doc, pnos) -> int:
    return page_clip.markup_count(doc, pnos)


# ---- labels ----
# A page without a label of its own shows its number. Once a PDF has labels at all, every page has one written
# down, and those that only said the number must go on saying the right one as pages come and go.
def _plain(labels, pnos) -> list[bool]:
    """Whether each of these pages just shows its number."""
    return [labels is None or labels[p] in ("", str(p + 1)) for p in pnos]


def _write_labels(pdf, labels) -> None:
    if all(text == str(i + 1) for i, text in enumerate(labels)):
        pdf.set_page_labels([])                 # nothing to remember
    else:
        page_clip._set_labels(pdf, labels)


def _renumbering(doc, name, change, sources=()):
    """Run `change()` as one undo step, after which the pages that only showed their number still do. `sources`
    are the clips that `change` inserts, whose new page numbers it returns."""
    with undo_step(doc, label=name):
        plain = _plain(page_clip._labels(doc.doc), range(doc.page_count))
        numbered = {doc.doc.page_xref(i) for i, yes in enumerate(plain) if yes}
        result = change()
        labels = page_clip._labels(doc.doc)
        if labels is not None:
            new = {}                            # the inserted pages: page -> whether it is numbered
            if result and sources:
                flags = [yes for clip in sources for yes in getattr(clip, "plain", [False] * clip.count)]
                new = dict(zip(result, flags))
            for i, text in enumerate(labels):
                if not text or new.get(i, doc.doc.page_xref(i) in numbered):
                    labels[i] = str(i + 1)
            _write_labels(doc.doc, labels)
    return result


# ---- pages ----
def delete_pages(doc, pnos) -> int:
    """Returns how many."""
    pnos = _kept(doc, pnos)
    _renumbering(doc, "Delete Pages", lambda: page_clip.delete(doc, pnos))
    return len(pnos)


def copy_pages(doc, pnos) -> int:
    """Put the pages on the page clipboard, which all documents share. Returns how many."""
    pnos = sorted(set(pnos))
    plain = _plain(page_clip._labels(doc.doc), pnos)
    clip = page_clip.copy(doc, pnos)
    clip.plain = plain
    return clip.count


def cut_pages(doc, pnos) -> int:
    pnos = _kept(doc, pnos)
    with undo_step(doc, label="Cut Pages"):
        copy_pages(doc, pnos)
        delete_pages(doc, pnos)
    return len(pnos)


def paste_pages(doc, after: int) -> list[int]:
    """Insert the copied pages after page `after`. Returns their numbers."""
    clip = page_clip.clipboard
    if clip is None:
        raise ValueError("no pages have been copied")
    return _renumbering(doc, "Paste Pages", lambda: page_clip.paste(doc, after + 1, clip), [clip])


def move_pages(doc, pnos, after: int) -> list[int]:
    """Move pages, in their order, to after page `after`. Returns their new numbers."""
    return _renumbering(doc, "Move Pages", lambda: page_clip.move(doc, pnos, after + 1))


def insert_blank(doc, after: int, width: float, height: float) -> list[int]:
    """A blank page of `width` x `height` points, as it is seen."""
    if not (SMALLEST <= width <= LARGEST and SMALLEST <= height <= LARGEST):
        raise ValueError("A page can be from 0.05 to 200 inches on each side.")
    return _renumbering(doc, "Insert Blank Page",
                        lambda: page_clip.insert_blank(doc, after + 1, width=width, height=height))


def load_source(path, password=None) -> page_clip.PageClip:
    """Every page of a PDF or a picture, ready to be inserted. Raises PasswordRequired for a protected file
    without the right password."""
    if images.is_image(path):
        data = images.to_pdf(path)
        with fitz.open("pdf", data) as pdf:
            clip = page_clip.PageClip(data, len(pdf))
        clip.plain = [True] * clip.count
        return clip
    source = Document(os.fspath(path), password)
    try:
        if not source.page_count:
            raise ValueError("the file has no pages")
        pnos = range(source.page_count)
        clip = page_clip._build(source, list(pnos))
        clip.plain = _plain(page_clip._labels(source.doc), pnos)
        return clip
    finally:
        source.doc.close()


def insert_sources(doc, after: int, sources) -> list[int]:
    """Insert what `load_source` returned, one after another, as one undo step. Returns the new page numbers."""
    def insert():
        at = after + 1
        for source in sources:
            page_clip.paste(doc, at, source)
            at += source.count
        return list(range(after + 1, at))
    return _renumbering(doc, "Insert Pages", insert, sources)


def set_labels(doc, names: dict) -> int:
    """Give pages the labels of `names` ({page: text}); an empty text gives a page its number again. Returns how
    many pages that was."""
    doc._check(list(names))
    with undo_step(doc, label="Page Labels"):
        labels = page_clip._labels(doc.doc) or [str(i + 1) for i in range(doc.page_count)]
        for pno, text in names.items():
            labels[pno] = text.strip() or str(pno + 1)
            record = read_record(doc.doc, pno)
            if record.get("number"):              # a stored sheet number is shown instead of the label
                del record["number"]
                record["unnumbered"] = True
                write_record(doc.doc, pno, record)
        _write_labels(doc.doc, labels)
    return len(names)


def number_pages(doc, pnos, prefix: str = "", start: int = 1, digits: int = 0) -> int:
    """Label the pages in order: A-101, A-102… `digits` pads the number with zeros to that width."""
    return set_labels(doc, {p: f"{prefix}{str(start + k).zfill(digits)}" for k, p in enumerate(sorted(set(pnos)))})


def clear_labels(doc, pnos) -> int:
    return set_labels(doc, {p: "" for p in pnos})


def flatten(doc, pnos=None) -> dict:
    """Make the markups and form fields of the pages (all if None) part of the page. See flattening.flatten for what it returns."""
    return flattening.flatten(doc, pnos, widgets=True)


def stamp_place(bounds, width, height, column, row) -> fitz.Rect:
    """Where a stamp of this natural size goes on a page of `bounds`: column 0 to 2 from the left, row 0 to 2 from
    the top."""
    if column not in (0, 1, 2) or row not in (0, 1, 2):
        raise ValueError("Choose one of the nine places.")
    size = stamp_library.fit_stamp(bounds, width, height, (0, 0))       # as large as from a click
    across, down = (min(STAMP_MARGIN, side / 8) for side in (bounds.width, bounds.height))
    wide, high = bounds.width - 2 * across, bounds.height - 2 * down
    scale = min(1.0, wide / size.width, high / size.height)
    w, h = size.width * scale, size.height * scale
    x, y = across + (wide - w) * column / 2, down + (high - h) * row / 2
    return fitz.Rect(x, y, x + w, y + h)


def stamp_pages(doc, pnos, key, column, row) -> int:
    """Put the stamp `key` (see stamp_art.art) in the same place on every one of these pages. Returns how many."""
    pnos = sorted(set(pnos))
    made, text = stamp_art.art(key, doc, pnos[0])
    with made:
        size = made[0].rect.width, made[0].rect.height
        stamp_library.place_on_pages(doc, made, {p: stamp_place(doc._page(p).rect, *size, column, row) for p in pnos},
                                     content=text)
    return len(pnos)


def grayscale(doc, pnos=None, include_markups: bool = True) -> int:
    """Turn pages gray. Returns how many."""
    return doc.grayscale(pnos, include_markups)
