"""The color dropper: a click on the drawing gives its color to the selected markups. backend.dropper.

It reads the pictures that are on screen, markups included, so nothing has to be drawn for it."""
from __future__ import annotations

import time

from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtGui import QGuiApplication

REACH = 2               # pixels looked at on each side of the pointer
NEAR = 10               # colors this close (0 to 255, in each of red, green and blue) are taken as one
HINT = "Click a color on the drawing. Esc cancels."
PROPERTIES = ("color", "fill", "labelColor", "labelFill")


def _alike(a, b) -> bool:
    return all(abs(x - y) <= NEAR for x, y in zip(a, b))


def ink(rows):
    """The color (red, green, blue) that is meant at the middle of these rows of pixels. The edge of a thin line or a
    letter is a mix with the paper beside it: then the unmixed color next to it is the one."""
    half = len(rows) // 2
    centre = rows[half][half]
    pixels = [p for row in rows for p in row if p]
    same = [[p is not None and _alike(p, centre) for p in row] for row in rows]
    # Two by two of one color is an area, or the paper itself. A mixed edge is one pixel wide.
    if any(same[j][i] and same[j][i + 1] and same[j + 1][i] and same[j + 1][i + 1]
           for j in (half - 1, half) for i in (half - 1, half)):
        alike = [p for p in pixels if _alike(p, centre)]
        return tuple(round(sum(p[i] for p in alike) / len(alike)) for i in range(3))
    # What the line or letter is on: the color there is most of. About as much of two is the edge of something wide,
    # and then the lighter one is the paper.
    counts = {p: sum(_alike(p, q) for q in pixels) for p in set(pixels)}
    most = max(counts.values())
    ground = max((p for p, n in counts.items() if 3 * n >= 2 * most), key=lambda p: (sum(p), p))
    way = [c - g for c, g in zip(centre, ground)]
    size = sum(v * v for v in way)
    best, furthest = centre, 1.0
    for p in counts if size else ():
        other = [c - g for c, g in zip(p, ground)]
        times = sum(a * b for a, b in zip(way, other)) / size
        # further from the ground, in the same direction
        if times > furthest and all(abs(a * times - b) <= NEAR * max(1.0, times) for a, b in zip(way, other)):
            best, furthest = p, times
    return best


class Dropper(QObject):
    changed = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self._for = ""                  # the property the color is for, while one is being picked
        self._selection: list = []      # and the markups
        self._at = None                 # where the pointer is, on screen
        self._color = None              # the color there, 0 to 255
        self._picked = (0.0, 0.0, 0.0)  # when the last one was taken, and where
        backend.view.moved.connect(self._look)

    hint = Property(str, lambda self: HINT, constant=True)
    active = Property(bool, lambda self: bool(self._for), notify=changed)
    shown = Property(bool, lambda self: bool(self._for and self._color), notify=changed)
    x = Property(float, lambda self: self._at[0] if self._at else 0.0, notify=changed)
    y = Property(float, lambda self: self._at[1] if self._at else 0.0, notify=changed)
    color = Property(str, lambda self: "#%02x%02x%02x" % self._color if self._color else "#ffffff", notify=changed)

    @Slot(str)
    def start(self, name):
        """The next click on the drawing gives its color to property `name` of what is selected."""
        b = self.b
        if name not in PROPERTIES or not b.document or b._blocked():
            return
        b.commitText(b._text.get("text", ""))
        b._cancel_drag()
        b.closeZoomBox()
        b._show_cue(None)
        b.slide.stop()
        if not b._selection:
            return
        self._for, self._selection = name, list(b._selection)
        self._at = self._color = None
        self.changed.emit()
        b.message.emit(HINT)

    @Slot()
    def stop(self):
        if self._for:
            self._for, self._selection = "", []
            self._at = self._color = None
            self.changed.emit()

    def follow(self, selection):
        """Something else was selected, or nothing: the color has nowhere to go."""
        if self._for and selection != self._selection:
            self.stop()

    def moved(self, x, y):
        self._at = (x, y)
        self._look()

    def left(self):
        self._at = None
        self._look()

    def _look(self):
        if self._for:
            self._color = self._read(*self._at) if self._at else None
            self.changed.emit()

    def _read(self, x, y):
        found = self.b.view.pixels(x, y, REACH)
        return ink(found) if found else None

    def press(self, x, y):
        """Take the color at this point. Beside the pages there is none, and it goes on."""
        self.moved(x, y)
        if not self._color:
            return
        name, color = self._for, [v / 255 for v in self._color]
        self._picked = time.monotonic(), x, y
        self.stop()
        self.b.setSelectionProperty(name, color)

    def again(self, x, y) -> bool:
        """Whether this is the second click of a double-click that took a color. It means nothing."""
        when, px, py = self._picked
        return (1000 * (time.monotonic() - when) < QGuiApplication.styleHints().mouseDoubleClickInterval()
                and max(abs(x - px), abs(y - py)) <= 8)
