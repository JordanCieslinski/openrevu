"""The Bookmarks panel: go to, add, rename, nest by drag, reorder, retarget, delete, export and import."""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets as W

from . import bookmarks
from .glass import round_menu
from .gui_ops import ERRORS
from .icons import tool_icon
from .links_ui import ask_target, follow, view_target

INDEX = QtCore.Qt.UserRole


class BookmarkTree(W.QTreeWidget):
    dropped = QtCore.pyqtSignal()
    delete_pressed = QtCore.pyqtSignal()

    def __init__(self):
        super().__init__(headerHidden=True)
        self.setDragDropMode(W.QAbstractItemView.InternalMove)
        self.setEditTriggers(W.QAbstractItemView.EditKeyPressed)
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.setWordWrap(True)

    def event(self, ev):
        # Delete here removes a bookmark: the window's Delete shortcut must not take a markup away instead.
        if ev.type() == QtCore.QEvent.ShortcutOverride and ev.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        if ev.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace) and self.state() != self.EditingState:
            return self.delete_pressed.emit()
        super().keyPressEvent(ev)

    def dropEvent(self, ev):
        super().dropEvent(ev)
        self.dropped.emit()

    def order(self) -> list:
        """[(place in the document, level)] as the tree shows it."""
        out = []

        def walk(item, level):
            for i in range(item.childCount()):
                child = item.child(i)
                out.append((child.data(0, INDEX), level))
                walk(child, level + 1)

        walk(self.invisibleRootItem(), 1)
        return out

    def place(self):
        item = self.currentItem()
        return None if item is None else item.data(0, INDEX)


