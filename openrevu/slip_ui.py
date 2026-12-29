"""The Slip Sheets window: a new file, a table of pairs that can be changed, and what to keep."""
from __future__ import annotations

import os

from PyQt5 import QtCore, QtWidgets as W

from . import slip
from .core import Document
from .filesafety import PasswordRequired
from .page_tools_ui import _Dialog, _note

NEW_SHEET = "Add as a new sheet"


def open_source(window, path):
    """The Document of the file with the new sheets, asking for a password. None if it was cancelled or failed."""
    password = None
    while True:
        try:
            return Document(path, password)
        except PasswordRequired:
            password, ok = W.QInputDialog.getText(window, "Password", f"Password for {os.path.basename(path)}:",
                                                  W.QLineEdit.Password)
            if not ok:
                return None
        except Exception as e:                       # unreadable or damaged
            W.QMessageBox.warning(window, "Slip sheets", f"That file could not be opened: {e}")
            return None


def _describe(row, index):
    number, title, label = row
    name = " ".join(x for x in (number or (label and f"label {label}"), title) if x)
    return f"Page {index + 1}" + (f": {name}" if name else "")


class SlipDialog(_Dialog):
    def __init__(self, window, path=None):
        super().__init__(window)
        self.main, self.doc = window, window.doc
        self.source = None
        self.setWindowTitle("Slip sheets")
        self.old_names = slip.names(self.doc)
        layout = W.QVBoxLayout(self)

        top = W.QHBoxLayout()
        self.file = W.QLineEdit(readOnly=True, placeholderText="No file chosen")
        browse = W.QPushButton("Choose new file…", autoDefault=False)
        browse.clicked.connect(self.browse)
        top.addWidget(self.file, 1)
        top.addWidget(browse)
        layout.addLayout(top)
        how = W.QHBoxLayout()
        how.addWidget(W.QLabel("Match by"))
        self.by = W.QComboBox()
        for key, text in slip.MATCHES.items():
            self.by.addItem(text, key)
        self.by.activated.connect(lambda _: self.fill())
        how.addWidget(self.by)
        how.addStretch(1)
        layout.addLayout(how)

        self.table = t = W.QTableWidget(0, 2)
        t.setHorizontalHeaderLabels(["Sheet in the new file", "Replaces in this document"])
        t.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        t.horizontalHeader().setDefaultAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        t.verticalHeader().hide()
        t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(W.QAbstractItemView.NoSelection)
        t.setMinimumSize(640, 200)
        layout.addWidget(t, 1)
        self.status = _note("Choose the file with the new sheets.")
        layout.addWidget(self.status)

        keep = W.QGroupBox("Carry over from the old sheets")
        grid = W.QGridLayout(keep)
        self.markups = W.QCheckBox("Markups")
        self.links = W.QCheckBox("Links")
        self.bookmarks = W.QCheckBox("Bookmarks")
        self.scales = W.QCheckBox("Scales")
        for k, box in enumerate((self.markups, self.links, self.bookmarks, self.scales)):
            box.setChecked(True)
            grid.addWidget(box, 0, k)
        layout.addWidget(keep)

        old = W.QGroupBox("The old pages")
        column = W.QVBoxLayout(old)
        self.old = {key: W.QRadioButton(text) for key, text in slip.OLD_PAGES.items()}
        for button in self.old.values():
            column.addWidget(button)
            button.toggled.connect(lambda _: self._sync())
        self.supersede = W.QCheckBox("Mark the old pages as superseded")
        column.addWidget(self.supersede)
        layout.addWidget(old)

        self.line_up = W.QCheckBox("Line up shifted sheets and move the markups with them")
        self.add_new = W.QCheckBox("Add sheets that had no match, at the end")
        self.add_new.setChecked(True)
        self.add_new.toggled.connect(lambda _: self._sync())
        layout.addWidget(self.line_up)
        layout.addWidget(self.add_new)
        form = W.QFormLayout()
        self.revision = W.QLineEdit(maxLength=40, placeholderText="Optional")
        self.description = W.QLineEdit(maxLength=200, placeholderText="Optional")
        form.addRow("Revision name", self.revision)
        form.addRow("Revision note", self.description)
        layout.addLayout(form)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Cancel)
        self.apply_button = buttons.addButton("Replace sheets", W.QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.old["remove"].setChecked(True)
        self._sync()
        if path:
            self.load(path)

    def browse(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "New version of the sheets", "", "PDF (*.pdf)")
        if path:
            self.load(path)

    def load(self, path):
        source = open_source(self, path)
        if source is None:
            return
        self.close_source()
        self.source = source
        self.file.setText(os.path.basename(path))
        self.file.setToolTip(path)
        self.new_names = slip.names(source)
        self.fill()

    def fill(self):
        if self.source is None:
            return
        found = slip.match(self.doc, self.source, self.by.currentData())
        self.table.setRowCount(len(found))
        for j, old in enumerate(found):
            item = W.QTableWidgetItem(_describe(self.new_names[j], j))
            item.setToolTip(item.text())
            self.table.setItem(j, 0, item)
            combo = W.QComboBox()
            combo.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.addItem(NEW_SHEET, None)
            for i, row in enumerate(self.old_names):
                combo.addItem(_describe(row, i), i)
                combo.setItemData(i + 1, _describe(row, i), QtCore.Qt.ToolTipRole)
            combo.setCurrentIndex(0 if old is None else old + 1)
            combo.currentIndexChanged.connect(lambda _: self._sync())
            self.table.setCellWidget(j, 1, combo)
        self.table.resizeRowsToContents()
        self._sync()

    def pairs(self):
        return [(self.table.cellWidget(j, 1).currentData(), j) for j in range(self.table.rowCount())]

    def old_choice(self):
        return next(key for key, button in self.old.items() if button.isChecked())

    def _sync(self):
        if not hasattr(self, "apply_button"):
            return
        self.supersede.setEnabled(self.old_choice() != "remove")
        pairs = self.pairs()
        used = [i for i, _ in pairs if i is not None]
        twice = sorted({i + 1 for i in used if used.count(i) > 1})
        fresh = len(pairs) - len(used)
        ok = bool(used or (fresh and self.add_new.isChecked())) and not twice
        if self.source is None:
            text = "Choose the file with the new sheets."
        elif twice:
            text = f"Page {twice[0]} is chosen twice. Each old page can be replaced once."
        else:
            text = (f"{len(used)} sheet(s) will be replaced, {fresh if self.add_new.isChecked() else 0} added, "
                    f"{self.doc.page_count - len(used)} left as they are. Locked markups are never changed.")
        self.status.setText(text)
        self.apply_button.setEnabled(ok)

    def options(self):
        return dict(markups=self.markups.isChecked(), keep_links=self.links.isChecked(),
                    bookmarks=self.bookmarks.isChecked(), scales=self.scales.isChecked(), old=self.old_choice(),
                    supersede=self.supersede.isChecked() and self.supersede.isEnabled(),
                    line_up=self.line_up.isChecked(), add_new=self.add_new.isChecked(),
                    revision=self.revision.text().strip(), description=self.description.text().strip())

    def close_source(self):
        if self.source is not None:
            self.source.doc.close()
            self.source = None


def apply(window, dialog):
    """Run what the dialog says. The report, or None if it did not happen."""
    options = dialog.options()
    if options["old"] == "file" and any(i is not None for i, _ in dialog.pairs()):
        path, _ = W.QFileDialog.getSaveFileName(window, "Save the old pages as",
                                                slip.default_old_path(window.doc.path), "PDF (*.pdf)")
        if not path:
            return None
        options["old_path"] = path
    progress = W.QProgressDialog("Replacing sheets…", "Cancel", 0, 0, window)
    progress.setWindowModality(QtCore.Qt.WindowModal)
    progress.setMinimumDuration(600)

    def step(done, total):
        progress.setMaximum(total + 1)
        progress.setValue(done)
        W.QApplication.processEvents()
        if progress.wasCanceled():
            raise ValueError("Cancelled. Nothing was changed.")

    try:
        report = window._page_op(slip.slip, window.doc, dialog.source, dialog.pairs(), progress=step, **options)
    finally:
        progress.close()
        progress.deleteLater()
    if report is not None:
        window.refresh_sheets()
        W.QMessageBox.information(window, "Slip sheets", report.summary())
    return report


def open_slip(window, path=None):
    if not window._need_doc():
        return
    dialog = SlipDialog(window, path)
    try:
        if dialog.exec_() == W.QDialog.Accepted and dialog.source is not None:
            apply(window, dialog)
    finally:
        dialog.close_source()
        dialog.deleteLater()
