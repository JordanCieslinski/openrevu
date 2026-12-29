"""The dialog of a legend table, and placing one."""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets as W

from . import legends

Qt = QtCore.Qt
ERRORS = (ValueError, RuntimeError, IndexError, KeyError)


class LegendDialog(W.QDialog):
    def __init__(self, parent, doc, spec=None):
        super().__init__(parent)
        self.doc = doc
        self.setWindowTitle("Legend")
        spec = {**legends.DEFAULTS, **(spec or {})}
        layout = W.QFormLayout(self)
        self.title = W.QLineEdit(spec["title"])
        self.title.setMinimumWidth(260)
        layout.addRow("Title", self.title)
        self.scope = W.QComboBox()
        for label, key in (("This page", "page"), ("These pages", "pages"), ("Whole document", "document")):
            self.scope.addItem(label, key)
        self.scope.setCurrentIndex(legends.SCOPES.index(spec["scope"]))
        layout.addRow("Count markups on", self.scope)
        self.pages = W.QLineEdit(spec["pages"], placeholderText=f"e.g. 1-3, 5 of {doc.page_count}")
        layout.addRow("Pages", self.pages)
        self.scope.currentIndexChanged.connect(lambda _: self.pages.setEnabled(self.scope.currentData() == "pages"))
        self.pages.setEnabled(spec["scope"] == "pages")

        self.subjects = W.QListWidget()
        self.subjects.setMinimumHeight(130)
        names = legends.subjects_in(doc)
        for name in names + [s for s in spec["subjects"] if s not in names]:
            item = W.QListWidgetItem(name, self.subjects)
            item.setCheckState(Qt.Checked if not spec["subjects"] or name in spec["subjects"] else Qt.Unchecked)
        layout.addRow("Subjects", self.subjects)

        boxes = W.QHBoxLayout()
        self.columns = {}
        for key, label in legends.COLUMNS.items():
            box = self.columns[key] = W.QCheckBox(label)
            box.setChecked(key in spec["columns"])
            boxes.addWidget(box)
        layout.addRow("Columns", boxes)
        self.size = W.QSpinBox()
        self.size.setRange(5, 48)
        self.size.setValue(int(spec["size"]))
        self.size.setSuffix(" pt")
        layout.addRow("Font size", self.size)
        self.error = W.QLabel()
        self.error.setWordWrap(True)
        layout.addRow(self.error)
        self.buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)

    def spec(self) -> dict:
        items = [self.subjects.item(i) for i in range(self.subjects.count())]
        chosen = [i.text() for i in items if i.checkState() == Qt.Checked]
        return {"scope": self.scope.currentData(), "pages": self.pages.text(), "title": self.title.text(),
                "subjects": [] if len(chosen) == len(items) else chosen,      # all: later subjects join too
                "columns": [k for k, b in self.columns.items() if b.isChecked()], "size": self.size.value()}

    def accept(self):
        items = [self.subjects.item(i) for i in range(self.subjects.count())]
        try:
            if items and not any(i.checkState() == Qt.Checked for i in items):
                raise ValueError("tick at least one subject")
            legends.check(self.doc, self.spec())
        except ValueError as e:
            return self.error.setText(str(e))
        super().accept()


def _ask(parent, doc, spec=None):
    dialog = LegendDialog(parent, doc, spec)
    ok = dialog.exec_() == W.QDialog.Accepted
    values = dialog.spec()
    dialog.deleteLater()
    return values if ok else None


def new_legend(window):
    """Choose what it lists, then click where it goes."""
    if not window._need_doc():
        return
    spec = _ask(window, window.doc, window.__dict__.get("_legend_spec"))
    if spec is None:
        return
    window._legend_spec = spec
    window.set_tool("Select", announce=False)

    def place(cv, pno, pt):
        _disarm(window)
        try:
            legends.add_legend(cv.doc, pno, pt, spec)
        except ERRORS as e:
            return cv.status.emit(str(e))
        cv.status.emit("Legend added. It follows the markups; drag it or its handles like any markup.")
        cv._done([pno])

    for cv in window.canvases():
        cv.tool_chest_item = lambda pno, pt, cv=cv: place(cv, pno, pt)
        cv.viewport().setCursor(Qt.CrossCursor)
    window.statusBar().showMessage("Click on the page where the legend's top left corner goes.")
    window.cv.setFocus()


def _disarm(window):
    for c in window.canvases():
        c.tool_chest_item = None
        c._tool_cursor()


def edit_legend(window, markup):
    spec = _ask(window, markup.d, legends.read(markup))
    if spec is None:
        return
    pno = markup.page_no
    try:
        legends.change(markup, spec)
    except ERRORS as e:
        return window.statusBar().showMessage(str(e))
    window.cv.invalidate([pno])
    window.cv.changed.emit()
