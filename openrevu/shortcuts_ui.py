"""The Keyboard Shortcuts window."""
from __future__ import annotations

import sys

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import shortcuts
from .page_tools_ui import _Dialog, _note

_Qt = QtCore.Qt
_FILTER = "OpenRevu shortcuts (*.orkeys)"


class ShortcutsDialog(_Dialog):
    def __init__(self, window):
        super().__init__(window)
        self.book = window.shortcuts
        self.keys = self.book.current()
        self.setWindowTitle("Keyboard shortcuts")
        layout = W.QVBoxLayout(self)
        self.search = W.QLineEdit(placeholderText="Search commands or keys", clearButtonEnabled=True)
        layout.addWidget(self.search)
        self.tree = t = W.QTreeWidget()
        t.setColumnCount(3)
        t.setHeaderLabels(["Command", "Windows and Linux", "Mac"])
        t.header().setStretchLastSection(False)
        t.header().setSectionResizeMode(0, W.QHeaderView.Stretch)
        for column in (1, 2):
            t.header().setSectionResizeMode(column, W.QHeaderView.ResizeToContents)
        t.header().setDefaultAlignment(_Qt.AlignLeft | _Qt.AlignVCenter)
        t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        t.setMinimumSize(640, 320)
        layout.addWidget(t, 1)
        self.items: dict = {}
        groups: dict = {}
        for ident, command in self.book.commands.items():
            top = groups.get(command.group)
            if top is None:
                top = groups[command.group] = W.QTreeWidgetItem([command.group])
                t.addTopLevelItem(top)
                top.setFirstColumnSpanned(True)
                top.setExpanded(True)
            item = self.items[ident] = W.QTreeWidgetItem([command.name])
            item.setData(0, _Qt.UserRole, ident)
            item.setToolTip(0, command.name)
            top.addChild(item)

        row = W.QHBoxLayout()
        row.addWidget(W.QLabel("New key"))
        self.editor = W.QKeySequenceEdit()
        row.addWidget(self.editor, 1)
        self.buttons = {}
        for key, text, fn in (("set", "Set", self.assign), ("clear", "Clear", self.clear), ("reset", "Reset", self.reset),
                              ("all", "Reset all", self.reset_all)):
            button = self.buttons[key] = W.QPushButton(text, autoDefault=False)
            button.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(button)
        layout.addLayout(row)
        self.status = _note("")
        layout.addWidget(self.status)
        layout.addWidget(_note("The drawing keeps Esc, Enter, Backspace, Tab, the arrows, F8, the numbers 1 to 9, and "
                               "the keys for select all and group. Single letters do nothing while you type in a box."))
        box = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        self.ok = box.button(W.QDialogButtonBox.Ok)
        for text, fn in (("Import…", self.import_file), ("Export…", self.export_file)):
            button = box.addButton(text, W.QDialogButtonBox.ResetRole)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, f=fn: f())
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self.search.textChanged.connect(lambda _: self.filter())
        t.itemSelectionChanged.connect(self._selected)
        self.show_keys()
        self._selected()

    def picked(self):
        item = self.tree.currentItem()
        return item.data(0, _Qt.UserRole) if item else None

    def select(self, ident):
        self.tree.setCurrentItem(self.items[ident])

    def _selected(self):
        ident = self.picked()
        for key in ("set", "clear", "reset"):
            self.buttons[key].setEnabled(ident is not None)
        self.editor.setEnabled(ident is not None)
        self.editor.setKeySequence(QtGui.QKeySequence(self.keys[ident][0]) if ident and self.keys[ident]
                                   else QtGui.QKeySequence())

    def show_keys(self):
        conflicts = self.book.conflicts(self.keys)
        clashing = {i for owners in conflicts.values() for i in owners}
        red = QtGui.QBrush(QtGui.QColor("#d64541"))
        for ident, item in self.items.items():
            values = self.keys[ident]
            for column, mac in ((1, False), (2, True)):
                item.setText(column, ", ".join(shortcuts.key_name(k, mac) for k in values))
            for column in range(3):
                item.setData(column, _Qt.ForegroundRole, red if ident in clashing else None)
        if conflicts:
            key, owners = next(iter(conflicts.items()))
            names = [self.book.commands[i].name for i in owners]
            names += [f"the drawing ({shortcuts.FIXED[key]})"] if key in shortcuts.FIXED else []
            shown = shortcuts.key_name(key, sys.platform == "darwin")
            self._say(f"{shown} is used by {' and '.join(names)}. Change or clear it before pressing OK.")
        else:
            self._say("")
        self.ok.setEnabled(not conflicts)

    def _say(self, text):
        self.status.setText(text)
        self.status.setMinimumHeight(self.status.heightForWidth(max(380, self.status.width())) if text else 0)

    def filter(self):
        needle = self.search.text().strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            top, shown = self.tree.topLevelItem(i), 0
            for j in range(top.childCount()):
                item = top.child(j)
                text = " ".join([top.text(0), *(item.text(c) for c in range(3))]).lower()
                item.setHidden(needle not in text)
                shown += needle in text
            top.setHidden(not shown)

    def assign(self):
        ident = self.picked()
        key = shortcuts.portable(self.editor.keySequence())
        if not ident or not key:
            return self._say("Press the new key in the box first.")
        if key in shortcuts.FIXED:
            return self._say(f"{shortcuts.key_name(key, False)} is used by the drawing ({shortcuts.FIXED[key]}).")
        others = [i for i, v in self.keys.items() if key in v and i != ident]
        if others:
            names = ", ".join(self.book.commands[i].name for i in others)
            question = f"{shortcuts.key_name(key, sys.platform == 'darwin')} is used by {names}. Move it here?"
            if W.QMessageBox.question(self, "Keyboard shortcuts", question, W.QMessageBox.Yes | W.QMessageBox.No,
                                      W.QMessageBox.No) != W.QMessageBox.Yes:
                return
            for other in others:
                self.keys[other] = [k for k in self.keys[other] if k != key]
        self.keys[ident] = [key]
        self.show_keys()

    def clear(self):
        if ident := self.picked():
            self.keys[ident] = []
            self.editor.clear()
            self.show_keys()

    def reset(self):
        if ident := self.picked():
            self.keys[ident] = list(self.book.commands[ident].defaults)
            self._selected()
            self.show_keys()

    def reset_all(self):
        self.keys = self.book.defaults()
        self._selected()
        self.show_keys()

    def import_file(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Import shortcuts", "", _FILTER)
        if not path:
            return
        try:
            changes, left = self.book.read(path)
        except (OSError, ValueError) as e:
            return W.QMessageBox.warning(self, "Keyboard shortcuts", str(e))
        self.keys = self.book.merged(changes)
        self._selected()
        self.show_keys()
        if left and not self.book.conflicts(self.keys):
            self._say(f"{left} entries in the file were not understood and were left out.")

    def export_file(self):
        path, _ = W.QFileDialog.getSaveFileName(self, "Export shortcuts", "shortcuts.orkeys", _FILTER)
        if path:
            try:
                self.book.export(path, self.keys)
            except OSError as e:
                W.QMessageBox.warning(self, "Keyboard shortcuts", str(e))

    def accept(self):
        if self.book.conflicts(self.keys):
            return
        self.book.store(self.keys)
        super().accept()


def open_shortcuts(window):
    dialog = ShortcutsDialog(window)
    dialog.exec_()
    dialog.deleteLater()
