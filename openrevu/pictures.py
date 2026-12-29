"""Picture markups: paste, crop and restore, replace. Qt-free.

A picture is a Stamp annotation whose appearance draws one image in a unit square. Cropping narrows the box of
that drawing, so nothing is thrown away and the crop can be undone at any time."""
from __future__ import annotations

import pymupdf as fitz

from . import turn
from ._util import undo_step

SUBJECT = "Picture"
MAX_PIXELS = 50_000_000
_TURNS = {0: (1, 0, 0, 1, 0, 0), 90: (0, 1, -1, 0, 1, 0), 180: (-1, 0, 0, -1, 1, 1), 270: (0, -1, 1, 0, 0, 1)}


def _form(doc, xref):
    """The appearance of an annotation, if it is a form that draws one picture."""
    t, v = doc.xref_get_key(xref, "AP/N")
    if t != "xref":
        return None
    form = int(v.split()[0])
    return form if doc.xref_get_key(form, "Resources/XObject/I")[0] == "xref" else None


_KEPT = ("BBox", "Matrix", "Resources/XObject/I")


def hold(annot):
    """MuPDF draws a changed stamp anew, which would lose the crop and the turn of a picture. put_back restores them."""
    if annot.type[0] != fitz.PDF_ANNOT_STAMP:
        return None
    doc = annot.parent.parent
    form = _form(doc, annot.xref)
    return form and [(k, v) for k in _KEPT for t, v in [doc.xref_get_key(form, k)] if t != "null"]


def put_back(annot, held):
    if held:
        doc = annot.parent.parent
        form = _form(doc, annot.xref)
        for key, value in held if form else ():
            doc.xref_set_key(form, key, value)


def upright(doc, xref, rotation):
    """Turn the appearance so that the picture reads upright on a turned page."""
    form = _form(doc, xref)
    if form and rotation % 360:
        doc.xref_set_key(form, "Matrix", "[%d %d %d %d %d %d]" % _TURNS[rotation % 360])


def is_picture(m) -> bool:
    return (m.kind == "Stamp" and m.subject not in ("Stamp", "Signature") and _form(m.d.doc, m.xref) is not None
            and m.d.doc.xref_get_key(m.xref, "OR_Count")[0] == "null")       # a count mark that shows a picture


def _box(doc, form, key, default):
    t, v = doc.xref_get_key(form, key)
    return [float(x) for x in v.strip("[]").split()] if t == "array" else list(default)


def is_cropped(m) -> bool:
    form = _form(m.d.doc, m.xref)
    return bool(form) and _box(m.d.doc, form, "BBox", (0, 0, 1, 1)) != [0, 0, 1, 1]


def _shown(doc, form):
    """(matrix, the part drawn, the same part after the matrix)"""
    matrix = fitz.Matrix(*_box(doc, form, "Matrix", (1, 0, 0, 1, 0, 0)))
    box = fitz.Rect(_box(doc, form, "BBox", (0, 0, 1, 1)))
    return matrix, box, (box * matrix).normalize()


def _editable(m):
    if not is_picture(m):
        raise ValueError("this is not a picture markup")
    m.check_unlocked()
    return _form(m.d.doc, m.xref)


def _set_box(doc, form, box):
    doc.xref_set_key(form, "BBox", "[%s]" % " ".join(f"{v:.8f}" for v in box))


def _place(m, rect):
    """Give the markup the rectangle `rect` (unrotated page coordinates)."""
    a = m.annot
    a.set_rect(rect)
    a.update()


def crop(m, left=0.0, top=0.0, right=0.0, bottom=0.0):
    """Cut these shares (0 to 1) off the sides of the picture as it is seen. One undo step."""
    form = _editable(m)
    if min(left, top, right, bottom) < 0 or left + right > 0.99 or top + bottom > 0.99:
        raise ValueError("the crop must leave part of the picture")
    if not (left or top or right or bottom):
        return
    d = m.d
    with undo_step(d, label="Crop picture"), turn.upright(m):       # a turned picture is cut along its own sides
        seen = m.rect
        keep = fitz.Rect(seen.x0 + left * seen.width, seen.y0 + top * seen.height,
                         seen.x1 - right * seen.width, seen.y1 - bottom * seen.height)
        old, new = m.annot.rect, d._ru(m.page_no, keep)
        matrix, _, shown = _shown(d.doc, form)
        fx0, fx1 = (new.x0 - old.x0) / old.width, (new.x1 - old.x0) / old.width
        fy0, fy1 = (old.y1 - new.y1) / old.height, (old.y1 - new.y0) / old.height     # the drawing's y goes up
        part = fitz.Rect(shown.x0 + fx0 * shown.width, shown.y0 + fy0 * shown.height,
                         shown.x0 + fx1 * shown.width, shown.y0 + fy1 * shown.height)
        _set_box(d.doc, form, (part * ~matrix).normalize())
        _place(m, new)


