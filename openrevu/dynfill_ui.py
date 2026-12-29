"""The Dynamic Fill mode of the canvas and its floating options bar.

Nothing is written to the document until Apply. The session keeps only page coordinates: the clicked points, the
rough outlines of Encircle and the temporary boundaries; the regions are worked out from them."""
from __future__ import annotations

import hashlib
from math import dist

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W, sip

from . import dynfill, geometry, quantities
from .core import UNITS, parse_length
from .scale_prompt import confirm_boundary

Qt = QtCore.Qt
ERRORS = (ValueError, RuntimeError, IndexError, KeyError, MemoryError)
# modes of the bar: id, button text, hint
MODES = (("fill", "Fill", "Click in a room to fill it. Click a filled area to remove it. Drag to paint several."),
         ("encircle", "Encircle", "Draw a rough outline around an object. It shrinks to what it encloses."),
         ("line", "Line", "Drag a boundary only the fill sees, to close a door or split a room. Click one to delete it."),
         ("box", "Box", "Drag a box that bounds the fill. Click its edge to delete it."))
# chest tools whose look a fill can take
LOOK_TOOLS = {"Area", "Volume", "Perimeter", "Polylength", "WallArea", "Polygon"}
_OPTIONS = dict(gap="", offset="", island="", markups=False, kinds=("Area",), depth="", name="", subject="")


