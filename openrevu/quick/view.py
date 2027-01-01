"""The drawing area: page layout, scrolling and zooming, and the pictures on screen.

World coordinates are PDF points: every page in visual coordinates (rotated and cropped, as shown), stacked
downwards and centred on x = 0. The whole world is one QML item, so scrolling and zooming only move and
scale it. Nothing here waits for a page to be drawn.
"""
from __future__ import annotations

import math
import time
from collections import OrderedDict

import numpy as np
from PySide6.QtCore import Property, QObject, QPointF, QRectF, QTimer, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtQuick import QQuickImageProvider

from .compose import Layer
from .models import Rows
from .render import RenderService

GAP = 16.0                     # points between pages
ZOOM_TIME = 0.16               # seconds a double-click zoom takes
TILE = 512                     # device pixels
BLOCK = 4                      # tiles per side asked for in one request
COARSE = 1400                  # long side of the first, coarse picture of a page
THUMB = 176                    # long side of a sidebar thumbnail
ZOOM_MIN, ZOOM_MAX = 0.05, 16.0
RAW_BUDGET = 96 * 1024 * 1024         # page pictures kept for reuse
STASH_BUDGET = 64 * 1024 * 1024       # and those of the tabs that are not shown, all together
PLACE = ("_zoom", "_sx", "_sy", "_fit", "_level", "_page", "_reserve", "_headroom")    # where a tab was left
SHOWN_BUDGET = 72 * 1024 * 1024       # composed pictures on screen (each is also a texture)
TICK_BUDGET = 0.006                   # seconds of composing per event loop turn


def page_state(document):
    """(rotation, width, height, content) of every page. `content` changes when what is drawn on the page does, or
    when another page takes its place; markups are not part of it."""
    out = []
    for pno in range(document.page_count):
        page = document.doc[pno]
        rect = page.rect
        content = page.xref, document.doc.xref_get_key(page.xref, "Contents")[1]
        out.append((page.rotation, rect.width, rect.height, content))
    return out


def _layout(state):
    y, pages = 0.0, []
    for _, width, height, _ in state:
        pages.append((-width / 2, y, width, height))
        y += height + GAP
    return pages


def _turned(point, size, degrees):
    """Where a point of a page of `size` is after the page is turned clockwise."""
    (x, y), (w, h) = point, size
    return {90: (h - y, x), 180: (w - x, h - y), 270: (y, w - x)}.get(degrees % 360, point)


class Pictures(QQuickImageProvider):
    """Hands finished pictures to QML: image://page/<number>."""

    def __init__(self, store):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self.store = store

    def requestImage(self, ident, size, requested):
        image = self.store.get(ident)
        if image is None:
            image = QImage(1, 1, QImage.Format_ARGB32_Premultiplied)
            image.fill(0)
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        return image


