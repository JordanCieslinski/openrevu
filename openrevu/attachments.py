"""Files embedded in a PDF, and file attachment markups. Qt-free.

An attachment is untrusted: its name is cleaned before it is offered as a file name, and nothing here opens
or runs one."""
from __future__ import annotations

import os
import tempfile
import unicodedata
import zlib
from dataclasses import dataclass

import pymupdf as fitz

from ._util import replace_file, undo_step
from .markup_shapes import is_locked

MAX_SIZE = 256 * 1024 * 1024                       # one attachment, unpacked
PROGRAM_TYPES = frozenset("""app appimage application appref-ms bat bash chm cmd com command cpl csh deb desktop
    diagcab dll dmg docm dotm exe gadget hta inf ins iso img jar js jse lnk msc msh msi msix msp mst pif pkg pl potm
    ppam ppsm pptm ps1 ps1xml psm1 py pyc pyw rb reg rpm scf scr sct settingcontent-ms sh shb sys url vb vbe vbs vhd
    vhdx workflow ws wsc wsf wsh xlam xll xlsb xlsm xltm xsl zsh""".split())
_RESERVED = {"con", "prn", "aux", "nul"} | {f"{a}{i}" for a in ("com", "lpt") for i in "0123456789¹²³"}


def safe_name(name, fallback="attachment") -> str:
    """A plain file name: no folders, no control or direction characters, nothing a system refuses."""
    name = unicodedata.normalize("NFC", str(name or "")).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    name = "".join("_" if c in '<>:"|?*' else c for c in name if unicodedata.category(c)[0] != "C")
    name = name.strip().rstrip(". ")
    if not name.strip("."):
        return fallback
    stem, dot, ext = name.rpartition(".")
    if not stem:
        stem, dot, ext = name, "", ""
    ext = ext if len(ext) <= 20 else ext[:20]
    if stem.split(".")[0].rstrip().lower() in _RESERVED:
        stem = "_" + stem
    room = 150 - len(dot) - len(ext)
    while len(stem.encode("utf-8")) > room:
        stem = stem[:-1]
    return (stem + dot + ext).rstrip(". ") or fallback


def is_program(name) -> bool:
    """True for a file type that can run code when opened."""
    return safe_name(name).rpartition(".")[2].lower() in PROGRAM_TYPES


@dataclass
class Item:
    name: str                   # as stored, untrusted: show it, never use it as a path
    size: int | None            # as the file declares it
    note: str
    index: int = -1             # place among the document's embedded files
    page: int | None = None     # a file attachment markup on this page
    xref: int = 0               # of the markup
    locked: bool = False


def _tree(doc):
    """[(file specification, name)] of the embedded files, whatever shape the name tree has."""
    m = fitz.mupdf
    pdf = fitz._as_pdf_document(doc)
    tree = m.pdf_load_name_tree(pdf, m.pdf_new_name("EmbeddedFiles"))
    out = []
    if not tree.m_internal:
        return out
    for i in range(m.pdf_dict_len(tree)):
        spec = m.pdf_dict_get_val(tree, i)
        name = ""
        for key in ("UF", "F"):
            name = name or m.pdf_to_text_string(m.pdf_dict_gets(spec, key))
        out.append((spec, name or m.pdf_to_name(m.pdf_dict_get_key(tree, i))))
    return out


def _stream_xref(spec) -> int:
    m = fitz.mupdf
    files = m.pdf_dict_gets(spec, "EF")
    for key in ("UF", "F"):
        f = m.pdf_dict_gets(files, key)
        if m.pdf_is_indirect(f):
            return m.pdf_to_num(f)
    return 0


def _size(doc, stream):
    t, v = doc.xref_get_key(stream, "Params/Size") if stream else ("null", "")
    return int(v) if t == "int" else None


def items(d) -> list[Item]:
    m = fitz.mupdf
    out = []
    for i, (spec, name) in enumerate(_tree(d.doc)):
        note = m.pdf_to_text_string(m.pdf_dict_gets(spec, "Desc"))
        out.append(Item(name, _size(d.doc, _stream_xref(spec)), "" if note == name else note, i))
    for mk in d.markups():
        if mk.kind == "FileAttachment":
            name = next((v for key in ("FS/UF", "FS/F") for t, v in [d.doc.xref_get_key(mk.xref, key)] if t == "string"), "")
            out.append(Item(name, _size(d.doc, _annot_stream(d.doc, mk.xref)),
                            "" if mk.comment == name else mk.comment, page=mk.page_no, xref=mk.xref, locked=is_locked(mk)))
    return out


def _annot_stream(doc, xref) -> int:
    for key in ("FS/EF/UF", "FS/EF/F"):
        t, v = doc.xref_get_key(xref, key)
        if t == "xref":
            return int(v.split()[0])
    return 0


def _unpack(doc, xref) -> bytes:
    """The bytes of a stream, refusing one that unpacks to more than MAX_SIZE."""
    too_big = ValueError(f"the attachment is larger than {MAX_SIZE // (1024 * 1024)} MB")
    if not xref or not doc.xref_is_stream(xref):
        raise ValueError("the attachment has no file data")
    raw = doc.xref_stream_raw(xref)
    kind = doc.xref_get_key(xref, "Filter")[1]
    if kind in ("/FlateDecode", "[/FlateDecode]") and doc.xref_get_key(xref, "DecodeParms")[0] == "null":
        unpacker = zlib.decompressobj()
        try:
            data = unpacker.decompress(raw, MAX_SIZE + 1)
        except zlib.error:
            raise ValueError("the attachment is damaged") from None
    elif kind == "null":
        data = raw
    else:                                   # other filters do not grow enough to matter at these sizes
        if len(raw) > MAX_SIZE // 8:
            raise too_big
        data = doc.xref_stream(xref)
    if len(data) > MAX_SIZE:
        raise too_big
    return data


