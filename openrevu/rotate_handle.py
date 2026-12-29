"""The round handle above the selection: drag it to turn the markups. Shift turns in steps of 15 degrees."""
from __future__ import annotations

from math import atan2, degrees

from PyQt5 import QtCore, QtGui

from . import arrange

BLUE = QtGui.QColor(0, 120, 255)
LIFT = 24           # screen pixels above the selection


class RotateHandle:
    """Mixed into Canvas."""
    _turn_spot = None       # where the handle is, in scene coordinates

    def _draw_rotate_handle(self):
        self._turn_spot = None
        items = self.selection
        if self.tool != "Select" or not items or any(arrange.rotate_refusal(m) for m in items):
            return
        pno = items[0].page_no
        box = QtCore.QRectF()
        for m in items:
            box = box.united(self._srect(pno, m.rect))
        top = QtCore.QPointF(box.center().x(), box.top() - 3)
        spot = top - QtCore.QPointF(0, LIFT)
        if spot.y() < self._rects[pno].top() + 6:          # no room above the page: below the selection
            top = QtCore.QPointF(box.center().x(), box.bottom() + 3)
            spot = top + QtCore.QPointF(0, LIFT)
        self._turn_spot = spot
        self._overlay.append(self.scene().addLine(QtCore.QLineF(top, spot), QtGui.QPen(BLUE, 1)))
        self._overlay.append(self.scene().addEllipse(QtCore.QRectF(spot.x() - 5, spot.y() - 5, 10, 10),
                                                     QtGui.QPen(BLUE, 1.5), QtGui.QBrush(QtCore.Qt.white)))

    def _press_rotate(self, pno, pt, sp) -> bool:
        if self._turn_spot is None or not self.selection or self.selected.page_no != pno:
            return False
        if QtCore.QLineF(sp, self._turn_spot).length() > 8:
            return False
        centre = arrange.centre_of(self.selection)
        self._mode, self._pg, self._start = "rotate", pno, pt
        self._turn_from = centre, degrees(atan2(pt[1] - centre[1], pt[0] - centre[0]))
        return True

    def _turned_by(self, sp, modifiers):
        centre, start = self._turn_from
        x, y = self._to_pdf(self._pg, sp)
        angle = (degrees(atan2(y - centre[1], x - centre[0])) - start) % 360
        return round(angle / 15) * 15 % 360 if modifiers & QtCore.Qt.ShiftModifier else round(angle, 1)

    def _preview_rotate(self, sp, modifiers):
        angle = self._turned_by(sp, modifiers)
        centre, pno = self._turn_from[0], self._pg
        self._clear_overlay()
        for m in self.selection:
            if m.kind == "Ink":
                paths = m.points()
            elif m.kind in ("Line", "PolyLine", "Polygon"):
                pts = m.points()
                paths = [pts + pts[:1] if m.kind == "Polygon" else pts]
            else:
                r = arrange.extent(m)
                paths = [[tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl), tuple(r.tl)]]
            for pts in paths:
                path = QtGui.QPainterPath()
                for i, p in enumerate(pts):
                    q = self._to_scene(pno, arrange.turned(p, centre, angle))
                    path.moveTo(q) if not i else path.lineTo(q)
                item = self.scene().addPath(path, QtGui.QPen(BLUE, 1.5))
                item.setZValue(10)
                self._overlay.append(item)
        self.status.emit(f"Rotate {angle:g}°")

    def _release_rotate(self, sp, modifiers):
        angle = self._turned_by(sp, modifiers)
        pno = self._pg
        self._reset()
        keys = [(m.page_no, m.xref) for m in self.selection]
        try:
            arrange.rotate(self.doc, self.selection, angle)
        except (ValueError, RuntimeError) as e:
            self.status.emit(str(e))
        self.reselect(keys)
        if angle % 360:
            self._done([pno])
