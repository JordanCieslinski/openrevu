"""The Compare Documents window, the three-point alignment picker and the report of changed sheets."""
from __future__ import annotations

import os

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import align, compare_marks as cm
from .background import run_job
from .core import Document
from .filesafety import PasswordRequired, same_file
from .geometry import SnapIndex

PICK_PIXELS = 2600          # long side of the picture that points are picked on


def note(parent, text):
    label = W.QLabel(text, parent)
    label.setWordWrap(True)
    return label


# ---- picking points and areas ----
class PagePicker(W.QGraphicsView):
    """One page to click on. In "points" mode up to three snapped points; in "areas" mode dragged rectangles.
    Everything is kept in the page's visual points."""
    changed = QtCore.pyqtSignal()

    def __init__(self, page, mode="points", parent=None):
        super().__init__(parent)
        self.mode, self.points, self.areas = mode, [], []
        self.scale_ = PICK_PIXELS / max(page.rect.width, page.rect.height)
        pix = page.get_pixmap(matrix=fitz.Matrix(self.scale_, self.scale_), colorspace=fitz.csRGB, annots=False)
        self.image = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888).copy()
        try:
            self.snap = SnapIndex(page)
        except Exception:
            self.snap = None
        self.setScene(W.QGraphicsScene(self))
        self.scene().addPixmap(QtGui.QPixmap.fromImage(self.image)).setTransformationMode(QtCore.Qt.SmoothTransformation)
        self.setRenderHints(QtGui.QPainter.Antialiasing)
        self.setTransformationAnchor(W.QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(self.palette().mid())
        self.setMinimumSize(360, 300)
        self._press = self._band = None
        self._fitted = True

    def fit(self):
        self.fitInView(self.sceneRect(), QtCore.Qt.KeepAspectRatio)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self._fitted:
            self.fit()

    def wheelEvent(self, ev):
        self._fitted = False
        f = 1.25 if ev.angleDelta().y() > 0 else 0.8
        if 0.05 < self.transform().m11() * f < 8:
            self.scale(f, f)

    def snapped(self, pt):
        """The nearest end point or crossing of the drawing; on a scan, the middle of the nearest dark lines."""
        radius = 10 / max(self.transform().m11(), 1e-6) / self.scale_
        if self.snap is not None:
            found, kind = self.snap.nearest((pt[0], pt[1]), radius)
            if kind:
                return fitz.Point(found)
        r = max(3, round(radius * self.scale_))
        first = self._darkest(pt, r)
        return fitz.Point(pt) if first is None else self._darkest(first, r)     # again, centred on what was found

    def _darkest(self, pt, r):
        x, y = round(pt[0] * self.scale_), round(pt[1] * self.scale_)
        box = QtCore.QRect(x - r, y - r, 2 * r + 1, 2 * r + 1) & self.image.rect()
        columns, rows = {}, {}
        for i in range(box.left(), box.right() + 1):
            for j in range(box.top(), box.bottom() + 1):
                if QtGui.qGray(self.image.pixel(i, j)) < 160:
                    columns[i] = columns.get(i, 0) + 1
                    rows[j] = rows.get(j, 0) + 1
        if not columns:
            return None

        def peak(counts):
            top = max(counts.values())
            best = [k for k, v in counts.items() if v >= 0.8 * top]
            return (sum(best) / len(best) + 0.5) / self.scale_

        return fitz.Point(peak(columns), peak(rows))

    def add_point(self, pt, snap=True):
        if len(self.points) < 3:
            self.points.append(self.snapped(pt) if snap else fitz.Point(pt))
            self.changed.emit()
            self.viewport().update()

    def remove_last(self):
        items = self.points if self.mode == "points" else self.areas
        if items:
            items.pop()
            self.changed.emit()
            self.viewport().update()

    def _page_point(self, pos):
        p = self.mapToScene(pos)
        return fitz.Point(p.x() / self.scale_, p.y() / self.scale_)

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            self._press = ev.pos()
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        if self._press is not None and (ev.pos() - self._press).manhattanLength() > 6:
            if self.mode == "areas":
                self._band = QtCore.QRect(self._press, ev.pos()).normalized()
            else:                                   # dragging moves the sheet, a click picks
                delta = ev.pos() - self._press
                self._press = ev.pos()
                self._band = "pan"
                self._fitted = False
                for bar, d in ((self.horizontalScrollBar(), delta.x()), (self.verticalScrollBar(), delta.y())):
                    bar.setValue(bar.value() - d)
            self.viewport().update()

    def mouseReleaseEvent(self, ev):
        if ev.button() != QtCore.Qt.LeftButton or self._press is None:
            return super().mouseReleaseEvent(ev)
        if self.mode == "points" and self._band is None:
            self.add_point(self._page_point(ev.pos()))
        elif self.mode == "areas" and isinstance(self._band, QtCore.QRect):
            r = fitz.Rect(*self._page_point(self._band.topLeft()), *self._page_point(self._band.bottomRight()))
            self.areas.append(tuple(r))
            self.changed.emit()
        self._press = self._band = None
        self.viewport().update()

    def drawForeground(self, painter, rect):
        accent = QtGui.QColor(217, 0, 115)
        pen = QtGui.QPen(accent, 0)
        painter.setPen(pen)
        fill = QtGui.QColor(accent)
        fill.setAlpha(45)
        for a in self.areas:
            painter.setBrush(fill)
            painter.drawRect(QtCore.QRectF(a[0] * self.scale_, a[1] * self.scale_,
                                           (a[2] - a[0]) * self.scale_, (a[3] - a[1]) * self.scale_))
        painter.save()
        painter.resetTransform()
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QtGui.QPen(accent, 2))
        painter.setBrush(QtCore.Qt.NoBrush)
        for n, p in enumerate(self.points, 1):
            v = self.mapFromScene(p.x * self.scale_, p.y * self.scale_)
            painter.drawEllipse(v, 7, 7)
            painter.drawLine(v.x() - 11, v.y(), v.x() + 11, v.y())
            painter.drawLine(v.x(), v.y() - 11, v.x(), v.y() + 11)
            painter.drawText(v + QtCore.QPoint(9, -9), str(n))
        if isinstance(self._band, QtCore.QRect):
            painter.drawRect(self._band)
        painter.restore()


