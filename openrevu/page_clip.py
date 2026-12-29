"""Page clipboard and multi-page operations: cut, copy, paste, move, duplicate, replace and extract. Qt-free.

A copied set of pages is a small PDF of its own, held in memory: it keeps the markups, replies, form fields,
links between the copied pages, bookmarks, page labels, sheet records, scales and viewports, and stays valid after
the source document closes. Pages of a protected document stay encrypted in the clipboard.

`Document.select` is never used here: it drops the form, the page labels and the assemblies of a PDF."""
from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass, field
from tempfile import mkstemp
from uuid import uuid4

import pymupdf as fitz

from . import markup_meta, pdfmeasure
from ._util import replace_file, undo_step
from .core import Document
from .filesafety import same_file
from .selection import GROUP_KEY
from .sheets import copy_records, read_record, write_record

_m = fitz.mupdf
_NO_PARENS = str.maketrans("()\\", "[]/")


@dataclass
class PageClip:
    data: bytes = field(repr=False)
    count: int
    password: str | None = field(default=None, repr=False)   # set when `data` is encrypted

    @property
    def protected(self) -> bool:
        return self.password is not None

    def open(self) -> fitz.Document:
        doc = fitz.open("pdf", self.data)
        if self.password and not doc.authenticate(self.password):
            raise PermissionError("cannot unlock the copied pages")
        return doc


clipboard: PageClip | None = None      # shared by every open document


def _pages(doc, pnos) -> list[int]:
    pnos = sorted(set(pnos))
    if not pnos:
        raise ValueError("no pages selected")
    doc._check(pnos)
    return pnos


# ---- page labels and bookmarks ----
def _labels(pdf: fitz.Document) -> list[str] | None:
    """The label of every page, or None if the PDF defines no labels."""
    return [pdf[i].get_label() for i in range(len(pdf))] if pdf.get_page_labels() else None


def _set_labels(pdf: fitz.Document, labels: list[str]) -> None:
    """Write one label per page, as few numbering rules as possible."""
    rules, expected = [], None
    for i, text in enumerate(labels):
        text = text.translate(_NO_PARENS)          # PyMuPDF cannot read these back from a page label
        prefix, number = re.match(r"(.*?)([1-9]\d*)?$", text, re.S).groups()
        if number and text == expected:
            last = rules[-1]
            expected = f"{last['prefix']}{last['firstpagenum'] + i - last['startpage'] + 1}"
            continue
        rules.append({"startpage": i, "prefix": prefix, "style": "D" if number else "",
                      "firstpagenum": int(number or 1)})
        expected = f"{prefix}{int(number) + 1}" if number else None
    pdf.set_page_labels(rules)


def _relevel(toc: list) -> list:
    """A bookmark list must start at level 1 and go down one level at a time."""
    level = 0
    for entry in toc:
        entry[0] = level = min(entry[0], level + 1)
    return toc


# ---- form fields ----
def _prune_fields(pdf: fitz.Document) -> None:
    """Remove form fields that lost every widget, so removed pages leave no names (or page objects) behind."""
    if not pdf.is_form_pdf:
        return
    raw = fitz._as_pdf_document(pdf)
    form = _m.pdf_dict_getp(_m.pdf_trailer(raw), "Root/AcroForm")
    live = {x for p in range(len(pdf)) for x, kind, _id in pdf.page_annot_xrefs(p) if kind == fitz.PDF_ANNOT_WIDGET}
    gone = set()

    def walk(array):
        for i in reversed(range(_m.pdf_array_len(array))):
            node = _m.pdf_array_get(array, i)
            kids = _m.pdf_dict_gets(node, "Kids")
            if _m.pdf_array_len(kids):
                walk(kids)
                dead = not _m.pdf_array_len(kids)
            else:
                widget = _m.pdf_to_name(_m.pdf_dict_gets(node, "Subtype")) == "Widget"
                dead = widget and _m.pdf_to_num(node) not in live
            if dead:
                gone.add(_m.pdf_to_num(node))
                _m.pdf_array_delete(array, i)

    walk(_m.pdf_dict_gets(form, "Fields"))
    order = _m.pdf_dict_gets(form, "CO")
    for i in reversed(range(_m.pdf_array_len(order))):
        if _m.pdf_to_num(_m.pdf_array_get(order, i)) in gone:
            _m.pdf_array_delete(order, i)


