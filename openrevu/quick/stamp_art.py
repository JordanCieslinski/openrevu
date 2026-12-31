"""The stamps of the Stamp tool: what is in the person's folder, the built-in ones, and their pictures. No Qt: the
pictures are made in a process of their own, so a huge or damaged file cannot hold up or take down the window."""
from __future__ import annotations

import os

import numpy as np
import pymupdf as fitz

from openrevu import stamp_library as library

from . import stamp_fields

PICTURE = 240            # pixels on the long side of a preview
MOST = 300               # files listed
LOOK = 1600              # pixels on the long side of the page searched for the stamp
PAPER = 245              # as light as this, or lighter, is paper
GREEN, BLUE, ORANGE, RED = (0.0, 0.45, 0.2), (0.05, 0.3, 0.7), (0.8, 0.4, 0.0), (0.8, 0.05, 0.05)


def _text(name, colour, *lines):
    return library.Stamp(name, "text", lines, color=colour, border_color=colour, border="rounded")


BUILT_IN = {s.name: s for s in (
    _text("Approved", GREEN, "APPROVED"), _text("Reviewed", BLUE, "REVIEWED"),
    _text("Revise and Resubmit", ORANGE, "REVISE AND RESUBMIT"), _text("Void", RED, "VOID"),
    _text("Received", BLUE, "RECEIVED", "{date}"))}


def listing(folder):
    """[(heading, [paths])]: the stamp files of `folder` ("" as heading), then of each folder inside it."""
    def entries(where):
        try:
            with os.scandir(where) as found:
                return sorted((e for e in found if not e.name.startswith((".", "~$"))), key=lambda e: e.name.casefold())
        except OSError:
            return []

    def files(found):
        return [e.path for e in found
                if os.path.splitext(e.name)[1].lower() in library.TYPES and e.is_file()]

    top = entries(folder)
    # the classic application's library keeps its copies of the artwork here, under made-up names
    hidden = {"assets"} if any(e.name == "stamps.json" for e in top) else set()
    groups = [("", files(top))]
    groups += [(e.name, files(entries(e.path))) for e in top if e.is_dir() and e.name not in hidden]
    left, out = MOST, []
    for heading, paths in groups:
        if paths and left > 0:
            out.append((heading, paths[:left]))
            left -= len(paths)
    return out


def load_art(path, doc=None) -> fitz.Document:
    """The file as a one page PDF, its date, time and name filled in. ValueError if it cannot be a stamp."""
    ext = library.TYPES.get(os.path.splitext(path)[1].lower())
    if not ext:
        raise ValueError("Choose a PNG, JPG, SVG or PDF file.")
    try:
        data = library._read_capped(path)
    except OSError:
        raise ValueError("The file cannot be read.") from None
    if ext == "pdf":
        data = library._flat_page(stamp_fields.fill(data, doc), 0)              # its first page, as it looks
    made = library._art_from_data(data, ext)
    return _trimmed(made) if ext == "pdf" else made


def _trimmed(made) -> fitz.Document:
    """The page cut down to what is drawn on it: Bluebeam keeps a stamp in the corner of a whole sheet of paper."""
    page = made[0]
    size = page.rect
    zoom = LOOK / max(size.width, size.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False)
    ink = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width] < PAPER
    across, down = np.flatnonzero(ink.any(axis=0)), np.flatnonzero(ink.any(axis=1))
    if not len(across):
        return made                                     # nothing but white: leave it as it is
    # one pixel to spare, so that no edge is shaved
    box = fitz.Rect(across[0] - 1, down[0] - 1, across[-1] + 2, down[-1] + 2) / zoom & size
    if box.width < 1 or box.height < 1 or (box.width > size.width * .98 and box.height > size.height * .98):
        return made
    out = fitz.open()
    out.new_page(width=box.width, height=box.height).show_pdf_page(
        fitz.Rect(0, 0, box.width, box.height), made, 0, clip=box)
    made.close()
    return out


def art(key, doc=None, pno=0):
    """(one page PDF, text of the annotation) for a key: "builtin:Name" or "file:path"."""
    kind, _, rest = key.partition(":")
    if kind == "builtin":
        return library._text_art(BUILT_IN[rest], doc, pno)
    return load_art(rest, doc), os.path.splitext(os.path.basename(rest))[0]


def picture(key):
    """(PNG bytes, natural width, natural height) in points."""
    made, _ = art(key)
    with made:
        size = made[0].rect
        zoom = PICTURE / max(size.width, size.height)
        png = made[0].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True).tobytes("png")
        return png, size.width, size.height


def pictures(connection, keys):
    """The helper process: for every key, (key, picture or None, why not)."""
    try:
        for key in keys:
            try:
                connection.send((key, picture(key), ""))
            except (ValueError, RuntimeError, OSError, MemoryError, OverflowError) as error:
                connection.send((key, None, str(error)))
    except (BrokenPipeError, EOFError, KeyboardInterrupt):
        pass
