"""Dialogs for flattening, unflattening and stamping many pages. The window supplies _run and the current view."""
from __future__ import annotations

import os

from PyQt5 import QtCore, QtWidgets as W

from . import flattening, stamp_pages
from .pages import parse_pages

UNFLATTEN_NOTE = ("With this on, the original markups stay inside the file, so anyone with the file can restore them. "
                  "Do not use it to hide or permanently fix content.")


def _buttons(dialog, form, ok="OK"):
    form.setSizeConstraint(W.QLayout.SetMinimumSize)          # wrapped notes would otherwise squeeze the rest
    bb = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    bb.button(W.QDialogButtonBox.Ok).setText(ok)
    bb.accepted.connect(dialog.accept)
    bb.rejected.connect(dialog.reject)
    form.addRow(bb)


def _note(text):
    label = W.QLabel(text, wordWrap=True)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setMinimumWidth(380)
    label.setMinimumHeight(label.heightForWidth(380))
    return label


class PageChoice(W.QWidget):
    """All pages, the current page, typed ranges, and optionally the selected markups."""
    changed = QtCore.pyqtSignal()

    def __init__(self, count, current, selected=0):
        super().__init__()
        self.count, self.current = count, current
        layout = W.QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.all = W.QRadioButton("All pages")
        self.one = W.QRadioButton(f"Current page ({current + 1})")
        self.typed = W.QRadioButton("Pages:")
        self.text = W.QLineEdit(f"1-{count}" if count > 1 else "1")
        self.text.setAccessibleName("Page range")
        self.selection = W.QRadioButton(f"Selected markups ({selected})")
        self.selection.setVisible(bool(selected))
        layout.addWidget(self.all, 0, 0, 1, 2)
        layout.addWidget(self.one, 1, 0, 1, 2)
        layout.addWidget(self.typed, 2, 0)
        layout.addWidget(self.text, 2, 1)
        layout.addWidget(self.selection, 3, 0, 1, 2)
        self.all.setChecked(True)
        self.text.textEdited.connect(lambda _: self.typed.setChecked(True))
        for button in (self.all, self.one, self.typed, self.selection):
            button.toggled.connect(lambda _: self.changed.emit())

    def pages(self):
        """Page numbers, or None for all. Raises ValueError for a range that cannot be read."""
        if self.all.isChecked():
            return None
        if self.typed.isChecked():
            return parse_pages(self.text.text(), self.count)
        return [self.current]


def save_name(parent, path, extension):
    """`path` from a save dialog, with `extension`. The dialog asked about the name without it, so ask again."""
    if path.lower().endswith(extension):
        return path
    path += extension
    if os.path.exists(path) and W.QMessageBox.question(
            parent, "Replace file", f"{os.path.basename(path)} exists. Replace it?",
            W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No) != W.QMessageBox.Yes:
        return None
    return path


class _Dialog(W.QDialog):
    def fit(self):
        """Wrapped notes need more height than Qt gives a form by itself."""
        layout = self.layout()
        layout.activate()
        width = max(480, layout.totalMinimumSize().width())
        self.setMinimumSize(width, max(layout.totalSizeHint().height(), layout.totalHeightForWidth(width)))
        self.resize(self.minimumSize())

    def showEvent(self, ev):
        self.fit()
        super().showEvent(ev)


