"""Panes in windows of their own, for a second monitor, and dragging a tab to another pane or out of the window.

A detached window holds panes as the main window does (split_view.py) and has its own drawing tools. The menus,
panels and status bar stay in the main window and follow the active pane, wherever it is. The window that is
clicked, or come back to from the keyboard, becomes the active one; a click on a panel of the main window keeps
the pane that was active, so that the panel edits what it shows.

The window belongs to the main window: it takes its look from it, goes when it goes, and on macOS shows its menu
bar."""
from __future__ import annotations

import sys

from PyQt5 import QtCore, QtGui, QtWidgets as W, sip

from .glass import GlassPanel
from .split_view import MAX_PANES, leaves, make_splitter

SIZE = QtCore.QSize(1000, 760)      # of a new window, where the screen has room
TITLE = 32                          # the height of a title bar that has to be on a screen to be taken hold of


def screens() -> list:
    """The usable rectangle of each screen, the primary one first."""
    primary = W.QApplication.primaryScreen()
    return [s.availableGeometry() for s in sorted(W.QApplication.screens(), key=lambda s: s is not primary)]


def fit_rect(rect: QtCore.QRect, areas) -> QtCore.QRect:
    """`rect` for a window that can be reached: where it was if its title bar is on a screen of `areas`, else in
    the middle of the first one. Never larger than that screen."""
    def seen(area):
        bar = QtCore.QRect(rect.x(), rect.y() - TITLE, rect.width(), TITLE) & area
        return bar.width() * bar.height() if bar.width() >= 80 and bar.height() >= TITLE // 2 else 0

    best = max(areas, key=seen)
    lost = not seen(best)
    if lost:
        best = areas[0]
    out = QtCore.QRect(rect.topLeft(), rect.size().boundedTo(QtCore.QSize(best.width(), best.height() - TITLE)))
    if lost:
        out.moveCenter(best.center())
    if out.top() < best.top() + TITLE:           # room for the title bar above the client area
        out.moveTop(best.top() + TITLE)
    return out


class PaneWindow(W.QWidget):
    """One window of detached panes."""

    def __init__(self, main):
        super().__init__(main, QtCore.Qt.Window)
        self.main = main
        self.current = None          # its last active pane
        self.tool_bar = None         # its drawing tools
        self.setAcceptDrops(True)
        self.setAttribute(QtCore.Qt.WA_StyledBackground)
        self.splitter = make_splitter()
        row = W.QVBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.splitter)
        if sys.platform != "darwin":
            # A window with an owner stays in front of it, is minimised with it and has no taskbar button.
            # (macOS does none of this, and finds the menu bar through the owner.)
            self.winId()
            self.windowHandle().setTransientParent(None)

    def changeEvent(self, ev):
        if ev.type() == QtCore.QEvent.ActivationChange and self.isActiveWindow():
            QtCore.QTimer.singleShot(0, lambda: sip.isdeleted(self) or self.main._window_activated(self))
        super().changeEvent(ev)

    def closeEvent(self, ev):
        if self in self.main._windows and not self.main.close_window(self):
            ev.ignore()

    def keyPressEvent(self, ev):
        if ev.key() == QtCore.Qt.Key_Escape and self.isFullScreen():
            return self.main.views.leave_full_screen(self)
        super().keyPressEvent(ev)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        self.main.drop_files(self, self.mapToGlobal(ev.pos()), ev.mimeData().urls())