class PointsDialog(W.QDialog):
    """Click the same three places on two sheets. `matrix` takes the first sheet onto the second."""

    def __init__(self, parent, moving, fixed, moving_name, fixed_name):
        super().__init__(parent)
        self.setWindowTitle("Align with three points")
        self.resize(1100, 680)
        self.matrix = None
        lay = W.QVBoxLayout(self)
        lay.addWidget(note(self, "Click three places on the first sheet, then the same three places on the second, "
                                 "in the same order. Choose places far apart that are not on one line. "
                                 "Points snap to the drawing. The wheel zooms, dragging moves."))
        row = W.QHBoxLayout()
        self.pickers = []
        for title, page in ((f"First: {moving_name}", moving), (f"Second: {fixed_name}", fixed)):
            col = W.QVBoxLayout()
            col.addWidget(note(self, title))
            picker = PagePicker(page, parent=self)
            picker.changed.connect(self._update)
            col.addWidget(picker, 1)
            back = W.QPushButton("Undo last point")
            back.clicked.connect(lambda _=False, p=picker: p.remove_last())
            col.addWidget(back)
            row.addLayout(col)
            self.pickers.append(picker)
        lay.addLayout(row, 1)
        self.status = note(self, "")
        lay.addWidget(self.status)
        self.buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._update()

    def _update(self):
        a, b = (p.points for p in self.pickers)
        ok = False
        text = f"First sheet: {len(a)} of 3 points. Second sheet: {len(b)} of 3 points."
        if len(a) == len(b) == 3:
            try:
                align.from_points(a, b)
                ok, text = True, "Ready."
            except ValueError as e:
                text = str(e)
        self.status.setText(text)
        self.buttons.button(W.QDialogButtonBox.Ok).setEnabled(ok)

    def accept(self):
        try:
            self.matrix = align.from_points(self.pickers[0].points, self.pickers[1].points)
        except ValueError as e:
            return self.status.setText(str(e))
        super().accept()


