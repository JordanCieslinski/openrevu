"""The render process. It owns a private copy of the open file and draws page content without markups.

PyMuPDF is not thread safe and a dense sheet takes a long time to draw, so this runs in its own process.
No Qt here. Pictures go back through one shared memory block that the parent owns.
"""
from __future__ import annotations

from collections import OrderedDict
from itertools import islice
from multiprocessing import connection, parent_process
from multiprocessing.shared_memory import SharedMemory

import pymupdf as fitz

from .compose import blank, draw

MAX_LISTS = 6            # parsed pages kept, over all documents
MAX_HITS = 100           # text search results


class Renderer:
    def __init__(self):
        self.doc, self.key, self.gen = None, None, 0
        self.docs, self.lists = {}, OrderedDict()       # key -> open document; (key, page) -> display list

    def open(self, gen, data, password, key=0, rotations=()):
        """Show document `key`. `data` is None when the parent knows it is still open here. Pages are turned to
        `rotations`."""
        if data is not None:
            self.drop(key)
            doc = fitz.open("pdf", data)
            if password:
                doc.authenticate(password)
            self.docs[key] = doc
        self.doc, self.key, self.gen = self.docs[key], key, gen
        for pno, rotation in enumerate(rotations[:len(self.doc)]):
            page = self.doc[pno]
            if page.rotation != rotation:
                page.set_rotation(rotation)
                self.lists.pop((key, pno), None)

    def drop(self, key):
        for held in [k for k in self.lists if k[0] == key]:
            del self.lists[held]
        doc = self.docs.pop(key, None)
        if doc:
            if doc is self.doc:
                self.doc = None
            doc.close()

    def list(self, pno):
        held = self.key, pno
        dl = self.lists.pop(held, None)
        if dl is None:
            dl = self.doc[pno].get_displaylist(annots=0)
        self.lists[held] = dl
        while len(self.lists) > MAX_LISTS:
            self.lists.popitem(last=False)
        return dl

    def render(self, pno, scale, clip, limit):
        """RGB picture of `clip` (device pixels at `scale`; None for the whole page), at most `limit` bytes."""
        dl = self.list(pno)
        area = (dl.rect * fitz.Matrix(scale, scale)).irect
        if clip:
            area &= fitz.IRect(clip)
        if area.is_empty or area.width * area.height * 3 > limit:
            raise ValueError("picture larger than the shared block, or empty")
        pix = blank(area, 255)
        draw(pix, dl.this, scale)
        return pix


def snap_lines(doc, pno, rotation):
    """The lines of a page for snapping, the page turned as the interface shows it."""
    from .snapping import pack
    # get_drawings reads annotations too: markups are snapped to from the live document, and may be gone by now
    doc.xref_set_key(doc.page_xref(pno), "Annots", "null")
    page = doc[pno]
    page.set_rotation(rotation)
    return pack(page)


def text_lines(page):
    """The text of a page for selecting: [(direction, [(character, box)])] in reading order, visual coordinates."""
    from openrevu.textsearch import _page_text
    from .textselect import reading_order
    out = []
    for block in _page_text(page)["blocks"]:
        for line in block.get("lines", ()):
            chars = [(c["c"], tuple(c["bbox"])) for span in line["spans"] for c in span["chars"]]
            direction = tuple(line["dir"])
            if min(map(abs, direction)) < 0.01:                 # upright or on its side
                out.append((direction, chars))
                continue
            quads = [fitz.recover_char_quad(direction, span, c) for span in line["spans"] for c in span["chars"]]
            out.append((direction, chars, [tuple(tuple(p) for p in (q.ul, q.ur, q.ll, q.lr)) for q in quads]))
    return reading_order(out)


class Search:
    """A text search, done one page per turn of the loop so that pictures are never kept waiting."""

    def __init__(self, renderer, ident, query):
        from openrevu.textsearch import pattern
        self.renderer, self.ident, self.regex = renderer, ident, pattern(query)
        self.page = self.found = 0

    def step(self, replies) -> bool:
        """Search one more page. False when there is nothing left to do."""
        from openrevu.textsearch import search_page
        if self.page < len(self.renderer.doc) and self.found < MAX_HITS:
            try:
                page = self.renderer.doc[self.page]
                hits = list(islice(search_page(page, self.regex, markups=False), MAX_HITS - self.found))
            except Exception:                             # a damaged page is skipped
                hits = []
            if hits:
                self.found += len(hits)
                replies.send(("found", self.ident, [(self.page, h["rect"], h["before"] + h["match"] + h["after"])
                                                    for h in hits]))
            self.page += 1
            return True
        replies.send(("searched", self.ident))
        return False


def run(requests, replies, shm_name, slot_size):
    """Serve requests until told to quit or until the app goes away."""
    shm = SharedMemory(name=shm_name)
    renderer = Renderer()
    search = None
    parent = parent_process()
    watch = [requests] + ([parent.sentinel] if parent else [])
    try:
        while True:
            ready = connection.wait(watch, 0 if search else None)
            if parent and parent.sentinel in ready:
                return                                    # the app ended or crashed
            if requests not in ready:
                if search and not search.step(replies):
                    search = None
                continue
            msg = requests.recv()
            kind = msg[0]
            if kind == "quit":
                return
            try:
                if kind == "open":
                    search = None
                    renderer.open(*msg[1:])
                elif kind == "drop":
                    search = None
                    renderer.drop(msg[1])
                elif kind == "render":
                    ident, gen, slot, pno, scale, clip = msg[1:]
                    if gen != renderer.gen:
                        replies.send(("error", ident, "stale document"))
                        continue
                    pix = renderer.render(pno, scale, clip, slot_size)
                    start, size = slot * slot_size, pix.width * pix.height * 3
                    shm.buf[start:start + size] = pix.samples_mv
                    replies.send(("done", ident, pix.width, pix.height, pix.x, pix.y))
                elif kind == "text":
                    gen, pno = msg[1:]
                    if gen == renderer.gen:
                        try:
                            lines = text_lines(renderer.doc[pno])
                        except Exception:                 # a damaged page has no text to select
                            lines = []
                        replies.send(("text", gen, pno, lines))
                elif kind == "snap":                   # only the helper that does no drawing gets these
                    gen, pno, rotation = msg[1:]
                    if gen == renderer.gen:
                        try:
                            data = snap_lines(renderer.doc, pno, rotation)
                        except Exception:                 # a damaged page has nothing to snap to
                            data = (b"",) * 5
                        replies.send(("snap", gen, pno, rotation, data))
                elif kind == "search":
                    ident, gen, query = msg[1:]
                    search = Search(renderer, ident, query) if gen == renderer.gen and query else None
            except (EOFError, BrokenPipeError):
                return
            except Exception as error:                    # a damaged page must not end the process
                if kind == "render":
                    replies.send(("error", msg[1], str(error)))
                elif kind == "search":
                    replies.send(("searched", msg[1]))
    except (EOFError, OSError):
        return
    finally:
        shm.close()
