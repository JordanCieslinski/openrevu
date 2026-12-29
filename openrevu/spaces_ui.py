"""The Spaces panel and the box that names a space."""
from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import quantities, spaces
from .markup_shapes import is_locked
from .takeoff_model import is_space

Qt = QtCore.Qt
ERRORS = (ValueError, RuntimeError, IndexError, KeyError)


class SpaceDialog(W.QDialog):
    def __init__(self, parent, name="", number="", color=spaces.COLOR):
        super().__init__(parent)
        self.setWindowTitle("Space")
        self.color = tuple(color)
        layout = W.QFormLayout(self)
        self.name = W.QLineEdit(name)
        self.number = W.QLineEdit(number)
        self.name.setMinimumWidth(220)
        self.swatch = W.QPushButton("Choose…", autoDefault=False)
        self.swatch.clicked.connect(self.pick)
        self._paint()
        layout.addRow("Name", self.name)
        layout.addRow("Number", self.number)
        layout.addRow("Colour", self.swatch)
        self.buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)

    def _paint(self):
        pix = QtGui.QPixmap(14, 14)
        pix.fill(QtGui.QColor.fromRgbF(*self.color))
        self.swatch.setIcon(QtGui.QIcon(pix))

    def pick(self):
        c = W.QColorDialog.getColor(QtGui.QColor.fromRgbF(*self.color), self, "Space colour")
        if c.isValid():
            self.color = c.redF(), c.greenF(), c.blueF()
            self._paint()

    def values(self):
        return self.name.text(), self.number.text(), self.color


def ask(parent, name="", number="", color=spaces.COLOR):
    """(name, number, colour) from the user, or None."""
    dialog = SpaceDialog(parent, name, number, color)
    ok = dialog.exec_() == W.QDialog.Accepted
    values = dialog.values()
    dialog.deleteLater()
    return values if ok else None


def draw_space(cv, pno, pts):
    """The corners of a space were clicked: name it, from the text inside if there is any."""
    doc = cv.doc
    name, number = spaces.name_from_text(doc, pno, pts)
    values = ask(cv, name or spaces.next_name(doc), number)
    if values is None:
        return
    try:
        spaces.add_space_polygon(doc, pno, pts, *values)
    except ERRORS as e:
        return cv.status.emit(str(e))
    cv.status.emit(f"Space added: {values[1]} {values[0]}".replace("  ", " "))
    cv._done([pno])


