"""Draw the markups of the live document over page pictures from the render process.

The annotations are recorded in a MuPDF display list and drawn onto the page pixels, so blend modes and
transparency come out exactly as Document.render draws them.
"""
from __future__ import annotations

import pymupdf as fitz
from pymupdf import mupdf

from openrevu.markup_meta import page_annots



def _annot_list(page, wanted=None):
    """A display list of the annotations and form fields of a page: all of them, or those `wanted(xref)`."""
    bound = page.rect
    dl = mupdf.FzDisplayList(mupdf.FzRect(bound.x0, bound.y0, bound.x1, bound.y1))
    device = mupdf.fz_new_list_device(dl)
    pdf = fitz._as_pdf_page(page.this)
    if wanted is None:                        # much faster than asking for each one from Python
        mupdf.pdf_run_page_annots(pdf, device, mupdf.FzMatrix(), mupdf.FzCookie())
        mupdf.pdf_run_page_widgets(pdf, device, mupdf.FzMatrix(), mupdf.FzCookie())
    else:
        for annot in page_annots(page):
            if wanted(annot.xref):
                mupdf.pdf_run_annot(annot.this, device, mupdf.FzMatrix(), mupdf.FzCookie())
        for widget in page.widgets() or ():
            if wanted(widget.xref):
                mupdf.pdf_run_annot(widget._annot.this, device, mupdf.FzMatrix(), mupdf.FzCookie())
    mupdf.fz_close_device(device)
    return dl


def blank(area, value: int, alpha=False):
    """A device-RGB pixmap over the pixel rectangle `area`, every byte `value`.

    Made from bytes on purpose: PyMuPDF's other constructor gives a colour space MuPDF converts into, which
    shifts every colour by a few levels against Page.get_pixmap."""
    n = 4 if alpha else 3
    pix = fitz.Pixmap(fitz.csRGB, area.width, area.height, bytes([value]) * (area.width * area.height * n), alpha)
    pix.set_origin(area.x0, area.y0)
    return pix


def draw(pix, dl, scale):
    """Run a MuPDF display list over the pixels of `pix`, which covers its own rectangle of the scaled page."""
    device = mupdf.fz_new_draw_device(mupdf.FzMatrix(), pix.this)
    mupdf.fz_run_display_list(dl, device, mupdf.FzMatrix(scale, 0, 0, scale, 0, 0),
                              mupdf.FzRect(mupdf.FzRect.Fixed_INFINITE), mupdf.FzCookie())
    mupdf.fz_close_device(device)


class Layer:
    """The markups of each page of one Document, cached until the document changes."""

    def __init__(self, document):
        self.document = document
        self.excluded: dict = {}              # page -> xrefs left out (while they are dragged)
        self._cache: dict = {}

    def _list(self, pno):
        d = self.document
        out = self.excluded.get(pno, frozenset())
        stamp = d.generation, d.revision, out
        cached = self._cache.get(pno)
        if not cached or cached[0] != stamp:
            page = d._page(pno)
            empty = page.first_annot is None and page.first_widget is None
            dl = None if empty else _annot_list(page, (lambda x: x not in out) if out else None)
            cached = self._cache[pno] = stamp, dl
        return cached[1]

    def clear(self):
        self._cache.clear()

    def compose(self, pno, rgb: bytes, width, height, x, y, scale):
        """The page picture with its markups: `rgb` covers device pixels (x, y, width, height) at `scale`."""
        dl = self._list(pno)
        if dl is None:
            return rgb
        pix = fitz.Pixmap(fitz.csRGB, width, height, rgb, False)
        pix.set_origin(x, y)
        draw(pix, dl, scale)
        return pix.samples

    def floating(self, pno, xrefs, scale, max_pixels=4_000_000):
        """Only the given markups on a clear background, for dragging: (RGBA premultiplied, width, height,
        rectangle in visual coordinates) or None."""
        page = self.document._page(pno)
        areas = [a.rect * page.rotation_matrix for a in page_annots(page) if a.xref in xrefs]
        if not areas:
            return None
        rect = fitz.Rect(areas[0])
        for a in areas[1:]:
            rect |= a
        rect = (rect + (-2, -2, 2, 2)) & page.rect
        if rect.is_empty:
            return None
        size = rect.width * rect.height * scale * scale
        if size > max_pixels:
            scale *= (max_pixels / size) ** .5
        clip = (rect * fitz.Matrix(scale, scale)).irect
        pix = blank(clip, 0, alpha=True)
        draw(pix, _annot_list(page, xrefs.__contains__), scale)
        return pix.samples, pix.width, pix.height, fitz.Rect(clip) / scale
