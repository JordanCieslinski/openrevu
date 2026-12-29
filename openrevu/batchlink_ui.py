"""The Batch Link window: find sheet references, tick the ones to link, then add them."""
from __future__ import annotations

import os
from contextlib import contextmanager

from PyQt5 import QtCore, QtWidgets as W

from . import batchlink
from .filesafety import same_file
from .page_tools_ui import _Dialog, _note

THIS = "This document (not saved yet)"
CUSTOM = "Chosen area (percent)"


@contextmanager
def progress_box(parent, title):
    """A progress window with Cancel. The callback raises InterruptedError when it was pressed."""
    box = W.QProgressDialog(title, "Cancel", 0, 0, parent)
    box.setWindowTitle(title)
    box.setWindowModality(QtCore.Qt.WindowModal)
    box.setMinimumDuration(400)
    box.setMinimumWidth(420)

    def step(message, done, total):
        box.setMaximum(total + 1)
        box.setLabelText(message)
        box.setValue(done)
        W.QApplication.processEvents()
        if box.wasCanceled():
            raise InterruptedError("Cancelled.")

    try:
        yield step
    finally:
        box.close()
        box.deleteLater()


class BatchLinkDialog(_Dialog):
    def __init__(self, window):
        super().__init__(window)
        self.main = window
        self.scan = None
        self.results = []
        self.setWindowTitle("Batch link")
        layout = W.QVBoxLayout(self)
        layout.addWidget(_note("Finds mentions of sheet numbers in the text of the files and links them to that sheet."))
        self.files = W.QListWidget()
        self.files.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.files.setMinimumHeight(80)
        self.files.setMaximumHeight(130)
        self.files.setWordWrap(True)
        self.files.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.files)
        row = W.QHBoxLayout()
        for text, fn in (("Add files…", self.add_files), ("Take out", self.take_out)):
            button = W.QPushButton(text, autoDefault=False)
            button.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)

        form = W.QFormLayout()
        self.region = W.QComboBox()
        self.region.addItems([*batchlink.REGIONS, CUSTOM])
        self.region.currentTextChanged.connect(lambda _: self._sync())
        form.addRow("Look in", self.region)
        self.area_box = W.QWidget()
        area = W.QHBoxLayout(self.area_box)
        area.setContentsMargins(0, 0, 0, 0)
        self.area = []
        for label, value in (("Left", 0), ("Top", 0), ("Right", 100), ("Bottom", 100)):
            area.addWidget(W.QLabel(label))
            spin = W.QSpinBox(minimum=0, maximum=100, value=value)
            self.area.append(spin)
            area.addWidget(spin)
        area.addStretch(1)
        form.addRow("", self.area_box)
        self.mask = W.QLineEdit(maxLength=batchlink.MAX_MASK, placeholderText="Any sheet number")
        form.addRow("Pattern", self.mask)
        layout.addLayout(form)
        layout.addWidget(_note("In a pattern, # is a digit, @ a letter, ? any one character and * any letters and "
                               "digits. Example: @-### finds A-101."))
        self.find_button = W.QPushButton("Find references", autoDefault=False)
        self.find_button.clicked.connect(lambda: self.find())
        layout.addWidget(self.find_button, 0, QtCore.Qt.AlignLeft)

        self.table = t = W.QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["File", "Page", "Text", "Goes to"])
        head = t.horizontalHeader()
        head.setSectionResizeMode(W.QHeaderView.Stretch)
        for column in (1, 2):
            head.setSectionResizeMode(column, W.QHeaderView.ResizeToContents)
        t.setWordWrap(True)
        head.setDefaultAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        t.verticalHeader().hide()
        t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        t.setMinimumSize(640, 230)
        t.itemChanged.connect(lambda _: self._sync())
        layout.addWidget(t, 1)
        ticks = W.QHBoxLayout()
        for text, state in (("Tick all", True), ("Untick all", False)):
            button = W.QPushButton(text, autoDefault=False)
            button.clicked.connect(lambda _=False, s=state: self.tick_all(s))
            ticks.addWidget(button)
        ticks.addStretch(1)
        layout.addLayout(ticks)
        self.status = _note("")
        layout.addWidget(self.status)

        self.copies = W.QRadioButton("Write copies into a folder you choose")
        self.replace = W.QRadioButton("Change the original files")
        self.copies.setChecked(True)
        layout.addWidget(self.copies)
        layout.addWidget(self.replace)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        self.remove_button = buttons.addButton("Remove earlier links", W.QDialogButtonBox.ActionRole)
        self.link_button = buttons.addButton("Add links", W.QDialogButtonBox.ActionRole)
        self.remove_button.setAutoDefault(False)
        self.remove_button.clicked.connect(lambda: self.apply(remove=True))
        self.link_button.clicked.connect(lambda: self.apply())
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if window.doc:
            self.add_path(window.doc.path or THIS)
        self._sync()

    # ---- the files ----
    def paths(self):
        return [self.files.item(i).data(QtCore.Qt.UserRole) for i in range(self.files.count())]

    def add_path(self, path):
        if any(p == path or (p != THIS and path != THIS and same_file(p, path)) for p in self.paths()):
            return
        folder = os.path.basename(os.path.dirname(path))
        item = W.QListWidgetItem(path if path == THIS else f"{os.path.basename(path)}  (in {folder or os.sep})")
        item.setData(QtCore.Qt.UserRole, path)
        item.setToolTip(path)
        self.files.addItem(item)
        self._changed()

    def add_files(self):
        paths, _ = W.QFileDialog.getOpenFileNames(self, "Add PDFs", "", "PDF (*.pdf)")
        for path in paths:
            self.add_path(os.path.abspath(path))

    def take_out(self):
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self._changed()

    def _changed(self):
        self.scan = None
        if hasattr(self, "table"):
            self.table.setRowCount(0)
            self._sync()

    def live(self):
        """True when the only file is the open document: it is changed in the window, as one undo step."""
        doc = self.main.doc
        paths = self.paths()
        return bool(doc) and len(paths) == 1 and (paths[0] == THIS or bool(doc.path) and same_file(paths[0], doc.path))

    def _open_docs(self):
        return [cv.doc for cv in self.main.documents()]

    def _blocked(self, replace):
        """Why the files on disk cannot be used as they are, or None."""
        for path in self.paths():
            if path == THIS:
                return "Save the open document first."
            for doc in self._open_docs():
                if doc.path and same_file(path, doc.path):
                    if doc.modified:
                        return f"{os.path.basename(path)} has changes that are not saved. Save it first."
                    if replace:
                        return f"{os.path.basename(path)} is open in a tab. Close the tab first, or write copies."
        return None

    def _region(self):
        name = self.region.currentText()
        return tuple(s.value() / 100 for s in self.area) if name == CUSTOM else batchlink.REGIONS[name]

    # ---- the steps ----
    def find(self):
        paths = self.paths()
        if not paths:
            return
        opened = {}
        if self.live():
            opened = {paths[0]: self.main.doc}
        elif reason := self._blocked(False):
            return W.QMessageBox.information(self, "Batch link", reason)
        try:
            with progress_box(self, "Finding references") as step:
                found = batchlink.scan(paths, region=self._region(), mask=self.mask.text(), opened=opened,
                                       progress=step)
        except InterruptedError:
            return
        except (ValueError, OSError, RuntimeError) as e:
            return W.QMessageBox.warning(self, "Batch link", str(e))
        self.scan = found
        self._fill()

    def _fill(self):
        t, paths = self.table, self.scan.paths
        t.blockSignals(True)
        t.setRowCount(len(self.scan.references))
        for row, ref in enumerate(self.scan.references):
            where = f"page {ref.target_page + 1}"
            if ref.target_file != ref.file:
                where = f"{os.path.basename(paths[ref.target_file])}, {where}"
            for col, text in enumerate((os.path.basename(paths[ref.file]), str(ref.page + 1), ref.text, where)):
                item = W.QTableWidgetItem(text)
                item.setToolTip(paths[ref.file] if col == 0 else text)
                if col == 0:
                    item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                    item.setCheckState(QtCore.Qt.Checked)
                t.setItem(row, col, item)
        t.blockSignals(False)
        t.resizeRowsToContents()
        self._sync()

    def tick_all(self, on):
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)

    def chosen(self):
        return [ref for row, ref in enumerate(self.scan.references if self.scan else [])
                if self.table.item(row, 0).checkState() == QtCore.Qt.Checked]

    def _sync(self):
        if not hasattr(self, "link_button"):
            return
        self.area_box.setEnabled(self.region.currentText() == CUSTOM)
        live = self.live()
        for button in (self.copies, self.replace):
            button.setEnabled(not live)
        count = len(self.chosen())
        if self.scan is None:
            text = ("Links go into the open document. Save it when you are ready." if live else
                    "Press Find references to see what would be linked.")
        else:
            text = f"{count} of {len(self.scan.references)} reference(s) ticked. {len(self.scan.sheets)} sheet number(s)."
            problems = [f"{os.path.basename(self.scan.paths[f])}: {why}" for f, why in self.scan.problems.items()]
            text = "\n".join([text, *problems[:4], *self.scan.notes])
        self.status.setText(text)
        self.status.setMinimumHeight(self.status.heightForWidth(max(380, self.status.width())))
        self.link_button.setEnabled(count > 0)
        self.remove_button.setEnabled(bool(self.paths()))

    def apply(self, remove=False):
        if self.live():
            return self._apply_live(remove)
        replace = self.replace.isChecked()
        if reason := self._blocked(replace):
            return W.QMessageBox.information(self, "Batch link", reason)
        paths = self.paths()
        scan = self.scan if self.scan and not remove else batchlink.Scan(paths)
        outputs = list(paths)
        if replace:
            if W.QMessageBox.question(self, "Batch link", f"Change {len(paths)} original file(s)? This cannot be undone.",
                                      W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No) != W.QMessageBox.Yes:
                return
        else:
            folder = W.QFileDialog.getExistingDirectory(self, "Folder for the copies")
            if not folder:
                return
            outputs = batchlink.output_paths(paths, folder)
        try:
            with progress_box(self, "Writing files") as step:
                self.results = batchlink.write(scan, [] if remove else self.chosen(), outputs, replace=replace,
                                               remove=remove, progress=step)
        except InterruptedError:
            return W.QMessageBox.information(self, "Batch link", "Cancelled. Files written before that are kept.")
        lines = [f"{os.path.basename(p)}: {'' if ok else 'not done: '}{message}" for p, ok, message in self.results]
        W.QMessageBox.information(self, "Batch link", "\n".join(lines[:40]))
        self._changed()

    def _apply_live(self, remove):
        window, doc = self.main, self.main.doc
        if remove:
            count = len(batchlink.marked(doc))
            if count:
                window._run(batchlink.remove_links, doc)
            message = f"{count} link(s) removed."
        else:
            refs = self.chosen()
            made = window._run(batchlink.add_links, doc, refs, 0, [doc.path or ""])
            if made is None:
                return
            message = f"{made[0]} link(s) added. Save the document to keep them."
        self.results = [(doc.path, True, message)]
        window.statusBar().showMessage(message)
        self.scan = None
        self.table.setRowCount(0)
        self._sync()
        self.status.setText(message)


def open_batch_link(window):
    dialog = BatchLinkDialog(window)
    dialog.exec_()
    dialog.deleteLater()
