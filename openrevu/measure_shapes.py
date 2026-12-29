"""Canvas gestures for radius measurements, area cut-outs and drawing to typed sizes (sketch to scale).

Mixed into Canvas. Nothing is written to the document until a shape is complete, so each one is a single undo step
and Esc leaves nothing behind.
"""
from __future__ import annotations

import re
from math import cos, dist, radians, sin

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import geometry, markup_shapes as ms, scale_setup
from .core import parse_length
from .form_ui import _STYLE

Qt = QtCore.Qt
RADIUS_TOOLS = {"Radius", "Radius3"}
CUTOUT_TOOLS = {"CutPolygon", "CutRect", "CutEllipse"}
SKETCH_TOOLS = {"SketchRect", "SketchEllipse", "SketchLine", "SketchPolygon"}
MEASURE_SHAPES = RADIUS_TOOLS | CUTOUT_TOOLS | SKETCH_TOOLS
ERRORS = (ValueError, IndexError, RuntimeError, KeyError)

_SIZE_HINT = "Width x height, e.g. 12'6\" x 8' or 3.5m x 2m. Enter draws it."
_LEG_HINT = ("Length < angle, e.g. 10' < 90. 0 is right, 90 is up. Enter adds the side; "
             "Enter on an empty line draws.")


def parse_size(text: str, unit: str):
    """'12' 6\" x 8'' as (width, height) in `unit`."""
    parts = re.split(r"\s*(?:[x×*]|\bby\b)\s*", text.strip(), flags=re.I)
    if len(parts) != 2:
        raise ValueError("type the width and the height, e.g. 12' x 8'")
    return tuple(parse_length(p, unit) for p in parts)


def parse_legs(text: str, unit: str):
    """'10' < 0, 8' < 90' as [(length, degrees), …]; semicolons work too, and @ or 'at' for <."""
    legs = []
    for part in filter(str.strip, re.split(r"[,;]", text)):
        pair = re.split(r"\s*(?:<|@|∠|\bat\b)\s*", part.strip(), flags=re.I)
        if len(pair) != 2:
            raise ValueError("type each side as length < angle, e.g. 10' < 90")
        try:
            angle = float(pair[1].strip().rstrip("°"))
        except ValueError:
            raise ValueError(f"{pair[1]!r} is not an angle in degrees") from None
        if not -360 <= angle <= 360:
            raise ValueError("an angle is between -360 and 360 degrees")
        legs.append((parse_length(pair[0], unit), angle))
    return legs


class _Entry(W.QFrame):
    """The small box for typed sizes, beside the clicked point. It does not block the window."""
    entered = QtCore.pyqtSignal()
    cancelled = QtCore.pyqtSignal()
    edited = QtCore.pyqtSignal()

    def __init__(self, parent, hint, measure):
        super().__init__(parent)
        self.setObjectName("sketchEntry")
        self.setFrameShape(W.QFrame.StyledPanel)
        self.setAutoFillBackground(True)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        self.line = W.QLineEdit()
        self.line.setStyleSheet(_STYLE)
        self.line.setMinimumWidth(230)
        self.line.installEventFilter(self)
        self.line.textChanged.connect(self.edited)
        self.label = W.QLabel(hint)
        self.label.setWordWrap(True)
        self.label.setFixedWidth(260)
        self.measure = W.QCheckBox("Record as a measurement")
        self.measure.setChecked(measure)
        self.measure.setFocusPolicy(Qt.NoFocus)       # Enter and Esc keep working after a click on it
        for w in (self.line, self.label, self.measure):
            layout.addWidget(w)
        self.setFocusProxy(self.line)

    def eventFilter(self, obj, ev):
        if ev.type() in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride):
            key = ev.key()
            if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
                if ev.type() == QtCore.QEvent.ShortcutOverride:
                    ev.accept()
                else:
                    (self.cancelled if key == Qt.Key_Escape else self.entered).emit()
                return True
        return False


