"""Banded printing adapted from mdouglass95/openrevu, commits 48506f6 and c023b0b.

`plan` decides where each page goes on the paper; the print dialog's preview and `print_document` both use it.
All positions are in points (1/72 inch) from the top left corner of the paper, so actual size is physically true
whatever the printer's margins are."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import pymupdf as fitz

from . import layers
from ._qt import QtCore, QtGui, QtPrintSupport

# Pixels for one page are rendered in horizontal bands of at most this many bytes (RGB), so a plotter
# sheet at full printer resolution never needs the whole page in memory at once.
BAND_BYTES = 32 * 2 ** 20
MAX_DPI = 600              # sharp on any printer; a finer printer scales these pixels up
CONTENT = ("markups", "document", "annotations")   # with markups, without them, or only markups and form fields
_m = fitz.mupdf


@dataclass
class Sheet:
    """One side of paper."""
    page: int
    landscape: bool
    zoom: float                  # 1.0 prints the page at its real size
    x: float                     # where the page's top left corner lands on the paper
    y: float
    area: fitz.Rect              # the part of the paper that can be printed
    paper: tuple                 # (width, height)
    clipped: bool = False        # part of the page does not print

    def region(self, page_rect: fitz.Rect) -> fitz.Rect:
        """The part of the page (in page points) that is on this sheet."""
        shown = (self.area - (self.x, self.y, self.x, self.y)) * fitz.Matrix(1 / self.zoom, 1 / self.zoom)
        return shown & page_rect


def paper_geometry(printer) -> dict:
    """{landscape: (paper size, printable rect)} for both orientations of the printer's paper."""
    out = {}
    for landscape in (False, True):
        layout = QtGui.QPageLayout(printer.pageLayout())
        layout.setOrientation(QtGui.QPageLayout.Landscape if landscape else QtGui.QPageLayout.Portrait)
        full = layout.fullRect(QtGui.QPageLayout.Point)
        m = layout.margins(QtGui.QPageLayout.Point)
        out[landscape] = ((full.width(), full.height()),
                          fitz.Rect(m.left(), m.top(), full.width() - m.right(), full.height() - m.bottom()))
    return out


def _place(page: int, size: fitz.Rect, landscape: bool, geometry, scale, tile, overlap) -> list[Sheet]:
    paper, area = geometry[landscape]
    fit = min(area.width / size.width, area.height / size.height)
    zoom = {"fit": fit, "shrink": min(1.0, fit), "actual": 1.0}.get(scale)
    if zoom is None:
        if not isinstance(scale, (int, float)) or not 1 <= scale <= 1000:
            raise ValueError("the print size must be between 1% and 1000%")
        zoom = scale / 100
    w, h = size.width * zoom, size.height * zoom
    over = w > area.width + .5 or h > area.height + .5
    if tile and over:
        step = area.width - overlap, area.height - overlap
        cols = max(1, math.ceil((w - overlap - .5) / step[0]))
        rows = max(1, math.ceil((h - overlap - .5) / step[1]))
        return [Sheet(page, landscape, zoom, area.x0 - c * step[0], area.y0 - r * step[1], area, paper)
                for r in range(rows) for c in range(cols)]

    def centre(length, sheet, lo, hi):
        # Centred on the paper, so a page the size of the paper lands exactly on it whatever the margins are.
        # A page that fits inside the printable area is moved into it.
        middle = (sheet - length) / 2
        return middle if length > hi - lo + .5 else min(max(middle, lo), hi - length)

    return [Sheet(page, landscape, zoom, centre(w, paper[0], area.x0, area.x1),
                  centre(h, paper[1], area.y0, area.y1), area, paper, over)]


def plan(doc, pages, geometry, *, scale="fit", auto_rotate=True, landscape=False, tile=False,
         overlap=18.0) -> list[Sheet]:
    """The sheets for `pages`. `scale` is "fit", "shrink" (only if too large), "actual" or a percentage.
    With auto_rotate each sheet is turned to suit its page; otherwise `landscape` applies to all of them."""
    sheets = []
    for i in pages:
        size = doc.doc[i].rect
        if not auto_rotate:
            ways = [landscape]
        else:
            ways = [size.width > size.height]
            if tile:
                ways.append(not ways[0])          # whichever takes fewer sheets
        sheets += min((_place(i, size, way, geometry, scale, tile, overlap) for way in ways), key=len)
    return sheets