class BookmarkUi:
    """Mixed into the main window."""

    def _build_bookmarks(self, layout):
        self.toc = BookmarkTree()
        self.toc.itemClicked.connect(lambda item, _: self._go_bookmark(item.data(0, INDEX)))
        self.toc.itemChanged.connect(self._bookmark_renamed)
        self.toc.delete_pressed.connect(self.remove_bookmark)
        self.toc.dropped.connect(lambda: QtCore.QTimer.singleShot(0, self._bookmarks_dragged))
        self.toc.customContextMenuRequested.connect(
            lambda pos: self.bookmark_menu().exec_(self.toc.viewport().mapToGlobal(pos)))
        layout.addWidget(self.toc)
        grid = W.QGridLayout()
        more = W.QPushButton("More")
        more.setToolTip("Rename, change the target, reorder, export and import")
        menu = W.QMenu(more)
        round_menu(menu)
        menu.aboutToShow.connect(lambda: self._fill_bookmark_menu(menu))
        more.setMenu(menu)
        for n, (text, icon, tip, fn) in enumerate((
                ("Add", "add", "Add a bookmark for the view on screen", self.add_bookmark),
                ("Delete", "delete", "Delete the selected bookmark and those under it", self.remove_bookmark),
                ("Auto", "auto", "Make bookmarks from the sheet numbers", self.auto_bookmarks))):
            b = W.QPushButton(tool_icon(icon, 18), text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            grid.addWidget(b, n // 2, n % 2)
        grid.addWidget(more, 1, 1)
        layout.addLayout(grid)

    def bookmark_menu(self) -> W.QMenu:
        menu = W.QMenu(self)
        round_menu(menu)
        self._fill_bookmark_menu(menu)
        return menu

    def _fill_bookmark_menu(self, menu):
        menu.clear()
        chosen = self.toc.place() is not None
        for text, fn, needs in (("Rename\tF2", self.rename_bookmark, True),
                                ("Change target…", self.retarget_bookmark, True),
                                ("Point at the view on screen", self.bookmark_here, True),
                                ("Move up", lambda: self.shift_bookmark(-1), True),
                                ("Move down", lambda: self.shift_bookmark(1), True),
                                (None, None, False),
                                ("Export bookmarks…", self.export_bookmarks, False),
                                ("Import bookmarks…", self.import_bookmarks, False)):
            if text is None:
                menu.addSeparator()
                continue
            a = menu.addAction(text, fn)
            a.setEnabled(chosen or not needs)

    def refresh_toc(self):
        keep = self.toc.place()
        self.toc.blockSignals(True)
        self.toc.clear()
        d = self.doc
        stack: list = []
        for i, node in enumerate(bookmarks.read(d) if d else []):
            item = W.QTreeWidgetItem([node["title"]])
            item.setToolTip(0, node["title"])
            item.setData(0, INDEX, i)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsEditable)
            del stack[node["level"] - 1:]
            (stack[-1] if stack else self.toc.invisibleRootItem()).addChild(item)
            stack.append(item)
            if i == keep:
                self.toc.setCurrentItem(item)
        self.toc.expandAll()
        self.toc.blockSignals(False)

    def _go_bookmark(self, i):
        if not self.cv:
            return
        nodes = bookmarks.read(self.doc)
        if i < len(nodes):
            follow(self.cv, bookmarks.target(self.doc, nodes[i]["xref"]))

    def _bookmark_change(self, fn, *args, select=None) -> bool:
        if not self._need_doc():
            return False
        try:
            result = fn(self.doc, *args)
        except ERRORS as e:
            self.statusBar().showMessage(f"Bookmarks: {e}")
            self.refresh_toc()
            return False
        self._after_change()
        self.refresh_toc()
        at = result if select is None else select
        for item in self.toc.findItems("", QtCore.Qt.MatchContains | QtCore.Qt.MatchRecursive):
            if item.data(0, INDEX) == at:
                self.toc.setCurrentItem(item)
        return True

    def add_bookmark(self):
        if not self._need_doc():
            return
        where = view_target(self.cv)
        t, ok = W.QInputDialog.getText(self, "Bookmark", "Title:")
        if ok and t.strip():
            self._bookmark_change(bookmarks.add, t, where, 1, self.toc.place())

    def remove_bookmark(self):
        i = self.toc.place()
        if i is not None:
            self._bookmark_change(bookmarks.delete, i, select=-1)

    def rename_bookmark(self):
        if self.toc.currentItem() is not None:
            self.toc.editItem(self.toc.currentItem(), 0)

    def _bookmark_renamed(self, item, _column):
        i, title = item.data(0, INDEX), item.text(0)
        # after the editor has closed: the tree is filled again
        QtCore.QTimer.singleShot(0, lambda: self._bookmark_change(bookmarks.rename, i, title, select=i))

    def retarget_bookmark(self):
        i = self.toc.place()
        if i is None or not self._need_doc():
            return
        current = bookmarks.target(self.doc, bookmarks.read(self.doc)[i]["xref"])
        where = ask_target(self, self.cv, current, "Bookmark target")
        if where:
            self._bookmark_change(bookmarks.set_target, i, where, select=i)

    def bookmark_here(self):
        i = self.toc.place()
        if i is not None and self.cv:
            if self._bookmark_change(bookmarks.set_target, i, view_target(self.cv), select=i):
                self.statusBar().showMessage("The bookmark now shows this view.")

    def shift_bookmark(self, step):
        i = self.toc.place()
        if i is not None:
            self._bookmark_change(bookmarks.shift, i, step)

    def _bookmarks_dragged(self):
        order = self.toc.order()
        if self.doc and order != [(i, n["level"]) for i, n in enumerate(bookmarks.read(self.doc))]:
            moved = self.toc.place()
            select = next((k for k, (i, _) in enumerate(order) if i == moved), -1)
            self._bookmark_change(bookmarks.arrange, order, select=select)

    def export_bookmarks(self):
        if not self._need_doc():
            return
        path, _ = W.QFileDialog.getSaveFileName(self, "Export bookmarks", "bookmarks.json", "Bookmarks (*.json)")
        if not path:
            return
        try:
            n = bookmarks.export_file(self.doc, path)
        except (OSError, *ERRORS) as e:
            return self.statusBar().showMessage(f"Cannot export the bookmarks: {e}")
        self.statusBar().showMessage(f"{n} bookmark(s) exported.")

    def _add_or_replace(self, title, question):
        """"add", "replace" or None. Nothing is asked when there is nothing to lose."""
        if not bookmarks.read(self.doc):
            return "add"
        box = W.QMessageBox(W.QMessageBox.Question, title, question, parent=self)
        add = box.addButton("Add to them", W.QMessageBox.AcceptRole)
        replace = box.addButton("Replace them", W.QMessageBox.DestructiveRole)
        box.addButton("Cancel", W.QMessageBox.RejectRole)
        box.setDefaultButton(add)
        box.exec_()
        return "add" if box.clickedButton() is add else "replace" if box.clickedButton() is replace else None

    def import_bookmarks(self):
        if not self._need_doc():
            return
        path, _ = W.QFileDialog.getOpenFileName(self, "Import bookmarks", "", "Bookmarks (*.json)")
        if not path:
            return
        how = self._add_or_replace("Import bookmarks", "This document has bookmarks already.")
        if how is None:
            return
        try:
            n = bookmarks.import_file(self.doc, path, replace=how == "replace")
        except (OSError, *ERRORS) as e:
            return W.QMessageBox.warning(self, "Import bookmarks", f"Nothing was imported: {e}")
        self._after_change()
        self.refresh_toc()
        self.statusBar().showMessage(f"{n} bookmark(s) imported.")

    def auto_bookmarks(self):
        if not self._need_doc():
            return
        had = bool(bookmarks.read(self.doc))
        how = self._add_or_replace("Automatic bookmarks", "This document has bookmarks already. Add the sheet "
                                   "bookmarks to them, or replace them?")
        if how is None:
            return
        n = self._run(self.doc.auto_bookmarks, add=had and how == "add")
        if n is not None:
            n = 0 if n is True else n
            self.refresh_toc()
            self.statusBar().showMessage(f"{n} sheet bookmark(s) created" if n else
                                         "No sheet numbers found" + (" that are not bookmarked already" if had and how == "add" else ""))
