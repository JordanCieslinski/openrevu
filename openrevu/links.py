"""Hyperlinks and the targets that links and bookmarks share. No Qt.

A target is {"kind": "page", "page", "x", "y", "zoom"} (x, y: the visual point at the top left of the view, or None),
{"kind": "uri", "uri"}, {"kind": "file", "path", "page"} or {"kind": "other", "what"} (shown, never followed)."""
from __future__ import annotations

import math
import os
import re
from urllib.parse import urlsplit

import pymupdf as fitz

from . import pdfmeasure
from ._util import undo_step

SCHEMES = ("http", "https", "mailto")
MAX_ADDRESS = 2000


def safe_address(text: str) -> str:
    """A web or e-mail address that may be opened. ValueError otherwise."""
    text = str(text).strip()
    if text.lower().startswith("www."):
        text = "https://" + text
    if not text or len(text) > MAX_ADDRESS or not text.isprintable() or any(c.isspace() for c in text) or "\\" in text:
        raise ValueError("that is not a web or e-mail address")
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in SCHEMES or (scheme == "mailto" and "@" not in parts.path) or (scheme != "mailto" and not parts.netloc):
        raise ValueError("an address must start with http://, https://, or mailto:")
    return text


def _network(path: str) -> bool:
    return path.replace("\\", "/").startswith("//") or "://" in path


def resolve_file(path: str, base: str | None) -> str:
    """The full path of the PDF a link names, relative to the folder of the document `base`. ValueError if it must not
    or cannot be opened. Network paths are refused before anything looks at them."""
    path = str(path)
    if os.name == "nt" and re.match(r"^/[A-Za-z]/", path):          # how a PDF writes C:/...
        path = f"{path[1]}:{path[2:]}"
    if not path or not path.isprintable() or _network(path):
        raise ValueError("network addresses are not opened")
    if not path.lower().endswith(".pdf"):
        raise ValueError("only PDF files are opened")
    if not os.path.isabs(path):
        if not base:
            raise ValueError("save this document first: the file name is relative to it")
        path = os.path.join(os.path.dirname(os.path.abspath(base)), path)
    path = os.path.normpath(path)
    if _network(path):
        raise ValueError("network addresses are not opened")
    if not os.path.isfile(path):
        raise ValueError(f"the file was not found: {path}")
    return path


def file_spec(path: str, base: str | None) -> str:
    """How to store a link to a PDF: relative if it is beside or below this document."""
    path = os.path.abspath(path)
    if base:
        folder = os.path.dirname(os.path.abspath(base))
        try:
            relative = os.path.relpath(path, folder)
        except ValueError:          # another drive
            relative = ".."
        if not relative.startswith(".."):
            return relative.replace("\\", "/")
    if re.match(r"^[A-Za-z]:", path):
        path = "/" + path[0] + path[2:]
    return path.replace("\\", "/")


def _get(doc, xref, key):
    kind, value = doc.xref_get_key(xref, key)
    return (None, None) if kind == "null" else (kind, value)


_DEST = re.compile(r"^\[\s*(\d+)(\s+\d+\s+R)?\s*/(\w+)([^\]]*)\]$")


def _numbers(text):
    out = []
    for word in text.split():
        try:
            out.append(float(word))
        except ValueError:
            out.append(None)
    return out


def _dest(doc, text, pages):
    """A destination array as a page target, or None."""
    m = _DEST.match(text.strip())
    if not m:
        return None
    pno = pages.get(int(m[1])) if m[2] else int(m[1])
    if pno is None:
        return None
    target = {"kind": "page", "page": pno, "x": None, "y": None, "zoom": 0.0}
    args, kind = _numbers(m[4]), m[3]
    x = y = None
    if kind == "XYZ" and len(args) >= 2:
        x, y = args[0], args[1]
        if len(args) > 2 and args[2] and 0 < args[2] <= 64:
            target["zoom"] = args[2]
    elif kind in ("FitH", "FitBH") and args:
        y = args[0]
    elif kind == "FitR" and len(args) == 4:
        x, y = args[0], args[3]
    if (x is not None or y is not None) and m[2]:
        page = doc[pno]
        matrix = pdfmeasure.pdf_to_visual(page)
        inverse = ~matrix
        corner = fitz.Point(0, 0) * inverse          # what is not given is taken from the top left of the page
        point = fitz.Point(corner.x if x is None else x, corner.y if y is None else y) * matrix
        target["x"], target["y"] = round(point.x, 4), round(point.y, 4)
    return target


def page_xrefs(doc) -> dict:
    return {doc.page_xref(i): i for i in range(len(doc))}


def read_target(doc, xref, pages=None) -> dict:
    """What the link annotation or outline item `xref` points at."""
    pages = page_xrefs(doc) if pages is None else pages
    other = lambda what: {"kind": "other", "what": str(what)[:200]}  # noqa: E731
    action = _get(doc, xref, "A/S")[1]
    if action is None:
        kind, value = _get(doc, xref, "Dest")
    elif action == "/GoTo":
        kind, value = _get(doc, xref, "A/D")
    elif action == "/URI":
        return {"kind": "uri", "uri": _get(doc, xref, "A/URI")[1] or ""}
    elif action == "/GoToR":
        kind, path = _get(doc, xref, "A/F")
        if kind != "string":
            path = _get(doc, xref, "A/F/UF")[1] or _get(doc, xref, "A/F/F")[1]
        m = _DEST.match((_get(doc, xref, "A/D")[1] or "").strip())
        return {"kind": "file", "path": path or "", "page": int(m[1]) if m and not m[2] else 0}
    elif action == "/Launch":
        return other("a program or file (not opened)")
    else:
        return other(f"a {action.lstrip('/')} action")
    if kind is None:
        return other("nothing")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
        kind = "array"
    if kind == "array":
        return _dest(doc, value, pages) or other("a destination that cannot be read")
    name = value.lstrip("/")
    found = doc.resolve_names().get(name)
    if found and 0 <= found.get("page", -1) < len(doc):
        return {"kind": "page", "page": found["page"], "x": None, "y": None, "zoom": 0.0}
    return other(f"the named place {name}")