# ---- copy / paste ----
def _build(doc: Document, pnos: list[int]) -> PageClip:
    """A PageClip of `pnos`. The live document is not changed."""
    labels = _labels(doc.doc)
    toc = [[level, title, pnos.index(page - 1) + 1] for level, title, page in doc.doc.get_toc() if page - 1 in pnos]
    with fitz.open("pdf", doc._snapshot()) as work:
        credential = doc._owner_pw or doc._password
        if (work.needs_pass or credential) and not work.authenticate(credential or ""):
            raise PermissionError("cannot unlock the document to copy from it")
        drop = sorted(set(range(len(work))) - set(pnos))
        if drop:
            work.delete_pages(drop)
        _prune_fields(work)
        work.set_toc(_relevel(toc))
        if labels:
            _set_labels(work, [labels[p] for p in pnos])
        doc._write_settings(work, pnos)          # scales, viewports and columns, renumbered for these pages
        keys = doc._encryption_kwargs()
        return PageClip(work.tobytes(garbage=3, deflate=True, **keys), len(pnos), keys.get("owner_pw"))


def copy(doc: Document, pnos) -> PageClip:
    """Put the pages on the page clipboard."""
    global clipboard
    clipboard = _build(doc, _pages(doc, pnos))
    return clipboard


def cut(doc: Document, pnos) -> PageClip:
    """Copy the pages, then remove them (one undo step). The clipboard is only replaced if the pages can go."""
    pnos = _pages(doc, pnos)
    if len(pnos) >= doc.page_count:
        raise ValueError("cannot cut every page")
    clip = copy(doc, pnos)
    delete(doc, pnos)
    return clip


def _fresh_identity(pdf: fitz.Document, xref: int, groups: dict) -> None:
    pdf.xref_set_key(xref, "NM", f"({uuid4().hex})")
    if pdf.xref_get_key(xref, "OR_McpId")[0] != "null":
        pdf.xref_set_key(xref, "OR_McpId", f"({secrets.token_hex(8)})")
    if pdf.xref_get_key(xref, "OR_ReviewID")[0] != "null":
        pdf.xref_set_key(xref, "OR_ReviewID", "null")
    kind, group = pdf.xref_get_key(xref, GROUP_KEY)
    if kind == "string":                        # grouped markups stay grouped, apart from the originals
        pdf.xref_set_key(xref, GROUP_KEY, f"({groups.setdefault(group, uuid4().hex)})")


def _graft_markups(doc: Document, src: fitz.Document, at: int) -> None:
    """Copy the annotations of `src` onto the pages of `doc` from `at`. insert_pdf would drop the replies.
    `src` is a throw-away copy: its page back-references are removed so that grafting cannot drag pages along."""
    skip = (fitz.PDF_ANNOT_LINK, fitz.PDF_ANNOT_POPUP, fitz.PDF_ANNOT_WIDGET)
    pages = [[x for x, kind, _id in src.page_annot_xrefs(i) if kind not in skip] for i in range(len(src))]
    for x in (x for page in pages for x in page):
        src.xref_set_key(x, "P", "null")
        src.xref_set_key(x, "Popup", "null")
        kind, parent = src.xref_get_key(x, "OR_Parent")
        if kind in ("int", "string") and parent.isdigit():         # older files: a bare object number
            src.xref_set_key(x, "OR_Parent", f"{parent} 0 R")
    a, b = fitz._as_pdf_document(src), fitz._as_pdf_document(doc.doc)
    graft = _m.pdf_new_graft_map(b)
    groups: dict = {}
    for i, xrefs in enumerate(pages):
        if not xrefs:
            continue
        page = _m.pdf_lookup_page_obj(b, at + i)
        array = _m.pdf_dict_gets(page, "Annots")
        if not _m.pdf_is_array(array):
            _m.pdf_dict_puts(page, "Annots", _m.pdf_new_array(b, len(xrefs)))
            array = _m.pdf_dict_gets(page, "Annots")
        for x in xrefs:
            new = _m.pdf_graft_mapped_object(graft, _m.pdf_new_indirect(a, x, 0))
            _m.pdf_array_push(array, new)
            num = _m.pdf_to_num(new)
            doc.doc.xref_set_key(num, "P", f"{doc.doc.page_xref(at + i)} 0 R")
            _fresh_identity(doc.doc, num, groups)


