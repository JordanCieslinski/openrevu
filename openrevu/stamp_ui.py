"""Stamp manager and editor for the persistent stamp library (openrevu.stamp_library).

GUI hooks: manage_stamps(window). The window provides arm_custom_stamp(name) and,
optionally, stamp_library and library_changed (called after every change).
"""
from __future__ import annotations

import os
from contextlib import contextmanager

from PyQt5 import QtCore, QtGui, QtWidgets as W

from .stamp_library import SET_SUFFIX, Stamp, StampLibrary

ERRORS = (ValueError, KeyError, OSError, RuntimeError)
BORDER_LABELS = {"No border": "none", "Rectangle": "rectangle", "Rounded": "rounded"}


def _pixmap(pm, width, height):
    """A preview on a sheet of paper (the stamp lands on a page, whatever the app theme)."""
    image = QtGui.QImage(pm.samples, pm.width, pm.height, pm.stride,
                         QtGui.QImage.Format_RGBA8888_Premultiplied).copy()
    out = QtGui.QPixmap(width, height)
    out.fill(QtCore.Qt.transparent)
    scaled = image.scaled(width - 8, height - 8, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    target = QtCore.QRect(QtCore.QPoint((width - scaled.width()) // 2, (height - scaled.height()) // 2), scaled.size())
    painter = QtGui.QPainter(out)
    painter.fillRect(target.adjusted(-3, -3, 3, 3), QtCore.Qt.white)
    painter.drawImage(target.topLeft(), scaled)
    painter.end()
    return out


@contextmanager
def _report(parent):
    try:
        yield
    except ERRORS as e:
        W.QMessageBox.warning(parent, "Stamps", str(e.args[0] if isinstance(e, KeyError) else e))


class ColorButton(W.QPushButton):
    changed = QtCore.pyqtSignal()

    def __init__(self, color):
        super().__init__()
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, color):
        self.color = tuple(color)
        swatch = QtGui.QPixmap(32, 16)
        swatch.fill(QtGui.QColor.fromRgbF(*self.color))
        self.setIcon(QtGui.QIcon(swatch))
        self.setIconSize(swatch.size())
        self.setText(QtGui.QColor.fromRgbF(*self.color).name())

    def _pick(self):
        chosen = W.QColorDialog.getColor(QtGui.QColor.fromRgbF(*self.color), self)
        if chosen.isValid():
            self.set_color(chosen.getRgbF()[:3])
            self.changed.emit()


class StampEditor(W.QDialog):
    """Edit one stamp. OK saves it to the library; self.name is then its name."""

    def __init__(self, parent, library, name=None, doc=None, pno=0):
        super().__init__(parent)
        self.library, self.name, self.doc, self.pno = library, name, doc, pno
        self.original = library.get(name) if name else Stamp(
            library.unique_name("New stamp"), lines=("APPROVED", "{author}  {date}"))
        s = self.original
        self.setWindowTitle("Edit stamp" if name else "New text stamp")
        form = W.QFormLayout(self)
        self.title = W.QLineEdit(s.name)
        self.title.setMaxLength(100)
        form.addRow("Name", self.title)
        self.lines, self.color, self.border_color, self.filled, self.fill, self.border = [], None, None, None, None, None
        if s.kind == "text":
            for i in range(3):
                edit = W.QLineEdit(s.lines[i] if i < len(s.lines) else "")
                edit.setMaxLength(200)
                edit.textChanged.connect(self.refresh)
                form.addRow(f"Line {i + 1}", edit)
                self.lines.append(edit)
            hint = W.QLabel("Fields: {author} {date} {time} {page} {pages} {file}", wordWrap=True)
            form.addRow(hint)
            self.color = ColorButton(s.color)
            self.border_color = ColorButton(s.border_color)
            self.filled = W.QCheckBox("Fill")
            self.filled.setChecked(s.fill is not None)
            self.fill = ColorButton(s.fill or (1.0, 1.0, 0.8))
            self.fill.setEnabled(s.fill is not None)
            self.border = W.QComboBox()
            for label, value in BORDER_LABELS.items():
                self.border.addItem(label, value)
            self.border.setCurrentIndex(self.border.findData(s.border))
            fill_row = W.QHBoxLayout()
            fill_row.addWidget(self.filled)
            fill_row.addWidget(self.fill, 1)
            form.addRow("Text colour", self.color)
            form.addRow("Border", self.border)
            form.addRow("Border colour", self.border_color)
            form.addRow("Background", fill_row)
            for button in (self.color, self.border_color, self.fill):
                button.changed.connect(self.refresh)
            self.filled.toggled.connect(self.fill.setEnabled)
            self.filled.toggled.connect(self.refresh)
            self.border.currentIndexChanged.connect(self.refresh)
        self.opacity = W.QSpinBox()
        self.opacity.setRange(5, 100)
        self.opacity.setSuffix(" %")
        self.opacity.setValue(round(s.opacity * 100))
        self.opacity.valueChanged.connect(self.refresh)
        form.addRow("Opacity", self.opacity)
        self.view = W.QLabel(alignment=QtCore.Qt.AlignCenter, wordWrap=True)
        self.view.setMinimumSize(360, 180)
        form.addRow(self.view)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(W.QDialogButtonBox.Ok)
        form.addRow(buttons)
        self.title.textChanged.connect(self.refresh)
        self.refresh()

    def stamp(self) -> Stamp:
        fields = dict(name=self.title.text(), opacity=self.opacity.value() / 100)
        if self.original.kind == "text":
            fields.update(lines=tuple(e.text() for e in self.lines), color=self.color.color,
                          border_color=self.border_color.color, border=self.border.currentData(),
                          fill=self.fill.color if self.filled.isChecked() else None)
        return Stamp(**{**self.original.__dict__, **fields})

    def refresh(self, *_):
        try:
            pm = self.library.preview(self.stamp(), 700, self.doc, self.pno)
        except ERRORS as e:
            self.view.setText(str(e))
            self.ok.setEnabled(False)
            return
        self.view.setPixmap(_pixmap(pm, 360, 180))
        self.ok.setEnabled(True)

    def accept(self):
        with _report(self):
            if self.name:
                self.name = self.library.update(self.name, self.stamp()).name
            else:
                self.name = self.library.add(self.stamp()).name
            super().accept()


class StampManager(W.QDialog):
    library_changed = QtCore.pyqtSignal()

    def __init__(self, parent=None, library=None, doc=None, pno=0):
        super().__init__(parent)
        self.library = library or StampLibrary()
        self.doc, self.pno, self.chosen = doc, pno, None
        self.to_pages = False               # chosen for "Apply to pages", not to place with a click
        self.setWindowTitle("Stamps")
        self.resize(560, 440)
        layout = W.QVBoxLayout(self)
        self.notice = W.QLabel(wordWrap=True)
        layout.addWidget(self.notice)
        row = W.QHBoxLayout()
        layout.addLayout(row, 1)
        self.list = W.QListWidget()
        self.list.setIconSize(QtCore.QSize(128, 64))
        self.list.itemDoubleClicked.connect(lambda _: self.place())
        self.list.currentRowChanged.connect(self._enable)
        row.addWidget(self.list, 1)
        side = W.QVBoxLayout()
        row.addLayout(side)
        self.buttons = {}
        for key, label, slot in [
                ("new", "New text stamp…", self.new_stamp), ("import", "Import image/PDF…", self.import_file),
                ("edit", "Edit…", self.edit), ("duplicate", "Duplicate", self.duplicate),
                ("delete", "Delete…", self.delete), ("up", "Up", lambda: self.move(-1)),
                ("down", "Down", lambda: self.move(1)), ("import_set", "Import set…", self.import_set),
                ("export_set", "Export set…", self.export_set)]:
            button = W.QPushButton(label, autoDefault=False)
            button.clicked.connect(lambda _=False, f=slot: f())
            side.addWidget(button)
            self.buttons[key] = button
        side.addStretch(1)
        box = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        self.buttons["place"] = box.addButton("Place", W.QDialogButtonBox.ActionRole)
        self.buttons["place"].clicked.connect(lambda _=False: self.place())
        self.buttons["place"].setDefault(True)
        self.buttons["pages"] = box.addButton("Apply to pages…", W.QDialogButtonBox.ActionRole)
        self.buttons["pages"].clicked.connect(lambda _=False: self.apply_to_pages())
        self.buttons["pages"].setAutoDefault(False)
        self.buttons["pages"].setVisible(doc is not None)
        box.button(W.QDialogButtonBox.Close).setAutoDefault(False)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self.refresh()

    def current(self):
        item = self.list.currentItem()
        return item.data(QtCore.Qt.UserRole) if item else None

    def refresh(self, select=None):
        select = select or self.current()
        self.list.clear()
        for name in self.library.names():
            item = W.QListWidgetItem(name)
            item.setData(QtCore.Qt.UserRole, name)
            try:
                thumb = _pixmap(self.library.preview(name, 256, self.doc, self.pno), 128, 64)
                icon = QtGui.QIcon(thumb)
                icon.addPixmap(thumb, QtGui.QIcon.Selected)  # no highlight tint over the stamp's colours
                item.setIcon(icon)
            except ERRORS as e:
                item.setToolTip(str(e))
            self.list.addItem(item)
            if name == select:
                self.list.setCurrentItem(item)
        if self.list.currentRow() < 0 and self.list.count():
            self.list.setCurrentRow(0)
        self.notice.setText("The stamp list file is damaged. It will be kept aside when you next save."
                            if self.library.damaged else "")
        self.notice.setVisible(self.library.damaged)
        self._enable()

    def _enable(self, *_):
        row, count = self.list.currentRow(), self.list.count()
        for key in ("edit", "duplicate", "delete", "place", "pages"):
            self.buttons[key].setEnabled(row >= 0)
        self.buttons["up"].setEnabled(row > 0)
        self.buttons["down"].setEnabled(0 <= row < count - 1)
        self.buttons["export_set"].setEnabled(count > 0)

    def _changed(self, select=None):
        self.refresh(select)
        self.library_changed.emit()

    def _editor(self, name=None):
        dialog = StampEditor(self, self.library, name, self.doc, self.pno)
        try:
            if dialog.exec_():
                self._changed(dialog.name)
        finally:
            dialog.deleteLater()

    def new_stamp(self):
        with _report(self):
            self._editor()

    def edit(self):
        if self.current():
            with _report(self):
                self._editor(self.current())

    def import_file(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Import stamp artwork", "",
                                                "Artwork (*.png *.jpg *.jpeg *.svg *.pdf)")
        if not path:
            return
        with _report(self):
            page = 0
            if os.path.splitext(path)[1].lower() == ".pdf":
                import pymupdf as fitz
                with fitz.open(path) as src:
                    pages = 1 if src.needs_pass else src.page_count
                if pages > 1:
                    number, ok = W.QInputDialog.getInt(self, "Import stamp", "PDF page", 1, 1, pages)
                    if not ok:
                        return
                    page = number - 1
            self._changed(self.library.import_file(path, page=page).name)

    def duplicate(self):
        if self.current():
            with _report(self):
                self._changed(self.library.duplicate(self.current()))

    def delete(self):
        name = self.current()
        if not name or W.QMessageBox.question(
                self, "Delete stamp", f"Delete “{name}” from your stamps? Stamps already placed stay.",
                W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No) != W.QMessageBox.Yes:
            return
        with _report(self):
            self.library.remove(name)
            self._changed()

    def move(self, offset):
        name = self.current()
        if name:
            with _report(self):
                self.library.move(name, offset)
                self._changed(name)

    def import_set(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Import stamp set", "", f"Stamp sets (*{SET_SUFFIX})")
        if path:
            with _report(self):
                names = self.library.import_set(path)
                self._changed(names[0])

    def export_set(self):
        path, _ = W.QFileDialog.getSaveFileName(self, "Export stamp set", f"stamps{SET_SUFFIX}",
                                                f"Stamp sets (*{SET_SUFFIX})")
        if path:
            with _report(self):
                self.library.export_set(path)

    def place(self):
        if self.current():
            self.chosen = self.current()
            self.accept()

    def apply_to_pages(self):
        if self.current():
            self.to_pages = True
            self.place()


def manage_stamps(window):
    """Open the manager; Place arms the chosen stamp on the window."""
    library = getattr(window, "stamp_library", None)
    if library is None:
        library = window.stamp_library = StampLibrary()
    else:
        library.reload()
    doc = getattr(window, "doc", None)
    pno = window.cv.current_page() if doc is not None else 0
    dialog = StampManager(window, library, doc, pno)
    changed = getattr(window, "library_changed", None)
    if changed is not None:
        dialog.library_changed.connect(changed)
    try:
        dialog.exec_()
        chosen, to_pages = dialog.chosen, dialog.to_pages
    finally:
        dialog.deleteLater()
    if chosen and to_pages:
        window.apply_stamp_to_pages(chosen)
    elif chosen:
        window.arm_custom_stamp(chosen)
    return chosen
