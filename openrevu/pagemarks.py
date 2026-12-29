"""Headers, footers, watermarks and Bates numbers that can be found, edited and removed again. Qt-free.

Each of them is page content in streams of its own. The streams carry OpenRevu keys, which travel with the page
through save, reorder and copy. A page that is rewritten (grayscale, redaction) keeps what it shows, but that can
no longer be taken off. Content without these keys is never touched."""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import uuid
from contextlib import contextmanager

import pymupdf as fitz

from ._util import undo_step
from .pages import _refs, _resolved

KEY, DATA = "OR_Stamp", "OR_StampData"
KINDS = {"header_footer": "Header and footer", "watermark": "Watermark", "watermark_image": "Image watermark",
         "bates": "Bates numbers"}


def _images(doc, pno) -> dict:
    """{name: xref} of the XObjects in the resources of a page."""
    res = _resolved(doc, doc.page_xref(pno), "Resources")
    found = re.search(r"/XObject\s+(\d+) \d+ R", res)
    if found:
        res = doc.xref_object(int(found[1]), compressed=True)
    else:
        found = re.search(r"/XObject\s*<<(.*?)>>", res, re.S)
        res = found[1] if found else ""
    return {name: int(x) for name, x in re.findall(r"/([^\s/<>\[\]()]+)\s+(\d+) \d+ R", res)}


@contextmanager
def same_group(d, group):
    """Stamps made inside count as the stamp `group` (used when one is edited)."""
    d._mark_group = group
    try:
        yield
    finally:
        d._mark_group = None


def new_group(d) -> str:
    return getattr(d, "_mark_group", None) or uuid.uuid4().hex


@contextmanager
def tag(d, pno, group, kind, params):
    """Mark whatever is written onto page `pno` inside."""
    doc, page = d.doc, d.doc[pno]
    if not page.is_wrapped:
        page.wrap_contents()
    before, had = set(page.get_contents()), set(_images(doc, pno))
    yield
    new = [x for x in doc[pno].get_contents() if x not in before]
    images = [n for n in _images(doc, pno) if n not in had]
    blob = base64.b64encode(json.dumps({"kind": kind, "params": params, "images": images}).encode()).decode()
    for x in new:
        doc.xref_set_key(x, KEY, f"({group})")
        doc.xref_set_key(x, DATA, f"({blob})")
        doc.xref_set_key(x, "OR_Uid", f"({uuid.uuid4().hex})")     # garbage collection must not merge two pages


def _read(doc, xref):
    """(group, data) of a marked stream, or None. The keys may come from any file, so nothing is taken on trust."""
    t, group = doc.xref_get_key(xref, KEY)
    if t != "string":
        return None
    try:
        data = json.loads(base64.b64decode(doc.xref_get_key(xref, DATA)[1], validate=True))
        if data["kind"] not in KINDS or not isinstance(data["params"], dict) or not isinstance(data["images"], list):
            return None
        _check(data["kind"], data["params"])
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    return group, data


def _check(kind, p):
    text = lambda *keys: all(isinstance(p[k], str) and len(p[k]) < 2000 for k in keys)  # noqa: E731
    number = lambda *keys: all(isinstance(p[k], (int, float)) and -1e9 < p[k] < 1e9 for k in keys)  # noqa: E731
    if kind == "header_footer":
        ok = all(len(p[k]) == 3 and all(isinstance(t, str) and len(t) < 2000 for t in p[k]) for k in ("header", "footer"))
        ok = ok and number("fontsize", "margin") and text("name")
    elif kind == "watermark":
        ok = text("text") and number("opacity", "fontsize", "angle") and len(p["color"]) == 3
    elif kind == "watermark_image":
        ok = number("opacity", "scale") and 0 < p["scale"] <= 10
    else:
        ok = text("prefix", "position") and number("number", "digits") and 0 <= p["digits"] <= 30
    if not ok:
        raise ValueError("unusable stamp settings")


def found(d) -> list[dict]:
    """What can be edited: [{group, kind, pages: {page: (params, image names)}}] in page order."""
    out = {}
    for pno in range(d.page_count):
        for x in d.doc[pno].get_contents():
            mark = _read(d.doc, x)
            if mark:
                group, data = mark
                entry = out.setdefault(group, {"group": group, "kind": data["kind"], "pages": {}})
                if data["kind"] == entry["kind"]:
                    entry["pages"][pno] = (data["params"], data["images"])
    return list(out.values())