def action(doc, target) -> str:
    """The PDF action dictionary for a target."""
    kind = target["kind"]
    if kind == "page":
        pno = target["page"]
        if not 0 <= pno < len(doc):
            raise ValueError(f"there is no page {pno + 1}")
        args = "null null null"
        if target.get("x") is not None:
            point = fitz.Point(target["x"], target["y"]) * ~pdfmeasure.pdf_to_visual(doc[pno])
            zoom = target.get("zoom") or 0
            if not all(map(math.isfinite, (point.x, point.y, zoom))):
                raise ValueError("that place is not on the page")
            args = f"{point.x:.4f} {point.y:.4f} {zoom:.4f}"
        return f"<</S/GoTo/D[{doc.page_xref(pno)} 0 R/XYZ {args}]>>"
    if kind == "uri":
        return f"<</S/URI/URI{fitz.get_pdf_str(safe_address(target['uri']))}>>"
    if kind == "file":
        path = str(target["path"])
        if not path.lower().endswith(".pdf") or _network(path) or not path.isprintable():
            raise ValueError("a link to a file must name a PDF, not a network address")
        return f"<</S/GoToR/F{fitz.get_pdf_str(path)}/D[{max(0, int(target.get('page', 0)))} /Fit]>>"
    raise ValueError("choose a page, a web address, or a PDF file")


def write_target(doc, xref, target):
    text = action(doc, target)          # checked before anything changes
    doc.xref_set_key(xref, "Dest", "null")
    doc.xref_set_key(xref, "A", text)


def describe(target) -> str:
    kind = target["kind"]
    if kind == "page":
        return f"Page {target['page'] + 1}" + (" (saved view)" if target.get("x") is not None else "")
    if kind == "uri":
        return target["uri"]
    if kind == "file":
        return f"{target['path']}, page {target.get('page', 0) + 1}"
    return target["what"]


# ---------- the link annotations of a page ----------
def _link_xrefs(page):
    return [x[0] for x in page.annot_xrefs() if x[1] == fitz.PDF_ANNOT_LINK]


def rects(doc, pno) -> list:
    """[(xref, visual rect)] of the links of a page. Cheap enough to call while painting."""
    page = doc._page(pno)
    matrix = pdfmeasure.pdf_to_visual(page)
    out = []
    for x in _link_xrefs(page):
        try:
            values = [float(v) for v in doc.doc.xref_get_key(x, "Rect")[1].strip("[]").split()]
            out.append((x, (fitz.Rect(values).normalize() * matrix).normalize()))
        except (ValueError, TypeError):
            continue
    return out


def hit(doc, pno, point):
    """The xref of the topmost link at the visual point, or None."""
    return next((x for x, r in reversed(rects(doc, pno)) if r.contains(fitz.Point(point))), None)


def _pdf_rect(page, rect):
    r = (fitz.Rect(rect).normalize() * ~pdfmeasure.pdf_to_visual(page)).normalize()
    if r.width < 1 or r.height < 1 or not all(map(math.isfinite, r)):
        raise ValueError("a link needs some width and some height")
    return f"[{r.x0:.4f} {r.y0:.4f} {r.x1:.4f} {r.y1:.4f}]"


def _set_annots(pdf, page_xref, xrefs):
    text = "[" + " ".join(f"{x} 0 R" for x in xrefs) + "]"
    kind, value = pdf.xref_get_key(page_xref, "Annots")
    if kind == "xref":
        pdf.update_object(int(value.split()[0]), text)
    else:
        pdf.xref_set_key(page_xref, "Annots", text)


def add(doc, pno, rect, target) -> int:
    with undo_step(doc):
        page, pdf = doc._page(pno), doc.doc
        box = _pdf_rect(page, rect)
        xref = pdf.get_new_xref()
        pdf.update_object(xref, f"<</Type/Annot/Subtype/Link/Rect{box}/Border[0 0 0]>>")
        write_target(pdf, xref, target)
        _set_annots(pdf, page.xref, [x[0] for x in page.annot_xrefs()] + [xref])
        return xref


def _require(doc, pno, xref):
    page = doc._page(pno)
    if xref not in _link_xrefs(page):
        raise ValueError("that link is no longer there")
    return page


def update(doc, pno, xref, *, rect=None, target=None):
    with undo_step(doc):
        page = _require(doc, pno, xref)
        if rect is not None:
            doc.doc.xref_set_key(xref, "Rect", _pdf_rect(page, rect))
            doc.doc.xref_set_key(xref, "QuadPoints", "null")
        if target is not None:
            write_target(doc.doc, xref, target)


def remove(doc, pno, xref):
    with undo_step(doc):
        page = _require(doc, pno, xref)
        _set_annots(doc.doc, page.xref, [x[0] for x in page.annot_xrefs() if x[0] != xref])
