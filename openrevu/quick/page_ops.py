"""What can be done to whole pages, without a window: for the interface, and for tools that drive it. No Qt.

Every function that changes the document is one undo step. Page numbers count from 0; `after=-1` means at the start.
On the document an open window shows, call them through `Backend.edit_pages` so that the screen follows.
"""
from __future__ import annotations

import os

import pymupdf as fitz

from openrevu import flattening, page_clip
from openrevu._util import undo_step
from openrevu.core import Document
from openrevu.sheets import read_record, write_record

from . import images

KEEP_ONE = "A PDF must keep at least one page."
PAGE_SIZES = (("Letter  8.5 × 11 in", 612, 792), ("Tabloid  11 × 17 in", 792, 1224),   # portrait, in points
              ("Arch C  18 × 24 in", 1296, 1728), ("Arch D  24 × 36 in", 1728, 2592),
              ("Arch E1  30 × 42 in", 2160, 3024), ("A4  210 × 297 mm", 595, 842),
              ("A3  297 × 420 mm", 842, 1191), ("A1  594 × 841 mm", 1684, 2384))
SMALLEST, LARGEST = 3.0, 14400.0       # the sides a PDF page can have, in points


def _kept(doc, pnos) -> list[int]:
    pnos = sorted(set(pnos))
    if len(pnos) >= doc.page_count:
        raise ValueError(KEEP_ONE)
    return pnos


def markup_count(doc, pnos) -> int:
    return page_clip.markup_count(doc, pnos)


def delete_pages(doc, pnos) -> None:
    page_clip.delete(doc, _kept(doc, pnos))


def copy_pages(doc, pnos) -> int:
    """Put the pages on the page clipboard, which all documents share. Returns how many."""
    return page_clip.copy(doc, pnos).count


def cut_pages(doc, pnos) -> int:
    return page_clip.cut(doc, _kept(doc, pnos)).count


def paste_pages(doc, after: int) -> list[int]:
    """Insert the copied pages after page `after`. Returns their numbers."""
    return page_clip.paste(doc, after + 1)


def insert_blank(doc, after: int, width: float, height: float) -> list[int]:
    """A blank page of `width` x `height` points, as it is seen."""
    if not (SMALLEST <= width <= LARGEST and SMALLEST <= height <= LARGEST):
        raise ValueError("A page can be from 0.05 to 200 inches on each side.")
    return page_clip.insert_blank(doc, after + 1, width=width, height=height)


def load_source(path, password=None) -> page_clip.PageClip:
    """Every page of a PDF or a picture, ready to be inserted. Raises PasswordRequired for a protected file
    without the right password."""
    if images.is_image(path):
        data = images.to_pdf(path)
        with fitz.open("pdf", data) as pdf:
            return page_clip.PageClip(data, len(pdf))
    source = Document(os.fspath(path), password)
    try:
        if not source.page_count:
            raise ValueError("the file has no pages")
        return page_clip._build(source, list(range(source.page_count)))
    finally:
        source.doc.close()


def insert_sources(doc, after: int, sources) -> list[int]:
    """Insert what `load_source` returned, one after another, as one undo step. Returns the new page numbers."""
    at = after + 1
    with undo_step(doc, label="Insert Pages"):
        for source in sources:
            page_clip.paste(doc, at, source)
            at += source.count
    return list(range(after + 1, at))


def set_labels(doc, names: dict) -> None:
    """Give pages the labels of `names` ({page: text}); an empty text gives a page its number again."""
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
        page_clip._set_labels(doc.doc, labels)


def number_pages(doc, pnos, prefix: str = "", start: int = 1, digits: int = 0) -> None:
    """Label the pages in order: A-101, A-102… `digits` pads the number with zeros to that width."""
    set_labels(doc, {p: f"{prefix}{str(start + k).zfill(digits)}" for k, p in enumerate(sorted(set(pnos)))})


def clear_labels(doc, pnos) -> None:
    set_labels(doc, {p: "" for p in pnos})


def flatten(doc, pnos=None) -> dict:
    """Make the markups of the pages (all if None) part of the page. See flattening.flatten for what it returns."""
    return flattening.flatten(doc, pnos)


def grayscale(doc, pnos=None, include_markups: bool = True) -> int:
    """Turn pages gray. Returns how many."""
    return doc.grayscale(pnos, include_markups)