class PageView(QObject):
    moved = Signal()
    pageChanged = Signal()
    layoutChanged = Signal()
    floatingChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.service = RenderService(self)
        self.service.rendered.connect(self._rendered)
        self.service.failed.connect(self._failed)
        self.service.idle.connect(self.update_tiles)
        self.document = None
        self.layer = None
        self.pages: list = []                      # (x, y, width, height) in world units
        self.state: list = []                      # page_state of what is laid out
        self._password = None
        self._reshaped: set = set()                # keys whose pages are no longer those of the bytes they were opened from
        self.images: dict = {}                     # picture id -> QImage
        self.provider_store = self.images
        self.tiles = Rows(["key", "px", "py", "pw", "ph", "level", "source"], self)
        self.sheets = Rows(["key", "px", "py", "pw", "ph", "number", "title", "thumb"], self)
        self._raw: OrderedDict = OrderedDict()     # tile key -> (bytes, width, height, x, y)
        self._raw_bytes = 0
        self._key = None                           # which tab's document is shown
        self._places: dict = {}                    # key -> how its tab was left
        self._stash: OrderedDict = OrderedDict()   # key -> (page pictures, bytes), oldest first
        self._shown: dict = {}                     # tile key -> picture id
        self._compose: OrderedDict = OrderedDict()
        self._thumbs_wanted: set = set()
        self._broken: set = set()
        self._next_id = 0
        self._w, self._h, self._dpr = 800.0, 600.0, 1.0
        self._insets = (24.0, 72.0, 24.0, 24.0)
        self._zoom, self._sx, self._sy = 1.0, 0.0, 0.0
        self._level = 1.0
        self._page = 0
        self._fit = "width"                        # refit on resize until the user zooms
        self._reserve = 0.0                        # extra room on the right, to bring a selection out from under a panel
        self._headroom = 0.0                       # and above, to bring it down below one
        self._glide = [0.0, 0.0]                   # wheel distance still to travel
        self._glider = QTimer(self, interval=8)
        self._glider.timeout.connect(self._glide_step)
        self._zooming = None                       # (start, factor, screen point, world point, began)
        self._zoomer = QTimer(self, interval=8)
        self._zoomer.timeout.connect(self._zoom_step)
        self._floating = {"source": "", "px": 0.0, "py": 0.0, "pw": 0.0, "ph": 0.0, "opacity": 1.0}
        self._hidden: dict = {}                    # where markups are left out without a floating picture
        self._tick = QTimer(self)
        self._tick.setInterval(0)
        self._tick.timeout.connect(self._work)
        self._later = QTimer(self, singleShot=True, interval=16)
        self._later.timeout.connect(self.update_tiles)
        self._settle = QTimer(self, singleShot=True, interval=140)
        self._settle.timeout.connect(self._settled)

    # --- document ---
    def set_document(self, document, password=None, key=0):
        """Show `document`. A `key` shown before comes back where it was left."""
        self._leave()
        self.document = document
        self._key = key if document is not None else None
        if document is None:
            self.layoutChanged.emit()
            self.moved.emit()
            return
        self.layer = Layer(document)
        self._password = password
        place = self._places.pop(key, None)
        if place:
            self.state, self.pages, rows = place["state"], place["pages"], place["rows"]
            self._raw, self._raw_bytes = self._stash.pop(key, (OrderedDict(), 0))
        else:
            self.state = page_state(document)
            self.pages = _layout(self.state)
            rows = [self._sheet_row(i) for i in range(len(self.pages))]
        self._open_service()
        self.sheets.reset(rows)
        self.layoutChanged.emit()
        if place:
            self._come_back(place)
        else:
            self._page = 0
            self.fit_width()
        self.pageChanged.emit()

    def _open_service(self):
        document, key = self.document, self._key
        # the bytes it was opened from, unless pages have been added or removed since
        data = document._dump if key in self._reshaped else lambda: bytes(document.doc.stream)
        self.service.open(key, data, self._password, [page[0] for page in self.state])

    def reshaped(self, key) -> bool:
        """Whether the pages of document `key` differ from the bytes it was opened from, turning aside."""
        return key in self._reshaped

    def saved(self):
        """The document was written: saving renumbers its objects, but the pages look as they did."""
        if self.document is not None:
            self.state = page_state(self.document)

    def renew(self) -> bool:
        """Lay out and draw again what has changed about the pages themselves, keeping the reader on the same
        page. False if nothing has."""
        if self.document is None:
            return False
        state = page_state(self.document)
        if state == self.state:
            return False
        pno = min(self._page, len(self.pages) - 1)
        centre = self.area.center()
        wx, wy = self.to_world(centre.x(), centre.y())
        x, y, w, h = self.pages[pno]
        at = wx - x, wy - y

        def paper(rotation, width, height, content):
            return ((height, width) if rotation % 180 else (width, height)), content
        if len(state) != len(self.state) or any(paper(*a) != paper(*b) for a, b in zip(state, self.state)):
            count = max(len(state), len(self.state))
            turned = {i for i in range(count) if state[i:i + 1] != self.state[i:i + 1]}
            self._reshaped.add(self._key)
            self.service.forget(self._key)                 # its copy has the wrong pages: send the file again
            pno = min(pno, len(state) - 1)
        else:
            turned = {i for i, (a, b) in enumerate(zip(state, self.state)) if a != b}
            if pno in turned:
                at = _turned(at, (w, h), state[pno][0] - self.state[pno][0])
        self._zoomer.stop()
        self._glider.stop()
        self._glide = [0.0, 0.0]
        self.clear_floating()
        # pictures of the old way round go by the same names as the new ones: all of them must go
        for key in [k for k in self._raw if k[1] in turned]:
            self._raw_bytes -= len(self._raw.pop(key)[0])
        for key in [k for k in self._shown if k[1] in turned]:
            self.images.pop(self._shown.pop(key), None)
        for key in [k for k in self._compose if k[1] in turned]:
            del self._compose[key]
        self._broken = {k for k in self._broken if k[1] not in turned}
        self._thumbs_wanted = {p for p in self._thumbs_wanted if p < len(state)}
        thumbs = {row["key"]: row["thumb"] for row in self.sheets.rows}
        for p in turned:
            self.images.pop(thumbs.pop(p, "").rsplit("/", 1)[-1], None)
        self.state, self.pages = state, _layout(state)
        self._open_service()                               # a new generation: late pictures are thrown away
        self._publish()
        self.sheets.sync([self._sheet_row(i, thumbs.get(i, "")) for i in range(len(self.pages))])
        self.layoutChanged.emit()
        x, y = self.pages[pno][:2]
        self._page = pno
        if self._fit:
            self._fit_to(self._fit, False)
        if self._fit != "page":
            centre = self.area.center()
            if not self._fit:
                self._sx = (x + at[0]) * self._zoom - centre.x()
            self._sy = (y + at[1]) * self._zoom - centre.y()
            self._apply()
        self._page = pno                                   # the screen centre may say another page
        self.pageChanged.emit()
        return True

    def _come_back(self, place):
        for name in PLACE:
            setattr(self, name, place[name])
        if place["viewport"] != (self._w, self._h, self._dpr, self._insets):
            if self._fit:                                  # the window changed meanwhile
                (self.fit_width if self._fit == "width" else self.fit_page)(keep=True)
                return
            w, h = place["viewport"][:2]
            self._sx += (w - self._w) / 2
            self._sy += (h - self._h) / 2
        self.moved.emit()
        self._settle.start()
        self._later.start()

    def _leave(self):
        """Put the shown document aside, remembering where it was."""
        if self._key is not None:
            self._places[self._key] = {
                **{name: getattr(self, name) for name in PLACE}, "state": self.state, "pages": self.pages,
                "rows": [{**row, "thumb": ""} for row in self.sheets.rows],
                "viewport": (self._w, self._h, self._dpr, self._insets)}
            self._stash[self._key] = self._raw, self._raw_bytes
            self._stash.move_to_end(self._key)
            self._raw, self._raw_bytes = OrderedDict(), 0
            while self._stash and sum(size for _, size in self._stash.values()) > STASH_BUDGET:
                self._stash.popitem(last=False)
        self.clear()

    def page_of(self, key) -> int:
        """The page the reader is on in the tab `key`, shown or not."""
        return self._page if key == self._key else self._places.get(key, {}).get("_page", 0)

    def forget(self, key):
        """The tab was closed: drop everything kept for it."""
        if key == self._key:
            self._key = None
            self.clear()
        self._places.pop(key, None)
        self._stash.pop(key, None)
        self._reshaped.discard(key)
        self.service.forget(key)

    def _sheet_row(self, pno, thumb=""):
        x, y, w, h = self.pages[pno]
        record = self.document.sheet_info(pno, detect=False) or {}
        number = record.get("number") or self.document.doc[pno].get_label() or str(pno + 1)
        return {"key": pno, "px": x, "py": y, "pw": w, "ph": h, "number": number,
                "title": record.get("title") or "", "thumb": thumb}

    def refresh_rows(self):
        """Read the pages' names again: a label can change while the pages look the same."""
        if self.document is not None:
            self.sheets.sync([self._sheet_row(i, row["thumb"]) for i, row in enumerate(self.sheets.rows)])

    def clear(self):
        self.service.cancel()
        for timer in (self._glider, self._zoomer, self._tick, self._later, self._settle):
            timer.stop()
        self._glide = [0.0, 0.0]
        self.document = self.layer = None
        self.pages, self.state = [], []
        self.tiles.reset([])
        self.sheets.reset([])
        self.images.clear()
        self._raw.clear()
        self._raw_bytes = 0
        self._shown.clear()
        self._compose.clear()
        self._thumbs_wanted.clear()
        self._broken.clear()
        self.clear_floating()

    def shutdown(self):
        self._tick.stop()
        self._later.stop()
        self._settle.stop()
        self._glider.stop()
        self._zoomer.stop()
        self.service.shutdown()

    # --- transform ---
    zoom = Property(float, lambda self: self._zoom, notify=moved)
    sx = Property(float, lambda self: self._sx, notify=moved)
    sy = Property(float, lambda self: self._sy, notify=moved)
    currentPage = Property(int, lambda self: self._page, notify=pageChanged)
    floating = Property("QVariantMap", lambda self: self._floating, notify=floatingChanged)

    @property
    def dpr(self):
        return self._dpr

    def to_world(self, px, py):
        return (px + self._sx) / self._zoom, (py + self._sy) / self._zoom

    def to_screen(self, wx, wy):
        return wx * self._zoom - self._sx, wy * self._zoom - self._sy

    def on_screen(self, wx, wy):
        x, y = self.to_screen(wx, wy)
        return 0 <= x <= self._w and 0 <= y <= self._h

    def page_at(self, wx, wy, nearest=False):
        """(page, point in its visual coordinates), or None between pages."""
        best = None
        for pno, (x, y, w, h) in enumerate(self.pages):
            if x <= wx <= x + w and y <= wy <= y + h:
                return pno, (wx - x, wy - y)
            if nearest:
                d = math.hypot(max(x - wx, 0, wx - x - w), max(y - wy, 0, wy - y - h))
                if best is None or d < best[0]:
                    best = d, pno, (min(max(wx - x, 0), w), min(max(wy - y, 0), h))
        return best[1:] if best else None

    def page_to_world(self, pno, point):
        x, y = self.pages[pno][:2]
        return point[0] + x, point[1] + y

    def page_to_screen(self, pno, point):
        return self.to_screen(*self.page_to_world(pno, point))

    @Slot(float, float, float)
    def set_viewport(self, width, height, dpr):
        if width < 2 or height < 2:
            return
        if (width, height, dpr) == (self._w, self._h, self._dpr):
            return
        centre = self.to_world(self._w / 2, self._h / 2)
        self._w, self._h, self._dpr = width, height, dpr
        if self._fit:
            (self.fit_width if self._fit == "width" else self.fit_page)(keep=True)
        else:
            self._sx, self._sy = centre[0] * self._zoom - width / 2, centre[1] * self._zoom - height / 2
            self._apply()
        self._settle.start()

    @Slot(float, float)
    def smooth_scroll(self, dx, dy):
        """One notch of a mouse wheel, spread over a few frames."""
        self._glide[0] += dx
        self._glide[1] += dy
        if not self._glider.isActive():
            self._glider.start()
            self._glide_step()

    def _glide_step(self):
        step = [v * 0.22 if abs(v) > 2 else v for v in self._glide]
        self._glide = [v - s for v, s in zip(self._glide, step)]
        self.scroll_by(*step)
        if not any(self._glide):
            self._glider.stop()

    @Slot(float)
    def set_reserve(self, pixels):
        if pixels != self._reserve:
            self._reserve = pixels
            self._apply()

    @Slot(float)
    def set_headroom(self, pixels):
        if pixels != self._headroom:
            self._headroom = pixels
            self._apply()

    @Slot(float, float, float, float)
    def set_insets(self, left, top, right, bottom):
        if (left, top, right, bottom) != self._insets:
            self._insets = (left, top, right, bottom)
            if self._fit:
                (self.fit_width if self._fit == "width" else self.fit_page)(keep=True)
            else:
                self._apply()

    @property
    def area(self):
        """The part of the viewport not under floating panels."""
        left, top, right, bottom = self._insets
        return QRectF(left, top, max(1.0, self._w - left - right), max(1.0, self._h - top - bottom))

    def _clamp(self):
        if not self.pages:
            self._sx = self._sy = 0.0
            return
        z, area = self._zoom, self.area
        low = min(p[0] for p in self.pages) * z, self.pages[0][1] * z
        high = max(p[0] + p[2] for p in self.pages) * z, (self.pages[-1][1] + self.pages[-1][3]) * z

        before = self._sx

        def fit(value, lo, hi, start, size):
            smallest, largest = lo - start, hi - start - size
            if largest < smallest:
                return (smallest + largest) / 2
            return min(max(value, smallest), largest)

        self._sx = fit(self._sx, low[0], high[0], area.x(), area.width())
        if self._reserve:                          # only allows going further, never moves by itself
            self._sx = min(max(self._sx, before), max(self._sx, high[0] - area.x() - area.width() + self._reserve))
        before = self._sy
        self._sy = fit(self._sy, low[1], high[1], area.y(), area.height())
        if self._headroom:
            self._sy = max(min(self._sy, before), min(self._sy, low[1] - area.y() - self._headroom))

    def _apply(self):
        self._clamp()
        d = self._dpr
        self._sx, self._sy = round(self._sx * d) / d, round(self._sy * d) / d      # keep pictures on whole pixels
        self.moved.emit()
        current = self._current()
        if current != self._page:
            self._page = current
            self.pageChanged.emit()
        if not self._later.isActive():
            self._later.start()

    def _current(self):
        if not self.pages:
            return 0
        wy = self.to_world(0, self.area.center().y())[1]
        for pno, (_, y, _, h) in enumerate(self.pages):
            if wy <= y + h + GAP / 2:
                return pno
        return len(self.pages) - 1

    @Slot(float, float)
    def scroll_by(self, dx, dy):
        self._zoomer.stop()
        self._sx += dx
        self._sy += dy
        self._apply()

    @Slot(float, float, float)
    def zoom_at(self, factor, px, py):
        """Zoom about the viewport point (px, py)."""
        self._zoomer.stop()
        zoom = min(ZOOM_MAX, max(ZOOM_MIN, self._zoom * factor))
        if zoom == self._zoom:
            return
        wx, wy = self.to_world(px, py)
        self._zoom, self._fit = zoom, None
        self._sx, self._sy = wx * zoom - px, wy * zoom - py
        self._apply()
        self._settle.start()

    def glide_zoom(self, factor, px, py, world=None, smooth=True):
        """zoom_at, over a few frames: what was at (px, py), or the point `world`, ends up there."""
        aim = self._zooming[0] * self._zooming[1] if self._zoomer.isActive() else self._zoom
        self._zoomer.stop()
        self._glider.stop()                        # a wheel still gliding would end the zoom partway
        self._glide = [0.0, 0.0]
        factor = min(ZOOM_MAX, max(ZOOM_MIN, aim * factor)) / self._zoom
        if factor == 1:
            return
        self._zooming = (self._zoom, factor, (px, py), world or self.to_world(px, py), time.perf_counter())
        self._fit = None
        if smooth:
            self._zoomer.start()
        else:
            self._zoom_step(1.0)

    def _zoom_step(self, done=None):
        start, factor, (px, py), (wx, wy), began = self._zooming
        t = done if done is not None else min(1.0, (time.perf_counter() - began) / ZOOM_TIME)
        if t >= 1:
            self._zoomer.stop()
        self._zoom = start * factor ** (1 - (1 - t) ** 3)
        self._sx, self._sy = wx * self._zoom - px, wy * self._zoom - py
        self._apply()
        self._settle.start()                       # sharp pictures once it has come to rest

    def set_zoom(self, zoom):
        c = self.area.center()
        self.zoom_at(zoom / self._zoom, c.x(), c.y())

    @Slot()
    def fit_width(self, keep=False):
        self._fit_to("width", keep)

    def fit_page(self, keep=False, pno=None):
        if pno is not None:
            self._page = pno
        self._fit_to("page", keep)

    def _fit_to(self, how, keep):
        self._zoomer.stop()
        self._fit = how
        if not self.pages:
            return
        pno = self._page if self._page < len(self.pages) else 0
        x, y, w, h = self.pages[pno]
        area = self.area
        zoom = area.width() / w
        if how == "page":
            zoom = min(zoom, area.height() / h)
        offset = (self._sy + area.y()) / self._zoom - y
        self._zoom = min(ZOOM_MAX, max(ZOOM_MIN, zoom))
        self._sx = (x + w / 2) * self._zoom - area.center().x()
        if keep and how == "width":
            self._sy = (y + offset) * self._zoom - area.y()
        else:
            self._sy = y * self._zoom - area.y()
            if how == "page":
                self._sy -= (area.height() - h * self._zoom) / 2
        self._apply()
        self._settle.start()

    @Slot(int)
    def go_to(self, pno, rect=None):
        """Scroll to a page, or centre `rect` (visual coordinates of that page)."""
        if not 0 <= pno < len(self.pages):
            return
        self._zoomer.stop()
        x, y, w, h = self.pages[pno]
        area = self.area
        if rect is None:
            self._sy = y * self._zoom - area.y()
            self._sx = (x + w / 2) * self._zoom - area.center().x()
        else:
            self._sx = (x + (rect[0] + rect[2]) / 2) * self._zoom - area.center().x()
            self._sy = (y + (rect[1] + rect[3]) / 2) * self._zoom - area.center().y()
        self._apply()
        self._page = pno
        self.pageChanged.emit()

    @Slot(int)
    def page_step(self, step):
        self.go_to(min(max(self._page + step, 0), len(self.pages) - 1))

    # --- which pictures are wanted ---
    def _settled(self):
        self._level = round(self._zoom * self._dpr, 4)
        self.update_tiles()

    def _coarse_scale(self, pno):
        _, _, w, h = self.pages[pno]
        return round(min(COARSE / max(w, h), 4.0), 4)

    def _visible(self, margin):
        x0, y0 = self.to_world(-self._w * margin, -self._h * margin)
        x1, y1 = self.to_world(self._w * (1 + margin), self._h * (1 + margin))
        return x0, y0, x1, y1

    def _wanted(self):
        """Tile keys for the screen and a margin around it, nearest the middle first."""
        if not self.pages:
            return []
        x0, y0, x1, y1 = self._visible(0.15)
        cx, cy = self.to_world(self._w / 2, self._h / 2)
        coarse, sharp = [], []
        s = self._level
        for pno, (x, y, w, h) in enumerate(self.pages):
            if y > y1 or y + h < y0 or x > x1 or x + w < x0:
                continue
            cs = self._coarse_scale(pno)
            coarse.append(("c", pno, cs, 0, 0))
            if s <= cs * 1.2:
                continue
            size = TILE / s
            cols, rows = math.ceil(w * s / TILE), math.ceil(h * s / TILE)
            for ty in range(max(0, int((y0 - y) // size)), min(rows, int((y1 - y) // size) + 1)):
                for tx in range(max(0, int((x0 - x) // size)), min(cols, int((x1 - x) // size) + 1)):
                    far = math.hypot(x + (tx + .5) * size - cx, y + (ty + .5) * size - cy)
                    sharp.append((far, ("t", pno, s, tx, ty)))
        sharp.sort()
        limit = int(SHOWN_BUDGET // (TILE * TILE * 4))
        return coarse + [key for _, key in sharp[:limit]]

    @Slot()
    def update_tiles(self):
        if self.document is None:
            return
        wanted = self._wanted()
        for key in wanted:
            if key not in self._shown and key in self._raw:
                self._compose[key] = True
        self._prune(wanted)
        self._request(wanted)
        if self._compose and not self._tick.isActive():
            self._tick.start()

    def _request(self, wanted):
        jobs, blocks = {}, OrderedDict()
        for key in wanted:
            if key in self._raw or key in self._broken:
                if key in self._raw:
                    self._raw.move_to_end(key)
                continue
            kind, pno, s, tx, ty = key
            if kind == "c":
                jobs[key] = (pno, s, None)
            else:
                blocks.setdefault((pno, s, tx // BLOCK, ty // BLOCK), []).append((tx, ty))
        flying = [k for k in self.service.in_flight() if k[0] == "b"]
        for (pno, s, bx, by), tiles in blocks.items():
            tiles = [(tx, ty) for tx, ty in tiles
                     if not any(f[1] == pno and f[2] == s and f[3] <= tx < f[5] and f[4] <= ty < f[6] for f in flying)]
            if not tiles:
                continue
            x0, y0 = min(t[0] for t in tiles), min(t[1] for t in tiles)
            x1, y1 = max(t[0] for t in tiles) + 1, max(t[1] for t in tiles) + 1
            jobs[("b", pno, s, x0, y0, x1, y1)] = (pno, s, (x0 * TILE, y0 * TILE, x1 * TILE, y1 * TILE))
        for pno in sorted(self._thumbs_wanted):
            _, _, w, h = self.pages[pno]
            jobs[("m", pno)] = (pno, THUMB / max(w, h), None)
        self.service.request(jobs)

    def _prune(self, wanted):
        """Drop pictures that are off screen. Sharp pictures of an older zoom stay until the new ones are ready."""
        keep = set(wanted)
        complete = all(key in self._shown for key in wanted)
        if not complete:
            x0, y0, x1, y1 = self._visible(0.0)
            for key in self._shown:
                if key not in keep and key[0] == "t" and key[2] != self._level:
                    px, py, pw, ph = self._geometry(key)
                    if px < x1 and px + pw > x0 and py < y1 and py + ph > y0:
                        keep.add(key)
        for key in [k for k in self._shown if k not in keep]:
            self.images.pop(self._shown.pop(key), None)
        over = len(self._shown) - int(SHOWN_BUDGET // (TILE * TILE * 4)) - 8
        if over > 0:
            for key in [k for k in self._shown if k not in set(wanted)][:over]:
                self.images.pop(self._shown.pop(key), None)
        self._publish()

    def _geometry(self, key):
        kind, pno, s, tx, ty = key
        x, y, w, h = self.pages[pno]
        if kind == "c":
            return x, y, w, h
        raw = self._raw.get(key)
        width, height = (raw[1], raw[2]) if raw else (TILE, TILE)
        return x + tx * TILE / s, y + ty * TILE / s, width / s, height / s

    def _publish(self):
        rows = []
        for key, ident in self._shown.items():
            image = self.images[ident]
            px, py, pw, ph = self._geometry(key)
            if key[0] == "t":
                pw, ph = image.width() / key[2], image.height() / key[2]
            level = 0 if key[0] == "c" else 2 if key[2] == self._level else 1
            rows.append({"key": key, "px": px, "py": py, "pw": pw, "ph": ph, "level": level,
                         "source": "image://page/" + ident})
        self.tiles.sync(rows)

    # --- pictures coming in ---
    def _store(self, key, value):
        old = self._raw.pop(key, None)
        if old:
            self._raw_bytes -= len(old[0])
        self._raw[key] = value
        self._raw_bytes += len(value[0])
        while self._raw_bytes > RAW_BUDGET and len(self._raw) > 1:
            victim = next(iter(self._raw))
            self._raw_bytes -= len(self._raw.pop(victim)[0])

    def _rendered(self, key, data, width, height, x, y):
        if self.document is None:
            return
        if key[0] == "m":
            pno = key[1]
            self._thumbs_wanted.discard(pno)
            if pno < len(self.pages):
                self._store(key, (data, width, height, x, y))
                self._make_thumb(pno)
        elif key[0] == "c":
            self._store(key, (data, width, height, x, y))
            self._compose[key] = True
            self._compose.move_to_end(key, last=False)
        else:
            _, pno, s, tx0, ty0, tx1, ty1 = key
            block = np.frombuffer(data, np.uint8).reshape(height, width, 3)
            for ty in range(ty0, ty1):
                for tx in range(tx0, tx1):
                    left, top = tx * TILE - x, ty * TILE - y
                    if left >= width or top >= height or left < 0 or top < 0:
                        continue
                    part = block[top:top + TILE, left:left + TILE]
                    tile = ("t", pno, s, tx, ty)
                    self._store(tile, (part.tobytes(), part.shape[1], part.shape[0], tx * TILE, ty * TILE))
                    self._compose[tile] = True
        if not self._tick.isActive():
            self._tick.start()

    def _failed(self, key, message, retry):
        if retry:
            self._later.start()
        else:
            self._broken.add(key)
            if key[0] == "m":
                self._thumbs_wanted.discard(key[1])

    def _picture(self, key):
        """Compose one tile with its markups into a QImage."""
        data, width, height, x, y = self._raw[key]
        pno = key[1]
        scale = width / self.pages[pno][2] if key[0] == "c" else key[2]
        if key[0] == "c":
            scale = key[2]
        rgb = self.layer.compose(pno, data, width, height, x, y, scale)
        return QImage(rgb, width, height, width * 3, QImage.Format_RGB888).convertToFormat(QImage.Format_RGB32)

    def pixels(self, px, py, reach):
        """The colors around a point of the screen, as rows of (red, green, blue) with the point in the middle, from
        the sharpest picture shown there; None for those past its edge. None beside the pages, or where nothing has
        been drawn yet."""
        if not self.pages:
            return None
        wx, wy = self.to_world(px, py)
        best = None
        for key, ident in self._shown.items():
            x, y, width, height = self._geometry(key)
            image = self.images[ident]
            scale = image.width() / width if key[0] == "c" else key[2]
            ix, iy = int((wx - x) * scale), int((wy - y) * scale)
            if wx < x or wy < y or ix >= image.width() or iy >= image.height():
                continue
            rank = key[0] == "t", key[2] == self._level
            if best is None or rank > best[0]:
                best = rank, key, ix, iy
        if best is None:
            return None
        _, key, ix, iy = best

        def at(i, j):
            there = key
            if key[0] == "t":                               # the next tile, past the edge of this one
                there = *key[:3], key[3] + i // TILE, key[4] + j // TILE
                i, j = i % TILE, j % TILE
            image = self.images[self._shown[there]] if there in self._shown else None
            if image is None or not (0 <= i < image.width() and 0 <= j < image.height()):
                return None
            value = image.pixel(i, j)
            return value >> 16 & 255, value >> 8 & 255, value & 255
        return [[at(i, j) for i in range(ix - reach, ix + reach + 1)] for j in range(iy - reach, iy + reach + 1)]

    def _new_image(self, image):
        self._next_id += 1
        ident = str(self._next_id)
        self.images[ident] = image
        return ident

    def _show(self, key):
        old = self._shown.get(key)
        self._shown[key] = self._new_image(self._picture(key))
        if old:
            self.images.pop(old, None)

    def _work(self):
        start = time.perf_counter()
        wanted = self._wanted()
        keep = set(wanted)
        done = False
        while self._compose and time.perf_counter() - start < TICK_BUDGET:
            key = self._compose.popitem(last=False)[0]
            if key in keep and key in self._raw:
                self._show(key)
                done = True
        if done:
            self._prune(wanted)
        if not self._compose:
            self._tick.stop()
            self._request(wanted)

    @property
    def busy(self) -> bool:
        """True while pictures for the current view are still being made."""
        return bool(self._compose or self._zoomer.isActive() or self._settle.isActive() or self._later.isActive()
                    or any(k not in self._shown and k not in self._broken for k in self._wanted()))

    # --- thumbnails ---
    @Slot(int)
    def want_thumb(self, pno):
        # a tab whose pages were changed while it was behind has its old rows until renew()
        if 0 <= pno < min(len(self.pages), self.document.page_count) and not self.sheets.rows[pno]["thumb"]:
            if ("m", pno) in self._raw:
                self._make_thumb(pno)
            else:
                self._thumbs_wanted.add(pno)
                self._later.start()

    def _make_thumb(self, pno):
        data, width, height, x, y = self._raw[("m", pno)]
        scale = THUMB / max(self.pages[pno][2:])
        rgb = self.layer.compose(pno, data, width, height, x, y, scale)
        image = QImage(rgb, width, height, width * 3, QImage.Format_RGB888).copy()
        old = self.sheets.rows[pno]["thumb"]
        self.images.pop(old.rsplit("/", 1)[-1], None)
        self.sheets.update(pno, thumb="image://page/" + self._new_image(image))

    # --- after an edit ---
    def changed(self, areas=None):
        """Redraw markups. `areas` is {page: [rectangles in visual coordinates]}; None means everything."""
        if self.document is None:
            return
        urgent = []
        for key in list(self._shown):
            pno = key[1]
            if areas is not None:
                if pno not in areas:
                    continue
                if key[0] == "t":
                    x, y = self.pages[pno][:2]
                    px, py, pw, ph = self._geometry(key)
                    if not any(r[0] - 6 < px - x + pw and r[2] + 6 > px - x
                               and r[1] - 6 < py - y + ph and r[3] + 6 > py - y for r in areas[pno]):
                        continue
            urgent.append(key)
        start = time.perf_counter()
        for key in urgent:
            if key not in self._raw:                  # the raw picture was evicted: ask for it again
                self.images.pop(self._shown.pop(key), None)
            elif time.perf_counter() - start < 2 * TICK_BUDGET:
                self._show(key)
            else:
                self._compose[key] = True
                self._compose.move_to_end(key, last=False)
        self._publish()
        for pno, row in enumerate(self.sheets.rows):
            if row["thumb"] and (areas is None or pno in areas) and ("m", pno) in self._raw:
                self._make_thumb(pno)
        self.update_tiles()
        if self._compose and not self._tick.isActive():
            self._tick.start()

    def hide(self, pno, xrefs, rect):
        """Leave markups out of the page while something else stands in for them."""
        self.layer.excluded = {pno: frozenset(xrefs)}
        self._hidden = {pno: [rect]}
        self.changed(self._hidden)

    def unhide(self):
        areas, self._hidden = self._hidden, {}
        if areas and self.layer:
            self.layer.excluded = {}
            self.changed(areas)

    # --- dragging ---
    def set_floating(self, pno, xrefs, opacity=1.0):
        """Take markups out of the page and show them as one picture that can be moved."""
        made = self.layer.floating(pno, xrefs, self._zoom * self._dpr)
        self.layer.excluded = {pno: frozenset(xrefs)}
        if made:
            data, width, height, rect = made
            image = QImage(data, width, height, width * 4, QImage.Format_RGBA8888_Premultiplied).copy()
            x, y = self.pages[pno][:2]
            self._floating = {"source": "image://page/" + self._new_image(image), "px": x + rect.x0,
                              "py": y + rect.y0, "pw": rect.width, "ph": rect.height, "opacity": opacity}
            self._float_base = self._floating
            self.changed({pno: [tuple(rect)]})
        self.floatingChanged.emit()

    def stretch_floating(self, pno, was, now):
        """Show the floating picture as if the rectangle `was` of the page had become `now`."""
        base = self._floating["source"] and self._float_base
        if not base:
            return
        x, y = self.pages[pno][:2]
        fx, fy = (now[2] - now[0]) / (was[2] - was[0]), (now[3] - now[1]) / (was[3] - was[1])
        self._floating = {**base, "px": x + now[0] + (base["px"] - x - was[0]) * fx,
                          "py": y + now[1] + (base["py"] - y - was[1]) * fy,
                          "pw": base["pw"] * fx, "ph": base["ph"] * fy}
        self.floatingChanged.emit()

    def clear_floating(self, redraw=None):
        if self.layer:
            self.layer.excluded = {}
        source = self._floating["source"]
        if source:
            if redraw is not None:
                self.changed(redraw)
            self.images.pop(source.rsplit("/", 1)[-1], None)
            self._floating = {"source": "", "px": 0.0, "py": 0.0, "pw": 0.0, "ph": 0.0, "opacity": 1.0}
            self.floatingChanged.emit()

    def memory(self) -> int:
        """Bytes held in pictures in this process, the block shared with the render process included."""
        return self._raw_bytes + sum(size for _, size in self._stash.values()) + sum(i.sizeInBytes() for i in self.images.values()) + self.service.shared_bytes