def scale_notes(doc, sheets) -> list[str]:
    """What the user should know before printing: cut-off content, and drawings that will not be to scale."""
    notes = []
    cut = sorted({s.page + 1 for s in sheets if s.clipped})
    if cut:
        listed = ", ".join(map(str, cut[:8])) + ("…" if len(cut) > 8 else "")
        notes.append(f"Parts of page{'s' if len(cut) > 1 else ''} {listed} are outside the printable area and will be cut off.")
    scaled = {p for p, _rect, _scale in doc.viewports} | set(doc.page_scales)
    percents = sorted({round(s.zoom * 100) for s in sheets
                       if abs(s.zoom - 1) > .005 and (doc.default_scale_explicit or s.page in scaled)})
    if percents:
        shown = f"{percents[0]}%" if len(percents) == 1 else f"{percents[0]}% to {percents[-1]}%"
        notes.append(f"Printed at {shown}: do not scale from this print.")
    return notes


def parse_range(text: str, count: int) -> list[int]:
    """'1-3, 7, 10-' -> 0-based page numbers, in the order given, without repeats."""
    out: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        first, dash, last = (v.strip() for v in part.partition("-"))
        try:
            a = int(first) if first else 1 if dash and last else None
            b = int(last) if last else count if dash and first else a if not dash else None
        except ValueError:
            a = b = None
        if a is None or b is None:
            raise ValueError(f"{part!r} is not a page or a range such as 3-5")
        if not 1 <= a <= b <= count:
            raise ValueError(f"{part!r} is outside pages 1-{count}")
        out += range(a - 1, b)
    if not out:
        raise ValueError("type the pages to print, for example 1-3, 7, 10-")
    return list(dict.fromkeys(out))


def render(doc, pno: int, zoom: float, clip: fitz.Rect, content: str = "markups") -> fitz.Pixmap:
    """RGB pixels of `clip` (page points) at `zoom`, with the chosen content."""
    printed = layers.printed_page(doc, pno)                   # layers that print differently from the screen
    if content == "markups":
        if printed is not None:
            return printed.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, annots=True)
        return doc.render(pno, zoom, clip=clip, everything=True)     # hidden markups print
    if content not in CONTENT:
        raise ValueError(f"unknown print content {content!r}")
    page = printed if printed is not None else doc._page(pno)
    pix = fitz.Pixmap(fitz.csRGB, (clip * fitz.Matrix(zoom, zoom)).irect, False)
    pix.clear_with(255)
    device = _m.fz_new_draw_device(_m.FzMatrix(), pix.this)
    matrix, cookie = _m.FzMatrix(zoom, 0, 0, zoom, 0, 0), _m.FzCookie()
    first = _m.fz_run_page_contents if content == "document" else _m.fz_run_page_annots
    first(page.this, device, matrix, cookie)
    _m.fz_run_page_widgets(page.this, device, matrix, cookie)     # filled-in values print either way
    _m.fz_close_device(device)
    return pix


