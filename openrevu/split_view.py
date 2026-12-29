"""The split view: panes of document tabs, side by side or stacked, up to 16 of them, nested in splitters.

Each pane is a tab widget with its own zoom and page bar. One pane is active; `Main.cv` and `Main.doc`
follow it, and with them the tools, menus and panels. The first pane (`Main.tabs`) always exists. Others are
made by splitting; a closed one is kept for the next split, never destroyed. Panes may also stand in windows of
their own (detached.py). "Split" below means the main window's panes; `many_panes` counts every window.

One PDF shown in several panes is one `Document` seen by as many canvases: one undo history and one saved state.
A canvas that draws again after a change tells the window, which brings the other views up to date.

Invariants: a pane holds at most one view of a document, and no pane of a split is empty."""
from __future__ import annotations

import os

from PyQt5 import QtCore, QtGui, QtWidgets as W, sip

from .canvas import Canvas

NARROW = 440        # a pane narrower than this shortens the sync label
TINY = 230          # and narrower than this leaves only the box
MIN_PANE = 260
SMALL = (130, 150)  # the least size of a pane when there are more than two
MAX_PANES = 16


class Pane(W.QTabWidget):
    """The document tabs of one side of the window."""

    def __init__(self):
        super().__init__(documentMode=True, tabsClosable=True, movable=True)
        self.shown = None              # the canvas last shown, to finish what was being typed on it
        self.glass = None              # its GlassOverlay
        self.zoom_box = self.page_spin = self.page_lbl = None
        self.sync_box = self.close_button = self.back_button = None
        self.synced = True             # takes part in "Sync pan and zoom"
        self.accent = W.QFrame(self)   # the line that marks the active pane
        self.accent.setObjectName("paneAccent")
        self.accent.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.accent.hide()

    def canvas(self):
        w = self.currentWidget()
        return w if isinstance(w, Canvas) else None

    def canvases(self):
        return [w for w in map(self.widget, range(self.count())) if isinstance(w, Canvas)]

    def set_marked(self, active: bool, split: bool):
        self.accent.setVisible(split and active)
        self.accent.raise_()
        inactive = split and not active
        if bool(self.property("inactivePane")) != inactive:
            self.setProperty("inactivePane", inactive)
            bar = self.tabBar()
            bar.style().unpolish(bar)
            bar.style().polish(bar)
            bar.update()

    def resizeEvent(self, ev):
        self.fit_corner()
        self.accent.setGeometry(0, 0, self.width(), 2)
        self._centre_corner()
        super().resizeEvent(ev)

    def fit_corner(self):
        """Shorten the sync label to the width of the pane."""
        if self.sync_box is None:
            return
        w = self.width()
        text = "" if w < TINY else "Sync" if w < NARROW else "Sync pan and zoom"
        if self.sync_box.text() != text:
            self.sync_box.setText(text)
            self.sync_box.parentWidget().adjustSize()

    def paintEvent(self, ev):
        if self.cornerWidget() is None or self.cornerWidget().isHidden():   # Qt would rule a line across the top of the corner widget
            super().paintEvent(ev)

    def tabInserted(self, index):
        super().tabInserted(index)
        self._centre_corner()

    def _centre_corner(self):
        """Qt sets a short corner widget at the bottom of the tab strip: give it the strip's height."""
        corner = self.cornerWidget() if self.sync_box is not None else None
        if corner is None:
            return
        spare = self.tabBar().sizeHint().height() - max(self.sync_box.sizeHint().height(), 18)
        margins = corner.layout().contentsMargins()
        if spare >= 0 and (margins.top(), margins.bottom()) != (spare // 2, spare - spare // 2):
            corner.layout().setContentsMargins(0, spare // 2, 6, spare - spare // 2)


class ViewLink(QtCore.QObject):
    """Keeps views at the same zoom and the same place on their pages.

    The views keep their page offsets: with page 1 beside page 3, panning in one moves the others within their own
    pages. Going to a page (page bar, thumbnail, bookmark) moves that view alone and sets new offsets."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.views = ()
        self.offsets = []          # page of each view minus the page of the first
        self._sheets = None        # the pages of the documents when the offsets were taken
        self.enabled = True
        self.busy = False
        self._connections = []

    @property
    def offset(self) -> int:
        """Page of the second view minus page of the first."""
        return self.offsets[1] if len(self.offsets) > 1 else 0

    @offset.setter
    def offset(self, pages):
        self.offsets = [0, pages]

    def set_views(self, *views):
        """Link these canvases (none, if fewer than two). The pages they show now become their offsets."""
        views = tuple(v for v in views if v is not None)
        views = views if len(views) > 1 else ()
        if views != self.views:
            self._disconnect()
            self.views = views
            self.offsets = []
            for v in views:
                for signal, slot in ((v.moved, lambda v=v: self.transfer_from(v)), (v.jumped, self.rebase)):
                    signal.connect(slot)
                    self._connections.append((v, signal, slot))
        self.rebase()

    def _disconnect(self):
        for view, signal, slot in self._connections:
            if not sip.isdeleted(view):
                signal.disconnect(slot)
        self._connections = []

    def rebase(self):
        if self.views and not self.busy and not any(map(sip.isdeleted, self.views)):
            # After a jump the current page is the one at the top; after a scroll, the one in the middle,
            # which is what a transfer works from. Compare like with like.
            pages = list(map(self._pages, self.views))
            pick = 0 if len({c == m for c, m in pages}) == 1 else 1
            self.offsets = [p[pick] - pages[0][pick] for p in pages]
            self._sheets = [list(v._page_ids) for v in self.views]

    def check_pages(self):
        """Pages were added, removed or moved: each view stayed on its sheet, so the offsets are others."""
        if self.views and not any(map(sip.isdeleted, self.views)) \
                and self._sheets != [list(v._page_ids) for v in self.views]:
            self.rebase()

    @staticmethod
    def _pages(view):
        """The current page of a view and the page in its middle."""
        current = view.current_page()
        middle = view._doc_point(view.viewport().rect().center())
        return current, current if middle is None else middle[0]

    def transfer_from(self, src):
        if src in self.views:
            for dest in self.views:
                if dest is not src:
                    self.transfer(src, dest)

    def transfer(self, src, dest):
        """Put `dest` at the zoom of `src`, with the matching point of its own page in the middle."""
        # Preview transforms and intermediate layout scrolls are not PDF positions.
        if (self.busy or not self.enabled or sip.isdeleted(src) or sip.isdeleted(dest) or src._zooming
                or dest._zooming or not src._rects or not dest._rects):
            return
        keep = src._doc_point(src.viewport().rect().center())
        i, (x, y) = keep
        where = {v: o for v, o in zip(self.views, self.offsets)}
        j = i + where.get(dest, 0) - where.get(src, 0)
        last = len(dest._rects) - 1
        beyond = j > last
        before = j < 0
        j = max(0, min(j, last))
        a, b = src._rects[i], dest._rects[j]
        x *= b.width() / dest.zoom / (a.width() / src.zoom)
        y *= b.height() / dest.zoom / (a.height() / src.zoom)
        if beyond or before:                    # there is no such page: wait at that end of the document
            y = b.height() / dest.zoom if beyond else 0.0
        self.busy = True
        try:
            pos = dest.viewport().rect().center()
            if dest.zoom != src.zoom:
                dest._zoom_to(src.zoom, pos, (j, (x, y)))
            else:
                dest._put_under(pos, (j, (x, y)))
        finally:
            self.busy = False


class _Activate(QtCore.QObject):
    """A press anywhere in a pane makes it the active one, before the press does its own work."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def watch(self, widget):
        widget.installEventFilter(self)
        for child in widget.findChildren(W.QWidget):
            child.installEventFilter(self)

    def eventFilter(self, obj, ev):
        # A key that reaches a drawing belongs to its pane too: a window can be come back to without a click.
        if ev.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) \
                and self.window.many_panes:
            if ev.type() != QtCore.QEvent.MouseButtonPress and not isinstance(obj, Canvas):
                return False
            pane = obj
            while pane is not None and not isinstance(pane, Pane):
                pane = pane.parentWidget()
            if pane is not None and pane is not self.window.pane:
                if not self.window.set_active_pane(pane):
                    return True          # a refused form value keeps the other pane active
        return False


def leaves(splitter) -> list:
    """The panes of a splitter tree, in reading order."""
    out = []
    for i in range(splitter.count()):
        w = splitter.widget(i)
        out += leaves(w) if isinstance(w, W.QSplitter) else [w]
    return out


def make_splitter(orientation=QtCore.Qt.Horizontal) -> W.QSplitter:
    s = W.QSplitter(orientation)
    s.setObjectName("panes")
    s.setChildrenCollapsible(False)
    s.setHandleWidth(5)
    return s


class SplitView:
    """Mixed into Main. Expects: self.tabs (the first Pane), self._make_view, self._build_nav, self.refresh_all."""

    def _init_split(self):
        self.tabs = Pane()
        self._active = self._current = self.tabs       # the active pane, and the last one of the main window
        self._windows = []                              # windows of detached panes
        self._spare = []                                # closed panes, for the next split
        self._classic = True
        self._mirroring = False
        self._activate = _Activate(self)
        from .detached import TabDrag
        self._tab_drag = TabDrag(self)
        self.view_link = ViewLink(self)
        self.splitter = make_splitter()
        self.splitter.addWidget(self.tabs)
        self._holder = W.QWidget(self)                  # where closed panes wait
        self._holder.hide()
        self._all_panes = [self.tabs]
        self._main_panes = [self.tabs]
        self._setup_pane(self.tabs)
        return self.splitter

    def _setup_pane(self, pane):
        pane.tabCloseRequested.connect(lambda i, p=pane: self.close_view(p.widget(i)))
        pane.currentChanged.connect(lambda _i, p=pane: self._pane_tab_changed(p))
        bar = pane.tabBar()
        bar.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        bar.customContextMenuRequested.connect(lambda pos, p=pane: self._tab_menu(p, pos))
        for w in (pane, bar):
            w.installEventFilter(self._activate)
        bar.installEventFilter(self._tab_drag)

    # ---------- the panes and what is in them ----------
    @property
    def split_open(self) -> bool:
        """The main window has more than one pane."""
        return len(self._main_panes) > 1

    @property
    def many_panes(self) -> bool:
        return len(self._all_panes) > 1

    @property
    def panes(self) -> list:
        """Every pane: those of the main window first, then those of the other windows."""
        return list(self._all_panes)

    @property
    def _second(self):
        """The second pane of the main window, or the one the next split will use."""
        if len(self._main_panes) > 1:
            return self._main_panes[1]
        return self._spare[-1] if self._spare else None

    @property
    def pane(self) -> Pane:
        """The active pane."""
        return self._active

    def panes_beside(self, pane) -> list:
        """The panes of the window that `pane` is in."""
        host = pane.window()
        return list(self._main_panes) if host is self else leaves(host.splitter)

    def other_pane(self, pane):
        """The pane after this one, going round."""
        panes = self.panes
        return panes[(panes.index(pane) + 1) % len(panes)] if len(panes) > 1 else None

    def canvases(self) -> list:
        """Every view, in every pane. A PDF shown in two panes has two."""
        return [cv for p in self._all_panes for cv in p.canvases()]

    def canvases_for(self, doc) -> list:
        return [cv for cv in self.canvases() if cv.doc is doc]

    def documents(self) -> list:
        """One view of each open document: the one in the active pane where there is a choice."""
        seen = {}
        for cv in self.canvases():
            seen.setdefault(id(cv.doc), self.view_of(cv.doc))
        return list(seen.values())

    def view_of(self, doc):
        """The view of `doc` to act on: the current one, else one in the active pane, else any."""
        if self.cv is not None and self.cv.doc is doc:
            return self.cv
        views = self.canvases_for(doc)
        return next((c for c in views if self.pane_of(c) is self.pane), views[0] if views else None)

    def pane_of(self, cv):
        return next((p for p in self._all_panes if p.indexOf(cv) >= 0), None)

    def show_canvas(self, cv) -> bool:
        """Bring a view to the front and make its pane active."""
        pane = self.pane_of(cv)
        if pane is None or not self.set_active_pane(pane):
            return False
        pane.setCurrentWidget(cv)
        if pane.window() is not self:
            pane.window().raise_()
        return pane.currentWidget() is cv

    # ---------- which pane is active ----------
    def set_active_pane(self, pane) -> bool:
        """Make `pane` active. False if the value being typed in the other one was refused."""
        if pane is self.pane:
            return True
        if pane not in self._all_panes:
            return False
        focus = W.QApplication.focusWidget()
        hosts = [self, *self._windows]
        if focus is not None and focus.window() in hosts and not pane.isAncestorOf(focus):
            focus.clearFocus()              # a panel field writes its value to the markup it was showing
        old = self.cv
        if old is not None:
            if old.commit_text(keep_tool=True):
                self._update_titles(old.doc)
            if not self.commit_form(old):
                return False
            old._settle_wheel_zoom()
            old._reset()                    # a shape half drawn there is dropped
        self._active = pane
        if pane.window() is self:
            self._current = pane
        else:
            pane.window().current = pane
        self._mark_panes()
        self._sync_split_actions()
        cv = self.cv
        focus = W.QApplication.focusWidget()
        if cv is not None and (focus is None or not pane.isAncestorOf(focus)):
            cv.setFocus()
        self._sync_field_actions()
        if old is not None and cv is not None and old.doc is cv.doc:     # thumbnails and bookmarks stay
            self.act_snap.setChecked(cv.snap_enabled)
            self.refresh_markups()
            self._load_props()
            self._update_status_widgets()
        else:
            self.refresh_all()
        self.active_canvas_changed.emit()
        return True

    def _mark_panes(self):
        """Put the drawing tools on the current pane of each window and mark the active one."""
        many = self.many_panes
        hosts = [(self, self._current, self._tool_bar)] + [(w, w.current, w.tool_bar) for w in self._windows]
        every = self._all_panes + self._spare
        for _host, current, bar in hosts:
            if bar is not None and current.glass.tools is not bar:
                for p in every:
                    if p.glass is not None and p.glass.tools is bar:
                        p.glass.tools = None
                current.glass.adopt(bar)
        for p in self._all_panes:
            p.set_marked(p is self.pane, many)
            if p.glass is not None:
                p.glass.sync()

    def _pane_tab_changed(self, pane):
        """The current tab of one pane changed."""
        if pane not in self._all_panes:
            return
        old, cv = pane.shown, pane.canvas()
        if old is not cv and old is not None and not sip.isdeleted(old) and pane.indexOf(old) >= 0:
            if old.commit_text(keep_tool=True):
                self._update_titles(old.doc)
            if not old.forms.commit():          # stay with the field whose value was refused
                pane.setCurrentWidget(old)
                self.commit_form(old)
                return
        pane.shown = cv
        if cv is not None:
            cv.catch_up()                       # it was hidden while another pane changed the document
        self._relink()
        self._title_window(pane)
        if pane is not self.pane:
            if cv is not None:
                self._canvas_moved(cv)
            return
        self._sync_field_actions()
        self.refresh_all()
        self.active_canvas_changed.emit()

    def _relink(self):
        if self.many_panes:
            self.view_link.set_views(*(p.canvas() for p in self._all_panes if p.synced or self._classic))
        else:
            self.view_link.set_views()

    def _set_sync(self, on):
        self.view_link.enabled = on
        if on and self.cv is not None:
            self.view_link.rebase()                     # the pages showing now are the pair to keep
            self.view_link.transfer_from(self.cv)       # zoom and place follow the active pane

    def _sync_ticked(self, pane, on):
        """The box of one pane. With two panes it is the one box for both."""
        if self._classic:
            return self._set_sync(on)
        pane.synced = on
        self.view_link.enabled = True
        self._relink()
        cv = pane.canvas()
        ref = self.cv if self.cv in self.view_link.views and self.cv is not cv else \
            next((v for v in self.view_link.views if v is not cv), None)
        if on and cv is not None and ref is not None:
            self.view_link.transfer(ref, cv)

    def sync_all(self, on):
        """Tick or untick the sync box of every pane."""
        for p in self._all_panes:
            p.synced = on
            if p.sync_box is not None:
                p.sync_box.blockSignals(True)
                p.sync_box.setChecked(on)
                p.sync_box.blockSignals(False)
        self.view_link.enabled = on if self._classic else True
        self._relink()
        if on:
            self.view_link.transfer_from(self.cv)

    # ---------- the tree of panes ----------
    def _make_pane(self) -> Pane:
        if self._spare:
            pane = self._spare.pop()
            pane.glass.apply_theme()                    # the theme may have changed while it waited
            return pane
        pane = Pane()
        self._build_overlay(pane)
        self._setup_pane(pane)
        return pane

    def _corner(self, pane):
        corner = W.QWidget()
        row = W.QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 6, 0)
        row.setSpacing(8)
        pane.close_button = close = W.QPushButton(self._close_icon(), "", corner)    # found first
        close.setObjectName("tabClose")
        close.setFixedSize(18, 18)
        close.setIconSize(QtCore.QSize(12, 12))
        close.setFocusPolicy(QtCore.Qt.NoFocus)
        close.clicked.connect(lambda _=False: self.close_pane(pane))
        pane.back_button = back = W.QPushButton("Move back", flat=True)
        back.setObjectName("paneBack")
        back.setFocusPolicy(QtCore.Qt.NoFocus)
        back.setToolTip("Move back to the main window")
        back.clicked.connect(lambda _=False: self.move_back(pane))
        pane.sync_box = W.QCheckBox("Sync pan and zoom")
        pane.sync_box.setToolTip("Sync pan and zoom: the ticked panes move together and keep their page offsets")
        pane.sync_box.setAccessibleName("Sync pan and zoom")
        pane.sync_box.setObjectName("paneSync")
        pane.sync_box.setFocusPolicy(QtCore.Qt.NoFocus)
        pane.sync_box.toggled.connect(lambda on: self._sync_ticked(pane, on))
        for w in (back, pane.sync_box, close):
            row.addWidget(w)
        pane.setCornerWidget(corner, QtCore.Qt.TopRightCorner)
        self._activate.watch(corner)

    def _after_layout(self):
        """The panes changed: bring the boxes, buttons, sizes, marks and links up to date."""
        self._main_panes = leaves(self.splitter)
        self._all_panes = list(self._main_panes)
        for w in self._windows:
            self._all_panes += leaves(w.splitter)
        if self._active not in self._all_panes:
            self._active = self._current if self._current in self._all_panes else self.tabs
        if self._current not in self._main_panes:
            self._current = self._active if self._active in self._main_panes else self.tabs
        for w in self._windows:
            if w.current not in leaves(w.splitter):
                w.current = leaves(w.splitter)[0]
        many, was = self.many_panes, self._classic
        self._classic = not self._windows and len(self._main_panes) <= 2
        link = self.view_link
        if was and not self._classic and not link.enabled:      # sync was off for both: off for each
            link.enabled = True
            for p in self._all_panes:
                p.synced = False
        elif self._classic and not was:
            link.enabled = all(p.synced for p in self._main_panes)
        if self._classic:
            for p in self._all_panes + self._spare:
                p.synced = True
        small = not self._classic
        for p in self._all_panes:
            host = p.window()
            beside = len(self.panes_beside(p))
            split_here = beside > 1
            p.setMinimumSize(*(SMALL if small and split_here else (MIN_PANE, 160) if split_here else (0, 0)))
            first = self._classic and p is self.tabs
            sync = many and not first
            close = split_here and not first
            back = host is not self
            if (sync or close or back) and p.cornerWidget() is None:
                self._corner(p)
            corner = p.cornerWidget()
            if corner is not None:
                p.sync_box.setVisible(sync)
                p.close_button.setVisible(close)
                p.back_button.setVisible(back)
                p.sync_box.blockSignals(True)
                p.sync_box.setChecked(link.enabled if self._classic else p.synced)
                p.sync_box.blockSignals(False)
                name = "Close split (F6)" if self._classic else "Close this pane"
                p.close_button.setToolTip(name)
                p.close_button.setAccessibleName(name.split(" (")[0])
                p.fit_corner()
                corner.setVisible(sync or close or back)
                corner.adjustSize()
                p._centre_corner()
            p.updateGeometry()
        self._mark_panes()
        self._sync_split_actions()
        self._update_titles()
        self._relink()

    def _split_leaf(self, pane, orientation) -> Pane:
        """A new, empty pane after `pane`, sharing its place."""
        new = self._make_pane()
        if len(self._all_panes) > 1:            # lower the minimum before Qt widens the window to keep it
            for p in (*self._all_panes, new):
                p.setMinimumSize(*SMALL)
        parent = pane.parentWidget()
        at = parent.indexOf(pane)
        sizes = parent.sizes()
        if parent.count() == 1:
            parent.setOrientation(orientation)
            parent.addWidget(new)
            new.show()
            size = parent.width() if orientation == QtCore.Qt.Horizontal else parent.height()
            parent.setSizes([size // 2, size - size // 2])
        elif parent.orientation() == orientation:
            parent.insertWidget(at + 1, new)
            new.show()
            room = sizes[at] - parent.handleWidth()
            sizes[at:at + 1] = [room // 2, room - room // 2]
            parent.setSizes(sizes)
        else:
            size = pane.width() if orientation == QtCore.Qt.Horizontal else pane.height()
            inner = make_splitter(orientation)
            parent.replaceWidget(at, inner)
            inner.addWidget(pane)
            inner.addWidget(new)
            pane.show()
            new.show()
            inner.show()
            parent.setSizes(sizes)
            inner.setSizes([size // 2, size - size // 2])
        synced = pane.synced
        new.synced = synced
        return new

    def _remove_leaf(self, pane):
        """Take an empty pane out of its tree and keep it for later."""
        parent = pane.parentWidget()
        root = pane.window().splitter
        pane.hide()
        pane.setParent(self._holder)
        pane.shown = None
        self._spare.append(pane)
        while parent is not root and parent.count() == 1:       # a splitter of one is no splitter
            child, above = parent.widget(0), parent.parentWidget()
            sizes = above.sizes()
            above.replaceWidget(above.indexOf(parent), child)
            child.show()
            parent.hide()
            parent.setParent(None)
            parent.deleteLater()
            above.setSizes(sizes)
            parent = above
        if root.count() == 1 and isinstance(root.widget(0), W.QSplitter):
            inner = root.widget(0)
            sizes = inner.sizes()
            root.setOrientation(inner.orientation())
            while inner.count():
                child = inner.widget(0)
                root.addWidget(child)
                child.show()
            inner.hide()
            inner.setParent(None)
            inner.deleteLater()
            root.setSizes(sizes)

    def _swap(self, a, b):
        """Exchange the places of two panes of one window."""
        pa, pb = a.parentWidget(), b.parentWidget()
        if pa is pb:
            sizes = pa.sizes()
            i, j = sorted((pa.indexOf(a), pa.indexOf(b)))
            first, second = pa.widget(i), pa.widget(j)
            pa.insertWidget(i, second)
            pa.insertWidget(j, first)
            pa.setSizes(sizes)
        else:
            sa, sb, i, j = pa.sizes(), pb.sizes(), pa.indexOf(a), pb.indexOf(b)
            holder = W.QWidget()
            pa.replaceWidget(i, holder)
            pb.replaceWidget(j, a)
            pa.replaceWidget(i, b)
            pa.setSizes(sa)
            pb.setSizes(sb)
        a.show()
        b.show()

    def _merge(self, src, dest, keep=None):
        """Give the tabs of `src` to `dest`. Where both show a document, one view stays."""
        for cv in src.canvases():
            twin = next((c for c in dest.canvases() if c.doc is cv.doc), None)
            if twin is None:
                self._move_tab(cv, src, dest)
            elif cv is keep:                    # keep what the user was looking at
                at = dest.indexOf(twin)
                self._move_tab(cv, src, dest, at)
                self._remove_view(twin)
            else:
                self._remove_view(cv)

    def _drop_pane(self, pane, keep=None):
        """Close one of several panes of a window: its tabs go to the pane beside it, which gets the room."""
        panes = self.panes_beside(pane)
        at = panes.index(pane)
        dest = panes[at - 1 if at else 1]
        gone = pane
        if pane is self.tabs:                   # that one stays: it takes the neighbour's place and tabs
            current = dest.canvas()
            self._swap(pane, dest)
            self._merge(dest, pane, keep)
            if keep is None or pane.indexOf(keep) < 0:
                keep = next((c for c in pane.canvases() if current is not None and c.doc is current.doc), None)
            gone, dest = dest, pane
        else:
            self._merge(pane, dest, keep)
        if self._active is gone or self._active is pane:
            self._active = dest
        if self._current is gone:
            self._current = dest
        if keep is not None and dest.indexOf(keep) >= 0:
            dest.setCurrentWidget(keep)
        dest.shown = dest.canvas()
        self._remove_leaf(gone)
        return dest

    # ---------- opening, turning and closing ----------
    def split_view(self, orientation=QtCore.Qt.Horizontal) -> bool:
        """Split the window in two, or turn an open split."""
        parent = self.pane.parentWidget()
        if len(self.panes_beside(self.pane)) > 1:
            if parent.orientation() != orientation:
                turned = leaves(parent)
                fitted = [cv for cv in (p.canvas() for p in turned) if self._is_fitted(cv)]
                parent.setOrientation(orientation)
                size = parent.width() if orientation == QtCore.Qt.Horizontal else parent.height()
                parent.setSizes([size // parent.count()] * parent.count())
                self._refit_later(fitted)
            return True
        return self.split_pane(self.pane, orientation)

    def can_split(self, pane, orientation) -> str:
        """Why `pane` cannot be split, or ""."""
        if len(self._all_panes) >= MAX_PANES:
            return f"There can be at most {MAX_PANES} panes."
        if pane.isVisible() and (len(self._main_panes) > 1 or self._windows):
            across = orientation == QtCore.Qt.Horizontal
            if (pane.width() if across else pane.height()) < 2 * SMALL[0 if across else 1] + 5:
                return "This pane is too small to split. Make the window larger or close a pane."
        return ""

    def split_pane(self, pane, orientation=QtCore.Qt.Horizontal) -> bool:
        """Split one pane. The new one shows its PDF at the same page."""
        if not self.set_active_pane(pane) or not self._need_doc():
            return False
        if why := self.can_split(pane, orientation):
            self.statusBar().showMessage(why)
            return False
        source = self.cv
        fitted = self._is_fitted(source)
        def anchor(cv):
            """A fitted page keeps its top where it is; a zoomed one keeps its middle."""
            return QtCore.QPoint(cv.viewport().width() // 2, 0 if fitted else cv.viewport().height() // 2)

        page, zoom, place = source.current_page(), source.zoom, source._doc_point(anchor(source))
        view = self._make_view(source.doc)
        view.snap_enabled, view.page_layout = source.snap_enabled, source.page_layout
        new = self._split_leaf(pane, orientation)
        self._add_view(new, view)
        self._after_layout()

        def settle():
            if sip.isdeleted(view) or sip.isdeleted(source):
                return
            self.view_link.busy = True         # setting the two up is not the user moving one
            try:
                # one zoom for both, though the panes may differ by a few pixels
                z = view.width_zoom(min(source.viewport().width(), view.viewport().width())) if fitted else zoom
                for cv in (source, view):
                    cv._quiet += 1
                    cv._zoom_to(z, anchor(cv), place)
                    cv._cur_page = page         # the sheet the user was on, though more may now show
                    cv._quiet -= 1
            finally:
                self.view_link.busy = False
            self.view_link.rebase()
            for cv in (source, view):
                self._canvas_moved(cv)

        QtCore.QTimer.singleShot(0, settle)
        return True

    def _is_fitted(self, cv) -> bool:
        if cv is None or not cv.doc.page_count:
            return False
        fit = cv.width_zoom(cv.viewport().width())
        return abs(cv.zoom / max(fit, 1e-6) - 1) < 0.02

    def _refit_later(self, canvases):
        def refit():
            for cv in canvases:
                if not sip.isdeleted(cv):
                    self._fit_quietly(cv)
        if canvases:
            QtCore.QTimer.singleShot(0, refit)

    def _fit_quietly(self, cv):
        """Fit a view to its width without taking the other panes along."""
        cv._quiet += 1
        try:
            cv.fit_width()
        finally:
            cv._quiet -= 1
        self.view_link.rebase()

    def toggle_split(self):
        self.close_split() if len(self.panes_beside(self.pane)) > 1 else self.split_view()

    def _commit_panes(self, panes) -> bool:
        for pane in panes:
            cv = pane.canvas()
            if cv is not None:
                cv.commit_text(keep_tool=True)
                if not self.commit_form(cv):
                    return False
        return True

    def close_split(self) -> bool:
        """Back to one pane in this window. No file is closed: the tabs of the others move to the one left."""
        panes = self.panes_beside(self.pane)
        if len(panes) < 2:
            return True
        if not self._commit_panes(panes):
            return False
        first = self.tabs if self.tabs in panes else panes[0]
        keep = self.cv or next((p.canvas() for p in panes if p.canvas() is not None), None)
        fitted = self._is_fitted(keep)
        self.view_link.set_views()
        self._active = first
        if first.window() is self:
            self._current = first
        for pane in panes:
            if pane is not first:
                self._merge(pane, first, keep)
                self._remove_leaf(pane)
        self._closed(first, keep, fitted)
        return True

    def close_pane(self, pane=None) -> bool:
        """Close one pane; its tabs go to the pane beside it. The only pane of another window closes the window."""
        pane = pane or self.pane
        panes = self.panes_beside(pane)
        if len(panes) < 2:
            return pane.window().close() if pane.window() is not self else True
        if not self._commit_panes([pane]):
            return False
        cv = self.cv
        keep = cv if cv is not None and pane.indexOf(cv) >= 0 else None
        fitted = self._is_fitted(keep)
        self.view_link.set_views()
        dest = self._drop_pane(pane, keep)
        self._closed(dest, keep, fitted)
        return True

    def _closed(self, pane, keep, fitted):
        pane.shown = pane.canvas()
        self._after_layout()
        if fitted and keep is not None:
            self._refit_later([keep])
        cv = self.cv
        if cv is not None:
            cv.catch_up()
            cv.setFocus()
        self._sync_field_actions()
        self.refresh_all()
        self.active_canvas_changed.emit()

    # ---------- tabs ----------
    def _add_view(self, pane, cv, index=None):
        """Show a canvas as a tab of `pane`, and make it that pane's current one."""
        i = pane.insertTab(pane.count() if index is None else index, cv, self._tab_title(cv))
        self._add_close_button(pane, i, cv)
        pane.setCurrentIndex(i)
        cv.catch_up()

    def _move_tab(self, cv, src, dest, index=None):
        src.blockSignals(True)
        src.removeTab(src.indexOf(cv))
        src.blockSignals(False)
        if src.shown is cv:
            src.shown = src.canvas()
        dest.blockSignals(True)
        i = dest.insertTab(dest.count() if index is None else index, cv, self._tab_title(cv))
        self._add_close_button(dest, i, cv)
        dest.blockSignals(False)

    def _remove_view(self, cv):
        """Take one view away. The document stays open if it has another."""
        pane = self.pane_of(cv)
        peer = getattr(self, "peer_dialog", None)
        if peer and peer.cv is cv:
            others = [c for c in self.canvases_for(cv.doc) if c is not cv]
            if others:
                peer.cv = others[0]
            else:
                peer.stop("Review tab closed.")
                peer.hide()
        if cv in self.view_link.views:
            self.view_link.set_views()
        pane.removeTab(pane.indexOf(cv))
        if pane.shown is cv:
            pane.shown = pane.canvas()
        cv.hide()
        cv.deleteLater()

    def _views_removed(self):
        """A pane without tabs closes. So does a window without panes."""
        while True:
            empty = next((p for p in self._all_panes if not p.count()
                          and (p.window() is not self or len(self._main_panes) > 1)), None)
            if empty is None:
                break
            if len(self.panes_beside(empty)) > 1:
                active = empty is self.pane
                dest = self._drop_pane(empty)
                if active:
                    self._active = dest
                keep = self.cv
                self._closed(dest, keep, self._is_fitted(keep))
            else:
                self._destroy_window(empty.window())
        self._relink()
        if self.many_panes:
            self._update_titles()

    def move_view(self, cv, dest) -> bool:
        """Move a tab to another pane. A pane that already shows the document keeps its own view."""
        src = self.pane_of(cv)
        if src is None or dest is src:
            return False
        if not self.commit_form(cv) or not self.set_active_pane(src):
            return False
        twin = next((c for c in dest.canvases() if c.doc is cv.doc), None)
        fitted = self._is_fitted(cv) and cv.isVisible()
        cv._settle_wheel_zoom()
        cv._reset()
        if twin is None:
            self.view_link.set_views()
            self._move_tab(cv, src, dest)
            twin = cv
        else:
            self._remove_view(cv)
        src.shown = src.canvas()
        if src.canvas() is not None:
            src.canvas().catch_up()
        dest.blockSignals(True)
        dest.setCurrentWidget(twin)
        dest.blockSignals(False)
        dest.shown = twin
        if not src.count() and (src.window() is not self or len(self._main_panes) > 1):
            self._views_removed()
        if dest not in self._all_panes:         # the two panes were the whole split
            dest = self.pane_of(twin)
        self._active = dest
        if dest.window() is self:
            self._current = dest
        else:
            dest.window().current = dest
        self._mark_panes()
        self._sync_split_actions()
        self._relink()
        self._sync_field_actions()
        dest.setCurrentWidget(twin)
        twin.catch_up()
        twin.setFocus()
        self._update_titles()
        self._sync_central()
        self.refresh_all()
        self.active_canvas_changed.emit()
        if fitted:
            self._refit_later([twin])
        return True

    def show_in_other_pane(self, cv, *, move=False):
        """Show the document of `cv` in the next pane as well, or move its tab there. Splits if needed."""
        if not self.commit_form(cv):
            return
        if not self.many_panes:
            if not self.show_canvas(cv):
                return
            if not move or self.tabs.count() < 2:
                self.split_view(self.splitter.orientation())
                return
            dest = self._split_leaf(self.tabs, self.splitter.orientation())
            self._after_layout()
            self.move_view(cv, dest)
            return
        dest = self.other_pane(self.pane_of(cv))
        if not move:
            twin = next((c for c in dest.canvases() if c.doc is cv.doc), None)
            if twin is None:
                twin = self._make_view(cv.doc)
                self.set_active_pane(dest)
                self._add_view(dest, twin)
                self._refit_later([twin])
            return self.show_canvas(twin)
        self.move_view(cv, dest)

    def _tab_menu(self, pane, pos):
        i = pane.tabBar().tabAt(pos)
        if i >= 0:
            self.build_tab_menu(pane.widget(i)).exec_(pane.tabBar().mapToGlobal(pos))

    def build_tab_menu(self, cv) -> W.QMenu:
        from .glass import round_menu
        menu = W.QMenu(self)
        round_menu(menu)
        menu.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        pane = self.pane_of(cv)
        move = lambda: self.show_in_other_pane(cv, move=True)  # noqa: E731
        if self.many_panes:
            two = self._classic
            menu.addAction("Move to other pane" if two else "Move tab to next pane").triggered.connect(move)
            dest = self.other_pane(pane)
            if not any(c.doc is cv.doc for c in dest.canvases()):
                menu.addAction("Show in both panes" if two else "Show in next pane too").triggered.connect(
                    lambda: self.show_in_other_pane(cv))
        else:
            if self.tabs.count() > 1:
                menu.addAction("Move to other pane").triggered.connect(move)
            for text, way in (("Split side by side", QtCore.Qt.Horizontal), ("Split top and bottom", QtCore.Qt.Vertical)):
                menu.addAction(text).triggered.connect(
                    lambda _=False, w=way: self.show_canvas(cv) and self.split_view(w))
        if pane.window() is not self:
            menu.addAction("Move back to the main window").triggered.connect(lambda: self.move_to_main(cv))
        menu.addAction("Move tab to a new window").triggered.connect(lambda: self.detach_view(cv))
        menu.addSeparator()
        menu.addAction("Close tab").triggered.connect(lambda: self.close_view(cv))
        return menu

    # ---------- titles ----------
    @staticmethod
    def doc_name(doc) -> str:
        if doc.path:
            return os.path.basename(doc.path)
        if getattr(doc, "suggested_path", None):
            return os.path.basename(doc.suggested_path) + " (recovered)"     # restored after a crash, not saved yet
        return "Untitled"

    def _sheet_label(self, doc, pno) -> str:
        """The sheet number or page label, else "p. 3". Cached: it is asked for while scrolling."""
        stamp = doc.generation, doc.revision
        cache = getattr(doc, "_sheet_labels", None)
        if cache is None or cache[0] != stamp:
            cache = doc._sheet_labels = stamp, {}
        if pno not in cache[1]:
            try:
                label = doc.sheet_info(pno)["number"] or doc.page_label(pno)
            except (RuntimeError, ValueError, KeyError, IndexError):
                label = ""
            cache[1][pno] = label or f"p. {pno + 1}"
        return cache[1][pno]

    def _tab_title(self, cv) -> str:
        d = cv.doc
        title = ("*" if d.modified else "") + self.doc_name(d)
        if self.many_panes and d.page_count:
            title += f" · {self._sheet_label(d, cv.current_page())}"
        return title

    def _update_titles(self, doc=None):
        """Name the tabs of `doc`, or all of them."""
        for pane in self._all_panes:
            for cv in pane.canvases():
                if doc is None or cv.doc is doc:
                    i, title = pane.indexOf(cv), self._tab_title(cv)
                    if pane.tabText(i) != title:
                        pane.setTabText(i, title)
            self._title_window(pane)

    # ---------- keeping two views of one document in step ----------
    def _mirror(self, source, pages, structural):
        """`source` has drawn its document again: do the same in every other pane that shows that document."""
        if self._mirroring or not self.many_panes:
            return
        self._mirroring = True
        try:
            for pane in self._all_panes:
                cv = pane.canvas()
                if cv is not None and cv is not source and cv.doc is source.doc:
                    if structural or cv.stale():
                        cv.follow(pages, structural)
                        self._canvas_moved(cv)
            if structural:
                self.view_link.check_pages()
        finally:
            self._mirroring = False

    def _catch_up_views(self):
        """For a change that redrew no view."""
        if self.many_panes:
            for pane in self._all_panes:
                if pane.canvas() is not None:
                    pane.canvas().catch_up()

    @staticmethod
    def _close_icon() -> QtGui.QIcon:
        from .appearance import tool_icon
        return tool_icon("close", 14)
