"""A stamp or picture as a count symbol. Qt-free.

Each mark is a small Stamp annotation. The drawing is stored once: the marks of one page rotation share one wrapper
form (stamp_library), and the wrappers share the artwork. The catalogue lists them under OR_CountArt, so a later
mark, a paste or a legend finds the drawing that is already in the file.
"""
from __future__ import annotations

import base64
import hashlib
import re

import pymupdf as fitz

from . import stamp_library
from .core import _xget

KEY, MARK = "OR_CountArt", "OR_Art"
MAX_ART_BYTES = 8 * 1024 * 1024


def make(art: fitz.Document, opacity=1.0) -> dict:
    """What add_count takes: {"art": base64 of a one-page PDF, "id": digest of how it looks, "opacity"}."""
    page = art[0]
    zoom = 96 / max(page.rect.width, page.rect.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True)
    digest = hashlib.sha256(f"{pix.width} {pix.height} {opacity:g} ".encode() + pix.samples).hexdigest()[:20]
    data = art.tobytes(garbage=3, deflate=True)
    if len(data) > MAX_ART_BYTES:
        raise ValueError("this artwork is too large for a count symbol")
    return {"art": base64.b64encode(data).decode(), "id": digest, "opacity": opacity}


def from_library(library, name, doc, pno) -> dict:
    stamp = library.get(name)
    art, _ = library._art(stamp, doc, pno)
    with art:
        return make(art, stamp.opacity)


def _open(data) -> fitz.Document:
    try:
        art = fitz.open("pdf", base64.b64decode(data["art"], validate=True))
        if art.needs_pass or not art.page_count or art[0].rect.is_empty:
            raise ValueError
    except Exception as e:
        raise ValueError("the count symbol has no artwork") from e
    return art


def _ref(pdf, xref, key):
    kind, value = pdf.xref_get_key(xref, key)
    return int(value.split()[0]) if kind == "xref" else None


def _size(pdf, wrapper):
    return tuple(float(v) for v in pdf.xref_get_key(wrapper, "BBox")[1].strip("[]").split()[2:4])


def stored(pdf) -> dict:
    """{(id, page rotation): wrapper xref} of the drawings in the file."""
    cat = pdf.pdf_catalog()
    kind, value = pdf.xref_get_key(cat, KEY)
    if kind == "xref":
        cat, path = int(value.split()[0]), ""
        names = pdf.xref_get_keys(cat)
    elif kind == "dict":
        names, path = re.findall(r"/(d[0-9a-f]+r\d+)\b", value), KEY + "/"
    else:
        return {}
    out = {}
    for name in names:
        xref = _ref(pdf, cat, path + name)
        ident, _, rotation = name[1:].partition("r")
        if xref and name.startswith("d") and rotation.isdigit() and _ref(pdf, xref, "Resources/XObject/Art"):
            out[ident, int(rotation)] = xref
    return out


def _wrapper(doc, pno, data):
    """The shared wrapper form for this drawing on this page, made if the file does not hold it yet."""
    pdf, page = doc.doc, doc._page(pno)
    rotation = page.rotation % 360
    ident = str(data.get("id", ""))
    if not ident or any(c not in "0123456789abcdef" for c in ident):
        raise ValueError("the count symbol has no artwork")
    found = stored(pdf)
    if (ident, rotation) in found:
        return found[ident, rotation]
    twin = next((x for (i, _), x in found.items() if i == ident), None)
    with _open(data) as art:
        xref = stamp_library._wrapper(pdf, page, art, inner=twin and _ref(pdf, twin, "Resources/XObject/Art"))
    pdf.xref_set_key(xref, MARK, f"({ident})")             # goes with the form when pages move to another file
    pdf.xref_set_key(pdf.pdf_catalog(), f"{KEY}/d{ident}r{rotation}", f"{xref} 0 R")
    return xref


def add(doc, pno, point, size, data):
    """A Stamp annotation showing the drawing, its longer side `size` points, centred on the visual point."""
    wrapper = _wrapper(doc, pno, data)
    pdf, page = doc.doc, doc._page(pno)
    w, h = _size(pdf, wrapper)
    f = size / max(w, h) / 2
    rect = doc._ru(pno, fitz.Rect(point[0] - w * f, point[1] - h * f, point[0] + w * f, point[1] + h * f))
    a = page.add_stamp_annot(rect, stamp=fitz.Pixmap(fitz.csRGB, (0, 0, 1, 1), True))
    a.set_rect(rect)
    pdf.xref_set_key(_ref(pdf, a.xref, "AP/N"), "Resources/XObject/I", f"{wrapper} 0 R")
    opacity = data.get("opacity", 1)
    if 0 <= opacity < 1:
        a.set_opacity(opacity)
    return a


def _inner(m):
    """(wrapper, artwork) xrefs of a mark's drawing."""
    pdf = m.d.doc
    ap = _ref(pdf, m.xref, "AP/N")
    wrapper = ap and _ref(pdf, ap, "Resources/XObject/I")
    inner = wrapper and _ref(pdf, wrapper, "Resources/XObject/Art")
    if not inner:
        raise ValueError("the count symbol has no artwork")
    return wrapper, inner


def _sheet(pdf, wrapper) -> fitz.Document:
    """A one-page PDF of the artwork in `wrapper`, upright."""
    from .markup_shapes import _graft
    out = fitz.open()
    w, h = _size(pdf, wrapper)
    page = out.new_page(width=w, height=h)
    n = _graft(pdf, _ref(pdf, wrapper, "Resources/XObject/Art"), out)
    out.xref_set_key(page.xref, "Resources", f"<</XObject<</S {n} 0 R>>>>")
    stream = out.get_new_xref()
    out.update_object(stream, "<<>>")
    out.update_stream(stream, b"/S Do")
    out.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
    return out


def ident_of(m) -> str:
    kind, value = m.d.doc.xref_get_key(_inner(m)[0], MARK)
    return value if kind == "string" else ""


def of(m) -> dict:
    """The drawing of a stamp count mark, to give to add_count again."""
    opacity = m.annot.opacity
    with _sheet(m.d.doc, _inner(m)[0]) as out:
        data = make(out, opacity if 0 <= opacity < 1 else 1.0)
    return {**data, "id": ident_of(m) or data["id"]}


def of_id(pdf, ident):
    """A one-page PDF of the stored drawing `ident`, or None."""
    wrapper = next((x for (i, _), x in stored(pdf).items() if i == ident), None)
    if wrapper is None and ident:       # pages from another file bring the forms but not the catalogue entry
        wrapper = next((x for x in range(1, pdf.xref_length())
                        if pdf.xref_get_key(x, MARK) == ("string", ident)), None)
    return None if wrapper is None else _sheet(pdf, wrapper)