def paste(doc: Document, at: int, clip: PageClip | None = None) -> list[int]:
    """Insert the copied pages before page `at` (0-based; page_count appends). Returns their new page numbers."""
    clip = clip or clipboard
    if clip is None:
        raise ValueError("no pages have been copied")
    n = doc.page_count
    if not 0 <= at <= n:
        raise IndexError(f"page {at} out of range")
    with clip.open() as src, undo_step(doc):
        default, scales, details, _style, _fraction, columns, explicit = Document._read_scales(src)
        ours = doc.default_scale, doc.default_scale_explicit
        labels, new_labels = _labels(doc.doc), _labels(src)
        toc = src.get_toc()
        k = len(src)
        used = {read_record(doc.doc, i).get("number") for i in range(n)} - {None, ""}
        doc._invalidate_pages()
        doc.doc.insert_pdf(src, start_at=at, annots=False)        # pages, internal links and form fields
        _graft_markups(doc, src, at)
        copy_records(src, range(k), doc.doc, at)
        pdfmeasure.copy_viewports(src, range(k), doc.doc, at)
        for i in range(at, at + k):              # a sheet number belongs to one page only
            record = read_record(doc.doc, i)
            if record.get("number") in used:
                record.pop("number")
                record["unnumbered"] = True
                write_record(doc.doc, i, record)
            elif record.get("number"):
                used.add(record["number"])
        doc._remap_scales({i: i + (k if i >= at else 0) for i in range(n)})
        for p in range(k):
            if p in scales or (default, explicit) != ours:
                doc.page_scales[at + p] = scales.get(p, default)
            doc.viewports.extend((at + p, r, sc) for q, r, sc in details if q == p)
        doc.columns.extend(c for c in columns if all(c["name"] != o["name"] for o in doc.columns))
        extra = [x for x in markup_meta.read_statuses(src) or ()
                 if x[0].lower() not in {n.lower() for n, _ in markup_meta.statuses(doc)}]
        if extra:
            doc.status_list = markup_meta.statuses(doc) + extra
        if labels or new_labels:
            old = labels or [str(i + 1) for i in range(n)]
            _set_labels(doc.doc, old[:at] + (new_labels or [""] * k) + old[at:])
        if toc:
            have = doc.doc.get_toc(simple=False)
            where = next((i for i, e in enumerate(have) if e[2] - 1 >= at + k), len(have))
            have[where:where] = [[level, title, at + page] for level, title, page in toc if page > 0]
            doc.doc.set_toc(_relevel(have))
        doc._store_scales()
    return list(range(at, at + k))


def _insert(doc: Document, at: int, make) -> list[int]:
    """Add one page with `make(at)`. Labels stay with their pages."""
    with undo_step(doc):
        labels = _labels(doc.doc)
        make(at)
        if labels:
            _set_labels(doc.doc, labels[:at] + [""] + labels[at:])
    return [at]


def insert_blank(doc: Document, at: int, width: float = 612, height: float = 792) -> list[int]:
    return _insert(doc, at, lambda i: doc.insert_blank(i, width=width, height=height))


def insert_image(doc: Document, path, at: int) -> list[int]:
    return _insert(doc, at, lambda i: doc.insert_image_page(path, i))


