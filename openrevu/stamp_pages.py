"""Put one stamp on many pages: a corner, the centre, or where it sits on another page. Qt-free."""
from __future__ import annotations

import pymupdf as fitz

from ._util import undo_step

POSITIONS = {"tl": "Top left", "tr": "Top right", "bl": "Bottom left", "br": "Bottom right", "center": "Centre",
             "same": "As the selected stamp on this page"}
TEXT_SIZE = (160.0, 48.0)          # the size a built-in text stamp gets from a click


def art_size(doc, pno, name=None, library=None):
    """(width, height) a stamp has when placed with a click."""
    if name is None:
        return TEXT_SIZE
    from .stamp_library import NATURAL_SIDE
    art, _ = library._art(library.get(name), doc, pno)
    with art:
        w, h = art[0].rect.width, art[0].rect.height
    side = max(w, h)
    scale = max(NATURAL_SIDE[0], min(side, NATURAL_SIDE[1])) / side
    return w * scale, h * scale


def place_rect(bounds, size, position, margin=36, source=None):
    """Where the stamp goes on a page of `bounds` (visual). `source` is (rect, page rect) for "same": each side
    keeps its distance to the nearer edge of the page."""
    w, h = size
    if position == "same":
        rect, page = source
        fit = min(1.0, bounds.width / w, bounds.height / h)
        w, h = w * fit, h * fit
        x = rect.x0 if rect.x0 + rect.x1 < page.width else bounds.width - (page.width - rect.x1) - w
        y = rect.y0 if rect.y0 + rect.y1 < page.height else bounds.height - (page.height - rect.y1) - h
    else:
        margin = max(0.0, min(margin, bounds.width / 4, bounds.height / 4))
        fit = min(1.0, (bounds.width - 2 * margin) / w, (bounds.height - 2 * margin) / h)
        w, h = w * fit, h * fit
        x = (bounds.width - w) / 2 if position == "center" else bounds.width - margin - w if "r" in position else margin
        y = (bounds.height - h) / 2 if position == "center" else bounds.height - margin - h if "b" in position else margin
    x = max(0.0, min(x, bounds.width - w))
    y = max(0.0, min(y, bounds.height - h))
    return fitz.Rect(x, y, x + w, y + h)


def stamp_pages(doc, pages, *, name=None, library=None, text=None, color=(0, 0.5, 0), position="br", margin=36,
                width=None, source=None):
    """Stamp `pages` with the library stamp `name`, or with a text stamp. `width` in points (None: the usual
    size). `source` is (page number, visual rect) for "same"; that page is skipped. One undo step.
    Returns the number of pages stamped."""
    if position not in POSITIONS:
        raise ValueError(f"unknown position {position!r}")
    if (name is None) == (not text):
        raise ValueError("choose a stamp")
    pages = list(dict.fromkeys(pages))
    doc._check(pages)
    if position == "same":
        if source is None:
            raise ValueError("select a stamp on this page first")
        at, rect = source
        pages = [p for p in pages if p != at]
        source = fitz.Rect(rect), fitz.Rect(doc._page(at).rect)
    if not pages:
        raise ValueError("no other pages to stamp")
    with undo_step(doc):
        for p in pages:
            w, h = art_size(doc, p, name, library)        # fields such as {page} change the shape
            if position == "same":
                fit = min(source[0].width / w, source[0].height / h)
                w, h = w * fit, h * fit
            elif width:
                w, h = width, h * width / w
            where = place_rect(doc._page(p).rect, (w, h), position, margin, source)
            if name is None:
                doc.add_stamp(p, where, text, color)
            else:
                library.place(doc, name, p, where)
    return len(pages)
