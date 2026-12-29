"""The split view: two panes of document tabs, side by side or stacked.

Each pane is a tab widget with its own zoom and page bar. One pane is active; `Main.cv` and `Main.doc`
follow it, and with them the tools, menus and panels. The first pane (`Main.tabs`) always exists. The second is
made at the first split and afterwards only hidden, never destroyed.

One PDF shown in both panes is one `Document` seen by two canvases: one undo history and one saved state.
A canvas that draws again after a change tells the window, which brings the other view up to date.

Invariants: a pane holds at most one view of a document, and neither pane of an open split is empty."""
from __future__ import annotations

import os

from PyQt5 import QtCore, QtGui, QtWidgets as W, sip

from .canvas import GAP, Canvas

NARROW = 440        # a pane narrower than this shortens the sync label
MIN_PANE = 260


class Pane(W.QTabWidget):
    """The document tabs of one side of the window."""

    def __init__(self):
        super().__init__(documentMode=True, tabsClosable=True, movable=True)
        self.shown = None              # the canvas last shown, to finish what was being typed on it
        self.glass = None              # its GlassOverlay
        self.zoom_box = self.page_spin = self.page_lbl = None
        self.sync_box = None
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
        if self.sync_box is not None:
            text = "Sync" if self.width() < NARROW else "Sync pan and zoom"
            if self.sync_box.text() != text:
                self.sync_box.setText(text)
                self.sync_box.parentWidget().adjustSize()
        self.accent.setGeometry(0, 0, self.width(), 2)
        self._centre_corner()
        super().resizeEvent(ev)

    def paintEvent(self, ev):
        if self.sync_box is None:        # Qt would rule a line across the top of the corner widget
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
    """Keeps two views at the same zoom and the same place on their pages.

    The views keep their page offset: with page 1 beside page 3, panning in one moves the other within its own
    page. Going to a page (page bar, thumbnail, bookmark) moves that view alone and sets a new offset."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.views = ()
        self.offset = 0            # page of the second view minus page of the first
        self._sheets = None        # the pages of the two documents when the offset was taken
        self.enabled = True
        self.busy = False
        self._connections = []

    def set_views(self, *views):
        """Link these two canvases (or none). The pages they show now become their offset."""
        views = tuple(v for v in views if v is not None)
        views = views if len(views) == 2 else ()
        if views != self.views:
            self._disconnect()
            self.views = views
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
            a, b = self.views
            # After a jump the current page is the one at the top; after a scroll, the one in the middle,
            # which is what a transfer works from. Compare like with like.
            (ca, ma), (cb, mb) = map(self._pages, self.views)
            self.offset = cb - ca if (ca == ma) == (cb == mb) else mb - ma
            self._sheets = list(a._page_ids), list(b._page_ids)

    def check_pages(self):
        """Pages were added, removed or moved: each view stayed on its sheet, so the offset is another."""
        if self.views and not any(map(sip.isdeleted, self.views)) \
                and self._sheets != tuple(v._page_ids for v in self.views):
            self.rebase()

    @staticmethod
    def _pages(view):
        """The current page of a view and the page in its middle."""
        current = view.current_page()
        middle = view._doc_point(view.viewport().rect().center())
        return current, current if middle is None else middle[0]

    def transfer_from(self, src):
        if src in self.views:
            self.transfer(src, self.views[1] if src is self.views[0] else self.views[0])

    def transfer(self, src, dest):
        """Put `dest` at the zoom of `src`, with the matching point of its own page in the middle."""
        # Preview transforms and intermediate layout scrolls are not PDF positions.
        if (self.busy or not self.enabled or sip.isdeleted(src) or sip.isdeleted(dest) or src._zooming
                or dest._zooming or not src._rects or not dest._rects):
            return
        keep = src._doc_point(src.viewport().rect().center())
        i, (x, y) = keep
        offset = self.offset if not self.views or src is self.views[0] else -self.offset
        j = i + offset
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
        if ev.type() == QtCore.QEvent.MouseButtonPress and self.window.split_open:
            pane = obj
            while pane is not None and not isinstance(pane, Pane):
                pane = pane.parentWidget()
            if pane is not None and pane is not self.window.pane:
                if not self.window.set_active_pane(pane):
                    return True          # a refused form value keeps the other pane active
        return False


class SplitView:
    """Mixed into Main. Expects: self.tabs (the first Pane), self._make_view, self._build_nav, self.refresh_all."""

    def _init_split(self):
        self.tabs = Pane()
        self._second = None
        self._active = self.tabs
        self._mirroring = False
        self._activate = _Activate(self)
        self.view_link = ViewLink(self)
        self.splitter = W.QSplitter(QtCore.Qt.Horizontal)
        self.splitter.setObjectName("panes")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(5)
        self.splitter.addWidget(self.tabs)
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

    # ---------- the panes and what is in them ----------
    @property
    def split_open(self) -> bool:
        return self._second is not None and not self._second.isHidden()

    @property
    def panes(self) -> list:
        return [self.tabs, self._second] if self.split_open else [self.tabs]

    @property
    def pane(self) -> Pane:
        """The active pane."""
        return self._active

    def other_pane(self, pane):
        return next((p for p in self.panes if p is not pane), None)

    def canvases(self) -> list:
        """Every view, in every pane. A PDF shown in both panes has two."""
        return [cv for p in self.panes for cv in p.canvases()]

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
        return next((p for p in self.panes if p.indexOf(cv) >= 0), None)

    def show_canvas(self, cv) -> bool:
        """Bring a view to the front and make its pane active."""
        pane = self.pane_of(cv)
        if pane is None or not self.set_active_pane(pane):
            return False
        pane.setCurrentWidget(cv)
        return pane.currentWidget() is cv

    # ---------- which pane is active ----------
    def set_active_pane(self, pane) -> bool:
        """Make `pane` active. False if the value being typed in the other one was refused."""
        if pane is self.pane:
            return True
        if pane not in self.panes:
            return False
        focus = W.QApplication.focusWidget()
        if focus is not None and self.isAncestorOf(focus) and not pane.isAncestorOf(focus):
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
        self._mark_panes()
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
        split = self.split_open
        overlays = [p.glass for p in (self.tabs, self._second) if p is not None and p.glass is not None]
        tools = next((o.tools for o in overlays if o.tools is not None), None)
        if tools is not None and self.pane.glass.tools is not tools:
            for o in overlays:
                o.tools = None
            self.pane.glass.adopt(tools)
        for p in (self.tabs, self._second):
            if p is not None:
                p.set_marked(p is self.pane, split)
                if p.glass is not None:
                    p.glass.sync()

    def _pane_tab_changed(self, pane):
        """The current tab of one pane changed."""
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
            cv.catch_up()                       # it was hidden while the other pane changed the document
        self._relink()
        if pane is not self.pane:
            if cv is not None:
                self._canvas_moved(cv)
            return
        self._sync_field_actions()
        self.refresh_all()
        self.active_canvas_changed.emit()

    def _relink(self):
        if self.split_open:
            self.view_link.set_views(self.tabs.canvas(), self._second.canvas())
        else:
            self.view_link.set_views()

    def _set_sync(self, on):
        self.view_link.enabled = on
        if on and self.cv is not None:
            self.view_link.rebase()                     # the pages showing now are the pair to keep
            self.view_link.transfer_from(self.cv)       # zoom and place follow the active pane

    # ---------- opening, turning and closing ----------
    def split_view(self, orientation=QtCore.Qt.Horizontal) -> bool:
        """Split the window, or turn an open split. The new pane shows the current PDF at the same page."""
        if self.split_open:
            if self.splitter.orientation() != orientation:
                fitted = [cv for cv in (p.canvas() for p in self.panes) if self._is_fitted(cv)]
                self.splitter.setOrientation(orientation)
                self._halve()
                self._refit_later(fitted)
            return True
        if not self._need_doc():
            return False
        source = self.cv
        fitted = self._is_fitted(source)
        def anchor(cv):
            """A fitted page keeps its top where it is; a zoomed one keeps its middle."""
            return QtCore.QPoint(cv.viewport().width() // 2, 0 if fitted else cv.viewport().height() // 2)

        page, zoom, place = source.current_page(), source.zoom, source._doc_point(anchor(source))
        view = self._make_view(source.doc)
        view.snap_enabled = source.snap_enabled
        self._open_second(orientation)
        self._add_view(self._second, view)
        self._update_titles()

        def settle():
            if sip.isdeleted(view) or sip.isdeleted(source):
                return
            self.view_link.busy = True         # setting the two up is not the user moving one
            try:
                widest = max(p.rect.width for p in view.doc.doc)
                # one zoom for both, though the panes may differ by a few pixels
                z = (min(source.viewport().width(), view.viewport().width()) - 2 * GAP) / widest if fitted else zoom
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

    def _open_second(self, orientation):
        if self._second is None:
            self._second = pane = Pane()
            self._build_overlay(pane)
            self._setup_pane(pane)
            corner = W.QWidget()
            row = W.QHBoxLayout(corner)
            row.setContentsMargins(0, 0, 6, 0)
            row.setSpacing(8)
            pane.sync_box = W.QCheckBox("Sync pan and zoom", checked=self.view_link.enabled)
            pane.sync_box.setToolTip("Sync pan and zoom: both panes move together and keep their page offset")
            pane.sync_box.setObjectName("paneSync")
            pane.sync_box.setFocusPolicy(QtCore.Qt.NoFocus)
            pane.sync_box.toggled.connect(self._set_sync)
            close = W.QPushButton(self._close_icon(), "")
            close.setObjectName("tabClose")
            close.setFixedSize(18, 18)
            close.setIconSize(QtCore.QSize(12, 12))
            close.setFocusPolicy(QtCore.Qt.NoFocus)
            close.setToolTip("Close split (F6)")
            close.setAccessibleName("Close split")
            close.clicked.connect(lambda _=False: self.close_split())
            row.addWidget(pane.sync_box)
            row.addWidget(close)
            pane.setCornerWidget(corner, QtCore.Qt.TopRightCorner)
            self._activate.watch(corner)
            self.splitter.addWidget(pane)
        self.splitter.setOrientation(orientation)
        self._second.show()
        self._second.cornerWidget().show()
        for p in (self.tabs, self._second):
            p.setMinimumSize(MIN_PANE, 160)
        self._halve()
        self._mark_panes()
        self._sync_split_actions()

    def _halve(self):
        size = self.splitter.width() if self.splitter.orientation() == QtCore.Qt.Horizontal else self.splitter.height()
        self.splitter.setSizes([size // 2, size - size // 2])

    def _is_fitted(self, cv) -> bool:
        if cv is None or not cv.doc.page_count:
            return False
        fit = (cv.viewport().width() - 2 * GAP) / max(p.rect.width for p in cv.doc.doc)
        return abs(cv.zoom / max(fit, 1e-6) - 1) < 0.02

    def _refit_later(self, canvases):
        def refit():
            for cv in canvases:
                if not sip.isdeleted(cv):
                    self._fit_quietly(cv)
        if canvases:
            QtCore.QTimer.singleShot(0, refit)

    def _fit_quietly(self, cv):
        """Fit a view to its width without taking the other pane along."""
        cv._quiet += 1
        try:
            cv.fit_width()
        finally:
            cv._quiet -= 1
        self.view_link.rebase()

    def toggle_split(self):
        self.close_split() if self.split_open else self.split_view()

    def close_split(self) -> bool:
        """Back to one pane. No file is closed: what was only in the second pane becomes a tab of the first."""
        if not self.split_open:
            return True
        for pane in self.panes:
            cv = pane.canvas()
            if cv is not None:
                cv.commit_text(keep_tool=True)
                if not self.commit_form(cv):
                    return False
        first, second = self.tabs, self._second
        keep = self.cv or first.canvas() or second.canvas()
        fitted = self._is_fitted(keep)
        self.view_link.set_views()
        self._active = first
        for cv in second.canvases():
            twin = next((c for c in first.canvases() if c.doc is cv.doc), None)
            if twin is None:
                self._move_tab(cv, second, first)
            elif cv is keep:                    # keep what the user was looking at
                at = first.indexOf(twin)
                self._move_tab(cv, second, first, at)
                self._remove_view(twin)
            else:
                self._remove_view(cv)
        second.hide()
        second.shown = None
        for p in (first, second):
            p.setMinimumSize(0, 0)
        if keep is not None and first.indexOf(keep) >= 0:
            first.setCurrentWidget(keep)
        first.shown = first.canvas()
        self._mark_panes()
        self._sync_split_actions()
        self._update_titles()
        if fitted:
            self._refit_later([keep])
        if first.canvas() is not None:
            first.canvas().catch_up()
            first.canvas().setFocus()
        self._sync_field_actions()
        self.refresh_all()
        self.active_canvas_changed.emit()
        return True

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
        """A pane without tabs closes the split."""
        if self.split_open and not all(p.count() for p in self.panes):
            if not self.pane.count():
                self._active = self.other_pane(self.pane)
            self.close_split()
        else:
            self._relink()
            if self.split_open:
                self._update_titles()

    def show_in_other_pane(self, cv, *, move=False):
        """Show the document of `cv` in the other pane as well, or move its tab there. Splits if needed."""
        if not self.commit_form(cv):
            return
        src = self.pane_of(cv)
        if not self.split_open:
            if not self.show_canvas(cv):
                return
            if not move or self.tabs.count() < 2:
                self.split_view(self.splitter.orientation())
                return
            self._open_second(self.splitter.orientation())
            self._move_tab(cv, self.tabs, self._second)
            self.tabs.shown = self.tabs.canvas()
            self._second.shown = cv
            self._relink()
            self._active = self.tabs                # activate the pane it went to, as a click would
            self._update_titles()
            self.set_active_pane(self._second)
            return
        dest = self.other_pane(src)
        twin = next((c for c in dest.canvases() if c.doc is cv.doc), None)
        if not move:
            if twin is None:
                twin = self._make_view(cv.doc)
                self.set_active_pane(dest)
                self._add_view(dest, twin)
                self._refit_later([twin])
            return self.show_canvas(twin)
        if not self.set_active_pane(src):
            return
        if twin is None:
            self._move_tab(cv, src, dest)
            twin = cv
        else:
            self._remove_view(cv)
        self._active = src
        src.shown = src.canvas()
        if src.count():
            self.set_active_pane(dest)
            dest.setCurrentWidget(twin)
            self._pane_tab_changed(dest)
            self._update_titles()
        else:                                   # nothing is left on that side
            self._active = dest
            dest.setCurrentWidget(twin)
            self.close_split()

    def _tab_menu(self, pane, pos):
        i = pane.tabBar().tabAt(pos)
        if i >= 0:
            self.build_tab_menu(pane.widget(i)).exec_(pane.tabBar().mapToGlobal(pos))

    def build_tab_menu(self, cv) -> W.QMenu:
        from .glass import round_menu
        menu = W.QMenu(self)
        round_menu(menu)
        menu.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        if self.split_open:
            menu.addAction("Move to other pane").triggered.connect(lambda: self.show_in_other_pane(cv, move=True))
            dest = self.other_pane(self.pane_of(cv))
            if not any(c.doc is cv.doc for c in dest.canvases()):
                menu.addAction("Show in both panes").triggered.connect(lambda: self.show_in_other_pane(cv))
        else:
            if self.tabs.count() > 1:
                menu.addAction("Move to other pane").triggered.connect(
                    lambda: self.show_in_other_pane(cv, move=True))
            for text, way in (("Split side by side", QtCore.Qt.Horizontal), ("Split top and bottom", QtCore.Qt.Vertical)):
                menu.addAction(text).triggered.connect(
                    lambda _=False, w=way: self.show_canvas(cv) and self.split_view(w))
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
        if self.split_open and d.page_count:
            title += f" · {self._sheet_label(d, cv.current_page())}"
        return title

    def _update_titles(self, doc=None):
        """Name the tabs of `doc`, or all of them."""
        for pane in self.panes:
            for cv in pane.canvases():
                if doc is None or cv.doc is doc:
                    i, title = pane.indexOf(cv), self._tab_title(cv)
                    if pane.tabText(i) != title:
                        pane.setTabText(i, title)

    # ---------- keeping two views of one document in step ----------
    def _mirror(self, source, pages, structural):
        """`source` has drawn its document again: do the same in the other pane if it shows that document."""
        if self._mirroring or not self.split_open:
            return
        self._mirroring = True
        try:
            for pane in self.panes:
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
        """For a change that redrew neither view."""
        if self.split_open:
            for pane in self.panes:
                if pane.canvas() is not None:
                    pane.canvas().catch_up()

    @staticmethod
    def _close_icon() -> QtGui.QIcon:
        from .appearance import tool_icon
        return tool_icon("close", 14)