def _bands(region: fitz.Rect, zoom: float, limit: int | None = None) -> list[fitz.Rect]:
    """Split `region` into horizontal strips (in page points) whose pixmaps at `zoom` stay under BAND_BYTES."""
    width = math.ceil(region.width * zoom) + 1
    top, bottom = math.floor(region.y0 * zoom), math.ceil(region.y1 * zoom)
    rows = max(1, (limit or BAND_BYTES) // (3 * width))
    return [fitz.Rect(region.x0, y / zoom, region.x1, min(y + rows, bottom) / zoom) for y in range(top, bottom, rows)]


def chosen_pages(printer, page_count: int, current: int) -> list[int]:
    """The 0-based page numbers the user chose in the print dialog: all pages, a range, or the current page."""
    P = QtPrintSupport.QPrinter
    rng = printer.printRange()
    if rng == P.CurrentPage:
        return [current]
    if rng == P.PageRange and printer.fromPage() > 0:
        first, last = max(1, printer.fromPage()), min(page_count, printer.toPage() or page_count)
        return list(range(first - 1, last))
    return list(range(page_count))


class Printout:
    """One print job on `printer`, painted band by band: whoever renders the bands hands them to `draw` in order.
    The arguments are those of `print_document`; `band_bytes` makes the bands smaller."""

    def __init__(self, printer, doc, pages=None, *, scale="fit", content="markups", auto_rotate=True, tile=False,
                 overlap=18.0, band_bytes=None):
        P = QtPrintSupport.QPrinter
        geometry = paper_geometry(printer)
        self.printer, self.content = printer, content
        self.orientation, self.full_page = printer.pageLayout().orientation(), printer.fullPage()
        self.sheets = plan(doc, range(doc.page_count) if pages is None else pages, geometry, scale=scale,
                           auto_rotate=auto_rotate, landscape=self.orientation == QtGui.QPageLayout.Landscape,
                           tile=tile, overlap=overlap)
        if not self.sheets:
            raise ValueError("there are no pages to print")
        if not printer.supportsMultipleCopies() and printer.copyCount() > 1:     # PDF output, some drivers
            copies = printer.copyCount()
            self.sheets = (self.sheets * copies if printer.collateCopies()
                           else [s for s in self.sheets for _ in range(copies)])
        self.res = printer.resolution()
        self.dpi = min(self.res, MAX_DPI)
        self.unit = self.dpi / 72                                                # render pixels per paper point
        self.bands = []                          # (sheet index, page, zoom, part of the page)
        for k, s in enumerate(self.sheets):
            zoom = s.zoom * self.unit
            region = s.region(doc.doc[s.page].rect)
            limit = () if band_bytes is None else (band_bytes,)
            self.bands += [(k, s.page, zoom, band) for band in _bands(region, zoom, *limit)]
        self.gray = printer.colorMode() == P.GrayScale
        self.painter, self._sheet = None, -1

    def _turn(self, sheet):
        self.printer.setPageOrientation(QtGui.QPageLayout.Landscape if sheet.landscape
                                        else QtGui.QPageLayout.Portrait)

    def _restore(self):
        self.printer.setFullPage(self.full_page)
        self.printer.setPageOrientation(self.orientation)

    def start(self):
        self.printer.setFullPage(True)                                          # the origin is the paper's corner
        self._turn(self.sheets[0])
        self.painter = QtGui.QPainter(self.printer)
        if not self.painter.isActive():
            self._restore()
            raise RuntimeError('Could not start the printer.')

    def _go_to(self, k):
        """Start the sheets up to `k`."""
        while self._sheet < k:
            self._sheet += 1
            sheet = self.sheets[self._sheet]
            if self._sheet:
                self._turn(sheet)
                if not self.printer.newPage():
                    raise RuntimeError('Could not print the next page.')
            self.painter.resetTransform()
            self.painter.scale(self.res / self.dpi, self.res / self.dpi)
            a, unit = sheet.area, self.unit
            self.painter.setClipRect(QtCore.QRectF(a.x0 * unit, a.y0 * unit, a.width * unit, a.height * unit))

    def draw(self, index, samples, width, height, stride, x, y):
        """Paint band `index`: RGB pixels whose top left corner is at (x, y) of the page."""
        k = self.bands[index][0]
        self._go_to(k)
        sheet = self.sheets[k]
        img = QtGui.QImage(samples, width, height, stride, QtGui.QImage.Format_RGB888)
        if self.gray:
            img = img.convertToFormat(QtGui.QImage.Format_Grayscale8)
        self.painter.drawImage(round(sheet.x * self.unit) + x, round(sheet.y * self.unit) + y, img)

    def finish(self):
        """Everything has been drawn: send the job."""
        try:
            self._go_to(len(self.sheets) - 1)
        finally:
            self.painter.end()
            self._restore()

    def abort(self):
        self.printer.abort()
        self.painter.end()
        self._restore()


def print_document(printer, doc, progress: Callable[[int, int], bool] | None = None, pages=None, *,
                   scale="fit", content="markups", auto_rotate=True, tile=False, overlap=18.0) -> bool:
    """Draw the `pages` of `doc` (0-based page numbers; default: every page) onto `printer`, at the printer's
    resolution. See `plan` for `scale`, `auto_rotate` and `tile`, and CONTENT for `content`. Colour or gray,
    copies, duplex and paper come from the printer.

    `progress(done, total)` is called before the first band and after each one; it returns False to cancel.
    Returns False if cancelled (the print job is aborted), True otherwise."""
    job = Printout(printer, doc, pages, scale=scale, content=content, auto_rotate=auto_rotate, tile=tile,
                   overlap=overlap)
    job.start()
    total = len(job.bands)
    try:
        if progress and not progress(0, total):
            job.abort()
            return False
        for i, (_sheet, page, zoom, band) in enumerate(job.bands):
            pix = render(doc, page, zoom, band, content)
            # samples_mv shares the pixmap's memory, so the band is not copied
            job.draw(i, pix.samples_mv, pix.width, pix.height, pix.stride, pix.x, pix.y)
            if progress and not progress(i + 1, total):
                job.abort()
                return False
        job.finish()
        return True
    except Exception:
        if job.painter.isActive():
            job.abort()
        raise