def _current(d, item: Item) -> Item:
    for now in items(d):
        if (now.page, now.index, now.name) == (item.page, item.index, item.name) and (item.page is None or now.xref == item.xref):
            return now
    raise ValueError("that attachment is no longer in the document")


def read(d, item: Item) -> bytes:
    item = _current(d, item)
    if item.page is None:
        return _unpack(d.doc, _stream_xref(_tree(d.doc)[item.index][0]))
    return _unpack(d.doc, _annot_stream(d.doc, item.xref))


def save_out(d, item: Item, path) -> str:
    """Write one attachment to `path` (chosen by the user), replacing that file safely."""
    data = read(d, item)
    path = os.path.abspath(os.fspath(path))
    if d.path and os.path.exists(path) and os.path.samefile(path, d.path):
        raise ValueError("that is the PDF itself; choose another file name")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".openrevu-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        replace_file(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


def _load(path):
    if os.path.getsize(path) > MAX_SIZE:
        raise ValueError(f"the file is larger than {MAX_SIZE // (1024 * 1024)} MB")
    with open(path, "rb") as f:
        return f.read(), safe_name(os.path.basename(path))


def _write_tree(doc, entries):
    """Replace the name tree by one flat list. `entries` is [(file specification, name)]."""
    m = fitz.mupdf
    pdf = fitz._as_pdf_document(doc)
    root = m.pdf_dict_gets(m.pdf_trailer(pdf), "Root")
    names = m.pdf_dict_gets(root, "Names")
    if not names.m_internal or not m.pdf_is_dict(names):
        names = m.pdf_dict_put_dict(root, m.pdf_new_name("Names"), 2)
    seen, keyed = set(), []
    for spec, name in entries:
        key, n = name or "attachment", 2
        while key in seen:
            key, n = f"{name} ({n})", n + 1
        seen.add(key)
        keyed.append((key, spec))
    array = m.pdf_new_array(pdf, 2 * len(keyed))
    for key, spec in sorted(keyed, key=lambda pair: pair[0].encode("utf-16-be")):
        m.pdf_array_push(array, m.pdf_new_text_string(key))
        m.pdf_array_push(array, spec)
    tree = m.pdf_dict_put_dict(names, m.pdf_new_name("EmbeddedFiles"), 1)
    m.pdf_dict_put(tree, m.pdf_new_name("Names"), array)


def add(d, path, note="") -> str:
    """Embed a file in the document. One undo step. Returns the name it was stored under."""
    data, name = _load(path)
    have = _tree(d.doc)
    taken = {n for _, n in have}
    stem, dot, ext = name.rpartition(".") if "." in name[1:] else (name, "", "")
    final, i = name, 2
    while final in taken:
        final, i = f"{stem} ({i}){dot}{ext}", i + 1
    with undo_step(d, label="Attach file"):
        doc = d.doc
        stream = doc.get_new_xref()
        doc.update_object(stream, f"<</Type/EmbeddedFile/Params<</Size {len(data)}/ModDate({fitz.get_pdf_now()})>>>>")
        doc.update_stream(stream, data)
        spec = doc.get_new_xref()
        doc.update_object(spec, f"<</Type/Filespec/EF<</F {stream} 0 R/UF {stream} 0 R>>>>")
        for key, value in (("F", final), ("UF", final), ("Desc", note)):
            if value:
                doc.xref_set_key(spec, key, fitz.get_pdf_str(value))
        m = fitz.mupdf
        _write_tree(doc, have + [(m.pdf_new_indirect(fitz._as_pdf_document(doc), spec, 0), final)])
    return final


def _used(d) -> set:
    return ({_stream_xref(spec) for spec, _ in _tree(d.doc)}
            | {_annot_stream(d.doc, m.xref) for m in d.markups() if m.kind == "FileAttachment"})


def delete(d, item: Item):
    """Remove an attachment and its data. One undo step. A locked markup is refused."""
    item = _current(d, item)
    if item.locked:
        raise ValueError("this markup is locked; unlock it first")
    with undo_step(d, label="Delete attachment"):
        if item.page is None:
            have = _tree(d.doc)
            stream = _stream_xref(have[item.index][0])
            _write_tree(d.doc, have[:item.index] + have[item.index + 1:])
        else:
            stream = _annot_stream(d.doc, item.xref)
            d.delete(next(m for m in d.markups(page_no=item.page) if m.xref == item.xref))
        if stream and stream not in _used(d):
            d.doc.update_stream(stream, b"")        # other references must not keep the file in the PDF


def add_markup(d, pno, point, path, note="") -> int:
    """A paperclip on the page that carries the file. One undo step. Returns its object number."""
    data, name = _load(path)
    d._check([pno])
    with undo_step(d, label="Attach file to page"):
        page = d._page(pno)
        a = page.add_file_annot(d._tu(pno, point), data, name, desc=note or name, icon="Paperclip")
        stamp = fitz.get_pdf_now()
        a.set_info(title=d.author, subject="Attachment", content=note or name, creationDate=stamp, modDate=stamp)
        a.set_rect(d._ru(pno, fitz.Rect(point[0], point[1], point[0] + 18, point[1] + 18)))   # also when turned
        a.update()
        xref = a.xref
        for key in ("FS/F", "FS/UF"):
            d.doc.xref_set_key(xref, key, fitz.get_pdf_str(name))
    return xref