class AreasDialog(W.QDialog):
    def __init__(self, parent, page, areas):
        super().__init__(parent)
        self.setWindowTitle("Areas to ignore")
        self.resize(800, 640)
        lay = W.QVBoxLayout(self)
        lay.addWidget(note(self, "Drag a box over each area that should not be compared, for example the title block. "
                                 "The same areas are ignored on every sheet."))
        self.picker = PagePicker(page, "areas", self)
        self.picker.areas = [tuple(a) for a in areas]
        lay.addWidget(self.picker, 1)
        row = W.QHBoxLayout()
        back = W.QPushButton("Remove last box")
        back.clicked.connect(self.picker.remove_last)
        row.addWidget(back)
        row.addStretch()
        box = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        row.addWidget(box)
        lay.addLayout(row)


# ---- choosing files ----
def open_documents(window):
    out = []
    for cv in window.canvases():
        if cv.doc not in out:
            out.append(cv.doc)
    return out


def load_document(window, path):
    """The open document for `path`, or a new core.Document that is not shown yet. None if the user gave up."""
    for doc in open_documents(window):
        if doc.path and same_file(doc.path, path):
            return doc
    password = None
    while True:
        try:
            return Document(path, password)
        except PasswordRequired:
            password, ok = W.QInputDialog.getText(window, "Password", f"Password for {os.path.basename(path)}:",
                                                  W.QLineEdit.Password)
            if not ok:
                return None
        except Exception as e:
            W.QMessageBox.warning(window, "Open failed", str(e))
            return None


def show_document(window, doc):
    """A canvas on `doc`, in front. It is opened as a tab if it is not shown anywhere."""
    for cv in window.canvases():
        if cv.doc is doc:
            return cv if window.show_canvas(cv) else None
    if doc.path:
        window.prefs.add_recent(doc.path)
    window._attach(doc, cm.name_of(doc))
    return window.cv


