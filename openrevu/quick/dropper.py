"""The color dropper: a click on the drawing gives its color to the selected markups. backend.dropper.

It reads the pictures that are on screen, markups included, so nothing has to be drawn for it."""
from __future__ import annotations

import time
from collections import Counter

from PySide6.QtCore import Property, QObject, Signal, Slot

REACH = 2               # pixels looked at on each side of the pointer
NEAR = 10               # colors this close (0 to 255, in each of red, green and blue) are taken as one
PROPERTIES = ("color", "fill", "labelColor", "labelFill")


def _alike(a, b) -> bool:
    return all(abs(x - y) <= NEAR for x, y in zip(a, b))


def ink(pixels, centre):
    """The color (red, green, blue) that is meant at `centre`, among the `pixels` around it. The edge of a thin line
    or a letter is a mix with the paper beside it: then the unmixed color next to it is the one."""
    same = [p for p in pixels if _alike(p, centre)]
    if 3 * len(same) >= len(pixels):                        # an area, or the paper itself
        return tuple(round(sum(p[i] for p in same) / len(same)) for i in range(3))
    ground = Counter(pixels).most_common(1)[0][0]
    way = [c - g for c, g in zip(centre, ground)]
    size = sum(v * v for v in way)
    best, furthest = centre, 1.0
    for p in set(pixels) if size else ():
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
        self._picked = 0.0              # when the last one was taken
        backend.view.moved.connect(self._look)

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
        b.message.emit("Click a color on the drawing. Esc cancels.")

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
        return ink(*found) if found else None

    def press(self, x, y):
        """Take the color at this point. Beside the pages there is none, and it goes on."""
        self.moved(x, y)
        if not self._color:
            return
        name, color = self._for, [v / 255 for v in self._color]
        self._picked = time.monotonic()
        self.stop()
        self.b.setSelectionProperty(name, color)

    @property
    def just_picked(self) -> bool:
        """The second click of a double-click that took a color means nothing."""
        return time.monotonic() - self._picked < 0.5