class MeasureShapes:
    """Needs the canvas attributes doc, zoom, tool, color, width, opacity, fill, selection and its drawing helpers."""

    def _init_measure_shapes(self):
        self._sketch = self.sketch_entry = None
        self.sketch_measure = False

    def _reset_measure_shapes(self):
        self._sketch = None
        entry, self.sketch_entry = self.sketch_entry, None
        if entry is not None:
            focused = entry.line.hasFocus()
            self.sketch_measure = entry.measure.isChecked()
            entry.hide()
            entry.deleteLater()
            if focused:
                self.setFocus()

    # ---------- mouse ----------
    def _press_measure(self, pno, pt):
        t = self.tool
        if t in SKETCH_TOOLS:
            return self._start_sketch(pno, pt)
        if t in ("CutRect", "CutEllipse"):
            self._start, self._pts = pt, [pt]
            return
        if self._pts and dist(self._pts[-1], pt) < 1e-5:
            return
        self._pts.append(pt)
        if len(self._pts) == {"Radius": 2, "Radius3": 3}.get(t):
            return self._finish_radius()
        self._preview()

    def _release_measure(self, sp, modifiers):
        pno, a = self._pg, self._start
        if self.tool in ("CutRect", "CutEllipse") and a is not None:
            b = self._precision(pno, self._to_pdf(pno, sp), modifiers, a)
            self._reset()
            r = fitz.Rect(a, b).normalize()
            if r.width < 1 or r.height < 1:
                self.status.emit("Drag a region with some width and some height.")
                return
            pts = (geometry.ellipse_points(r) if self.tool == "CutEllipse"
                   else [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)])
            self._cut(pno, pts, a)
        elif self.tool == "Radius" and len(self._pts) == 1:       # pressed at the centre and dragged out
            b = self._precision(pno, self._to_pdf(pno, sp), modifiers, self._pts[0])
            if dist(self._pts[0], b) * self.zoom >= 8:
                self._pts.append(b)
                self._finish_radius()

    # ---------- radius ----------
    def _finish_radius(self):
        pts, pno, three = list(self._pts), self._pg, self.tool == "Radius3"
        self._reset()
        try:
            if three:
                circle, r = geometry.circle_through(*pts)          # before any change: nothing to roll back
                bounds = [(circle[0] - r, circle[1] - r), (circle[0] + r, circle[1] + r)] if r < 2000 else pts
            else:
                r = dist(*pts)
                bounds = [(pts[0][0] - r, pts[0][1] - r), (pts[0][0] + r, pts[0][1] + r)]
            from .scale_prompt import confirm_boundary
            if not confirm_boundary(self, self.doc, pno, bounds):
                return self.invalidate([pno])
            add = self.doc.add_radius_arc if three else self.doc.add_radius
            with self._making(pno):
                xref = add(pno, *pts)[0].xref
        except ERRORS as e:
            self.status.emit(str(e))
            return self.invalidate([pno])
        self.status.emit(f"Radius: {self.doc.fmt(*self._markup(pno, xref).measurement())}")
        self._done([pno])

    # ---------- cut-outs ----------
    def _finish_cut_polygon(self):
        if self.tool != "CutPolygon" or not self._pts:
            return
        pts, pno = list(self._pts), self._pg
        if len(pts) < 3:
            return self.status.emit("Click at least three corners, then double-click or press Enter.")
        self._reset()
        self._cut(pno, pts, pts[0])

    def _cut_target(self, pno, first):
        """The selected area or volume on this page, otherwise the topmost one under the first point."""
        m = self.selected
        if m is not None and m.page_no == pno:
            m = self._markup(pno, m.xref)                   # a fresh handle; a cut-out stands for its area
            if m is None and self.selected.is_cutout:
                m = self.selected.parent()
            r = m and m.measurement()
            if r and r[0] in ("area", "volume"):
                return m
        return self.doc.area_at(pno, first)

    def _cut(self, pno, pts, first):
        try:
            target = self._cut_target(pno, first)
            if target is None:
                self.status.emit("Draw the cutout inside an area or volume measurement.")
                return self.invalidate([pno])
            xref = target.xref
            self.doc.add_cutout(target, pts)
        except ERRORS as e:
            self.status.emit(f"Cannot cut that out: {e}")
            return self.invalidate([pno])
        m = self._markup(pno, xref)
        self.status.emit(f"Cutout added: {self.doc.fmt(*m.measurement())} left")
        if self.selection:
            self.selection = (m,)
        self._done([pno])
        self.selection_changed.emit()

    def cutout_under(self, m, pt):
        """The cut-out of measurement `m` that holds the point, or None."""
        r = m.measurement()
        if not r or r[0] not in ("area", "volume"):
            return None
        return next((c for c in reversed(m.cutouts()) if geometry.on_or_inside(pt, c.points()) >= 0), None)

    def _cutout_click(self, hit, pt):
        """A click in a hole of the measurement that is already selected picks the hole."""
        held = self.selected
        if held is None or len(self.selection) != 1 or held.page_no != hit.page_no:
            return hit
        if held.is_cutout:
            held = held.parent()
        return (held and held.xref == hit.xref and self.cutout_under(hit, pt)) or hit

    # ---------- sketch to scale ----------
    def _scale_here(self, pno, pt):
        """The scale at the point, asking for one if there is none. None if the user cancels."""
        d = self.doc
        set_here = any(p == pno and r.contains(fitz.Point(pt)) for p, r, _ in d.viewports)
        if not (set_here or scale_setup.is_calibrated(d, pno)):
            from .scale_prompt import choose_preset, scale_choice, scale_targets
            scale = choose_preset(self)
            target = scale and scale_targets(self, d, pno)
            if not target:
                return None
            pages, kwargs, _ = target
            choice = scale_choice(self, d, pages)
            if choice is None:
                return None
            d.set_scale(scale, **kwargs, recalculate=choice)
            self.changed.emit()
            if not scale_setup.is_calibrated(d, pno):
                self.status.emit("This page still has no scale.")
                return None
        return d.scale_at(pno, [pt])

    def _start_sketch(self, pno, pt):
        measure = self.sketch_entry.measure.isChecked() if self.sketch_entry else self.sketch_measure
        self._reset()
        self.sketch_measure = measure
        if self._scale_here(pno, pt) is None:
            return self.status.emit("Sketch to scale needs a drawing scale.")
        self._pg = pno
        self._sketch = {"page": pno, "at": pt, "legs": []}       # legs: the sides as typed
        legs = self.tool in ("SketchLine", "SketchPolygon")
        entry = self.sketch_entry = _Entry(self.viewport(), _LEG_HINT if legs else _SIZE_HINT, measure)
        entry.line.setPlaceholderText("10' < 0" if legs else "12' x 8'")
        entry.entered.connect(self._sketch_enter)
        entry.cancelled.connect(self.cancel)
        entry.edited.connect(self._sketch_preview)
        entry.adjustSize()
        self._place_entry()
        entry.show()
        entry.setFocus()
        self._sketch_preview()

    def _place_entry(self):
        e, s = self.sketch_entry, self._sketch
        if e is None or s is None or s["page"] >= len(self._rects):
            return
        p = self.mapFromScene(self._to_scene(s["page"], s["at"])) + QtCore.QPoint(16, 16)
        view = self.viewport().rect()
        x = max(0, min(p.x(), view.width() - e.width()))
        above = p.y() - e.height() - 32           # a box grows down and right of the click: stay out of its way
        fits = p.y() + e.height() <= view.height()
        y = above if above >= 0 and (self.tool in ("SketchRect", "SketchEllipse") or not fits) else p.y()
        e.move(x, max(0, min(y, view.height() - e.height())))

    def _sketch_points(self, text):
        """The shape as page points: the two corners of a box, or the vertices of a line or polygon."""
        s = self._sketch
        x, y = s["at"]
        scale = self.doc.scale_at(s["page"], [s["at"]])          # now: it may change while the box is open
        per = 1 / scale.unit_per_pt
        if self.tool in ("SketchRect", "SketchEllipse"):
            w, h = parse_size(text, scale.unit)
            pts = [(x, y), (x + w * per, y + h * per)]
        else:
            pts = [(x, y)]
            for length, angle in parse_legs(";".join(s["legs"] + [text]), scale.unit):
                x, y = x + length * per * cos(radians(angle)), y - length * per * sin(radians(angle))
                pts.append((x, y))
        if max(abs(v) for p in pts for v in p) > 30000:
            raise ValueError("that is far larger than the page; check the size and the scale")
        return pts

    def _sketch_enter(self):
        s, entry = self._sketch, self.sketch_entry
        if s is None:
            return
        text = entry.line.text().strip()
        legs = self.tool in ("SketchLine", "SketchPolygon")
        try:
            if legs and text:
                self._sketch_points(text)                # refuse before keeping any of it
                s["legs"] += [p for p in re.split(r"[,;]", text) if p.strip()]
                entry.line.clear()
                entry.label.setText(f"{len(s['legs'])} side(s). " + _LEG_HINT)
                entry.adjustSize()
                return self._sketch_preview()
            if not text and not (legs and s["legs"]):
                raise ValueError("type a size first")
            pts = self._sketch_points(text)
            if self.tool == "SketchPolygon":
                if len(pts) > 2 and dist(pts[0], pts[-1]) * self.zoom < 1:
                    pts.pop()                            # the last side came back to the start
                if len(pts) < 3 or geometry.visual_area(pts) < 1:
                    raise ValueError("a polygon needs at least two sides that are not in a line")
            d, pno = self.doc, s["page"]
            # a measurement takes the scale at its middle; it must agree with the size that was typed
            if entry.measure.isChecked() and d.scale_at(pno, pts) != d.scale_at(pno, [s["at"]]):
                raise ValueError("the middle of that shape is in a different scale from the clicked point, so it "
                                 "cannot be recorded as a measurement; start inside the other scale, or untick")
        except ERRORS as e:
            entry.label.setText(str(e))
            entry.adjustSize()
            return self.status.emit(str(e))
        self._make_sketch(s["page"], pts, entry.measure.isChecked())

    def _make_sketch(self, pno, pts, measure):
        d, t, c, width = self.doc, self.tool, self.color, self.width
        self._reset()
        self.sketch_measure = measure

        def make():
            if t == "SketchRect":
                if measure:
                    d.add_rect_area(pno, fitz.Rect(*pts))
                else:
                    d.add_rect(pno, fitz.Rect(*pts), c, width, fill=self.fill, opacity=self.opacity)
            elif t == "SketchEllipse":
                if measure:
                    d.add_ellipse_area(pno, fitz.Rect(*pts))
                else:
                    d.add_ellipse(pno, fitz.Rect(*pts), c, width, fill=self.fill, opacity=self.opacity)
            elif t == "SketchPolygon":
                if measure:
                    d.add_area(pno, pts)
                else:
                    d.add_polygon(pno, pts, c, width, fill=self.fill, opacity=self.opacity)
            elif measure:
                d.add_length(pno, pts)
            elif len(pts) == 2:
                self._faded(d.add_line(pno, *pts, c, width))
            else:
                self._faded(d.add_polyline(pno, pts, c, width))
        self._place(pno, make)

    # ---------- preview ----------
    def _sketch_preview(self):
        s, entry = self._sketch, self.sketch_entry
        if s is None:
            return
        self._clear_overlay()
        try:
            pts = self._sketch_points(entry.line.text())
        except ERRORS:
            try:
                pts = self._sketch_points("") if s["legs"] else [s["at"]]
            except ERRORS:
                pts = [s["at"]]
        sp = [self._to_scene(s["page"], p) for p in pts]
        path = QtGui.QPainterPath()
        path.addEllipse(self._to_scene(s["page"], s["at"]), 3, 3)
        if self.tool == "SketchRect" and len(sp) == 2:
            path.addRect(QtCore.QRectF(sp[0], sp[1]))
        elif self.tool == "SketchEllipse" and len(sp) == 2:
            path.addEllipse(QtCore.QRectF(sp[0], sp[1]))
        else:
            path.moveTo(sp[0])
            for p in sp[1:] + (sp[:1] if self.tool == "SketchPolygon" else []):
                path.lineTo(p)
        self._add_preview(path)

    def _measure_preview(self, sp):
        """The rubber band of a radius or cut-out tool through scene points. False for other tools."""
        t = self.tool
        if t not in RADIUS_TOOLS | CUTOUT_TOOLS:
            return False
        path = QtGui.QPainterPath(sp[0])
        if t in ("CutRect", "CutEllipse") and len(sp) == 2:
            box = QtCore.QRectF(sp[0], sp[1]).normalized()
            path.addRect(box) if t == "CutRect" else path.addEllipse(box)
        elif t == "Radius" and len(sp) == 2:
            r = dist((sp[0].x(), sp[0].y()), (sp[1].x(), sp[1].y()))
            path.lineTo(sp[1])
            path.addEllipse(sp[0], r, r)
        elif t == "Radius3" and len(sp) == 3 and ms._arc(*((p.x(), p.y()) for p in sp)):
            for one, two, end in ms._arc(*((p.x(), p.y()) for p in sp)):
                path.cubicTo(*one, *two, *end)
        else:
            for p in sp[1:] + (sp[:1] if t == "CutPolygon" and len(sp) > 2 else []):
                path.lineTo(p)
        self._add_preview(path)
        return True
