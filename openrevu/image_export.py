"""Export pages as PNG, JPEG or TIFF. One page is in memory at a time, and its size is limited."""
from __future__ import annotations

import math
import os
import tempfile

import pymupdf as fitz

from ._util import replace_file

FORMATS = {"png": "PNG (*.png)", "jpg": "JPEG (*.jpg)", "tif": "TIFF (*.tif)"}
MAX_PIXELS = 120_000_000                # about 360 MB while one page is drawn
MIN_DPI, MAX_DPI = 36, 1200


def pixels(page_rect, dpi) -> tuple[int, int]:
    return math.ceil(page_rect.width * dpi / 72), math.ceil(page_rect.height * dpi / 72)


def best_dpi(page_rect) -> int:
    """The highest dpi at which this page stays within the limit."""
    dpi = min(MAX_DPI, int(72 * math.sqrt(MAX_PIXELS / (page_rect.width * page_rect.height))))
    while dpi > 1 and math.prod(pixels(page_rect, dpi)) > MAX_PIXELS:
        dpi -= 1
    return dpi


def check(d, pages, dpi):
    """Raise before anything is written if a page would be too large."""
    d._check(pages)
    if not MIN_DPI <= dpi <= MAX_DPI:
        raise ValueError(f"choose between {MIN_DPI} and {MAX_DPI} dpi")
    for p in pages:
        rect = d.doc[p].rect
        w, h = pixels(rect, dpi)
        if w * h > MAX_PIXELS:
            raise ValueError(f"page {p + 1} at {dpi} dpi would be {w} x {h} pixels, more than the limit of "
                             f"{MAX_PIXELS // 1_000_000} million. Use {best_dpi(rect)} dpi or less.")


def names(path, pages, count) -> list[str]:
    """The files that would be written: `path` for one page, else path-p001.ext and so on."""
    stem, ext = os.path.splitext(path)
    if len(pages) == 1:
        return [path]
    width = max(3, len(str(count)))
    return [f"{stem}-p{p + 1:0{width}d}{ext}" for p in pages]


def _write(pix, path, kind, dpi):
    pix.set_dpi(dpi, dpi)
    if kind == "png":
        pix.save(path, output="png")
    elif kind == "jpg":
        pix.save(path, output="jpg", jpg_quality=90)
    else:                               # MuPDF writes no TIFF; Qt does
        from PyQt5 import QtGui
        image = QtGui.QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
        image.setDotsPerMeterX(round(dpi / 0.0254))
        image.setDotsPerMeterY(round(dpi / 0.0254))
        writer = QtGui.QImageWriter(path, b"tiff")
        writer.setCompression(1)                                    # LZW, lossless
        if not writer.write(image):
            raise OSError(f"TIFF could not be written: {writer.errorString()}")


def export(d, pages, path, dpi=150, kind=None, progress=None) -> list[str]:
    """Write `pages` as pictures with markups. Returns the files. `progress(done, total)` returning False stops."""
    kind = (kind or os.path.splitext(path)[1].lstrip(".")).lower()
    kind = {"jpeg": "jpg", "tiff": "tif"}.get(kind, kind)
    if kind not in FORMATS:
        raise ValueError("choose PNG, JPEG or TIFF")
    pages = list(pages)
    check(d, pages, dpi)
    done = []
    for i, (p, target) in enumerate(zip(pages, names(path, pages, d.page_count))):
        if progress and progress(i, len(pages)) is False:
            break
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(target)), prefix=".openrevu-", suffix="." + kind)
        os.close(fd)
        try:
            _write(d._page(p).get_pixmap(dpi=dpi, annots=True, alpha=False, colorspace=fitz.csRGB), tmp, kind, dpi)
            replace_file(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        done.append(target)
    return done