class TabDrag(QtCore.QObject):
    """A tab dragged off its strip: onto another pane it moves there, out of the windows it gets its own."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.held = None             # (canvas, where the press was)

    @staticmethod
    def _off(bar, at) -> bool:
        pane = bar.parentWidget()
        return not QtCore.QRect(0, -12, pane.width(), bar.height() + 24).contains(bar.mapFromGlobal(at))

    def eventFilter(self, bar, ev):
        kind = ev.type()
        if kind == QtCore.QEvent.MouseButtonPress and ev.button() == QtCore.Qt.LeftButton:
            i = bar.tabAt(ev.pos())
            self.held = (bar.parentWidget().widget(i), ev.globalPos()) if i >= 0 else None
        elif kind == QtCore.QEvent.MouseMove and self.held:
            if self._off(bar, ev.globalPos()):
                bar.setCursor(QtCore.Qt.DragMoveCursor)
            else:
                bar.unsetCursor()
        elif kind == QtCore.QEvent.MouseButtonRelease and self.held:
            (cv, start), self.held = self.held, None
            bar.unsetCursor()
            at = ev.globalPos()
            if self._off(bar, at) and (at - start).manhattanLength() > 2 * W.QApplication.startDragDistance():
                # after the bar has finished with the release
                QtCore.QTimer.singleShot(0, lambda: self.window.drop_tab(cv, at))
        return False


class Detached:
    """Mixed into Main beside SplitView. Expects: self._fill_tools, self._tool_bars, self.shortcuts."""

    def dialog_parent(self) -> W.QWidget:
        """The window the user is working in: questions about its document appear there."""
        return self.pane.window()

    def _window_activated(self, host):
        """A window came to the front: its pane is the active one."""
        if W.QApplication.activeModalWidget() is not None or not host.isActiveWindow():
            return
        if self.pane.window() is host:
            return
        if host is self:
            # A click on a panel is to edit what the panel shows: leave that pane active.
            under = W.QApplication.widgetAt(QtGui.QCursor.pos())
            if under is not None and under.window() is self and under is not self.stack \
                    and not self.stack.isAncestorOf(under):
                return
            pane = self._current
        else:
            pane = host.current
        if pane is not None and pane.canvas() is not None:
            self.set_active_pane(pane)

    def changeEvent(self, ev):
        if ev.type() == QtCore.QEvent.ActivationChange and self.isActiveWindow() and getattr(self, "_windows", None):
            QtCore.QTimer.singleShot(0, lambda: sip.isdeleted(self) or self._window_activated(self))
        super().changeEvent(ev)

    def _title_window(self, pane):
        host = pane.window()
        if host is self or host not in self._windows or host.current is None:
            return
        cv = host.current.canvas()
        title = f"{self._tab_title(cv)} — OpenRevu" if cv is not None else "OpenRevu"
        if host.windowTitle() != title:
            host.setWindowTitle(title)

    def _new_window(self, geometry) -> PaneWindow:
        """An empty window with one pane, on a screen."""
        host = PaneWindow(self)
        pane = self._make_pane()
        pane.synced = False                 # a second monitor usually shows something else
        host.splitter.addWidget(pane)
        pane.show()
        host.current = pane
        host.tool_bar = GlassPanel(pane, "Drawing tools")
        self._fill_tools(host.tool_bar)
        self._activate.watch(host.tool_bar)
        host.addActions([c.action for c in self.shortcuts.commands.values()])
        self._windows.append(host)
        host.setGeometry(fit_rect(geometry, screens()))
        host.show()
        self._after_layout()
        return host

    def detach_view(self, cv, at=None) -> bool:
        """Move a tab to a new window, at the global position `at` if given."""
        src = self.pane_of(cv)
        if src is None:
            return False
        host = src.window()
        if host is not self and src.count() == 1 and len(leaves(host.splitter)) == 1:
            if at is not None:              # it has a window to itself already: that one moves
                host.setGeometry(fit_rect(QtCore.QRect(at - QtCore.QPoint(120, 0), host.size()), screens()))
            host.raise_()
            return True
        if len(self.panes) >= MAX_PANES:
            self.statusBar().showMessage(f"There can be at most {MAX_PANES} panes.")
            return False
        if not self.commit_form(cv) or not self.set_active_pane(src):
            return False
        if at is None:
            at = host.frameGeometry().topLeft() + QtCore.QPoint(60, 60)
        else:
            at = at - QtCore.QPoint(120, 0)
        new = self._new_window(QtCore.QRect(at, SIZE))
        self.move_view(cv, new.current)
        new.activateWindow()
        cv.setFocus()
        return True

    def move_to_main(self, cv) -> bool:
        """Move a tab of another window back to the main window."""
        if not self.move_view(cv, self._current):
            return False
        self.activateWindow()
        return True

    def move_back(self, pane=None):
        """Every tab of the window of `pane` goes back to the main window."""
        host = (pane or self.pane).window()
        if host is self:
            return self.statusBar().showMessage("This tab is in the main window.")
        views = [cv for p in leaves(host.splitter) for cv in p.canvases()]
        shown = host.current.canvas()
        for cv in sorted(views, key=lambda c: c is shown):      # the one that showed goes last, and stays in front
            if not self.move_to_main(cv):
                return

    def close_window(self, host) -> bool:
        """Close a detached window, asking as closing its tabs would. Cancel leaves it as it was."""
        views = [cv for p in leaves(host.splitter) for cv in p.canvases()]
        if not all(self.commit_form(cv) for cv in views):
            return False
        docs = {id(cv.doc): cv.doc for cv in views}
        for doc in docs.values():
            here = sum(cv.doc is doc for cv in views)
            if here == len(self.canvases_for(doc)):             # nothing else shows it: it closes
                if not self._ask_to_save(doc):
                    return False
                for cv in self.canvases_for(doc):
                    cv.reload()                                 # saving renumbered its objects
        if not views:
            self._destroy_window(host)
            return True
        return all(self.close_view(cv, ask=False) for cv in views)

    def _destroy_window(self, host):
        """Take down a window whose panes are empty, and keep the panes."""
        if host not in self._windows:
            return
        was_active = self.pane.window() is host
        bar = host.tool_bar
        for pane in leaves(host.splitter):
            if pane.glass.tools is bar:
                pane.glass.tools = None
            pane.hide()
            pane.setParent(self._holder)
            pane.shown = None
            self._spare.append(pane)
        self._tool_bars = [(panel, buttons) for panel, buttons in self._tool_bars if panel is not bar]
        bar.surface.hide()
        bar.hide()
        bar.surface.deleteLater()
        bar.deleteLater()
        self._windows.remove(host)
        host.hide()
        host.deleteLater()
        self._after_layout()
        if was_active:
            if self.cv is not None:
                self.cv.catch_up()
            self.refresh_all()
            self.active_canvas_changed.emit()
        self._sync_central()

    def drop_tab(self, cv, at):
        """A tab was let go of at the global position `at`, off its strip."""
        if sip.isdeleted(cv) or self.pane_of(cv) is None:
            return
        host = next((w for w in [*reversed(self._windows), self]
                     if w.isVisible() and w.frameGeometry().contains(at)), None)
        if host is None:
            return self.detach_view(cv, at)
        pane = next((p for p in leaves(host.splitter)
                     if p.isVisible() and p.rect().contains(p.mapFromGlobal(at))), None)
        if host is self and not self.tabs.isVisible() and not self.split_open:     # the start page
            pane = self.tabs
        if pane is not None and pane is not self.pane_of(cv):
            self.move_view(cv, pane)

    def drop_files(self, host, at, urls):
        """PDF files dropped on a window open in the pane under them."""
        for pane in leaves(host.splitter):
            if pane.isVisible() and pane.rect().contains(pane.mapFromGlobal(at)):
                self.set_active_pane(pane)
        for u in urls:
            if u.toLocalFile().lower().endswith(".pdf"):
                self.open(u.toLocalFile())