def duplicate(doc: Document, pnos) -> list[int]:
    """Copy the pages right after the last of them. The page clipboard is left alone."""
    pnos = _pages(doc, pnos)
    return paste(doc, pnos[-1] + 1, _build(doc, pnos))


# ---- remove / move ----
def delete(doc: Document, pnos) -> None:
    """Delete pages with their form fields, bookmarks and labels (one undo step)."""
    pnos = _pages(doc, pnos)
    with undo_step(doc):
        labels = _labels(doc.doc)
        dead = {i for i, (_l, _t, page) in enumerate(doc.doc.get_toc()) if page - 1 in pnos}
        doc.delete_pages(pnos)
        _prune_fields(doc.doc)
        if dead:
            toc = [e for i, e in enumerate(doc.doc.get_toc(simple=False)) if i not in dead]
            doc.doc.set_toc(_relevel(toc))
        if labels:
            _set_labels(doc.doc, [t for i, t in enumerate(labels) if i not in pnos])


def _own_attributes(pdf: fitz.Document) -> None:
    """Give every page its own copy of what it inherits, so it keeps its size and content wherever it moves."""
    raw = fitz._as_pdf_document(pdf)
    for i in range(len(pdf)):
        page = _m.pdf_lookup_page_obj(raw, i)
        for key in ("MediaBox", "CropBox", "Resources", "Rotate"):
            value = _m.pdf_dict_get_inheritable(page, _m.pdf_new_name(key))
            if _m.pdf_is_null(_m.pdf_dict_gets(page, key)) and not _m.pdf_is_null(value):
                _m.pdf_dict_puts(page, key, value)


def _reorder(doc: Document, order: list[int]) -> None:
    """Put the pages in `order` (old page numbers). The caller owns the undo step."""
    labels = _labels(doc.doc)
    doc._invalidate_pages()
    _own_attributes(doc.doc)
    current = list(range(len(order)))
    for i, want in enumerate(order):
        j = current.index(want)
        if j != i:
            doc.doc.move_page(j, i)
            current.insert(i, current.pop(j))
    doc._remap_scales({old: new for new, old in enumerate(order)})
    if labels:
        _set_labels(doc.doc, [labels[i] for i in order])
    doc._store_scales()


def move(doc: Document, pnos, to: int) -> list[int]:
    """Move the pages, in their order, to just before page `to` (page_count: the end). Returns the new numbers."""
    pnos = _pages(doc, pnos)
    n = doc.page_count
    if not 0 <= to <= n:
        raise IndexError(f"page {to} out of range")
    others = [i for i in range(n) if i not in pnos]
    start = sum(i < to for i in others)
    order = others[:start] + pnos + others[start:]
    if order != list(range(n)):
        with undo_step(doc):
            _reorder(doc, order)
    return list(range(start, start + len(pnos)))


def set_labels(doc: Document, pnos, text: str) -> None:
    """Label one page `text`; several pages count up from it ('A-101' -> A-101, A-102...).
    An empty text gives the pages their page numbers again."""
    pnos = _pages(doc, pnos)
    match = re.match(r"(.*?)(\d*)$", text.strip(), re.S)
    prefix, digits = match.groups()
    with undo_step(doc):
        labels = _labels(doc.doc) or [str(i + 1) for i in range(doc.page_count)]
        for k, p in enumerate(pnos):
            if not text.strip():
                labels[p] = str(p + 1)
            elif len(pnos) == 1:
                labels[p] = text.strip()
            else:
                labels[p] = prefix + str(int(digits or 1) + k).zfill(len(digits))
        _set_labels(doc.doc, labels)


def markup_count(doc: Document, pnos) -> int:
    return sum(len(doc.markups(page_no=p)) for p in pnos)


# ---- other files ----
def _load(path, password) -> PageClip:
    source = Document(os.fspath(path), password)
    try:
        return _build(source, list(range(source.page_count)))
    finally:
        source.doc.close()