class FillBar(W.QFrame):
    """The small floating panel of the mode. Drag its background to move it."""

    def __init__(self, parent, options):
        super().__init__(parent)
        self.setObjectName("fillBar")
        self.setFrameShape(W.QFrame.StyledPanel)
        self.setAutoFillBackground(True)
        self.setCursor(Qt.ArrowCursor)
        self.moved_to = self._grab = None
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        def row(*widgets):
            line = W.QHBoxLayout()
            line.setSpacing(4)
            for w in widgets:
                line.addStretch(1) if w is None else line.addWidget(w)
            layout.addLayout(line)

        def button(text, tip="", checkable=False):
            b = W.QPushButton(text, autoDefault=False, checkable=checkable)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)                 # the drawing keeps the keyboard
            return b

        self.modes = {key: button(text, tip, True) for key, text, tip in MODES}
        self.modes["fill"].setChecked(True)
        row(*self.modes.values())

        head = layout
        body = W.QWidget()
        layout = W.QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.scroll = W.QScrollArea(widgetResizable=True)
        self.scroll.setFrameShape(W.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setWidget(body)
        self.body = body
        grid = W.QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        layout.addLayout(grid)

        def field(at, label, key, hint, tip):
            text = W.QLabel(label)
            edit = W.QLineEdit(options[key], placeholderText=hint)
            edit.setToolTip(tip)
            edit.setAccessibleName(label)
            grid.addWidget(text, at, 0)
            grid.addWidget(edit, at, 1)
            return text, edit

        self.gap = field(0, "Close gaps up to", "gap", "off", "Openings this wide or narrower are closed, e.g. 3'")[1]
        self.offset = field(1, "Edge offset", "offset", "none", "Grow the area (6\") or shrink it (-6\")")[1]
        self.island_label, self.island = field(2, "Skip islands under", "island", "",
                                               "Smaller islands (lettering, symbols) are not cut out. 0 keeps all.")
        self.markups = W.QCheckBox("Existing markups also bound the fill")
        self.markups.setChecked(options["markups"])
        self.markups.setFocusPolicy(Qt.NoFocus)
        layout.addWidget(self.markups)

        layout.addWidget(W.QLabel("Make"))
        boxes = W.QGridLayout()
        boxes.setHorizontalSpacing(12)
        boxes.setVerticalSpacing(3)
        layout.addLayout(boxes)
        self.kinds = {}
        for i, kind in enumerate(dynfill.KINDS):
            box = self.kinds[kind] = W.QCheckBox(kind)
            box.setChecked(kind in options["kinds"])
            box.setFocusPolicy(Qt.NoFocus)
            boxes.addWidget(box, i // 3, i % 3)
        more = W.QGridLayout()
        more.setHorizontalSpacing(8)
        more.setVerticalSpacing(4)
        layout.addLayout(more)

        def extra(at, label, key, hint):
            text = W.QLabel(label)
            edit = W.QLineEdit(options[key], placeholderText=hint)
            edit.setAccessibleName(label)
            more.addWidget(text, at, 0)
            more.addWidget(edit, at, 1)
            return text, edit

        self.depth_row = extra(0, "Depth / height", "depth", "e.g. 8' or 4\"")
        self.name_row = extra(1, "Space name", "name", "from the room's text")
        self.subject = extra(2, "Subject", "subject", "Fill Area")[1]
        self.anyway = button("Fill anyway", "Keep this fill although it runs through an opening")
        self.anyway.hide()
        self.status = W.QLabel()
        self.status.setWordWrap(True)
        self.status.setFixedWidth(330)
        head.addWidget(self.status)
        layout_body, layout = layout, head
        row(self.anyway, None)
        self.undo = button("Undo", "Take back the last fill or boundary")
        self.cancel = button("Cancel", "Leave without making anything (Esc)")
        self.apply = button("Apply", "Make the chosen results (Enter)")
        self.apply.setObjectName("fillApply")
        row(self.undo, None, self.cancel, self.apply)
        head.addWidget(self.scroll)
        for kind in ("Volume", "Wall area", "Space"):
            self.kinds[kind].toggled.connect(self.show_rows)
        self.show_rows()

    def show_rows(self):
        deep = self.kinds["Volume"].isChecked() or self.kinds["Wall area"].isChecked()
        for w, shown in ((self.depth_row, deep), (self.name_row, self.kinds["Space"].isChecked())):
            for part in w:
                part.setVisible(shown)
        self.fit()

    def fit(self):
        """Size to the contents, scrolling the options when the view is too short for them."""
        area = self.parentWidget().height() - 126          # clear of the floating bars above and below
        self.scroll.setFixedHeight(0)
        self.adjustSize()
        room = max(90, area - self.height())
        want = self.body.sizeHint().height()
        self.scroll.setFixedWidth(self.body.sizeHint().width() + (12 if want > room else 0))
        self.scroll.setFixedHeight(min(want, room))
        self.adjustSize()

    def options(self) -> dict:
        return dict(gap=self.gap.text(), offset=self.offset.text(), island=self.island.text(),
                    markups=self.markups.isChecked(), kinds=tuple(k for k, b in self.kinds.items() if b.isChecked()),
                    depth=self.depth_row[1].text(), name=self.name_row[1].text(), subject=self.subject.text())

    def mousePressEvent(self, ev):
        self._grab = ev.pos()
        ev.accept()

    def mouseMoveEvent(self, ev):
        if self._grab is not None:
            p, area = self.pos() + ev.pos() - self._grab, self.parentWidget().rect()
            self.moved_to = QtCore.QPoint(max(0, min(p.x(), area.width() - self.width())),
                                          max(0, min(p.y(), area.height() - 40)))
            self.move(self.moved_to)
        ev.accept()

    def mouseReleaseEvent(self, ev):
        self._grab = None
        ev.accept()


class FillSession(QtCore.QObject):
    """One canvas in Dynamic Fill mode."""

    def __init__(self, cv, options):
        super().__init__(cv)
        self.cv = cv
        self.items = ()          # (page, "seed", point, forced) or (page, "lasso", points, False)
        self.walls = ()          # (page, points)
        self.history = []
        self.mode = "fill"
        self.problem = None      # (page, item, Leak) of the last refused fill
        self.sheets, self.found, self.pages = {}, {}, {}
        self.notes = {}          # item: (centre, width) of an opening its area also runs through
        self.drag = self.anchor = self.hover = None
        self.stroke = None       # "paint" or "erase" while the button is down
        self.bar = FillBar(cv, options)
        self._seen = self._state()
        for key, button in self.bar.modes.items():
            button.clicked.connect(lambda _=False, k=key: self.set_mode(k))
        for edit in (self.bar.gap, self.bar.offset, self.bar.island):
            edit.editingFinished.connect(self.recompute)
        self.bar.markups.toggled.connect(lambda _: self.recompute(force=True))
        for edit in self.bar.findChildren(W.QLineEdit):
            edit.installEventFilter(self)
        self.bar.undo.clicked.connect(self.undo)
        self.bar.cancel.clicked.connect(self.leave)
        self.bar.apply.clicked.connect(self.apply)
        self.bar.anyway.clicked.connect(self.fill_anyway)
        self._options_used = self._shape_options()
        cv.installEventFilter(self)
        cv.viewport().installEventFilter(self)
        cv.view_changed.connect(self.place)
        cv.repainted.connect(self.validate)
        cv.reloaded.connect(self.validate)
        window = cv.main or cv.window()
        if hasattr(window, "active_canvas_changed"):
            window.active_canvas_changed.connect(self.place)
        self.say(MODES[0][2])
        self.place()
        self.bar.show()

    def close(self):
        self.cv.removeEventFilter(self)
        self.cv.viewport().removeEventFilter(self)
        for signal, slot in ((self.cv.view_changed, self.place), (self.cv.repainted, self.validate),
                             (self.cv.reloaded, self.validate)):
            signal.disconnect(slot)
        window = self.cv.main or self.cv.window()
        if hasattr(window, "active_canvas_changed"):
            try:
                window.active_canvas_changed.disconnect(self.place)
            except TypeError:
                pass
        self.sheets.clear()
        self.bar.hide()
        self.bar.deleteLater()
        self.deleteLater()
        self.cv.viewport().update()

    # ---------- the bar ----------
    def place(self, *_):
        bar, view = self.bar, self.cv.viewport().geometry()
        if sip.isdeleted(bar):
            return
        window = self.cv.main or self.cv.window()
        bar.setVisible(getattr(window, "cv", self.cv) is self.cv or bool(self.items or self.walls))
        bar.fit()
        if bar.moved_to is None:
            top = 58 if view.height() - bar.height() > 66 else max(4, view.height() - bar.height() - 4)
            bar.move(max(0, view.right() - bar.width() - 12), view.top() + top)
        bar.raise_()

    def say(self, message=""):
        lines = []
        regions = self.regions()
        if regions:
            n = len(regions)
            lines.append(f"<b>{n} area{'s' if n > 1 else ''}: {dynfill.area_text(self.cv.doc, regions)}</b>")
        for pno, (_, width) in self.openings():
            shown = self.cv.doc.fmt("length", width * self.cv.doc.scale_for(pno).unit_per_pt,
                                    self.cv.doc.scale_for(pno).unit)
            warning = f"One area also runs through an opening about {shown} wide (ringed in amber). Check it."
            message = f"{message} {warning}".strip()
        if message:
            lines.append(QtCore.Qt.convertFromPlainText(message, Qt.WhiteSpaceNormal))
            self.cv.status.emit(message)
        self.bar.status.setText("<br>".join(lines))
        self.bar.apply.setEnabled(bool(regions))
        self.bar.undo.setEnabled(bool(self.history))
        leak = self.problem and self.problem[2]
        self.bar.anyway.setVisible(bool(leak) and not leak.sure)
        unit = self.cv.doc.scale_for(self.cv.current_page()).unit
        label = quantities.unit_text("area", unit, quantities.names(self.cv.doc))
        self.bar.island_label.setText(f"Skip islands under ({label})")
        self.bar.island.setPlaceholderText(f"{self._island_default(self.cv.current_page()):g}")
        self.bar.status.adjustSize()
        self.place()
        self.cv.viewport().update()

    def set_mode(self, mode):
        self.mode, self.drag, self.anchor = mode, None, None
        for key, button in self.bar.modes.items():
            button.setChecked(key == mode)
        self.say(next(m[2] for m in MODES if m[0] == mode))

    # ---------- sizes ----------
    def _length(self, pno, text):
        """A typed length (with a leading - allowed) as page points. 0 for blank or "off"."""
        t = text.strip()
        if t.lower() in ("", "off", "none", "0"):
            return 0.0
        sign = -1 if t.startswith("-") else 1
        sc = self.cv.doc.scale_for(pno)
        return sign * parse_length(t.lstrip("+-"), sc.unit) / sc.unit_per_pt

    def _island_default(self, pno):
        """Half a square foot: lettering and small symbols, but not a column."""
        sc = self.cv.doc.scale_for(pno)
        if dynfill.calibrated(self.cv.doc, pno) and sc.unit in UNITS:
            return float(f"{72 * UNITS[sc.unit] ** 2:.2g}")
        return float(f"{100 * sc.unit_per_pt ** 2:.2g}")

    def _island(self, pno):
        text = self.bar.island.text().strip().replace(",", "")
        sc = self.cv.doc.scale_for(pno)
        try:
            value = float(text) if text else self._island_default(pno)
        except ValueError:
            raise ValueError("type the island size as a number, e.g. 2") from None
        return max(0.0, value) / sc.unit_per_pt ** 2

    # ---------- the document ----------
    def _signature(self, pno):
        d = self.cv.doc
        if pno >= d.page_count:
            return None
        page = d._page(pno)
        return (d.page_count, tuple(page.rect), page.rotation, hashlib.md5(page.read_contents()).digest())

    def _state(self):
        return self.cv.doc.generation, self.cv.doc.revision

    def validate(self, *_):
        """After a change to the document: forget pictures, and whatever was on a page that is no longer the same."""
        if self._state() == self._seen:
            return
        self._seen = self._state()
        gone = {p for p, sig in self.pages.items() if self._signature(p) != sig}
        self.sheets.clear()
        if gone:
            self.items = tuple(i for i in self.items if i[0] not in gone)
            self.walls = tuple(w for w in self.walls if w[0] not in gone)
            self.history.clear()
            self.problem = None
            for p in gone:
                self.pages.pop(p)
        if gone:
            self.found = {i: r for i, r in self.found.items() if i[0] not in gone}
        if self.bar.markups.isChecked():
            self.recompute(force=True)
        if gone or not self.bar.markups.isChecked():
            self.say("The page changed, so its fills were dropped." if gone else "")

    def _walls_of(self, pno):
        lines = [list(pts) for p, pts in self.walls if p == pno]
        if self.bar.markups.isChecked():
            lines += dynfill.markup_lines(self.cv.doc, pno)
        return lines

    def _sheet(self, pno):
        self.validate()
        if pno not in self.sheets:
            while len(self.sheets) > 1:                       # a sheet is some tens of megabytes
                self.sheets.pop(next(iter(self.sheets)))
            self.pages.setdefault(pno, self._signature(pno))
            self.sheets[pno] = dynfill.Sheet(self.cv.doc, pno, self._walls_of(pno))
        return self.sheets[pno]

    # ---------- regions ----------
    def _compute(self, item):
        pno, kind, data, forced = item
        sizes = dict(gap=max(0.0, self._length(pno, self.bar.gap.text())),
                     offset=self._length(pno, self.bar.offset.text()), min_island=self._island(pno))
        if kind == "lasso":
            self.pages.setdefault(pno, self._signature(pno))
            return dynfill.encircle(self.cv.doc, pno, list(data), self._walls_of(pno), **sizes)
        sheet = self._sheet(pno)
        region = dynfill.fill(sheet, data, force=forced, **sizes)
        self.notes[item] = sheet.note
        return [region]

    def regions(self) -> list:
        return [(item[0], region) for item in self.items for region in self.found.get(item, ())]

    def openings(self) -> list:
        return [(item[0], self.notes[item]) for item in self.items if self.notes.get(item) and item in self.found]

    def filled_at(self, pno, pt):
        """The item whose area holds the point, or None."""
        return next((item for item in reversed(self.items) if item[0] == pno
                     and any(dynfill.contains(r, pt) for r in self.found.get(item, ()))), None)

    def _push(self):
        self.history.append((self.items, self.walls))
        del self.history[:-100]

    def add(self, item, *, remember=True) -> bool:
        """Fill from a clicked point or a rough outline. False, with a message, if nothing came of it."""
        W.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = self._compute(item)
        except dynfill.Leak as e:
            self.problem = item[0], item, e
            self.say(self._leak_text(item[0], e))
            return False
        except ERRORS as e:
            self.problem = None
            self.say("Not enough memory for this fill" if isinstance(e, MemoryError) else str(e))
            return False
        finally:
            W.QApplication.restoreOverrideCursor()
        if remember:
            self._push()
        self.problem = None
        self.found[item] = found
        self.items += (item,)
        self.say("")
        return True

    def _leak_text(self, pno, e):
        if e.at is None:
            return f"{e}."
        unit = self.cv.doc.scale_for(pno).unit
        width = e.width * self.cv.doc.scale_for(pno).unit_per_pt
        shown = self.cv.doc.fmt("length", width, unit)
        rest = "" if e.sure else " Press Fill anyway if that is intended."
        return f"{e} about {shown} wide (marked in red). Raise Close gaps, or draw a Line across it.{rest}"

    def fill_anyway(self):
        if self.problem:
            pno, item, _ = self.problem
            self.add((pno, item[1], item[2], True))

    def remove(self, item):
        self._push()
        self.items = tuple(i for i in self.items if i != item)
        self.problem = None
        self.say("Area removed.")

    def _shape_options(self):
        return self.bar.gap.text(), self.bar.offset.text(), self.bar.island.text()

    def recompute(self, force=False):
        """Fill again from the same points, after the sizes or the boundaries changed."""
        if not force and self._shape_options() == self._options_used:
            return
        self._options_used = self._shape_options()
        if force:
            self.sheets.clear()
        self.found.clear()
        self.problem = None
        lost, leak = 0, None
        W.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for item in self.items:
                pno, kind, data, _ = item
                if kind == "seed" and self.filled_at(pno, data):
                    continue                                   # two clicks that are one room now
                try:
                    self.found[item] = self._compute(item)
                except dynfill.Leak as e:
                    lost, leak = lost + 1, (pno, item, e)
                except ERRORS:
                    lost += 1
        finally:
            W.QApplication.restoreOverrideCursor()
        self.problem = leak
        message = ""
        if lost:
            message = f"{lost} clicked area{'s' if lost > 1 else ''} cannot be filled with these settings. "
            message += self._leak_text(leak[0], leak[2]) if leak else ""
        self.say(message)

    def add_wall(self, pno, pts):
        self._push()
        self.walls += ((pno, tuple(map(tuple, pts))),)
        self.recompute(force=True)

    def wall_at(self, pno, pt):
        tol = 5 / self.cv.zoom
        return next((w for w in reversed(self.walls) if w[0] == pno and
                     any(dist(pt, geometry.project(pt, a, b)) <= tol for a, b in zip(w[1], w[1][1:]))), None)

    def remove_wall(self, wall):
        self._push()
        self.walls = tuple(w for w in self.walls if w is not wall)
        self.recompute(force=True)

    def undo(self) -> bool:
        if not self.history:
            return False
        items, walls = self.history.pop()
        walls_changed = walls != self.walls
        self.items, self.walls, self.problem = items, walls, None
        if walls_changed or any(i not in self.found for i in items):
            self.recompute(force=True)
        else:
            self.say("")
        return True

    # ---------- finishing ----------
    def leave(self):
        self.cv.tool_ended.emit()              # the window goes back to Select, which closes this
        if self.cv.fill_session is self:
            self.cv.set_tool("Select")

    def apply(self):
        cv, doc = self.cv, self.cv.doc
        if self._shape_options() != self._options_used:
            self.recompute()
        regions = self.regions()
        if not regions:
            return self.say("Click in a room first.")
        options = self.bar.options()
        height = None
        try:
            if options["depth"].strip():
                unit = doc.scale_for(regions[0][0]).unit
                height = parse_length(options["depth"], unit) / UNITS.get(unit, 1.0)
            for pno, (outer, _) in regions:
                if not confirm_boundary(cv, doc, pno, outer):
                    return
            made = dynfill.make_results(doc, regions, options["kinds"], color=cv.color,
                                        subject=options["subject"].strip(), height_in=height,
                                        space_name=options["name"].strip(), look=cv.look)
        except ERRORS as e:
            return self.say(f"Nothing was made: {e}")
        cv.fill_options.update(options)
        total = dynfill.area_text(doc, regions)
        self.items, self.walls, self.history, self.found, self.problem = (), (), [], {}, None
        for pno, xrefs in made.items():
            cv.made.emit(pno, xrefs)
        self.say("")
        message = f"Filled {total}: {', '.join(options['kinds'])} added."
        cv.invalidate(list(made))
        cv.changed.emit()
        cv.status.emit(message)
        cv.tool_done.emit()

    # ---------- input ----------
    def _at(self, pos):
        sp = self.cv.mapToScene(pos)
        pno = self.cv.page_at(sp)
        return (None, None) if pno is None else (pno, self.cv._to_pdf(pno, sp))

    def press(self, ev):
        pno, pt = self._at(ev.pos())
        self.cv.setFocus()
        if pno is None:
            return
        if ev.button() == Qt.RightButton:
            wall = self.wall_at(pno, pt)
            if wall:
                self.remove_wall(wall)
            return
        if self.mode == "fill":
            item = self.filled_at(pno, pt)
            self.drag = pno, [pt]
            if item:
                self.stroke = "erase"
                self.remove(item)
            else:
                self.stroke = "paint"
                self._refused = set()
                if not self.add((pno, "seed", pt, False)):
                    self._remember_refusal(pno, pt)
                    self.stroke = "paint"
                else:
                    self.stroke = "painting"       # further areas of this stroke share its undo step
            return
        if self.mode == "encircle":
            self.drag = pno, [pt]
            return
        wall = self.wall_at(pno, pt)
        if wall and self.anchor is None:
            return self.remove_wall(wall)
        pt = self.cv._precision(pno, pt, ev.modifiers(), self.anchor and self.anchor[1], True)
        self.drag = self.anchor if self.anchor and self.anchor[0] == pno else (pno, [pt])
        if self.anchor:
            self.drag = pno, [self.anchor[1], pt]
        self.anchor = None

    def _remember_refusal(self, pno, pt):
        """An open area that could not be filled is not tried again while the same stroke goes over it."""
        sheet = self.sheets.get(pno)
        if sheet:
            try:
                x, y = sheet.pixel(pt)
                self._refused.add((pno, int(sheet.labels[y, x])))
            except ValueError:
                pass

    def move(self, ev):
        pno, pt = self._at(ev.pos())
        if self.drag is None:
            if self.anchor and pno == self.anchor[0]:
                self.hover = self.cv._precision(pno, pt, ev.modifiers(), self.anchor[1], True)
                self.cv.viewport().update()
            elif pno is not None and self.mode in ("line", "box"):
                self.cv._precision(pno, pt, ev.modifiers(), show=True)
            return
        if pno != self.drag[0]:
            return
        if self.mode == "fill":
            if self.stroke == "erase":
                item = self.filled_at(pno, pt)
                if item:
                    self.items = tuple(i for i in self.items if i != item)
                    self.say("")
            elif not self.filled_at(pno, pt):
                sheet = self.sheets.get(pno)
                try:
                    x, y = sheet.pixel(pt) if sheet else (0, 0)
                except ValueError:
                    return
                if sheet and (pno, int(sheet.labels[y, x])) in self._refused:
                    return
                if self.add((pno, "seed", pt, False), remember=self.stroke != "painting"):
                    self.stroke = "painting"
                else:
                    self._remember_refusal(pno, pt)
        elif self.mode == "encircle":
            if dist(self.drag[1][-1], pt) * self.cv.zoom > 3:
                self.drag[1].append(pt)
        else:
            pt = self.cv._precision(pno, pt, ev.modifiers(), self.drag[1][0], True)
            self.drag = pno, [self.drag[1][0], pt]
        self.cv.viewport().update()

    def release(self, ev):
        if self.drag and self.mode in ("line", "box"):
            self.move(ev)                          # the release point is the end of the line
        drag, self.drag = self.drag, None
        self.stroke = None
        if drag is None:
            return
        pno, pts = drag
        if self.mode == "encircle":
            if len(pts) < 3:
                return self.say("Drag around the object.")
            self.add((pno, "lasso", tuple(pts), False))
        elif self.mode in ("line", "box"):
            a, b = pts[0], pts[-1]
            if dist(a, b) * self.cv.zoom < 4:
                if self.mode == "line":
                    self.anchor, self.hover = (pno, a), a
                return self.cv.viewport().update()
            if self.mode == "box":
                r = fitz.Rect(a, b).normalize()
                self.add_wall(pno, [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl), tuple(r.tl)])
            else:
                self.add_wall(pno, [a, b])
        self.cv.viewport().update()

    def eventFilter(self, obj, ev):
        kind = ev.type()
        if isinstance(obj, W.QLineEdit):
            if kind == QtCore.QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
                self.cv.setFocus()                       # takes the value; it does not apply or leave
                return True
            return False
        if obj is self.cv:
            if kind == QtCore.QEvent.Resize:
                self.place()
            if kind != QtCore.QEvent.KeyPress:
                return False
            key = ev.key()
            if key == Qt.Key_Escape:
                if self.anchor or self.drag:
                    self.anchor = self.drag = None
                    self.cv.viewport().update()
                else:
                    self.leave()
            elif key in (Qt.Key_Return, Qt.Key_Enter):
                self.apply()
            elif key in (Qt.Key_Backspace, Qt.Key_Delete):
                self.undo()
            else:
                return False
            return True
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick) \
                and ev.button() in (Qt.LeftButton, Qt.RightButton):
            self.cv._settle_wheel_zoom()
            self.press(ev)
            return True
        if kind == QtCore.QEvent.MouseMove and not ev.buttons() & Qt.MiddleButton and self.cv._mode != "pan":
            self.move(ev)
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and ev.button() == Qt.LeftButton:
            self.release(ev)
            return True
        return kind == QtCore.QEvent.ContextMenu

    # ---------- preview ----------
    def paint(self, painter):
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rgb = QtGui.QColor.fromRgbF(*self.cv.color)

        def poly(pno, pts):
            return QtGui.QPolygonF([self.cv._to_scene(pno, p) for p in pts])

        def pen(colour, width, style=Qt.SolidLine):
            p = QtGui.QPen(colour, width, style)
            p.setCosmetic(True)
            return p

        pages = len(self.cv._rects)
        fill = QtGui.QColor(rgb)
        fill.setAlpha(60)
        for pno, (outer, holes) in self.regions():
            if pno < pages:
                path = QtGui.QPainterPath()
                for ring in (outer, *holes):
                    path.addPolygon(poly(pno, ring))
                    path.closeSubpath()
                painter.setPen(pen(rgb, 1.5))
                painter.setBrush(fill)
                painter.drawPath(path)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(pen(QtGui.QColor("#bd3600"), 2.5, Qt.DashLine))
        for pno, pts in self.walls:
            if pno < pages:
                painter.drawPolyline(poly(pno, pts))
        painter.setPen(pen(QtGui.QColor(0, 120, 255), 1.5, Qt.DashLine))
        live = self.drag or (self.anchor and self.hover and (self.anchor[0], [self.anchor[1], self.hover]))
        if live and self.mode != "fill":
            pno, pts = live
            if self.mode == "box" and len(pts) > 1:
                painter.drawRect(QtCore.QRectF(self.cv._to_scene(pno, pts[0]), self.cv._to_scene(pno, pts[-1])))
            else:
                painter.drawPolyline(poly(pno, pts))
        for pno, (at, width) in self.openings():
            if pno < pages:
                r = max(width * self.cv.zoom / 2 + 6, 12)
                painter.setPen(pen(QtGui.QColor("#d08700"), 3))
                painter.drawEllipse(self.cv._to_scene(pno, at), r, r)
        leak = self.problem
        if leak and leak[2].at and leak[0] < pages:
            at = self.cv._to_scene(leak[0], leak[2].at)
            r = max(leak[2].width * self.cv.zoom / 2 + 6, 12)
            painter.setPen(pen(QtGui.QColor("#d0021b"), 3))
            painter.drawEllipse(at, r, r)
        painter.restore()


class FillOps:
    """Mixed into Canvas. The mode is on while the Fill tool is."""

    fill_session = None

    def _fill_mode(self, tool):
        if tool != "Fill":
            session, self.fill_session = self.fill_session, None
            if session is not None:
                if session.items:
                    self.status.emit("The fill preview was discarded.")
                self.fill_options.update(session.bar.options())
                session.close()
            return
        if self.fill_session is None:
            try:
                dynfill.check_available()
            except RuntimeError as e:
                return self.status.emit(str(e))
            self.select(None)
            self.fill_session = FillSession(self, self.fill_options)

    @property
    def fill_options(self) -> dict:
        return self.__dict__.setdefault("_fill_options", dict(_OPTIONS))

    def fill_undo(self) -> bool:
        return self.fill_session is not None and self.fill_session.undo()

    def _paint_fill(self, painter):
        if self.fill_session is not None:
            self.fill_session.paint(painter)
