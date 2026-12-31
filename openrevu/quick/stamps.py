"""The Stamp tool: backend.stamps. The list, the folder it reads, the chosen stamp and its ghost under the pointer."""
from __future__ import annotations

import multiprocessing
import os
import time
from datetime import date

import pymupdf as fitz
from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage

from openrevu import stamp_library

from . import stamp_art
from .models import Rows

PATIENCE = 15.0          # seconds one file may take before it is given up


class Stamps(QObject):
    folderChanged = Signal()
    ghostChanged = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.backend = backend
        self.rows = Rows(["key", "heading", "name", "source", "problem", "note"], self)
        self.images: dict = {}                  # picture id -> QImage, for image://stamp/<id>
        self.chosen = ""                        # the key of the stamp in hand
        self._ghost: dict = {}
        self._known: dict = {}                  # key -> (file stamp, picture id, width, height, problem)
        self._stamped: dict = {}                # the file stamps of what is being asked for
        self._waiting: list = []                # keys the helper has still to answer, in order
        self._helper = None
        self._pipe = None
        self._heard = 0.0
        self._next = 0
        self._poll = QTimer(self, interval=30)
        self._poll.timeout.connect(self._listen)

    # --- the folder ---
    def _folder(self) -> str:
        chosen = self.backend.settings.get("stampFolder")
        return chosen if isinstance(chosen, str) and chosen else stamp_library.stamps_dir()

    folder = Property(str, _folder, notify=folderChanged)
    folderUrl = Property(QUrl, lambda self: QUrl.fromLocalFile(self._folder()), notify=folderChanged)
    model = Property(QObject, lambda self: self.rows, constant=True)

    @Slot("QVariant")
    def setFolder(self, value):
        path = value.toLocalFile() if isinstance(value, QUrl) else str(value)
        if path:
            self.backend.settings.set("stampFolder", path)
            self.folderChanged.emit()
            self.refresh()

    @Slot()
    def openFolder(self):
        try:
            os.makedirs(self._folder(), exist_ok=True)         # the usual one is made only when wanted
        except OSError as error:
            self.backend.message.emit(f"Could not open the stamp folder: {error}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._folder()))

    # --- the list ---
    @Slot()
    def refresh(self):
        """Read the folder again (each time the list opens). Pictures of unchanged files are kept."""
        if self.backend._tool == "stamp":
            self.backend.setTool("pan")         # the file in hand may have changed or gone: pick again
        self._stop()
        rows, wanted = [], []

        def heading(text, note=""):
            rows.append({"key": f"heading:{len(rows)}", "heading": text, "name": "", "source": "", "problem": "",
                         "note": note})

        def add(key, name, stamped):
            known = self._known.get(key)
            if not known or known[0] != stamped:
                if known:
                    self.images.pop(known[1], None)
                self._known.pop(key, None)
                known = None
                wanted.append((key, stamped))
            rows.append({"key": key, "heading": "", "name": name, "source": self._source(known and known[1]),
                         "problem": known[4] if known else "", "note": ""})

        groups = stamp_art.listing(self._folder())
        if not any(title == "" for title, _ in groups):
            heading("Your stamps", "" if groups else "No stamps in this folder yet. Put PDF, PNG, JPG or SVG files "
                                                     "in it, or choose another folder.")
        for title, paths in groups:
            heading(title or "Your stamps")
            for path in paths:
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                add("file:" + path, os.path.splitext(os.path.basename(path))[0],
                    (stat.st_mtime_ns, stat.st_size, date.today()))         # today's date may be in the picture
        heading("Built in")
        for name in stamp_art.BUILT_IN:
            add("builtin:" + name, name, date.today())       # {date} is in the picture
        self.rows.reset(rows)
        self._stamped = dict(wanted)
        self._start([key for key, _ in wanted])

    @staticmethod
    def _source(ident):
        return f"image://stamp/{ident}" if ident else ""

    def _start(self, keys):
        self._waiting = keys
        if not keys:
            return
        context = multiprocessing.get_context("spawn")
        self._pipe, sender = context.Pipe(duplex=False)
        self._helper = context.Process(target=stamp_art.pictures, args=(sender, keys), daemon=True)
        self._helper.start()
        sender.close()
        self._heard = time.monotonic() + PATIENCE           # it has to start first
        self._poll.start()

    def _stop(self):
        self._poll.stop()
        if self._helper:
            if self._helper.is_alive():
                self._helper.kill()
            self._helper.join()
            self._helper.close()
            self._pipe.close()
            self._helper = self._pipe = None
        self._waiting = []

    def _listen(self):
        dead = False
        try:
            while self._waiting and self._pipe.poll():
                key, made, problem = self._pipe.recv()
                self._arrived(key, made, problem)
                self._heard = time.monotonic()
        except (EOFError, OSError):
            dead = True
        if not self._waiting:
            self._stop()
        elif dead or time.monotonic() - self._heard > PATIENCE:
            # the helper died or is stuck on this file: give it up and go on with the others
            rest = self._waiting[1:]
            self._arrived(self._waiting[0], None, "This file could not be read.")
            self._stop()
            self._start(rest)

    def _arrived(self, key, made, problem):
        self._waiting.remove(key)
        ident, width, height = "", 0.0, 0.0
        if made:
            png, width, height = made
            self._next += 1
            ident = str(self._next)
            self.images[ident] = QImage.fromData(png, "PNG")
        self._known[key] = (self._stamped.get(key, ()), ident, width, height, problem)
        self.rows.update(key, source=self._source(ident), problem=problem)

    busy = property(lambda self: bool(self._waiting))

    # --- the stamp in hand ---
    @Slot(str, result=bool)
    def choose(self, key):
        """Take the stamp of a row. False if its picture is not there."""
        known = self._known.get(key)
        if not known or not known[1] or not self.backend.document:
            return False
        self.chosen = key
        self.backend.setTool("stamp")
        return True

    def rect(self, pno, start, end=None, size=None):
        """Where the chosen stamp goes, in page coordinates: centred on `start` at its natural size, or with `end`
        fitted into the box dragged from `start`, proportions kept. `size`: of the artwork, if not its picture's."""
        bounds = fitz.Rect(self.backend.document._page(pno).rect)
        width, height = size or self._known[self.chosen][2:4]
        if end and abs(end[0] - start[0]) > 3 and abs(end[1] - start[1]) > 3:
            scale = min(abs(end[0] - start[0]) / width, abs(end[1] - start[1]) / height)
            x = start[0] if end[0] > start[0] else start[0] - width * scale
            y = start[1] if end[1] > start[1] else start[1] - height * scale
            return stamp_library.fit_stamp(bounds, width, height, (x, y, x + width * scale, y + height * scale))
        return stamp_library.fit_stamp(bounds, width, height, start)

    def place(self, pno, start, end=None):
        """One undo step. Returns (xref, rectangle)."""
        document = self.backend.document
        made, text = stamp_art.art(self.chosen, document, pno)
        with made:
            # the time in it may be longer now than in its picture
            where = self.rect(pno, start, end, (made[0].rect.width, made[0].rect.height))
            annot = stamp_library.place_art(document, made, pno, tuple(where), content=text)
        return annot.xref, tuple(where)

    ghost = Property("QVariantMap", lambda self: self._ghost, notify=ghostChanged)

    def show_ghost(self, pno, start, end=None):
        r = self.rect(pno, start, end)
        x, y = self.backend.view.page_to_world(pno, (r.x0, r.y0))
        self._set_ghost({"source": self._source(self._known[self.chosen][1]), "x": x, "y": y, "w": r.width,
                         "h": r.height})

    def hide_ghost(self):
        self._set_ghost({})

    def _set_ghost(self, ghost):
        if ghost != self._ghost:
            self._ghost = ghost
            self.ghostChanged.emit()

    def shutdown(self):
        self._stop()
