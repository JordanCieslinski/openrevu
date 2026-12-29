"""Find text on a page and in its markups, with the context and the exact place. No Qt: the folder search runs
this in a separate process, and each match is a plain dict."""
from __future__ import annotations

import os
import re

import pymupdf as fitz

from .markup_meta import LABEL_KEY

MAX_HITS = 2000
MAX_FILES = 2000
MAX_DIRS = 2000
MAX_BYTES = 200 * 1024 * 1024
MAX_PAGES = 3000
CONTEXT = 40
FLAGS = fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP     # ligatures are spelled out


def pattern(query: str, *, case=False, whole=False):
    words = query.split()
    if not words:
        raise ValueError("type something to search for")
    body = r"\s+".join(map(re.escape, words))
    if whole:
        body = rf"(?<!\w){body}(?!\w)"
    return re.compile(body, 0 if case else re.IGNORECASE)


def _found(regex, text):
    for m in regex.finditer(text):
        before = text[max(0, m.start() - CONTEXT):m.start()]
        after = text[m.end():m.end() + CONTEXT]
        yield m, {"before": before.lstrip(), "match": m.group(), "after": after.rstrip()}


def _one_line(text):
    return " ".join(text.split())


def _page_text(page):
    """The text of the page and of its form fields, in visual coordinates. Page.get_text also reads the text
    boxes among the markups, which are searched as markups."""
    m = fitz.mupdf
    text = m.FzStextPage(m.fz_bound_page(page.this))
    options = m.FzStextOptions()
    options.flags = FLAGS
    device = m.fz_new_stext_device(text, options)
    m.fz_run_page_contents(page.this, device, m.FzMatrix(), m.FzCookie())
    m.fz_run_page_widgets(page.this, device, m.FzMatrix(), m.FzCookie())
    m.fz_close_device(device)
    return fitz.TextPage(text).extractRAWDICT()


def _text_hits(page, regex):
    text, where, lines = [], [], []          # where[i] is (line number, char) or None for a line break
    for block in _page_text(page)["blocks"]:
        for line in block.get("lines", ()):
            n = len(lines)
            lines.append(line)
            for span in line["spans"]:
                for char in span["chars"]:
                    text.append(char["c"])
                    where.append((n, span, char))
            text.append(" ")
            where.append(None)
    for m, hit in _found(regex, "".join(text)):
        by_line: dict = {}
        for w in where[m.start():m.end()]:
            if w:
                by_line.setdefault(w[0], []).append(w[1:])
        quads = []
        for n, chars in by_line.items():
            direction = lines[n]["dir"]
            a = fitz.recover_char_quad(direction, *chars[0])
            b = fitz.recover_char_quad(direction, *chars[-1])
            quads.append(fitz.Quad(a.ul, b.ur, a.ll, b.lr))
        if not quads:
            continue
        box = fitz.Rect()
        for q in quads:
            box |= q.rect
        yield {"kind": "text", "quads": [tuple(tuple(p * page.derotation_matrix) for p in q) for q in quads],
               "rect": tuple(box), **hit}


def _markup_hits(page, regex):
    doc = page.parent
    for a in page.annots() or []:
        if a.type[1] in ("Popup", "Link", "Widget", "Redact") or doc.xref_get_key(a.xref, "OR_Parent")[0] != "null":
            continue
        info = a.info
        label = doc.xref_get_key(a.xref, LABEL_KEY)
        parts = [info.get("content", ""), info.get("subject", ""), label[1] if label[0] == "string" else ""]
        seen = set()
        for part in parts:
            part = _one_line(part)
            if part in seen:
                continue
            seen.add(part)
            for _m, hit in _found(regex, part):
                yield {"kind": "markup", "quads": [tuple(tuple(p) for p in a.rect.quad)],
                       "rect": tuple(a.rect * page.rotation_matrix), "type": info.get("subject") or a.type[1], **hit}


def search_page(page, regex, *, text=True, markups=True):
    if text:
        yield from _text_hits(page, regex)
    if markups:
        yield from _markup_hits(page, regex)


def pdf_files(folder, subfolders=False):
    """(the PDFs, notes about what was left out). The walk is bounded and does not follow folder links."""
    files, notes, todo, seen = [], [], [folder], 0
    while todo:
        here = todo.pop(0)
        seen += 1
        try:
            entries = sorted(os.scandir(here), key=lambda e: e.name.lower())
        except OSError as e:
            notes.append(f"{here}: {e.strerror or e}")
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if subfolders and not entry.is_symlink() and len(todo) + seen < MAX_DIRS:
                        todo.append(entry.path)
                elif entry.name.lower().endswith(".pdf") and entry.is_file():
                    if len(files) >= MAX_FILES:
                        notes.append(f"Only the first {MAX_FILES} PDFs are searched.")
                        return files, notes
                    files.append(entry.path)
            except OSError as e:
                notes.append(f"{entry.path}: {e.strerror or e}")
    return files, notes


def search_file(path, regex, *, text=True, markups=True, room=MAX_HITS):
    """(hits, note) for one file. Raises for a file that cannot be read."""
    if os.path.getsize(path) > MAX_BYTES:
        raise ValueError(f"larger than {MAX_BYTES // (1024 * 1024)} MB")
    with open(path, "rb") as f:
        data = f.read(MAX_BYTES)
    if not data.lstrip()[:1024].__contains__(b"%PDF"):
        raise ValueError("not a PDF file")
    hits, note = [], ""
    with fitz.open("pdf", data) as doc:
        if doc.needs_pass:
            raise ValueError("password protected")
        if not len(doc):
            raise ValueError("no pages can be read")
        if len(doc) > MAX_PAGES:
            note = f"only the first {MAX_PAGES} pages were searched"
        for pno in range(min(len(doc), MAX_PAGES)):
            for hit in search_page(doc[pno], regex, text=text, markups=markups):
                hits.append({**hit, "page": pno})
                if len(hits) >= room:
                    return hits, note
    return hits, note


def folder_worker(conn, files, start, query, options, room):
    with conn:
        regex = pattern(query, case=options["case"], whole=options["whole"])
        for i in range(start, len(files)):
            conn.send(("file", i))
            try:
                hits, note = search_file(files[i], regex, text=options["text"], markups=options["markups"], room=room)
            except Exception as e:             # one bad file must not stop the search
                conn.send(("bad", i, str(e) or type(e).__name__))
                continue
            room -= len(hits)
            conn.send(("hits", i, hits, note))
            if room <= 0:
                break
        conn.send(("done",))
