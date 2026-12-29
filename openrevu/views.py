"""How pages are shown: side by side, full screen and presentation."""
from __future__ import annotations

import sys

from PyQt5 import QtCore, QtGui, QtWidgets as W, sip

LAYOUTS = {"single": "One page wide", "two": "Two pages side by side", "cover": "Two pages, cover on its own"}


def rows(count, mode):
    """The pages of each row as [(page, column)]; column 0 is left, 1 right, None the middle."""
    if mode == "single":
        return [[(i, None)] for i in range(count)]
    out, start = [], 0
    if mode == "cover" and count:
        out, start = [[(0, 1)]], 1
    for i in range(start, count, 2):
        out.append([(p, column) for column, p in enumerate(range(i, min(i + 2, count)))])
    return out


class Presentation(W.QWidget):
    """One page at a time, fitted on black. Keys and clicks turn pages; Esc leaves."""
    closed = QtCore.pyqtSignal(int)

    def __init__(self, parent, doc, pno):
        super().__init__(parent, QtCore.Qt.Window)
        self.setWindowTitle("Presentation")
        self.setWindowModality(QtCore.Qt.ApplicationModal)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.doc, self.pno = doc, pno
        self._wheel = 0
        self._shown = None          # (what was rendered, pixmap)

    def turn(self, to):
        self.pno = max(0, min(self.doc.page_count - 1, to))
        self.update()

    def paintEvent(self, _ev):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtCore.Qt.black)
        self.pno = max(0, min(self.doc.page_count - 1, self.pno))
        ratio = max(1.0, self.devicePixelRatioF())
        key = self.pno, self.width(), self.height(), ratio, self.doc.generation, self.doc.revision
        if self._shown is None or self._shown[0] != key:
            r = self.doc.doc[self.pno].rect
            zoom = min(self.width() / r.width, self.height() / r.height) * ratio
            pix = self.doc.render(self.pno, zoom)
            image = QtGui.QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
            shown = QtGui.QPixmap.fromImage(image.copy())
            shown.setDevicePixelRatio(ratio)
            self._shown = key, shown
        shown = self._shown[1]
        painter.drawPixmap(int((self.width() - shown.width() / ratio) / 2),
                           int((self.height() - shown.height() / ratio) / 2), shown)

    def keyPressEvent(self, ev):
        qt, key = QtCore.Qt, ev.key()
        if key in (qt.Key_Escape, qt.Key_F5):
            self.close()
        elif key in (qt.Key_Right, qt.Key_Down, qt.Key_PageDown, qt.Key_Space, qt.Key_Return, qt.Key_Enter):
            self.turn(self.pno + 1)
        elif key in (qt.Key_Left, qt.Key_Up, qt.Key_PageUp, qt.Key_Backspace):
            self.turn(self.pno - 1)
        elif key == qt.Key_Home:
            self.turn(0)
        elif key == qt.Key_End:
            self.turn(self.doc.page_count - 1)

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            self.turn(self.pno + 1)
        elif ev.button() == QtCore.Qt.RightButton:
            self.turn(self.pno - 1)

    def wheelEvent(self, ev):
        self._wheel += ev.angleDelta().y()      # a trackpad sends many small steps
        notches = int(self._wheel / 120)
        if notches:
            self._wheel -= 120 * notches
            self.turn(self.pno - notches)

    def closeEvent(self, ev):
        self.closed.emit(self.pno)
        super().closeEvent(ev)


class Views:
    """The View menu entries. `window` is the main window."""

    def __init__(self, window, menu):
        self.window, self.presentation = window, None
        layouts = menu.addMenu("Page layout")
        group = W.QActionGroup(window)
        self.layout_actions = {}
        for mode, text in LAYOUTS.items():
            a = self.layout_actions[mode] = window._act(layouts, text, lambda m=mode: self.set_layout(m))
            a.setCheckable(True)
            group.addAction(a)
        self.layout_actions["single"].setChecked(True)
        self.full = window._act(menu, "Full screen", self.toggle_full_screen, "F11")
        if sys.platform == "darwin":
            self.full.setShortcuts([QtGui.QKeySequence("Meta+Ctrl+F"), QtGui.QKeySequence("F11")])
        self.full.setCheckable(True)
        window._act(menu, "Presentation", self.present, "F5")
        window.active_canvas_changed.connect(self.sync)

    def sync(self):
        cv = self.window.cv
        self.layout_actions[cv.page_layout if cv else "single"].setChecked(True)
        self.full.setChecked(self.window.dialog_parent().isFullScreen())

    def set_layout(self, mode):
        if self.window._need_doc():
            self.window.cv.set_page_layout(mode)
        self.sync()

    def toggle_full_screen(self):
        """Of the window that is being worked in."""
        window = self.window.dialog_parent()
        if window.isFullScreen():
            self.leave_full_screen(window)
        else:
            window._maximized = window.isMaximized()
            window.showFullScreen()
            self.full.setChecked(True)

    def leave_full_screen(self, window=None):
        window = window or self.window
        if window.isFullScreen():
            window.showMaximized() if getattr(window, "_maximized", False) else window.showNormal()
        self.full.setChecked(False)

    def present(self):
        window = self.window
        if not window._need_doc() or not window.commit_form():
            return
        cv = window.cv
        view = self.presentation = Presentation(window, cv.doc, cv.current_page())

        def done(pno):
            self.presentation = None
            if not sip.isdeleted(cv):
                cv.goto_page(pno)
                cv.setFocus()

        view.closed.connect(done)
        host = cv.window()                          # on the monitor of the window it was asked from
        screen = W.QApplication.screenAt(host.frameGeometry().center())
        if screen is not None:
            view.setGeometry(screen.geometry())
        view.showFullScreen()
        view.setFocus()
