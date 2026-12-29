"""The Overlay Pages window, and the window that changes an overlay's layers afterwards."""
from __future__ import annotations

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import compare_marks as cm, overlay
from ._util import undo_step
from .background import run_job
from .compare_ui import PointsDialog, Source, note, show_document
from .core import Document


def swatch(button, color):
    pix = QtGui.QPixmap(40, 14)
    pix.fill(QtGui.QColor.fromRgbF(*color))
    button.setIcon(QtGui.QIcon(pix))
    button.setIconSize(pix.size())
    button.setToolTip(f"Colour {QtGui.QColor.fromRgbF(*color).name()}. Click to change it.")


class LayerTable(W.QTableWidget):
    """Layers, bottom first, with a colour button and an opacity box in each row."""

    def __init__(self, headers, stretch=0):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().hide()
        self.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.setSelectionMode(W.QAbstractItemView.SingleSelection)
        head = self.horizontalHeader()
        for column in range(len(headers)):
            head.setSectionResizeMode(column, W.QHeaderView.Stretch if column == stretch else W.QHeaderView.ResizeToContents)
        self.setMinimumHeight(180)

    def color_button(self, row, column, layer):
        button = W.QPushButton()
        swatch(button, layer["color"])

        def pick():
            c = W.QColorDialog.getColor(QtGui.QColor.fromRgbF(*layer["color"]), self)
            if c.isValid():
                layer["color"] = c.getRgbF()[:3]
                swatch(button, layer["color"])

        button.clicked.connect(lambda _=False: pick())
        self.setCellWidget(row, column, button)

    def opacity_box(self, row, column, layer):
        box = W.QSpinBox()
        box.setRange(5, 100)
        box.setSuffix(" %")
        box.setValue(round(layer["opacity"] * 100))
        box.valueChanged.connect(lambda v: layer.__setitem__("opacity", v / 100))
        self.setCellWidget(row, column, box)


def moved(items, row, way):
    """Swap items[row] with its neighbour; returns where it is now."""
    other = row + way
    if 0 <= row < len(items) and 0 <= other < len(items):
        items[row], items[other] = items[other], items[row]
        return other
    return row