class FlattenDialog(_Dialog):
    def __init__(self, parent, doc, current, selection=(), selected=False):
        super().__init__(parent)
        self.setWindowTitle("Flatten")
        self.doc, self.xrefs = doc, [m.xref for m in selection]
        form = W.QFormLayout(self)
        self.scope = PageChoice(doc.page_count, current, len(self.xrefs))
        form.addRow(self.scope)
        form.addRow(W.QLabel("Markups to include:"))
        box = W.QWidget()
        grid = W.QGridLayout(box)
        grid.setContentsMargins(16, 0, 0, 0)
        self.kinds = {}
        for i, (key, label) in enumerate(flattening.KINDS.items()):
            check = self.kinds[key] = W.QCheckBox(label)
            check.setChecked(True)
            grid.addWidget(check, i // 2, i % 2)
        form.addRow(box)
        self.fields = W.QCheckBox("Flatten form fields (this cannot be undone later with Unflatten)")
        self.fields.setChecked(bool(doc.doc.is_form_pdf))
        self.fields.setVisible(bool(doc.doc.is_form_pdf))
        form.addRow(self.fields)
        self.recoverable = W.QCheckBox("Allow unflatten")
        form.addRow(self.recoverable)
        form.addRow(_note(UNFLATTEN_NOTE))
        n = sum(flattening.restorable(doc).values())
        self.forget = W.QCheckBox("Also make permanent what was flattened earlier on these pages")
        self.forget.setChecked(True)
        self.has_earlier = bool(n)
        form.addRow(self.forget)
        measured = sum(1 for m in doc.markups() if m.measurement())
        self.warning = _note(f"{measured} measurement markup(s) will become page content and leave the takeoff."
                             if measured else "")
        self.warning.setVisible(bool(measured))
        form.addRow(self.warning)
        form.addRow(_note("Locked markups and redaction marks are left as they are. Undo is available."))
        _buttons(self, form, "Flatten")
        self.scope.changed.connect(self._sync)
        self.recoverable.toggled.connect(self._sync)
        if selected and self.xrefs:
            self.scope.selection.setChecked(True)
        self._sync()

    def _sync(self):
        picked = self.scope.selection.isChecked()
        self.fields.setEnabled(not picked)
        self.forget.setVisible(self.has_earlier and not picked and not self.recoverable.isChecked())
        if self.isVisible():
            self.fit()

    def options(self):
        """Keyword arguments for flattening.flatten."""
        picked = self.scope.selection.isChecked()
        kinds = {key for key, check in self.kinds.items() if check.isChecked()}
        recoverable = self.recoverable.isChecked()
        return dict(pages=self.scope.pages(), kinds=kinds, xrefs=self.xrefs if picked else None,
                    widgets=not picked and self.fields.isChecked() and bool(self.doc.doc.is_form_pdf),
                    recoverable=recoverable,
                    forget_earlier=self.has_earlier and not picked and not recoverable and self.forget.isChecked())


class UnflattenDialog(_Dialog):
    def __init__(self, parent, doc, current, found):
        super().__init__(parent)
        self.setWindowTitle("Unflatten")
        form = W.QFormLayout(self)
        pages = ", ".join(str(p + 1) for p in list(found)[:12]) + (", …" if len(found) > 12 else "")
        form.addRow(_note(f"{sum(found.values())} markup(s) can be restored, on page(s) {pages}."))
        self.scope = PageChoice(doc.page_count, current)
        form.addRow(self.scope)
        _buttons(self, form, "Unflatten")


class StampPagesDialog(_Dialog):
    """`stamps` is [(label, name in the library or None, text)]; `source` (page, rect) of the selected stamp."""

    def __init__(self, parent, doc, current, stamps, chosen=0, source=None):
        super().__init__(parent)
        self.setWindowTitle("Stamp pages")
        self.doc, self.stamps, self.source = doc, stamps, source
        form = W.QFormLayout(self)
        self.stamp = W.QComboBox()
        for label, _name, _text in stamps:
            self.stamp.addItem(label)
        self.stamp.setCurrentIndex(max(0, chosen))
        form.addRow("Stamp", self.stamp)
        self.scope = PageChoice(doc.page_count, current)
        form.addRow("On", self.scope)
        self.position = W.QComboBox()
        for key, label in stamp_pages.POSITIONS.items():
            self.position.addItem(label, key)
        if source is None:
            item = self.position.model().item(self.position.findData("same"))
            item.setEnabled(False)
            item.setToolTip("Select a stamp on the current page first")
        self.position.setCurrentIndex(self.position.findData("same" if source else "br"))
        form.addRow("Position", self.position)
        self.margin = W.QDoubleSpinBox(minimum=0, maximum=1000, value=36, suffix=" pt")
        form.addRow("Margin", self.margin)
        self.width = W.QDoubleSpinBox(minimum=0, maximum=3000, value=0, suffix=" pt")
        self.width.setSpecialValueText("Automatic")
        form.addRow("Width", self.width)
        _buttons(self, form, "Stamp")
        self.position.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        same = self.position.currentData() == "same"
        self.margin.setEnabled(not same and self.position.currentData() != "center")
        self.width.setEnabled(not same)

    def options(self):
        _label, name, text = self.stamps[self.stamp.currentIndex()]
        pages = self.scope.pages()
        return dict(pages=range(self.doc.page_count) if pages is None else pages, name=name, text=text,
                    position=self.position.currentData(), margin=self.margin.value(),
                    width=self.width.value() or None, source=self.source)


def _ask(window, dialog):
    """The dialog's options, or None when cancelled or unreadable."""
    try:
        if dialog.exec_() != W.QDialog.Accepted:
            return None
        return dialog.options() if hasattr(dialog, "options") else {"pages": dialog.scope.pages()}
    except ValueError as e:
        W.QMessageBox.warning(window, "OpenRevu", str(e))
        return None
    finally:
        dialog.deleteLater()


def flatten(window, selected=False):
    if not window._need_doc():
        return
    cv, doc = window.cv, window.doc
    options = _ask(window, FlattenDialog(window, doc, cv.current_page(), cv.selection, selected))
    if options is None or window.cv is not cv:
        return
    if options["xrefs"] is not None:
        options["pages"] = [cv.selected.page_no]
    cv.select(None)
    result = window._run(flattening.flatten, doc, structural=True, **options)
    if result:
        said = f"Flattened {result['markups']} markup(s)"
        if result["fields"]:
            said += f" and {result['fields']} form field(s)"
        if result["locked"]:
            said += f"; {result['locked']} locked markup(s) were left alone"
        window.statusBar().showMessage(said + ".")


def unflatten(window):
    if not window._need_doc():
        return
    cv, doc = window.cv, window.doc
    found = flattening.restorable(doc)
    if not found:
        return window.statusBar().showMessage("There is nothing to unflatten: only markups flattened with "
                                              "“Allow unflatten” can be restored.")
    options = _ask(window, UnflattenDialog(window, doc, cv.current_page(), found))
    if options is None or window.cv is not cv:
        return
    cv.select(None)
    n = window._run(flattening.unflatten, doc, structural=True, **options)
    if n is not None:
        window.statusBar().showMessage(f"Restored {n} markup(s).")


def apply_stamp(window, name=None):
    """Ask which pages and where, then stamp them. `name` preselects a library stamp."""
    if not window._need_doc():
        return
    cv, doc, library = window.cv, window.doc, window.stamp_library
    from .gui import STAMPS
    stamps = [(n, n, None) for n in library.names()]
    stamps += [(t, None, t) for t in STAMPS]
    if window._custom_stamp is None and window._stamp_text not in STAMPS:
        stamps.append((window._stamp_text, None, window._stamp_text))
    want = name or window._custom_stamp or window._stamp_text
    chosen = next((i for i, s in enumerate(stamps) if s[0] == want), 0)
    m = cv.selected
    source = (m.page_no, m.rect) if m and m.kind == "Stamp" and m.page_no == cv.current_page() else None
    options = _ask(window, StampPagesDialog(window, doc, cv.current_page(), stamps, chosen, source))
    if options is None or window.cv is not cv:
        return
    color = window.color if window.color != (1.0, 0.0, 0.0) else (0, 0.5, 0)
    pages = options.pop("pages")
    cv.select(None)
    n = window._run(stamp_pages.stamp_pages, doc, pages, library=library, color=color, **options)
    if n is not None:
        window.refresh_thumbs()
        window.statusBar().showMessage(f"Stamped {n} page(s).")