def restore(m):
    """Show the whole picture again, at the size it has now. One undo step."""
    form = _editable(m)
    d = m.d
    if _box(d.doc, form, "BBox", (0, 0, 1, 1)) == [0, 0, 1, 1]:
        raise ValueError("this picture is not cropped")
    with undo_step(d, label="Restore picture"), turn.upright(m):
        old = m.annot.rect
        matrix, box, shown = _shown(d.doc, form)
        whole = (fitz.Rect(0, 0, 1, 1) * matrix).normalize()
        sx, sy = old.width / shown.width, old.height / shown.height
        x0, y1 = old.x0 - (shown.x0 - whole.x0) * sx, old.y1 + (shown.y0 - whole.y0) * sy
        _set_box(d.doc, form, (0, 0, 1, 1))
        _place(m, fitz.Rect(x0, y1 - whole.height * sy, x0 + whole.width * sx, y1))


def _pixmap(data):
    try:
        pix = fitz.Pixmap(data)
    except Exception:                       # the image libraries raise many types for a bad file
        raise ValueError("that file cannot be read as a picture") from None
    if pix.width * pix.height > MAX_PIXELS:
        raise ValueError(f"the picture has more than {MAX_PIXELS // 1_000_000} million pixels")
    return pix


def replace(m, data):
    """Put another picture (file bytes) in this markup, keeping its place and width. One undo step."""
    form = _editable(m)
    d = m.d
    pix = _pixmap(data)
    with undo_step(d, label="Replace picture"), turn.upright(m):
        seen = m.rect
        height = seen.width * pix.height / pix.width
        rect = fitz.Rect(seen.x0, seen.y0, seen.x1, seen.y0 + height)
        page = d._page(m.page_no)
        spare = page.add_stamp_annot(page.rect, stamp=pix)        # builds the image object
        image = d.doc.xref_get_key(_form(d.doc, spare.xref), "Resources/XObject/I")[1]
        page.delete_annot(spare)
        d.doc.xref_set_key(form, "Resources/XObject/I", image)
        _set_box(d.doc, form, (0, 0, 1, 1))
        _place(m, d._ru(m.page_no, rect))


def add(d, pno, data, rect) -> int:
    """A picture (file bytes) filling `rect` (visual coordinates). One undo step. Returns its object number."""
    pix = _pixmap(data)
    with undo_step(d, label="Paste picture"):
        d._check([pno])
        page = d._page(pno)
        a = page.add_stamp_annot(d._ru(pno, rect), stamp=pix)
        a.set_rect(d._ru(pno, rect))                    # MuPDF sized it for an unturned page
        stamp = fitz.get_pdf_now()
        a.set_info(title=d.author, subject=SUBJECT, creationDate=stamp, modDate=stamp)
        d.doc.xref_set_key(a.xref, "Contents", "null")          # not MuPDF's "Image Stamp"
        a.update()
        upright(d.doc, a.xref, page.rotation)
        xref = a.xref
    return xref


def fit(page_rect, width, height, point=None) -> fitz.Rect:
    """Where a picture of this size (points) goes: its top left at `point` or centred, shrunk to fit the page."""
    scale = min(1, page_rect.width * 0.9 / width, page_rect.height * 0.9 / height)
    w, h = width * scale, height * scale
    x, y = point or ((page_rect.width - w) / 2, (page_rect.height - h) / 2)
    x, y = max(0, min(x, page_rect.width - w)), max(0, min(y, page_rect.height - h))
    return fitz.Rect(x, y, x + w, y + h)
