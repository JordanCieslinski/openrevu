"""The "Edit page content" tool: click a line of text to change it; click a picture to move, size, replace or delete it."""
from __future__ import annotations

import os

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import pagecontent
from .layers_ui import confirm_signed
from .page_tools_ui import _Dialog

Qt = QtCore.Qt
_ERRORS = (ValueError, RuntimeError, PermissionError, OSError)


class LineDialog(_Dialog):
    """Change one line of page text. Says, while typing, which font will be used."""

    def __init__(self, parent, doc, pno, line):
        super().__init__(parent)
        self.setWindowTitle("Edit page text")
        self.doc, self.pno, self.line, self.delete = doc, pno, line, False
        layout = W.QVBoxLayout(self)
        layout.addWidget(W.QLabel(f"{line.font}, {line.size:.1f} pt"))
        self.text = W.QLineEdit(line.text)
        self.text.setMaxLength(pagecontent.MAX_TEXT)
        layout.addWidget(self.text)
        self.note = W.QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        remove = buttons.addButton("Delete line", W.QDialogButtonBox.DestructiveRole)
        remove.clicked.connect(self._remove)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=200)
        self.timer.timeout.connect(self.check)
        self.text.textChanged.connect(lambda _: self.timer.start())
        self.check()

    def check(self):
        _font, name, own = pagecontent.font_for(self.doc, self.pno, self.line, self.text.text() or " ")
        notes = [] if own else [f"The original font cannot be used for these letters (the PDF holds only some of them, "
                                f"or none). {name} will be used instead."]
        if self.line.mixed:
            notes.append("This line mixes styles. The new text takes the style of most of it.")
        self.note.setText("\n".join(notes) or "The line keeps its font, size, colour and place.")
        if self.isVisible():
            self.fit()

    def _remove(self):
        self.delete = True
        self.accept()


def _say(cv, text):
    cv.status.emit(text)


def _apply(cv, pno, call):
    """Run one change to the page, after the question for signed files, and show the result."""
    if not confirm_signed(cv.main or cv.window(), "Edit page content"):
        return draw(cv)
    try:
        result = call()
    except _ERRORS as e:
        cv.reload()
        return _say(cv, f"Nothing changed: {e}")
    cv._content = None
    cv._clear_overlay()
    cv.reload()
    cv.invalidate([pno])
    cv.changed.emit()
    return result if result is not None else True


def edit_line(cv, pno, line):
    if line.hidden:
        return _say(cv, "This is the hidden text of a scanned page. Erase the area and add a text box instead.")
    dialog = LineDialog(cv.window(), cv.doc, pno, line)
    if dialog.exec_() != W.QDialog.Accepted:
        return
    text = "" if dialog.delete else dialog.text.text()
    if text == line.text:
        return
    done = _apply(cv, pno, lambda: pagecontent.replace_text(cv.doc, pno, line, text, force=True))
    if done:
        name, own = done
        _say(cv, ("Line deleted." if not text else f"Text changed, in {name}."
                  + ("" if own else " The original font could not be used.")) + " Undo brings it back.")


def _contains(rect, pt):
    return rect[0] <= pt[0] <= rect[2] and rect[1] <= pt[1] <= rect[3]


def draw(cv, rect=None):
    cv._clear_overlay()
    if not cv._content:
        return
    pno, picture = cv._content
    box = cv._srect(pno, rect or picture.rect)
    pen = QtGui.QPen(QtGui.QColor("#1a73e8"), 1, Qt.DashLine)
    pen.setCosmetic(True)
    cv._overlay = [cv.scene().addRect(box, pen),
                   cv.scene().addRect(QtCore.QRectF(box.right() - 4, box.bottom() - 4, 8, 8), pen,
                                      QtGui.QBrush(QtGui.QColor("#1a73e8")))]
    for item in cv._overlay:
        item.setZValue(10)


def press(cv, pno, pt):
    handle = 8 / cv.zoom
    if cv._content and cv._content[0] == pno:
        r = cv._content[1].rect
        size = abs(pt[0] - r[2]) <= handle and abs(pt[1] - r[3]) <= handle
        if size or _contains(r, pt):
            cv._mode, cv._pg, cv._start = "content", pno, tuple(pt)
            cv._drag = (size, r)
            return
    cv._content = None
    cv._clear_overlay()
    try:
        line = next((x for x in pagecontent.lines(cv.doc, pno) if _contains(x.rect, pt)), None)
        picture = None if line else next((p for p in reversed(pagecontent.pictures(cv.doc, pno))
                                          if _contains(p.rect, pt)), None)
    except _ERRORS as e:
        return _say(cv, f"This page cannot be edited: {e}")
    if line:
        return edit_line(cv, pno, line)
    if picture is None:
        return _say(cv, "Click a line of text or a picture of the page. Lines and shapes: use Erase content.")
    cv._content = (pno, picture)
    cv._mode, cv._pg, cv._start, cv._drag = "content", pno, tuple(pt), (False, picture.rect)
    draw(cv)
    _say(cv, "Picture chosen. Drag it or its corner; Delete removes it; right-click replaces it.")


def _dragged(cv, pt):
    size, r = cv._drag
    dx, dy = pt[0] - cv._start[0], pt[1] - cv._start[1]
    if size:
        width, height = r[2] - r[0], r[3] - r[1]
        factor = max((width + dx) / width, (height + dy) / height, 4 / min(width, height))   # keeps its shape
        return (r[0], r[1], r[0] + width * factor, r[1] + height * factor)
    return (r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)


def drag(cv, pt):
    draw(cv, _dragged(cv, pt))


def release(cv, pt):
    cv._mode = None
    if not cv._content or max(abs(pt[0] - cv._start[0]), abs(pt[1] - cv._start[1])) * cv.zoom < 3:
        return draw(cv)
    pno, picture = cv._content
    rect = _dragged(cv, pt)
    if _apply(cv, pno, lambda: pagecontent.change_picture(cv.doc, pno, picture.index, rect=rect, force=True)):
        _say(cv, "Picture moved. Undo puts it back.")


def delete(cv):
    if not cv._content:
        return
    pno, picture = cv._content
    if _apply(cv, pno, lambda: pagecontent.change_picture(cv.doc, pno, picture.index, delete=True, force=True)):
        _say(cv, "Picture deleted. Undo brings it back.")


def replace(cv):
    if not cv._content:
        return
    pno, picture = cv._content
    path, _ = W.QFileDialog.getOpenFileName(cv.window(), "Replace picture", "",
                                            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)")
    if not path:
        return

    def change():
        if os.path.getsize(path) > pagecontent.MAX_FILE:
            raise ValueError("That picture file is too large.")
        with open(path, "rb") as f:
            data = f.read()
        pagecontent.change_picture(cv.doc, pno, picture.index, image=data, force=True)

    if _apply(cv, pno, change):
        _say(cv, "Picture replaced. Undo brings the old one back.")


def menu(cv, ev):
    if not cv._content:
        return
    m = W.QMenu(cv)
    m.addAction("Replace picture…", lambda: replace(cv))
    m.addAction("Delete picture", lambda: delete(cv))
    m.exec_(ev.globalPos())
