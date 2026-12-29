"""The hatch list of the Properties panel and the window for the user's own patterns."""
from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import hatches, markup_shapes as ms
from .page_tools_ui import _Dialog

Qt = QtCore.Qt
MANAGE = "\0manage"


def fill_combo(combo):
    combo.blockSignals(True)
    combo.clear()
    combo.addItem("None", None)
    for name in ms.HATCHES:
        combo.addItem(name.capitalize(), name)
    for name in hatches.load():
        if name not in ms.HATCHES:
            combo.addItem(name, name)
    combo.addItem("Own patterns…", MANAGE)
    combo.blockSignals(False)


def chosen(win, index):
    value = win.p_hatch.itemData(index)
    if value != MANAGE:
        return win.set_hatch(value)
    manage(win)
    win._load_props()


def manage(win):
    HatchDialog(win).exec_()
    fill_combo(win.p_hatch)


class HatchDialog(_Dialog):
    """Own patterns: a name and one line family per row, as in a .pat file."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Own hatch patterns")
        layout = W.QVBoxLayout(self)
        row = W.QHBoxLayout()
        self.list = W.QListWidget()
        self.list.setMaximumWidth(180)
        row.addWidget(self.list)
        edit = W.QVBoxLayout()
        self.name = W.QLineEdit()
        self.name.setPlaceholderText("Name")
        self.name.setMaxLength(hatches.MAX_NAME)
        self.text = W.QPlainTextEdit()
        self.text.setPlaceholderText("45, 0, 0, 0, 1")
        self.text.setMinimumHeight(110)
        self.preview = W.QLabel()
        self.preview.setFixedSize(300, 110)
        help_ = W.QLabel("Each row is a family of lines: angle, x, y, shift, distance, then dashes "
                         "(positive: line, negative: gap, 0: dot). The closest lines are drawn one hatch spacing apart.")
        help_.setWordWrap(True)
        for widget in (self.name, self.text, help_, self.preview):
            edit.addWidget(widget)
        row.addLayout(edit, 1)
        layout.addLayout(row)
        self.note = W.QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = W.QHBoxLayout()
        for text, fn in (("Import .pat…", self.import_file), ("Save pattern", self.save), ("Delete", self.delete),
                         ("Close", self.accept)):
            button = W.QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, f=fn: f())
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.list.currentTextChanged.connect(self.show_pattern)
        self.text.textChanged.connect(self.draw)
        self.refresh()

    def refresh(self, select=None):
        self.list.clear()
        self.list.addItems(list(hatches.load()))
        for item in self.list.findItems(select or "", Qt.MatchExactly):
            self.list.setCurrentItem(item)
        self.draw()

    def show_pattern(self, name):
        families = hatches.load().get(name)
        if families:
            self.name.setText(name)
            self.text.setPlainText(hatches.text_of(families))

    def _families(self):
        return hatches.parse("*x\n" + self.text.toPlainText())["x"]

    def draw(self):
        pix = QtGui.QPixmap(self.preview.size())
        pix.fill(Qt.white)
        try:
            families = self._families()
        except ValueError as e:
            self.note.setText(str(e) if self.text.toPlainText().strip() else "")
        else:
            self.note.setText("")
            painter = QtGui.QPainter(pix)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)

            def bounds(turn):
                inverse = QtGui.QTransform().rotate(-turn)
                box = inverse.mapRect(QtCore.QRectF(0, 0, pix.width(), pix.height()))
                return box.left(), box.top(), box.right(), box.bottom()

            painter.translate(0, pix.height())                # as on a page: y goes up
            painter.scale(1, -1)
            flipped = lambda turn: bounds(turn)
            for turn, dash, period, lines in hatches.lines(families, 10, flipped, 0, 200):
                painter.save()
                painter.rotate(turn)
                pen = QtGui.QPen(Qt.black, 1)
                if dash:
                    pen.setCapStyle(Qt.RoundCap)
                    pen.setDashPattern([max(v, 0.01) for v in dash])
                for x0, x1, y, start in lines:
                    if dash:
                        pen.setDashOffset((x0 - start) % period)
                    painter.setPen(pen)
                    painter.drawLine(QtCore.QPointF(x0, y), QtCore.QPointF(x1, y))
                painter.restore()
            painter.end()
        self.preview.setPixmap(pix)

    def save(self):
        try:
            name = self.name.text().strip()
            if name in ms.HATCHES:
                raise ValueError("that name belongs to a built-in pattern")
            hatches.save({**hatches.load(), name: self._families()})
        except (ValueError, OSError) as e:
            return self.note.setText(str(e))
        self.refresh(name)

    def delete(self):
        item = self.list.currentItem()
        if item:
            kept = hatches.load()
            kept.pop(item.text(), None)
            try:
                hatches.save(kept)
            except OSError as e:
                return self.note.setText(str(e))
            self.refresh()

    def import_file(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Import hatch patterns", "", "Patterns (*.pat)")
        if not path:
            return
        try:
            names = hatches.import_file(path)
        except (ValueError, OSError) as e:
            return self.note.setText(f"Not imported: {e}")
        self.refresh(names[0])
        self.note.setText(f"Imported {len(names)} pattern(s).")