class Source(W.QWidget):
    """A file (open or from disk) and a page range."""
    changed = QtCore.pyqtSignal()

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window_ = window
        row = W.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.combo = W.QComboBox()
        self.combo.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(18)
        for doc in open_documents(window):
            self.combo.addItem(cm.name_of(doc), doc)
        self.browse = W.QPushButton("Browse…")
        self.browse.clicked.connect(self._browse)
        self.pages = W.QLineEdit()
        self.pages.setPlaceholderText("All pages")
        self.pages.setToolTip("Pages to use, for example 1-3, 7. Empty means all.")
        self.pages.setFixedWidth(110)
        row.addWidget(self.combo, 1)
        row.addWidget(self.browse)
        row.addWidget(W.QLabel("Pages"))
        row.addWidget(self.pages)
        self.combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.pages.editingFinished.connect(self.changed.emit)

    def _browse(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Choose a PDF", "", "PDF (*.pdf)")
        if path:
            self.set_path(path)

    def set_path(self, path):
        doc = load_document(self.window_, path)
        if doc is not None:
            self.set_document(doc)

    def set_document(self, doc):
        i = next((i for i in range(self.combo.count()) if self.combo.itemData(i) is doc), -1)
        if i < 0:
            self.combo.addItem(cm.name_of(doc), doc)
            i = self.combo.count() - 1
        if i == self.combo.currentIndex():
            self.changed.emit()
        else:
            self.combo.setCurrentIndex(i)

    @property
    def doc(self):
        return self.combo.currentData()

    def page_list(self):
        return cm.parse_range(self.pages.text(), self.doc.page_count)


class CompareDialog(W.QDialog):
    def __init__(self, window, old_path=None, new_path=None):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle("Compare documents")
        self.resize(760, 700)
        self.pairs: list = []           # [old page or None, new page or None, matrix or None]
        self.areas: list = []
        self.color = QtGui.QColor.fromRgbF(0.85, 0, 0.45)
        lay = W.QVBoxLayout(self)

        files = W.QGridLayout()
        self.old, self.new = Source(window, self), Source(window, self)
        files.addWidget(W.QLabel("Old version"), 0, 0)
        files.addWidget(self.old, 0, 1)
        files.addWidget(W.QLabel("New version"), 1, 0)
        files.addWidget(self.new, 1, 1)
        swap = W.QPushButton("Swap")
        swap.setToolTip("Exchange the old and the new version")
        swap.clicked.connect(self.swap)
        files.addWidget(swap, 0, 2, 2, 1)
        files.setColumnStretch(1, 1)
        lay.addLayout(files)

        row = W.QHBoxLayout()
        row.addWidget(W.QLabel("Pair sheets by"))
        self.by = W.QComboBox()
        self.by.addItem("Sheet number or page label", "number")
        self.by.addItem("Page order", "order")
        row.addWidget(self.by)
        row.addStretch()
        lay.addLayout(row)
        self.table = W.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["New sheet", "Compared with old sheet", "Alignment"])
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(W.QAbstractItemView.NoSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, W.QHeaderView.Stretch)
        head.setSectionResizeMode(1, W.QHeaderView.Stretch)
        head.setSectionResizeMode(2, W.QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(150)
        lay.addWidget(self.table, 1)

        settings = W.QGridLayout()
        settings.setHorizontalSpacing(12)

        def spin(value, top, step, suffix, tip):
            box = W.QDoubleSpinBox()
            box.setRange(0, top)
            box.setSingleStep(step)
            box.setDecimals(2 if step < 1 else 1)
            box.setValue(value)
            box.setSuffix(suffix)
            box.setToolTip(tip)
            return box

        self.sensitivity = W.QComboBox()
        for text, key in (("High", "high"), ("Normal", "normal"), ("Low", "low")):
            self.sensitivity.addItem(text, key)
        self.sensitivity.setCurrentIndex(1)
        self.sensitivity.setToolTip("High also finds faint lines and very small moves. Low suits rough scans.")
        self.alignment = W.QComboBox()
        self.alignment.addItem("Automatic", "auto")
        self.alignment.addItem("None (sheets already match)", "none")
        self.speck = spin(cm.DEFAULTS["speck"], 36, .5, " pt", "Dots smaller than this square are not differences")
        self.min_size = spin(cm.DEFAULTS["min_size"], 144, 1, " pt", "Changes shorter than this are not marked")
        self.join = spin(cm.DEFAULTS["join"], 144, 2, " pt", "Differences closer than this get one cloud")
        self.margin = spin(0, 6, .25, " in", "A border of this width around every sheet is not compared")
        cells = (("Sensitivity", self.sensitivity), ("Alignment", self.alignment), ("Ignore specks under", self.speck),
                 ("Smallest change", self.min_size), ("Join changes within", self.join), ("Ignore margin", self.margin))
        for k, (text, widget) in enumerate(cells):
            settings.addWidget(W.QLabel(text), k // 2, 2 * (k % 2))
            settings.addWidget(widget, k // 2, 2 * (k % 2) + 1)
        area = W.QHBoxLayout()
        pick = W.QPushButton("Areas to ignore…")
        pick.clicked.connect(self.pick_areas)
        self.area_count = W.QLabel("None")
        area.addWidget(pick)
        area.addWidget(self.area_count)
        area.addStretch()
        settings.addLayout(area, 3, 0, 1, 2)
        self.annots = W.QCheckBox("Compare markups too")
        settings.addWidget(self.annots, 3, 2, 1, 2)
        settings.addWidget(W.QLabel("Cloud subject"), 4, 0)
        self.subject = W.QLineEdit("Change")
        settings.addWidget(self.subject, 4, 1)
        settings.addWidget(W.QLabel("Cloud colour"), 4, 2)
        self.color_button = W.QPushButton()
        self.color_button.clicked.connect(self.pick_color)
        settings.addWidget(self.color_button, 4, 3)
        self.replace = W.QCheckBox("Replace the clouds of the last comparison")
        self.replace.setChecked(True)
        self.replace.setToolTip("Removes earlier change clouds from the sheets compared now, with any status or reply. "
                                "Locked clouds stay.")
        settings.addWidget(self.replace, 5, 0, 1, 4)
        settings.setColumnStretch(1, 1)
        settings.setColumnStretch(3, 1)
        lay.addLayout(settings)

        self.status = note(self, "")
        lay.addWidget(self.status)
        buttons = W.QDialogButtonBox()
        self.run_button = buttons.addButton("Compare", W.QDialogButtonBox.AcceptRole)
        buttons.addButton(W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.run)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self._set_color(self.color)
        current = window.doc
        docs = open_documents(window)
        if old_path:
            self.old.set_path(old_path)
        elif current is not None:
            other = next((d for d in docs if d is not current), None)
            self.old.set_document(other or current)
        if new_path:
            self.new.set_path(new_path)
        elif current is not None and any(d is not current for d in docs):
            self.new.set_document(current)
        else:
            self.new.combo.setCurrentIndex(-1)
        for source in (self.old, self.new):
            source.changed.connect(self.rebuild)
        self.by.currentIndexChanged.connect(lambda _i: self.rebuild())
        self.rebuild()

    def _set_color(self, color):
        self.color = color
        pix = QtGui.QPixmap(36, 14)
        pix.fill(color)
        self.color_button.setIcon(QtGui.QIcon(pix))
        self.color_button.setIconSize(pix.size())
        self.color_button.setText(color.name())

    def pick_color(self):
        c = W.QColorDialog.getColor(self.color, self)
        if c.isValid():
            self._set_color(c)

    def pick_areas(self):
        rows = [p for p in self.pairs if p[1] is not None]
        if not rows:
            return self.status.setText("Choose both files first.")
        dlg = AreasDialog(self, self.new.doc.doc[rows[0][1]], self.areas)
        if dlg.exec_() == W.QDialog.Accepted:
            self.areas = dlg.picker.areas
            self.area_count.setText(f"{len(self.areas)} box(es)" if self.areas else "None")

    def swap(self):
        a, b = self.old.doc, self.new.doc
        pa, pb = self.old.pages.text(), self.new.pages.text()
        for source, doc, text in ((self.old, b, pb), (self.new, a, pa)):
            source.combo.blockSignals(True)
            if doc is None:
                source.combo.setCurrentIndex(-1)
            else:
                source.set_document(doc)
            source.combo.blockSignals(False)
            source.pages.setText(text)
        self.rebuild()

    # ---- pairs ----
    def rebuild(self):
        """Pair the pages again from the files, the ranges and the pairing rule."""
        self.pairs = []
        self.status.setText("")
        a, b = self.old.doc, self.new.doc
        if a is not None and b is not None:
            try:
                self.old_labels, self.new_labels = cm.labels(a), cm.labels(b)
                self.pairs = [[i, j, None] for i, j in cm.pair_pages(
                    self.old.page_list(), self.new.page_list(), self.old_labels, self.new_labels, self.by.currentData())]
            except ValueError as e:
                self.status.setText(f"Page range: {e}")
        else:
            self.status.setText("Choose the old and the new version.")
        self._fill()

    def page_name(self, doc_labels, i):
        return f"Page {i + 1}" + (f" ({doc_labels[i]})" if doc_labels[i] else "")

    def _fill(self):
        t = self.table
        t.setRowCount(0)
        for row, (i, j, matrix) in enumerate(self.pairs):
            t.insertRow(row)
            t.setItem(row, 0, W.QTableWidgetItem(self.page_name(self.new_labels, j) if j is not None
                                                 else "(not in the new version)"))
            if j is None:
                t.setItem(row, 1, W.QTableWidgetItem(self.page_name(self.old_labels, i)))
                continue
            combo = W.QComboBox()
            combo.addItem("(none: a new sheet)", None)
            for k in self.old.page_list():
                combo.addItem(self.page_name(self.old_labels, k), k)
            combo.setCurrentIndex(max(0, combo.findData(i)) if i is not None else 0)
            combo.currentIndexChanged.connect(lambda _n, r=row, c=combo: self.set_pair(r, c.currentData()))
            t.setCellWidget(row, 1, combo)
            if i is not None:
                button = W.QPushButton("By hand ✓" if matrix else "3 points…")
                button.setToolTip("Line these two sheets up by clicking three matching points on each")
                button.clicked.connect(lambda _=False, r=row: self.pick_points(r))
                t.setCellWidget(row, 2, button)
        t.resizeRowsToContents()
        self.run_button.setEnabled(any(p[0] is not None and p[1] is not None for p in self.pairs))

    def set_pair(self, row, old):
        """Correct one pair. An old page belongs to one new page only; pages left over are listed at the end."""
        rows = [p for p in self.pairs if p[1] is not None]
        target = self.pairs[row]
        for p in rows:
            if old is not None and p[0] == old:
                p[0], p[2] = None, None
        target[0], target[2] = old, None
        used = {p[0] for p in rows}
        self.pairs = rows + [[k, None, None] for k in self.old.page_list() if k not in used]
        QtCore.QTimer.singleShot(0, self._fill)          # not while the combo box that changed is still busy

    def pick_points(self, row):
        i, j, _ = self.pairs[row]
        dlg = PointsDialog(self, self.old.doc.doc[i], self.new.doc.doc[j],
                           f"{cm.name_of(self.old.doc)}, {self.page_name(self.old_labels, i)}",
                           f"{cm.name_of(self.new.doc)}, {self.page_name(self.new_labels, j)}")
        if dlg.exec_() == W.QDialog.Accepted:
            self.pairs[row][2] = tuple(dlg.matrix)
            self._fill()

    # ---- run ----
    def settings(self):
        return dict(sensitivity=self.sensitivity.currentData(), speck=self.speck.value(), min_size=self.min_size.value(),
                    join=self.join.value(), margin=self.margin.value() * 72, ignore=[tuple(a) for a in self.areas],
                    annots=self.annots.isChecked(), align=self.alignment.currentData())

    def run(self):
        window, old, new = self.window_, self.old.doc, self.new.doc
        if old is None or new is None:
            return self.status.setText("Choose the old and the new version.")
        for cv in window.canvases():
            if cv.doc in (old, new) and not window.commit_form(cv):
                return
        try:
            results = run_job(self, "Compare", cm.worker, cm.snapshot(old), cm.snapshot(new),
                              [tuple(p) for p in self.pairs], self.settings())
        except (RuntimeError, PermissionError, OSError, ValueError) as e:
            return W.QMessageBox.warning(self, "Compare", str(e))
        if results is None:
            return self.status.setText("Cancelled. Nothing was changed.")
        cv = show_document(window, new)
        if cv is None:
            return
        done = window._run(cm.apply, new, results, color=self.color.getRgbF()[:3],
                           subject=self.subject.text().strip() or "Change", replace=self.replace.isChecked(),
                           old_name=cm.name_of(old))
        if done is None:
            return
        self.accept()
        show_report(window, old, new, results, done)


def show_report(window, old, new, results, done):
    previous = getattr(window, "compare_report", None)
    if previous is not None:
        previous.close()
    window.compare_report = ReportDialog(window, old, new, results, done)
    window.compare_report.show()
    return window.compare_report


class ReportDialog(W.QDialog):
    """The pairs that were compared. It stays open beside the drawing."""
    WORDS = {"changed": "Changed", "unchanged": "No changes", "added": "Only in new", "removed": "Only in old",
             "failed": "Not compared", "unaligned": "Could not align"}

    def __init__(self, window, old, new, results, done):
        super().__init__(window)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, False)
        self.window_, self.old, self.new, self.results = window, old, new, results
        self.at = None                  # the change last stepped to: (page, number)
        self.setWindowTitle("Changed sheets")
        self.resize(720, 420)
        lay = W.QVBoxLayout(self)
        text = cm.summary(results)
        text += f" Added {done['added']} cloud(s) to {cm.name_of(new)}."
        if done["removed"]:
            text += f" Replaced {done['removed']} earlier cloud(s)."
        if done["locked"]:
            text += f" {done['locked']} locked cloud(s) were kept."
        if done["added"] or done["removed"]:
            text += " Undo takes back the whole comparison. The file is not saved yet."
        self.summary = note(self, text)
        lay.addWidget(self.summary)
        labels = cm.labels(new), cm.labels(old)
        self.table = t = W.QTableWidget(len(results), 4)
        t.setHorizontalHeaderLabels(["Sheet", "Result", "Changes", "Notes"])
        t.verticalHeader().hide()
        t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        t.setSelectionMode(W.QAbstractItemView.SingleSelection)
        t.setWordWrap(True)
        head = t.horizontalHeader()
        for column in range(3):
            head.setSectionResizeMode(column, W.QHeaderView.ResizeToContents)
        head.setSectionResizeMode(3, W.QHeaderView.Stretch)
        for row, r in enumerate(results):
            if r["new"] is not None:
                sheet = labels[0][r["new"]] or f"Page {r['new'] + 1}"
            else:
                sheet = (labels[1][r["old"]] or f"Page {r['old'] + 1}") + " (old)"
            for column, value in enumerate((sheet, self.WORDS[r["status"]], str(len(r["regions"])), r["note"])):
                item = W.QTableWidgetItem(value)
                item.setToolTip(value)
                t.setItem(row, column, item)
        t.cellClicked.connect(lambda row, _c: self.go_to(row))
        lay.addWidget(t, 1)
        row = W.QHBoxLayout()
        self.buttons = {}
        for text, fn in (("Previous change", lambda: self.step(-1)), ("Next change", lambda: self.step(1)),
                         ("Side by side", self.side_by_side), ("Close", self.close)):
            b = W.QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
            self.buttons[text] = b
            if text == "Next change":
                row.addStretch()
        lay.addLayout(row)
        self.status = note(self, "")
        lay.addWidget(self.status)
        QtCore.QTimer.singleShot(0, t.resizeRowsToContents)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.table.resizeRowsToContents()

    def _view(self):
        cv = show_document(self.window_, self.new) if any(c.doc is self.new for c in self.window_.canvases()) else None
        if cv is None:
            self.status.setText("The new version has been closed.")
        return cv

    def _select(self, cv, page, markup):
        cv.set_tool("Select")
        cv.goto_page(page, max(0, markup.rect.y0 - 80))
        cv.select(markup)

    def go_to(self, row):
        r = self.results[row]
        self.status.setText("")
        if r["new"] is None:
            return self.status.setText("This sheet is only in the old version.")
        cv = self._view()
        if cv is None or r["new"] >= self.new.page_count:
            return
        found = cm.tagged(self.new, r["new"])
        if found:
            page, number, markup = found[0]
            self.at = page, number
            self._select(cv, page, markup)
        else:
            cv.goto_page(r["new"])

    def step(self, way):
        """To the next or previous change cloud that is still there."""
        cv = self._view()
        if cv is None:
            return
        found = cm.tagged(self.new)
        if not found:
            return self.status.setText("There are no change clouds.")
        keys = [(p, n) for p, n, _m in found]
        if self.at is None:
            k = 0 if way > 0 else len(found) - 1
        elif way > 0:
            k = next((i for i, key in enumerate(keys) if key > self.at), 0)
        else:
            k = next((i for i in reversed(range(len(keys))) if keys[i] < self.at), len(keys) - 1)
        page, number, markup = found[k]
        self.at = page, number
        self._select(cv, page, markup)
        self.status.setText(f"Change {k + 1} of {len(found)}: {markup.comment}")

    def side_by_side(self):
        """The old sheet and the new sheet of the chosen row in the split view."""
        row = self.table.currentRow()
        if row < 0:
            row = next((k for k, r in enumerate(self.results) if r["old"] is not None and r["new"] is not None), -1)
        if row < 0:
            return self.status.setText("No sheet is in both versions.")
        r = self.results[row]
        if self.old is self.new:
            return self.status.setText("Both versions are the same file.")
        if r["old"] is None or r["new"] is None:
            return self.status.setText("This sheet is in one version only.")
        if self._view() is None:
            return
        if not any(c.doc is self.old for c in self.window_.canvases()):
            # never shown, or closed since: read the file again rather than bring back what was closed
            doc = load_document(self.window_, self.old.path) if self.old.path else None
            if doc is None:
                return self.status.setText("The old version has been closed.")
            self.old = doc
        side_by_side(self.window_, self.old, r["old"], self.new, r["new"])


def side_by_side(window, old, old_page, new, new_page):
    cv_old = show_document(window, old)
    cv_new = show_document(window, new)
    if cv_old is None or cv_new is None:
        return
    if not window.many_panes:
        window.show_in_other_pane(cv_new, move=True)          # old on the left, new on the right
    elif window.pane_of(cv_old) is window.pane_of(cv_new):
        window.show_in_other_pane(cv_new, move=True)

    def settle():
        views = []
        for doc, page in ((old, old_page), (new, new_page)):
            cv = next((c for c in window.canvases() if c.doc is doc), None)
            if cv is None:
                return
            window.pane_of(cv).setCurrentWidget(cv)
            views.append((cv, page))
        for cv, _page in views:                               # the two move together, whatever was ticked
            box = window.pane_of(cv).sync_box
            if box is not None and not box.isHidden() and not box.isChecked():
                box.setChecked(True)
        window.view_link.busy = True
        try:
            for cv, page in views:
                cv.goto_page(page)
        finally:
            window.view_link.busy = False
        window.view_link.rebase()
        window.show_canvas(views[1][0])

    QtCore.QTimer.singleShot(0, lambda: QtCore.QTimer.singleShot(0, settle))


def compare_documents(window, old_path=None, new_path=None):
    CompareDialog(window, old_path, new_path).exec_()