class OverlayDialog(W.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle("Overlay pages")
        self.resize(820, 520)
        self.layers: list = []          # bottom first: {"doc", "page", "color", "opacity", "align"}
        lay = W.QVBoxLayout(self)
        lay.addWidget(note(self, "Each sheet gets its own colour and PDF layer. Where the drawings agree the colours "
                                 "add up to a dark line. The first sheet is the one the others are lined up with."))
        add = W.QHBoxLayout()
        self.source = Source(window, self)
        if window.doc is not None:
            self.source.set_document(window.doc)
        add.addWidget(self.source, 1)
        button = W.QPushButton("Add sheets")
        button.clicked.connect(lambda _=False: self.add_pages())
        add.addWidget(button)
        lay.addLayout(add)
        self.table = LayerTable(["Sheet", "Colour", "Opacity", "Alignment"])
        lay.addWidget(self.table, 1)
        row = W.QHBoxLayout()
        for text, fn in (("Move up", lambda: self.move(-1)), ("Move down", lambda: self.move(1)),
                         ("Remove", self.remove)):
            b = W.QPushButton(text)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.markups = W.QCheckBox("Include markups and form fields")
        lay.addWidget(self.markups)
        out = W.QHBoxLayout()
        out.addWidget(W.QLabel("Put the overlay in"))
        self.output = W.QComboBox()
        self.output.addItem("A new document", "new")
        if window.doc is not None:
            self.output.addItem(f"A new page at the end of {cm.name_of(window.doc)}", window.doc)
        self.output.setSizeAdjustPolicy(W.QComboBox.AdjustToContents)
        out.addWidget(self.output)
        out.addStretch()
        lay.addLayout(out)
        self.status = note(self, "")
        lay.addWidget(self.status)
        buttons = W.QDialogButtonBox()
        self.create_button = buttons.addButton("Create overlay", W.QDialogButtonBox.AcceptRole)
        buttons.addButton(W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(lambda: self.create())
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self._fill()

    def add_pages(self):
        doc = self.source.doc
        if doc is None:
            return self.status.setText("Choose a file first.")
        try:
            pages = self.source.page_list()
        except ValueError as e:
            return self.status.setText(f"Page range: {e}")
        if len(self.layers) + len(pages) > 12:
            return self.status.setText("An overlay holds up to 12 sheets. Give a page range.")
        self.status.setText("")
        for p in pages:
            color = overlay.COLORS[len(self.layers) % len(overlay.COLORS)]
            self.layers.append({"doc": doc, "page": p, "color": color, "opacity": 1.0, "align": "auto"})
        self._fill()

    def move(self, way):
        row = moved(self.layers, self.table.currentRow(), way)
        self._fill()
        self.table.selectRow(row)

    def remove(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.layers):
            del self.layers[row]
            self._fill()

    def name(self, layer):
        label = cm.labels(layer["doc"])[layer["page"]]
        return f"{cm.name_of(layer['doc'])}, page {layer['page'] + 1}" + (f" ({label})" if label else "")

    def _fill(self):
        t = self.table
        t.setRowCount(0)
        for row, layer in enumerate(self.layers):
            t.insertRow(row)
            item = W.QTableWidgetItem(self.name(layer))
            item.setToolTip(item.text())
            t.setItem(row, 0, item)
            t.color_button(row, 1, layer)
            t.opacity_box(row, 2, layer)
            if row == 0:
                t.setItem(row, 3, W.QTableWidgetItem("Base sheet"))
                continue
            combo = W.QComboBox()
            combo.addItem("Automatic", "auto")
            combo.addItem("None", "none")
            combo.addItem("Three points…", "points")
            if isinstance(layer["align"], tuple):
                combo.addItem("Three points (set)", "set")
                combo.setCurrentIndex(3)
            else:
                combo.setCurrentIndex(0 if layer["align"] == "auto" else 1)
            combo.setSizeAdjustPolicy(W.QComboBox.AdjustToContents)
            combo.activated.connect(lambda _n, r=row, c=combo: self.set_alignment(r, c.currentData()))
            t.setCellWidget(row, 3, combo)
        t.resizeRowsToContents()
        self.create_button.setEnabled(len(self.layers) >= 2)

    def set_alignment(self, row, how):
        layer, base = self.layers[row], self.layers[0]
        if how == "points":
            dlg = PointsDialog(self, layer["doc"].doc[layer["page"]], base["doc"].doc[base["page"]],
                               self.name(layer), self.name(base))
            if dlg.exec_() == W.QDialog.Accepted:
                layer["align"] = tuple(dlg.matrix)
                layer["base"] = base["doc"], base["page"]
        elif how != "set":
            layer["align"] = how
        QtCore.QTimer.singleShot(0, self._fill)

    def create(self):
        window = self.window_
        if len(self.layers) < 2:
            return self.status.setText("Add at least two sheets.")
        base = self.layers[0]
        stale = [x for x in self.layers[1:] if isinstance(x["align"], tuple) and x["base"] != (base["doc"], base["page"])]
        if stale:
            return self.status.setText("The first sheet changed. Set the three points again.")
        docs = []
        for x in self.layers:
            if x["doc"] not in docs:
                docs.append(x["doc"])
        for cv in window.canvases():
            if cv.doc in docs and not window.commit_form(cv):
                return
        shots = [cm.snapshot(d) for d in docs]
        wanted = [x for x in self.layers[1:] if x["align"] == "auto"]
        matrices = {}
        if wanted:
            try:
                found = run_job(self, "Lining up", overlay.worker, shots,
                                [(docs.index(x["doc"]), x["page"]) for x in [base, *wanted]])
            except (RuntimeError, OSError, ValueError) as e:
                return W.QMessageBox.warning(self, "Overlay pages", str(e))
            if found is None:
                return self.status.setText("Cancelled. Nothing was changed.")
            for x, m in zip(wanted, found):
                if m is None:
                    return self.status.setText(f"Could not line up {self.name(x)}. Choose Three points or None for it.")
                matrices[id(x)] = m
        sources = []
        try:
            for data, password in shots:
                pdf = fitz.open("pdf", data)
                if (pdf.needs_pass or password) and not pdf.authenticate(password or ""):
                    raise ValueError("Cannot unlock a source document.")
                sources.append(pdf)
            layers = [{"source": sources[docs.index(x["doc"])], "page": x["page"], "color": x["color"],
                       "opacity": x["opacity"], "name": self.name(x),
                       "matrix": matrices.get(id(x)) or (x["align"] if isinstance(x["align"], tuple) else None)}
                      for x in self.layers]
            hidden = any(not c["on"] for d in docs for c in d.layers())
            if not self.build(layers, base):
                return
        finally:
            for pdf in sources:
                pdf.close()
        self.accept()
        window.statusBar().showMessage(
            "Overlay created. Switch its layers in the Layers panel; change colours with Document > Overlay layers."
            + (" Hidden layers of the sources are shown in the overlay." if hidden else ""))

    def build(self, layers, base):
        window, target = self.window_, self.output.currentData()
        markups = self.markups.isChecked()
        try:
            if target == "new":
                doc = Document()
                overlay.add_page(doc.doc, layers, markups=markups)
                copy_scale(base, doc, 0)
                overlay.reload(doc)
                doc.clear_history()          # undo must not take away the only page
                doc.modified = True
                show_document(window, doc)
                return True
            cv = show_document(window, target)
            if cv is None:
                return False

            def add():
                with undo_step(target):
                    n = overlay.add_page(target.doc, layers, markups=markups)
                    target._invalidate_pages()
                    copy_scale(base, target, n)
                overlay.reload(target)
                return n

            n = window._run(add, structural=True)
            if n is None:
                return False
            window.refresh_all()
            n = target.page_count - 1
            QtCore.QTimer.singleShot(0, lambda: window.cv and window.cv.goto_page(n))
            return True
        except (RuntimeError, ValueError, OSError) as e:
            W.QMessageBox.warning(self, "Overlay pages", str(e))
            return False


def copy_scale(base, doc, pno):
    """The base sheet's scale holds on the overlay, which keeps its size."""
    source, page = base["doc"], base["page"]
    if page in source.page_scales or source.default_scale_explicit:
        doc.set_scale(source.scale_for(page), page=pno)


class LayersDialog(W.QDialog):
    """Colour, opacity, visibility and order of the layers of one overlay page."""

    def __init__(self, window, doc, page):
        super().__init__(window)
        self.window_, self.doc, self.page = window, doc, page
        self.layers = overlay.read(doc.doc, page)
        live = {c["text"]: c["on"] for c in doc.layers()}          # what the Layers panel shows now
        for x in self.layers:
            x["visible"] = live.get(x["name"], x["visible"])
        self.setWindowTitle("Overlay layers")
        self.resize(720, 360)
        lay = W.QVBoxLayout(self)
        lay.addWidget(note(self, f"The layers of page {page + 1}, bottom first."))
        self.table = LayerTable(["Layer", "Show", "Colour", "Opacity"])
        lay.addWidget(self.table, 1)
        row = W.QHBoxLayout()
        for text, way in (("Move up", -1), ("Move down", 1)):
            b = W.QPushButton(text)
            b.clicked.connect(lambda _=False, w=way: self.move(w))
            row.addWidget(b)
        row.addStretch()
        box = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        box.accepted.connect(lambda: self.apply())
        box.rejected.connect(self.reject)
        row.addWidget(box)
        lay.addLayout(row)
        self._fill()

    def _fill(self):
        t = self.table
        t.setRowCount(0)
        for row, layer in enumerate(self.layers):
            t.insertRow(row)
            item = W.QTableWidgetItem(layer["name"])
            item.setToolTip(layer["name"])
            t.setItem(row, 0, item)
            show = W.QCheckBox()
            show.setChecked(layer["visible"])
            show.toggled.connect(lambda on, x=layer: x.__setitem__("visible", on))
            holder = W.QWidget()
            inner = W.QHBoxLayout(holder)
            inner.setContentsMargins(10, 0, 10, 0)
            inner.addWidget(show)
            t.setCellWidget(row, 1, holder)
            t.color_button(row, 2, layer)
            t.opacity_box(row, 3, layer)
        t.resizeRowsToContents()

    def move(self, way):
        row = moved(self.layers, self.table.currentRow(), way)
        self._fill()
        self.table.selectRow(row)

    def apply(self):
        cv = show_document(self.window_, self.doc)
        if cv is None:
            return
        if self.window_._run(overlay.change, self.doc, self.page, self.layers, structural=True) is None:
            return
        self.window_.refresh_all()
        self.accept()


def overlay_pages(window):
    OverlayDialog(window).exec_()


def overlay_layers(window):
    if not window._need_doc():
        return
    doc, page = window.doc, window.cv.current_page()
    if not overlay.read(doc.doc, page):
        page = next((i for i in range(doc.page_count) if overlay.read(doc.doc, i)), None)
    if page is None:
        return window.statusBar().showMessage("No overlay page in this document. Make one with Overlay pages.")
    LayersDialog(window, doc, page).exec_()
