"""Drawing aids and display options: snap to markups and to a grid, the grid, rulers, a dimmed page and thicker
lines. They are for the screen only: nothing here changes what is saved, printed or exported."""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, fields
from math import dist, floor, log10

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

RULER = 20
DIM_INK = 0xABABAB          # what black becomes on a dimmed page
MIN_LINE = 2.2              # device pixels
MIN_GRID = 6                # screen pixels between grid lines; a denser grid is not drawn
_VERTEX = ("Line", "PolyLine", "Polygon", "Ink")


@dataclass
class Aids:
    """One object for the window, shared by its views."""
    snap_markups: bool = False
    snap_grid: bool = False
    grid: bool = False
    rulers: bool = False
    dim: bool = False
    thick: bool = False
    spacing: float = 1.0    # in the drawing's units

    def load(self, saved):
        for f in fields(self):
            value = saved.get(f.name) if isinstance(saved, dict) else None
            if type(value) is type(f.default) and (f.name != "spacing" or 0 < value < 1e7):
                setattr(self, f.name, value)

    def saved(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def render(doc, pno, zoom, clip=None, *, dim=False, thick=False):
    """A page as Document.render draws it, with the page content dimmed or its thin lines thickened.
    The markups are drawn after that, so they keep their own colours and widths."""
    if not (dim or thick):
        return doc.render(pno, zoom, clip)
    m = fitz.mupdf
    with doc.hidden.applied(pno) if doc.hidden else contextlib.nullcontext():
        page = doc._page(pno)
        area = fitz.Rect(page.rect) if clip is None else fitz.Rect(clip) & page.rect
        box = (area * fitz.Matrix(zoom, zoom)).irect
        # made by MuPDF itself: on a pixmap made by fitz.Pixmap the markup colours come out differently
        raw = m.fz_new_pixmap_with_bbox(m.fz_device_rgb(), m.FzIrect(box.x0, box.y0, box.x1, box.y1),
                                        m.FzSeparations(), 0)
        m.fz_clear_pixmap_with_value(raw, 255)
        matrix = m.FzMatrix(zoom, 0, 0, zoom, 0, 0)

        def draw(run):
            device = m.fz_new_draw_device(matrix, raw)
            run(page.this, device, m.FzMatrix(), m.FzCookie())
            m.fz_close_device(device)

        old = m.fz_graphics_min_line_width()
        try:
            if thick:                   # a setting of the whole library: put it back at once
                m.fz_set_graphics_min_line_width(MIN_LINE)
            draw(m.fz_run_page_contents)
        finally:
            m.fz_set_graphics_min_line_width(old)
        if dim:
            m.fz_tint_pixmap(raw, DIM_INK, 0xFFFFFF)
        draw(m.fz_run_page_annots)
        draw(m.fz_run_page_widgets)
    return fitz.Pixmap("raw", raw)


def nice_step(units_per_pixel, pixels=60) -> float:
    """1, 2 or 5 times a power of ten: at least `pixels` apart on screen."""
    want = units_per_pixel * pixels
    base = 10 ** floor(log10(want))
    return next(base * k for k in (1, 2, 5, 10) if base * k >= want * .999)


class Ruler(W.QWidget):
    def __init__(self, canvas, across):
        super().__init__(canvas)
        self.cv, self.across = canvas, across

    def paintEvent(self, _ev):
        cv = self.cv
        pno = cv.current_page()
        if pno >= len(cv._rects):
            return
        painter = QtGui.QPainter(self)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.color(QtGui.QPalette.Window))
        line = QtGui.QColor(palette.color(QtGui.QPalette.WindowText))
        line.setAlpha(150)
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(line)
        length = self.width() if self.across else self.height()
        painter.drawLine(*((0, RULER - 1, length, RULER - 1) if self.across else (RULER - 1, 0, RULER - 1, length)))
        zoom = cv.zoom * cv.transform().m11()                   # screen pixels per point
        origin = cv.viewportTransform().map(cv._rects[pno].topLeft())
        zero = origin.x() if self.across else origin.y()
        scale = cv.doc.scale_for(pno)
        per_pixel = scale.unit_per_pt / zoom
        step = nice_step(per_pixel)
        small = step / 5 / per_pixel
        k = floor(-zero / small)
        while zero + k * small <= length:
            at = round(zero + k * small)
            major = k % 5 == 0
            tick = 8 if major else 4
            if self.across:
                painter.drawLine(at, RULER - 1 - tick, at, RULER - 1)
                if major:
                    painter.drawText(at + 3, 10, f"{k / 5 * step:g}")
            else:
                painter.drawLine(RULER - 1 - tick, at, RULER - 1, at)
                if major:
                    painter.save()
                    painter.translate(10, at - 3)
                    painter.rotate(-90)
                    painter.drawText(0, 0, f"{k / 5 * step:g}")
                    painter.restore()
            k += 1


