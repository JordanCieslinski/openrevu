"""Find sheet references in the text of one or several PDFs and link them to the right sheet. Qt-free.

The links made here carry a mark, so a later run can remove them again. Links between files are relative."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import pymupdf as fitz

from . import links
from ._util import undo_step
from .batch_files import publish, unique, temp_beside
from .core import Document

KEY = "OR_AutoLink"
MAX_REFERENCES = 5000
MAX_WORD = 40
MAX_MASK = 24
# parts of the page, as fractions of its width and height: left, top, right, bottom
REGIONS = {"Whole page": (0, 0, 1, 1), "Right quarter": (.75, 0, 1, 1), "Bottom quarter": (0, .75, 1, 1),
           "Bottom right": (.6, .7, 1, 1), "Without the title block on the right": (0, 0, .85, 1)}
_TOKEN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.\-_]*[A-Za-z0-9])?")


def mask_regex(mask: str):
    """A simple pattern as a regex that cannot run away: # a digit, @ a letter, ? any one character,
    * any letters and digits (at most twice); everything else stands for itself. None for an empty mask."""
    mask = (mask or "").strip()
    if not mask:
        return None
    if len(mask) > MAX_MASK:
        raise ValueError(f"the pattern may have at most {MAX_MASK} characters")
    if mask.count("*") > 2:
        raise ValueError("the pattern may have at most two * characters")
    words = {"#": "[0-9]", "@": "[A-Za-z]", "?": ".", "*": "[A-Za-z0-9]*"}
    return re.compile("".join(words.get(c, re.escape(c)) for c in mask), re.I)


@dataclass
class Reference:
    file: int
    page: int
    rect: tuple           # where the text is, as seen on the page
    text: str
    target_file: int
    target_page: int


@dataclass
class Scan:
    paths: list
    references: list = field(default_factory=list)
    sheets: dict = field(default_factory=dict)         # NUMBER -> [(file, page)]
    problems: dict = field(default_factory=dict)       # file index -> why it was left out
    notes: list = field(default_factory=list)


def _open(path):
    doc = Document(path)
    if not doc.page_count:
        doc.doc.close()
        raise ValueError("the file has no pages")
    return doc


def _pieces(word, box):
    """The sheet-number-like runs of a word, with their share of its box."""
    found = list(_TOKEN.finditer(word))
    for m in found:
        if len(found) == 1:
            yield m.group(), box
            continue
        x0, x1 = (box.x0 + box.width * k / len(word) for k in m.span())
        yield m.group(), fitz.Rect(x0, box.y0, x1, box.y1)


def scan(paths, *, region=(0, 0, 1, 1), mask="", opened=None, progress=None) -> Scan:
    """Read every file twice: first for the sheet numbers, then for mentions of them. `opened` maps a path to a
    Document that is already open, which is read instead of the file."""
    pattern = mask_regex(mask)
    x0, y0, x1, y1 = region
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("that part of the page is empty")
    result = Scan(list(paths))
    opened = opened or {}
    docs = {}
    try:
        for f, path in enumerate(paths):
            if progress:
                progress(f"Reading {os.path.basename(path)}…", f, 2 * len(paths))
            try:
                docs[f] = opened.get(path) or _open(path)
                for i in range(docs[f].page_count):
                    number = docs[f].sheet_info(i)["number"]
                    if number:
                        result.sheets.setdefault(number.upper(), []).append((f, i))
            except Exception as e:                      # damaged, locked, missing: the rest go on
                result.problems[f] = str(e) or type(e).__name__
        unclear = set()
        for f, doc in docs.items():
            if progress:
                progress(f"Searching {os.path.basename(paths[f])}…", len(paths) + f, 2 * len(paths))
            if f in result.problems:
                continue
            for i in range(doc.page_count):
                page = doc.doc[i]
                size = page.rect
                area = fitz.Rect(x0 * size.width, y0 * size.height, x1 * size.width, y1 * size.height)
                taken = [r for _x, r in links.rects(doc, i)]
                for wx0, wy0, wx1, wy1, word, *_ in page.get_text("words"):
                    if len(word) > MAX_WORD:
                        continue
                    for text, box in _pieces(word, fitz.Rect(wx0, wy0, wx1, wy1)):
                        where = result.sheets.get(text.upper())
                        if not where or (pattern and not pattern.fullmatch(text)):
                            continue
                        shown = (box * page.rotation_matrix).normalize()
                        if not area.contains((shown.tl + shown.br) / 2) or any(shown.intersects(t) for t in taken):
                            continue
                        if (f, i) in where:            # its own number
                            continue
                        own = [w for w in where if w[0] == f]
                        choice = own if own else where
                        if len(choice) != 1:
                            unclear.add(text)
                            continue
                        if len(result.references) >= MAX_REFERENCES:
                            result.notes.append(f"Only the first {MAX_REFERENCES} references are listed.")
                            return result
                        result.references.append(Reference(f, i, tuple(shown), text, *choice[0]))
        if unclear:
            result.notes.append("Left out because two sheets have the number: " + ", ".join(sorted(unclear)[:20]))
    finally:
        for f, doc in docs.items():
            if paths[f] not in opened:
                doc.doc.close()
    return result


def relative(target: str, source: str) -> str:
    """How a link in the file `source` names the file `target`. ValueError when there is no relative way."""
    try:
        path = os.path.relpath(os.path.abspath(target), os.path.dirname(os.path.abspath(source)))
    except ValueError:
        raise ValueError(f"{os.path.basename(target)} is on another drive, so it cannot be linked") from None
    return path.replace("\\", "/")


def add_links(doc: Document, references, own: int, outputs) -> tuple[int, list]:
    """Put the references of file `own` into `doc` (one undo step). `outputs` are the paths the files will have."""
    made, notes = 0, []
    with undo_step(doc):
        for ref in references:
            if ref.target_file == own:
                target = {"kind": "page", "page": ref.target_page, "x": None, "y": None, "zoom": 0.0}
            else:
                try:
                    path = relative(outputs[ref.target_file], outputs[own])
                except ValueError as e:
                    notes.append(str(e))
                    continue
                target = {"kind": "file", "path": path, "page": ref.target_page}
            xref = links.add(doc, ref.page, ref.rect, target)
            doc.doc.xref_set_key(xref, KEY, "true")
            made += 1
    return made, sorted(set(notes))


def marked(doc: Document) -> list:
    """[(page, xref)] of the links that an earlier run made."""
    pdf = doc.doc
    return [(i, x) for i in range(len(pdf)) for x, kind, _ in pdf.page_annot_xrefs(i)
            if kind == fitz.PDF_ANNOT_LINK and pdf.xref_get_key(x, KEY)[0] != "null"]


def remove_links(doc: Document) -> int:
    """Remove the links that batch linking made (one undo step)."""
    found = marked(doc)
    if found:
        with undo_step(doc):
            for pno, xref in found:
                links.remove(doc, pno, xref)
    return len(found)


def output_paths(paths, folder, suffix="") -> list:
    """Where the copies go: in `folder` (or beside each original) under names nothing else has."""
    taken: set = set()
    out = []
    for path in paths:
        stem, ext = os.path.splitext(os.path.basename(path))
        out.append(unique(os.path.join(folder or os.path.dirname(os.path.abspath(path)), stem + suffix + ext), taken))
    return out


def write(scan_result: Scan, references, outputs, *, replace=False, remove=False, progress=None) -> list:
    """Write every readable file with its links (or with the earlier links removed). `replace` changes the
    originals. Returns [(path, ok, message)]."""
    results = []
    paths = scan_result.paths
    for f, path in enumerate(paths):
        name = os.path.basename(path)
        if progress:
            progress(f"Writing {name}…", f, len(paths))
        if f in scan_result.problems:
            results.append((path, False, scan_result.problems[f]))
            continue
        target = path if replace else outputs[f]
        try:
            doc = _open(path)
            try:
                if doc.doc.is_repaired and replace:
                    raise ValueError("the file is damaged; it was not replaced")
                if remove:
                    count = remove_links(doc)
                    message, notes = f"{count} link(s) removed", []
                else:
                    count, notes = add_links(doc, [r for r in references if r.file == f], f, outputs if not replace
                                             else paths)
                    message = f"{count} link(s) added"
                if replace:
                    if count:
                        doc.save()
                else:
                    temp = temp_beside(target)
                    try:
                        doc.save(temp)
                        publish(temp, target)
                    finally:
                        if os.path.exists(temp):
                            os.remove(temp)
            finally:
                doc.doc.close()
            results.append((target, True, "; ".join([message, *notes])))
        except Exception as e:
            results.append((path, False, str(e) or type(e).__name__))
    return results