class SpacesPanel(W.QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.main = window
        layout = W.QVBoxLayout(self)
        self.tree = W.QTreeWidget()
        self.tree.setHeaderLabels(["Space / markup", "Area / value"])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, W.QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, W.QHeaderView.ResizeToContents)
        self.tree.setMinimumWidth(0)
        self.tree.itemClicked.connect(self.show_item)
        self.tree.itemDoubleClicked.connect(lambda item, _: self.edit())
        layout.addWidget(self.tree)
        grid = W.QGridLayout()
        layout.addLayout(grid)
        buttons = (("Draw space", "Click the corners, then double-click", self.draw),
                   ("Fill spaces", "Click in rooms to make spaces from them", self.fill),
                   ("Edit…", "Name, number and colour", self.edit),
                   ("Name from text", "Read the name and number printed in the room", self.from_text),
                   ("Delete", "Remove the space; its markups stay", self.delete))
        for i, (text, tip, fn) in enumerate(buttons):
            b = W.QPushButton(text, autoDefault=False)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            grid.addWidget(b, i // 2, i % 2)
        self.note = W.QLabel("A markup belongs to the smallest space around it.")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self._seen = None
        window.active_canvas_changed.connect(self.reload)

    def showEvent(self, ev):
        super().showEvent(ev)
        self.reload()

    def reload(self, *_):
        if not self.isVisible():
            return
        doc = self.main.doc
        same = self._seen == self._of(doc)            # a save or a reopen renumbers the objects
        open_ = {self.tree.topLevelItem(i).data(0, Qt.UserRole) for i in range(self.tree.topLevelItemCount())
                 if not self.tree.topLevelItem(i).isExpanded()} if same else set()
        current = self.current() if same else None
        self._seen = self._of(doc)
        self.tree.clear()
        if not doc:
            return

        def add(parent, node):
            m, children, markups = node
            key = m.page_no, m.xref
            item = W.QTreeWidgetItem([spaces.title(m), spaces.area_text(m)])
            item.setData(0, Qt.UserRole, key)
            item.setToolTip(0, f"{spaces.title(m)}  ·  page {m.page_no + 1}")
            pix = QtGui.QPixmap(12, 12)
            stroke = m.annot.colors.get("stroke") or spaces.COLOR
            pix.fill(QtGui.QColor.fromRgbF(*stroke[:3]) if len(stroke) >= 3 else QtGui.QColor("gray"))
            item.setIcon(0, QtGui.QIcon(pix))
            parent.addChild(item)
            for child in children:
                add(item, child)
            for x in markups:
                leaf = W.QTreeWidgetItem([x.subject or x.kind, quantities.text(x)])
                leaf.setData(0, Qt.UserRole, (x.page_no, x.xref))
                leaf.setToolTip(0, f"{x.subject or x.kind}  ·  page {x.page_no + 1}")
                item.addChild(leaf)
            item.setExpanded(key not in open_)
            if key == current:
                self.tree.setCurrentItem(item)

        for node in spaces.tree(doc):
            add(self.tree.invisibleRootItem(), node)

    @staticmethod
    def _of(doc):
        return (id(doc), doc.generation) if doc else None

    def current(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def markup(self):
        key = self.current()
        if not key or not self.main.doc or self._seen != self._of(self.main.doc):
            return None
        return next((m for m in self.main.doc.markups(page_no=key[0]) if m.xref == key[1]), None)

    def show_item(self, *_):
        m = self.markup()
        if m:
            self.main.set_tool("Select", announce=False)
            self.main.cv.goto_page(m.page_no, max(0, m.rect.y0 - 40))
            self.main.cv.select(m)

    def _space(self):
        m = self.markup()
        if m is None or not is_space(m):
            self.note.setText("Choose a space in the list first.")
            return None
        if is_locked(m):
            self.note.setText("This space is locked. Unlock it first.")
            return None
        return m

    def _changed(self, pno):
        self.main.cv.invalidate([pno])
        self.main.cv.changed.emit()

    def draw(self):
        if self.main._need_doc():
            self.main.set_tool("Space")

    def fill(self):
        if self.main._need_doc():
            self.main.set_tool("Fill")
            session = self.main.cv.fill_session
            if session:
                for kind, box in session.bar.kinds.items():
                    box.setChecked(kind == "Space")

    def edit(self):
        m = self._space()
        if m is None:
            return
        stroke = m.annot.colors.get("stroke") or spaces.COLOR
        values = ask(self, m.comment, spaces.number_of(m), stroke if len(stroke) == 3 else spaces.COLOR)
        if values:
            self._apply(m, name=values[0], number=values[1], color=values[2])

    def from_text(self):
        m = self._space()
        if m is None:
            return
        from .takeoff_model import space_outline
        name, number = spaces.name_from_text(m.d, m.page_no, space_outline(m))
        if not name and not number:
            return self.note.setText("There is no room text inside this space. A scanned page needs OCR first.")
        self._apply(m, name=name or None, number=number or None)

    def _apply(self, m, **values):
        pno = m.page_no
        try:
            spaces.change(m, **values)
        except ERRORS as e:
            return self.note.setText(str(e))
        self._changed(pno)

    def delete(self):
        m = self._space()
        if m is None:
            return
        pno = m.page_no
        try:
            m.d.delete(m)
        except ERRORS as e:
            return self.note.setText(str(e))
        self.main.cv.select(None)
        self._changed(pno)


def install(window):
    window.spaces_panel = SpacesPanel(window)
    window._add_panel(window.right_tabs, window.spaces_panel, "Spaces", "RectArea")


def refresh(window):
    panel = getattr(window, "spaces_panel", None)
    if panel is not None:
        panel.reload()