def is_protected(path, password=None) -> bool:
    with fitz.open(path) as pdf:
        return bool(pdf.needs_pass) or pdf.xref_get_key(-1, "Encrypt")[0] != "null"


def insert_file(doc: Document, path, at: int, password: str | None = None) -> list[int]:
    """Insert every page of another PDF before page `at`."""
    return paste(doc, at, _load(path, password))


def replace(doc: Document, pnos, path, password: str | None = None, *, keep_markups: bool = True) -> list[int]:
    """Replace the pages with the pages of another PDF (one undo step): the first new page takes the place of the
    first selected one, and so on; extra new pages follow the last one. With keep_markups each replaced page hands
    its markups to the page that takes its place; markups of pages without a counterpart go with them."""
    pnos = _pages(doc, pnos)
    clip = _load(path, password)
    at, n = pnos[0], doc.page_count
    with undo_step(doc):
        before = _labels(doc.doc)
        new = paste(doc, at, clip)                      # all new pages first, just before the first old one
        old = [p + clip.count for p in pnos]
        mapping = {}
        for i, o in zip(new, old):
            old_x, new_x = doc.doc.page_xref(o), doc.doc.page_xref(i)
            if keep_markups:
                doc._move_annotations(o, i, old_x, new_x)
            mapping[old_x] = new_x
            record = read_record(doc.doc, o)
            if record:
                write_record(doc.doc, i, {**record, **read_record(doc.doc, i)})
            if i not in doc.page_scales and o in doc.page_scales:
                doc.page_scales[i] = doc.page_scales[o]
        doc._retarget_destinations(mapping)
        delete(doc, old)
        # now the new pages are the block at `at`; move each to its counterpart's place
        order = [i for i in range(doc.page_count) if not at <= i < at + clip.count]
        slots = {}
        for k in range(clip.count):
            slots[pnos[k] if k < len(pnos) else pnos[-1] + k - len(pnos) + 1] = at + k
        for slot in sorted(slots):
            order.insert(min(slot, len(order)), slots[slot])
        _reorder(doc, order)
        new = [order.index(at + k) for k in range(clip.count)]
        if before:
            labels = _labels(doc.doc)
            for i, p in zip(new, pnos):
                labels[i] = before[p]
            _set_labels(doc.doc, labels)
        doc._store_scales()
    return new


def _write(clip: PageClip, path: str) -> None:
    """Write a new file next to the target, check that it opens with every page, then put it in place."""
    handle, tmp = mkstemp(suffix=".pdf", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(clip.data)
            f.flush()
            os.fsync(f.fileno())
        with fitz.open(tmp) as check:
            if (clip.password and not check.authenticate(clip.password)) or len(check) != clip.count:
                raise OSError("the new file could not be verified")
        replace_file(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def extract(doc: Document, pnos, path, *, delete_after: bool = False, one_per_page: bool = False) -> list[str]:
    """Write the pages to a new PDF (or one PDF per page, named <path>_p003.pdf and so on) and return the paths.
    With delete_after the pages leave this document, after every new file has been written and checked."""
    pnos = _pages(doc, pnos)
    path = os.fspath(path)
    if delete_after and len(pnos) >= doc.page_count:
        raise ValueError("cannot remove every page from the document")
    if one_per_page:
        stem, ext = os.path.splitext(path)
        jobs = [([p], f"{stem}_p{p + 1:03d}{ext or '.pdf'}") for p in pnos]
        existing = [t for _p, t in jobs if os.path.exists(t)]
        if existing:
            raise FileExistsError(f"{existing[0]} already exists; choose another name")
    else:
        jobs = [(pnos, path)]
    for _p, target in jobs:
        if same_file(target, doc.path) or same_file(target, doc._loaded_path):
            raise ValueError("choose a different file: the open document cannot be overwritten")
    for pages, target in jobs:
        _write(_build(doc, pages), target)
    if delete_after:
        delete(doc, pnos)
    return [t for _p, t in jobs]
