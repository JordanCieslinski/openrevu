"""Set Scale: what the scale is for (this page, all pages or a detail window), where it comes from (a preset or a
known distance), and the question about measurements that are already there."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import Property, QObject, Signal, Slot

from openrevu import scale_ops
from openrevu.scale_setup import PRESETS

PICKING = ("scaleWindow", "calibrate")


class ScaleFlow(QObject):
    changed = Signal()
    updateQuestion = Signal(int)                # how many measurements the new scale reaches
    editRequested = Signal()                    # a window's Change was clicked: the sheet, for that one

    def __init__(self, backend):
        super().__init__(backend)
        self.backend = backend
        self._open = False                      # the sheet is showing
        self._apply = None                      # "page", "all", "window" or "change"; None: this page
        self._rect = None                       # (page, rectangle) of the window being made
        self._index = None                      # the window being changed
        self._preset = None
        self._pending = None                    # the change waiting for the answer about measurements
        backend.stateChanged.connect(self.changed)
        backend.selectionChanged.connect(self.changed)
        backend.toolChanged.connect(self._tool_changed)

    def _set_open(self, value):
        if value != self._open:
            self._open = value
            self.changed.emit()

    sheetOpen = Property(bool, lambda self: self._open, _set_open, notify=changed)
    changing = Property(bool, lambda self: self._apply == "change", notify=changed)

    def _get_windows(self):
        """The detail windows, in world units, while a scale is being set."""
        b = self.backend
        if not b.document or not (self._open or b.tool == "scaleWindow" or (b.tool == "calibrate" and self._apply)):
            return []
        out = []
        for index, pno, rect, scale in scale_ops.windows(b.document):
            if pno < len(b.view.pages):
                x, y = b.view.page_to_world(pno, (rect.x0, rect.y0))
                out.append({"index": index, "x": float(x), "y": float(y), "w": rect.width, "h": rect.height,
                            "text": scale_ops.scale_name(scale)})
        return out

    windows = Property("QVariantList", _get_windows, notify=changed)

    def _tool_changed(self):
        if self.backend.tool not in PICKING or (self.backend.tool == "calibrate" and self._apply == "window"
                                                and not self._rect):
            self.reset()
        self.changed.emit()

    @Slot()
    def reset(self):
        self._apply = self._rect = self._index = self._preset = None
        self.changed.emit()

    @Slot()
    def cancel(self):
        """Forget what was being set, and put down the tool that was picking for it."""
        if self.backend.tool in PICKING:
            self.backend.setTool("pan")
        self.reset()

    def leave(self):
        """Another file is being shown: what was being picked belonged to this one."""
        if self._apply or self.backend.tool == "scaleWindow":
            self.cancel()
        self._pending = None

    # --- from the sheet ---
    @Slot(str, str)
    def choose(self, preset, apply):
        """OK on the sheet. `preset` is a name, or "" to measure a known distance; `apply` is "page", "all" or
        "window" (ignored while a window is being changed)."""
        b = self.backend
        if not b.document:
            return
        if self._apply != "change":
            self.reset()
            self._apply = apply
        self._preset = preset or None
        if self._apply == "window":
            self._pick("scaleWindow", "Drag a rectangle around the detail.")
        elif preset:
            self.finish(PRESETS[preset])
        else:
            self._pick("calibrate", "Draw a line of known length.")

    def _pick(self, tool, message):
        keep = self._apply, self._rect, self._index, self._preset
        self.backend.setTool(tool)
        self._apply, self._rect, self._index, self._preset = keep
        self.changed.emit()
        self.backend.message.emit(message)

    def picked(self, pno, a, b):
        """The rectangle of a new window was dragged."""
        rect = tuple(fitz.Rect(a, b).normalize())
        self._apply, self._rect = "window", (pno, rect)
        if self._preset:
            self.finish(PRESETS[self._preset])
        else:
            self._pick("calibrate", "Now draw a line of known length inside the window.")

    @Slot(int)
    def change(self, index):
        self.backend.setTool("pan")
        self._apply, self._index = "change", index
        self.changed.emit()
        self.editRequested.emit()

    @Slot(int)
    def delete(self, index):
        self.backend.setTool("pan")
        self._request({"what": "delete", "index": index})

    # --- making the change ---
    def finish(self, scale, pno=None):
        """A scale was chosen or measured (on page `pno`): put it where it was wanted."""
        what = self._apply or "page"
        change = {"what": what, "scale": scale}
        if what == "page":
            change["pno"] = self.backend.view.currentPage if pno is None else pno
        elif what == "window":
            change["pno"], change["rect"] = self._rect
        elif what == "change":
            change["index"] = self._index
        self.reset()
        self._request(change)

    def _request(self, change):
        try:
            count = scale_ops.affected(self.backend.document, **change)
        except Exception as error:                      # e.g. the window was undone meanwhile
            self.backend.message.emit(str(error))
            return
        if count:
            self._pending = self.backend._current, change
            self.backend.setTool("pan")
            self.updateQuestion.emit(count)
        else:
            self._make(change, False)

    @Slot(str)
    def answer(self, how):
        """"update" the measurements, "keep" their values, or "cancel" the change."""
        pending, self._pending = self._pending, None
        if pending and how != "cancel" and pending[0] is self.backend._current:
            self._make(pending[1], how == "update")

    def _make(self, change, recalculate):
        b = self.backend
        try:
            scale_ops.apply(b.document, recalculate=recalculate, **change)
        except Exception as error:
            b.message.emit(str(error))
        b.setTool("pan")
        b._after_edit(None)
        self.changed.emit()
