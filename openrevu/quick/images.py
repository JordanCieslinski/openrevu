"""Pictures opened as documents: every picture, or every page of a TIFF, becomes one PDF page.

MuPDF reads PNG, JPEG, BMP, GIF and TIFF itself: it turns photos the way their EXIF data says and keeps the
bytes of a JPEG as they are. Anything else goes through Qt first, when Qt has a reader for it (WebP everywhere,
HEIC on macOS). Nothing here ever writes to the picture.
"""
from __future__ import annotations

from pathlib import Path

import pymupdf as fitz

MUPDF = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff")
THROUGH_QT = (".webp", ".heic", ".heif")
SUFFIXES = MUPDF + THROUGH_QT
NO_DPI = 96.5            # up to this, the resolution in a file says nothing: phones write 72, screens 96
UNSET_SCALE = 72 / 96    # then a pixel is a screen pixel,
UNSET_LONG = 792.0       # but no page is longer than 11 inches
LARGEST = 14400.0        # the largest page a PDF can hold


def is_image(path) -> bool:
    return Path(path).suffix.lower() in SUFFIXES


def page_size(width, height, dpi):
    """Points for a picture of width x height pixels."""
    if dpi > NO_DPI:
        scale, longest = 72 / dpi, LARGEST
    else:
        scale, longest = UNSET_SCALE, UNSET_LONG
    scale = min(scale, longest / max(width, height))
    return max(width * scale, 3.0), max(height * scale, 3.0)


def _through_qt(path) -> bytes:
    """The picture as PNG bytes, by way of Qt."""
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QImageReader

    kind = Path(path).suffix[1:].upper()
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.width() * size.height() * 4 > QImageReader.allocationLimit() << 20 > 0:
        raise ValueError(f"the {kind} picture is too large to read. Save it as JPEG or PNG first")
    image = reader.read()
    if image.isNull():
        raise ValueError(f"this computer cannot read {kind} pictures. Save it as JPEG or PNG first")
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError(f"the {kind} picture could not be converted")
    return bytes(data)


def to_pdf(path) -> bytes:
    """The picture file as the bytes of a PDF."""
    suffix = Path(path).suffix.lower()
    if suffix in THROUGH_QT:
        data, filetype = _through_qt(path), "png"
    else:
        data, filetype = Path(path).read_bytes(), suffix[1:]
    with fitz.open(stream=data, filetype=filetype) as picture:
        pages = picture.page_count if suffix in (".tif", ".tiff") else min(picture.page_count, 1)
        if not pages:
            raise ValueError("there is no picture in the file")
        with fitz.open("pdf", picture.convert_to_pdf(0, pages - 1)) as source, fitz.open() as out:
            for pno in range(source.page_count):
                rect = source[pno].rect
                pixels = max((max(image[2], image[3]) for image in source[pno].get_images()), default=0)
                if not pixels:                                  # a PDF or the like under a picture's name
                    raise ValueError("the file is not a picture")
                long_side = max(rect.width, rect.height)
                dpi = pixels * 72 / long_side
                width, height = page_size(rect.width / long_side * pixels, rect.height / long_side * pixels, dpi)
                page = out.new_page(width=width, height=height)
                page.show_pdf_page(page.rect, source, pno)
            return out.tobytes(garbage=3, deflate=True)
