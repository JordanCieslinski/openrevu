"""Sliding the page when the pointer rests near an edge of it, so that a line or a shape can be carried on
past what is on screen while zoomed in."""
from __future__ import annotations

import time

from PySide6.QtCore import Property, QObject, QPointF, QRectF, QTimer, Signal, Slot

from .editor import POINTING

BAND = 48                  # screen pixels from the edge
DWELL = 0.35               # seconds the pointer must stay there before the page moves
SLOW, FAST = 60, 1100      # screen pixels a second: at the inner side of the band, and at the edge
MARGIN = 12                # shown beyond the end of the page


class EdgeSlide(QObject):
    changed = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.backend = backend
        self._blocked = False              # a sheet or a menu is open, or the window is not in front
        self._covered = [0.0, 0.0, 0.0]    # left, top and right of the window, where there is no page to see
        self._panels: list = []            # rectangles of what floats over the page
        self._since = None                 # when the pointer came to the edge
        self._last = 0.0
        self._rest = [0.0, 0.0]            # movement still short of a whole pixel
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self.tick)

    def _set_blocked(self, value):
        self._blocked = value
        if value:
            self.stop()
        self.changed.emit()

    def _set_covered(self, value):
        self._covered = [float(v) for v in _plain(value)]
        self.changed.emit()

    def _set_panels(self, value):
        self._panels = [QRectF(*map(float, r)) for r in _plain(value)]
        self.changed.emit()

    blocked = Property(bool, lambda self: self._blocked, _set_blocked, notify=changed)
    covered = Property("QVariantList", lambda self: self._covered, _set_covered, notify=changed)
    panels = Property("QVariantList", lambda self: [[r.x(), r.y(), r.width(), r.height()] for r in self._panels],
                      _set_panels, notify=changed)

    def region(self):
        """The part of the window where the page can be seen."""
        left, top, right = self._covered
        view = self.backend.view
        return QRectF(left, top, view._w - left - right, view._h - top)

    def push(self, x, y):
        """(-1..1, -1..1): how hard the pointer at (x, y) pushes against the edges of the page area."""
        area, at = self.region(), QPointF(x, y)
        if not area.contains(at) or any(r.contains(at) for r in self._panels):
            return 0.0, 0.0

        def axis(value, low, high):
            if value - low < BAND:
                return (value - low) / BAND - 1
            return 1 - (high - value) / BAND if high - value < BAND else 0.0
        return axis(x, area.left(), area.right()), axis(y, area.top(), area.bottom())

    def wanted(self) -> bool:
        """Whether something is being drawn, measured or dragged."""
        b = self.backend
        if self._blocked or not b.document or b._text.get("active") or b._zoom_box:
            return False
        drag = b._drag
        if drag:
            return drag["kind"] not in ("pan", "zoom", "text") and (drag["kind"] == "draw" or drag["moved"])
        return b.tool not in POINTING

    def pointer(self, x, y):
        """The pointer is at (x, y)."""
        if not any(self.push(x, y)) or not self.wanted():
            self.stop()
        elif self._since is None:
            self._since = self._last = time.monotonic()
            self._timer.start()

    @Slot()
    def stop(self):
        self._timer.stop()
        self._since = None
        self._rest = [0.0, 0.0]

    def _page(self, x, y):
        """The page being worked on: it is the one whose end the slide stops at."""
        b = self.backend
        if b._drag and "page" in b._drag:
            return b._drag["page"]
        if b._draft:
            return b._draft[0]
        where = b.view.page_at(*b.view.to_world(x, y), nearest=True)
        return where[0] if where else None

    def tick(self):
        b, now = self.backend, time.monotonic()
        hover = b._hover
        if not hover or not self.wanted():
            return self.stop()
        push = self.push(*hover[:2])
        pno = self._page(*hover[:2])
        if not any(push) or pno is None:
            return self.stop()
        dt, self._last = min(now - self._last, 0.05), now
        if now - self._since < DWELL:
            return
        view, area = b.view, self.region()
        w, h = view.pages[pno][2:]
        near, far = view.page_to_screen(pno, (0, 0)), view.page_to_screen(pno, (w, h))
        step = []
        for axis, (force, low, high) in enumerate(zip(push, (area.left(), area.top()),
                                                      (area.right(), area.bottom()))):
            d = (SLOW + (FAST - SLOW) * force * force) * dt * ((force > 0) - (force < 0))
            d = min(d, max(0.0, far[axis] + MARGIN - high)) if d > 0 else max(d, min(0.0, near[axis] - MARGIN - low))
            self._rest[axis] = self._rest[axis] + d if d else 0.0
            step.append(int(self._rest[axis] * view.dpr) / view.dpr)
            self._rest[axis] -= step[-1]
        if not any(step):
            return
        view.scroll_by(*step)
        b.pointerMoved(*hover)              # the preview line and the snap go with the page


def _plain(value):
    return value.toVariant() if hasattr(value, "toVariant") else value