def present(d) -> bool:
    return any(d.doc.xref_get_key(x, KEY)[0] == "string" for pg in d.doc for x in pg.get_contents())


def forget(d, pnos):
    """Drop the stored settings (they hold the text) from these pages; what they show stays."""
    for pno in pnos:
        for x in d.doc[pno].get_contents():
            for key in (KEY, DATA):
                if d.doc.xref_get_key(x, key)[0] != "null":
                    d.doc.xref_set_key(x, key, "null")


def _entry(d, group) -> dict:
    entry = next((e for e in found(d) if e["group"] == group), None)
    if entry is None:
        raise ValueError("that stamp is no longer in the document")
    return entry


def _drop_images(doc, names):
    """Take pictures that no page draws any more out of the resources, so they leave the file."""
    for name in names:
        needle = f"/{name} ".encode()
        if any(needle in doc.xref_stream(x) for pg in doc for x in pg.get_contents()):
            continue
        for pno in range(len(doc)):
            holder, path = doc.page_xref(pno), "Resources"
            for step in ("Resources", "XObject"):
                t, v = doc.xref_get_key(holder, path)
                if t == "xref":
                    holder, path = int(v.split()[0]), ""
                path = path if step == "Resources" else f"{path}/XObject".lstrip("/")
            t, v = doc.xref_get_key(holder, path)
            if t == "xref":
                holder, path = int(v.split()[0]), ""
            key = f"{path}/{name}".lstrip("/")
            if doc.xref_get_key(holder, key)[0] != "null":
                doc.xref_set_key(holder, key, "null")


def remove(d, group):
    """Take one stamp off all its pages. One undo step."""
    entry = _entry(d, group)
    with undo_step(d, label="Remove " + KINDS[entry["kind"]].lower()):
        doc, names = d.doc, set()
        for pno, (_, images) in entry["pages"].items():
            names.update(n for n in images if re.fullmatch(r"[\w.-]+", str(n)))
            keep = [x for x in doc[pno].get_contents() if (_read(doc, x) or ("",))[0] != group]
            doc.xref_set_key(doc.page_xref(pno), "Contents", "[%s]" % " ".join(f"{x} 0 R" for x in keep))
        _drop_images(doc, names)
        d._invalidate_pages()


def picture(d, group, path):
    """Write the picture of an image watermark to `path` as PNG."""
    entry = _entry(d, group)
    pno, (_, images) = next(iter(entry["pages"].items()))
    xref = _images(d.doc, pno).get(images[0]) if images else None
    if not xref:
        raise ValueError("the picture of this watermark cannot be read; choose a new one")
    pix = fitz.Pixmap(d.doc, xref)
    if pix.colorspace and pix.colorspace.n > 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    t, v = d.doc.xref_get_key(xref, "SMask")
    if t == "xref":
        pix = fitz.Pixmap(pix, fitz.Pixmap(d.doc, int(v.split()[0])))
    pix.save(path, output="png")


def edit(d, group, image_path=None, **changes):
    """Change one stamp: take it off and put it on again with new settings. One undo step.
    For Bates numbers `number` is the new first number."""
    entry = _entry(d, group)
    kind, pages = entry["kind"], list(entry["pages"])
    params = dict(entry["pages"][pages[0]][0])
    first = min((v[0].get("number", 0) for v in entry["pages"].values()), default=0)
    offsets = {p: v[0].get("number", 0) - first for p, v in entry["pages"].items()}
    params.update({"number": first} if kind == "bates" else {})
    unknown = changes.keys() - params.keys()
    if unknown:
        raise ValueError(f"unknown setting {sorted(unknown)[0]!r}")
    params.update(changes)
    _check(kind, params)
    with tempfile.TemporaryDirectory() as tmp, undo_step(d, label="Edit " + KINDS[kind].lower()):
        if kind == "watermark_image" and not image_path:
            image_path = os.path.join(tmp, "watermark.png")
            picture(d, group, image_path)
        remove(d, group)
        with same_group(d, group):
            if kind == "header_footer":
                d.header_footer(params["header"], params["footer"], params["fontsize"], params["margin"], pages,
                                params["name"])
            elif kind == "watermark":
                d.watermark(params["text"], pages, tuple(params["color"]), params["opacity"], params["fontsize"],
                            params["angle"])
            elif kind == "watermark_image":
                d.watermark_image(image_path, pages, params["opacity"], params["scale"])
            else:
                for p in pages:
                    d.bates(params["prefix"], int(params["number"]) + offsets[p], int(params["digits"]), [p],
                            params["position"])