class Corner(W.QLabel):
    """Where the rulers meet: the unit they count in."""


class AidTool:
    """Mixed into Canvas."""
    aids = Aids()
    _rulers = None
    _marks_index = None     # (key, points of the markups of one page)

    def apply_aids(self):
        """Take the settings of `self.aids` into use."""
        if self.aids.rulers and self._rulers is None:
            corner = Corner(self)
            corner.setAlignment(QtCore.Qt.AlignCenter)
            corner.setStyleSheet("font-size: 10px; background: palette(window);")
            self._rulers = Ruler(self, True), Ruler(self, False), corner
            self.view_changed.connect(self._update_rulers)
            self.page_changed.connect(lambda _: self._update_rulers())
        margin = RULER if self.aids.rulers else 0
        self.setViewportMargins(margin, margin, 0, 0)
        if self._rulers:
            for widget in self._rulers:
                widget.setVisible(self.aids.rulers)
            self._place_rulers()
        look = self.aids.dim, self.aids.thick
        if look != getattr(self, "_look", (False, False)):
            self._look = look
            self.invalidate()
        self._clear_cue()
        self.viewport().update()

    def _place_rulers(self):
        if not (self._rulers and self.aids.rulers):
            return
        across, down, corner = self._rulers
        v = self.viewport().geometry()
        across.setGeometry(v.left(), v.top() - RULER, v.width(), RULER)
        down.setGeometry(v.left() - RULER, v.top(), RULER, v.height())
        corner.setGeometry(v.left() - RULER, v.top() - RULER, RULER, RULER)
        for widget in self._rulers:
            widget.raise_()
        self._update_rulers()

    def _update_rulers(self):
        if self._rulers and self.aids.rulers and self.current_page() < len(self._rects):
            self._rulers[2].setText(self.doc.scale_for(self.current_page()).unit)
            self._rulers[0].update()
            self._rulers[1].update()

    def grid_points(self, pno) -> float:
        """The grid spacing on a page, in page points."""
        return self.aids.spacing / self.doc.scale_for(pno).unit_per_pt

    def _paint_grid(self, painter, rect):
        if not self.aids.grid:
            return
        painter.save()
        pen = QtGui.QPen(QtGui.QColor(0, 120, 255, 70), 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        for pno, page in enumerate(self._rects):
            seen = page.intersected(rect)
            step = self.grid_points(pno) * self.zoom
            if seen.isEmpty() or step * self.transform().m11() < MIN_GRID:
                continue
            lines = []
            x = page.left() + floor((seen.left() - page.left()) / step) * step
            while x <= seen.right():
                lines.append(QtCore.QLineF(x, seen.top(), x, seen.bottom()))
                x += step
            y = page.top() + floor((seen.top() - page.top()) / step) * step
            while y <= seen.bottom():
                lines.append(QtCore.QLineF(seen.left(), y, seen.right(), y))
                y += step
            painter.drawLines(lines)
        painter.restore()

    def _markup_points(self, pno):
        held = {m.xref for m in self.selection if m.page_no == pno} if self._mode == "vertex" else set()
        key = pno, self.doc.revision, self.doc.generation, frozenset(held)
        if self._marks_index is None or self._marks_index[0] != key:
            points = []
            for m in self._page_markups(pno):
                if m.xref in held:
                    continue
                if m.kind in _VERTEX:
                    if m.kind != "Ink":
                        points += [tuple(p) for p in m.points()]
                else:
                    r = m.rect
                    if m.kind in ("Square", "Circle"):
                        from .arrange import extent
                        r = extent(m)
                    points += [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)]
            self._marks_index = key, points
        return self._marks_index[1]

    def _snap_aids(self, pno, pt, found, kind, radius):
        """`found`, `kind`: what the page content gave. A nearer markup point wins; the grid takes what is left."""
        if self.aids.snap_markups:
            try:
                near = min(self._markup_points(pno), key=lambda p: dist(p, pt), default=None)
            except (ValueError, RuntimeError):
                near = None
            if near is not None and dist(near, pt) <= radius and (kind is None or dist(near, pt) < dist(found, pt)):
                return near, "Markup"
        if kind is None and self.aids.snap_grid:
            step = self.grid_points(pno)
            return (round(pt[0] / step) * step, round(pt[1] / step) * step), "Grid"
        return found, kind
