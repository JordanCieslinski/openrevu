"""The Sets window: the sheets of several files as one list, and the way to the next and previous one."""
from __future__ import annotations

import os
import sqlite3

from PyQt5 import QtCore, QtWidgets as W

from . import sets
from .batchlink_ui import progress_box
from .filesafety import same_file
from .page_tools_ui import save_name
from .print_ui import run_print
from .project_db import Project

_Qt = QtCore.Qt
_FILTER = "OpenRevu set (*.orset)"
_ERRORS = (ValueError, OSError, RuntimeError, IndexError, KeyError, sqlite3.Error)
SORTS = {"order": "Set order", "number": "Sheet number", "title": "Title", "revision": "Revision date"}


class SetsWindow(W.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.main = window
        self.set = None
        self.cache: dict = {}
        self.rows: list = []
        self.groups: list = []
        self.setWindowTitle("Sets")
        layout = W.QVBoxLayout(self)
        top = W.QHBoxLayout()
        self.buttons = {}
        for key, text, fn in (("new", "New set…", self.new), ("open", "Open set…", self.open),
                              ("add", "Add files…", self.add_files), ("project", "Add from project…", self.add_project),
                              ("remove", "Take file out", self.remove), ("category", "File category…", self.set_category)):
            button = self.buttons[key] = W.QPushButton(text, autoDefault=False)
            button.clicked.connect(lambda _=False, f=fn: f())
            top.addWidget(button)
        top.addStretch(1)
        layout.addLayout(top)
        how = W.QHBoxLayout()
        self.filter = W.QLineEdit(placeholderText="Filter by number, title, file or revision", clearButtonEnabled=True)
        how.addWidget(self.filter, 1)
        how.addWidget(W.QLabel("Group by"))
        self.group = W.QComboBox()
        self.group.addItem("Category", "category")
        self.group.addItem("File", "file")
        how.addWidget(self.group)
        how.addWidget(W.QLabel("Sort by"))
        self.sort = W.QComboBox()
        for key, text in SORTS.items():
            self.sort.addItem(text, key)
        how.addWidget(self.sort)
        layout.addLayout(how)
        self.tree = t = W.QTreeWidget()
        t.setColumnCount(4)
        t.setHeaderLabels(["Sheet", "Title", "Revision", "File"])
        t.header().setDefaultAlignment(_Qt.AlignLeft | _Qt.AlignVCenter)
        t.header().setStretchLastSection(True)
        for column in range(3):
            t.header().setSectionResizeMode(column, W.QHeaderView.ResizeToContents)
        t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        t.setMinimumHeight(260)
        layout.addWidget(t, 1)
        self.status = W.QLabel("", wordWrap=True)
        self.status.setTextFormat(_Qt.PlainText)
        layout.addWidget(self.status)
        bottom = W.QHBoxLayout()
        for key, text, fn in (("sheet", "Open sheet", self.open_sheet), ("previous", "Previous", lambda: self.step(-1)),
                              ("next", "Next", lambda: self.step(1)), ("print", "Print set…", self.print_set),
                              ("export", "Export set as PDF…", self.export), ("refresh", "Refresh", self.refresh)):
            button = self.buttons[key] = W.QPushButton(text, autoDefault=False)
            button.clicked.connect(lambda _=False, f=fn: f())
            bottom.addWidget(button)
        bottom.addStretch(1)
        close = W.QPushButton("Close", autoDefault=False)
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        self.filter.textChanged.connect(lambda _: self.show_rows())
        self.group.currentIndexChanged.connect(lambda _: self.show_rows())
        self.sort.currentIndexChanged.connect(lambda _: self.show_rows())
        t.itemActivated.connect(lambda item, _c: self.open_sheet(item))
        t.itemSelectionChanged.connect(self._sync)
        self.resize(max(820, self.sizeHint().width()), 560)
        self._sync()

    # ---- the set file ----
    def load(self, path) -> bool:
        try:
            value = sets.read(path)
        except _ERRORS as e:
            W.QMessageBox.warning(self, "Sets", f"The set could not be opened: {e}")
            return False
        self.set = value
        self.main.prefs.set("last_set", value.path)
        self.refresh()
        return True

    def new(self):
        path, _ = W.QFileDialog.getSaveFileName(self, "New set", "", _FILTER)
        path = path and save_name(self, path, sets.EXTENSION)
        if not path:
            return
        value = sets.Set(os.path.abspath(path), os.path.splitext(os.path.basename(path))[0])
        doc = self.main.doc
        if doc and doc.path:
            try:
                value.add(doc.path)
            except ValueError as e:
                W.QMessageBox.information(self, "Sets", f"The open file was not added: {e}.")
        self._save(value)

    def open(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Open set", "", _FILTER)
        if path:
            self.load(path)

    def _save(self, value):
        try:
            sets.write(value)
        except OSError as e:
            return W.QMessageBox.warning(self, "Sets", f"The set could not be saved: {e}")
        self.set = value
        self.main.prefs.set("last_set", value.path)
        self.refresh()

    def _add(self, paths, category=""):
        left = []
        for path in paths:
            try:
                self.set.add(path, category)
            except ValueError as e:
                left.append(f"{os.path.basename(path)}: {e}")
        self._save(self.set)
        if left:
            W.QMessageBox.warning(self, "Sets", "\n".join(left[:20]))

    def add_files(self):
        paths, _ = W.QFileDialog.getOpenFileNames(self, "Add PDFs to the set", "", "PDF (*.pdf)")
        if paths:
            self._add(paths)

    def add_project(self):
        """Every file of a project catalog, all its revisions, so they stack here."""
        path, _ = W.QFileDialog.getOpenFileName(self, "Add from project", "", "OpenRevu project (*.orproj)")
        if not path:
            return
        project = None
        try:
            project = Project(path)
            found = [hit.path for hit in sorted(project.search(), key=lambda h: h.id)]
        except _ERRORS as e:
            return W.QMessageBox.warning(self, "Sets", str(e))
        finally:
            if project:
                project.close()
        self._add(list(dict.fromkeys(found)))

    def _picked(self):
        item = self.tree.currentItem()
        return item.data(0, _Qt.UserRole) if item and item.isSelected() else None

    def remove(self):
        sheet = self._picked()
        if sheet:
            self.set.remove(sheet.path)
            self._save(self.set)

    def set_category(self):
        sheet = self._picked()
        if not sheet:
            return
        entry = next(e for e in self.set.files if os.path.normcase(e.path) == os.path.normcase(sheet.path))
        text, ok = W.QInputDialog.getText(self, "File category",
                                          "Category for sheets of this file that have no discipline:",
                                          text=entry.category)
        if ok:
            entry.category = "".join(c for c in text.strip() if c.isprintable())[:60]
            self._save(self.set)

    # ---- the list ----
    def refresh(self):
        if self.set is None:
            return
        try:
            with progress_box(self, "Reading the sheets") as step:
                self.rows = sets.sheets(self.set, self.cache,
                                        lambda done, total: step("Reading the sheets…", done, total))
        except InterruptedError:
            return
        self.setWindowTitle(f"Sets: {self.set.name or os.path.basename(self.set.path)}")
        self.show_rows()

    def _item(self, sheet):
        number = sheet.number or ("" if sheet.page is None else f"page {sheet.page + 1}")
        title = sheet.title if not sheet.state else f"{sheet.state}: {sheet.title}"
        revision = " ".join(x for x in (sheet.revision, sheet.date) if x)
        item = W.QTreeWidgetItem([number, title, revision, os.path.basename(sheet.path)])
        item.setData(0, _Qt.UserRole, sheet)
        for column in range(4):
            item.setToolTip(column, sheet.path if column == 3 else item.text(column))
        if sheet.state:
            for column in range(4):
                item.setForeground(column, self.palette().brush(self.palette().Disabled, self.palette().Text))
        return item

    def show_rows(self):
        self.tree.clear()
        self.groups = sets.arrange(self.rows, group=self.group.currentData(), sort=self.sort.currentData(),
                                   text=self.filter.text())
        for name, members in self.groups:
            top = W.QTreeWidgetItem([f"{name} ({len(members)})"])
            self.tree.addTopLevelItem(top)
            top.setFirstColumnSpanned(True)
            for sheet in members:
                item = self._item(sheet)
                top.addChild(item)
                for older in sheet.older:
                    item.addChild(self._item(older))
            top.setExpanded(True)
        missing = sum(1 for r in self.rows if r.state)
        count = len(sets.flat(self.groups))
        text = "Make a new set or open one." if self.set is None else f"{count} sheet(s) from {len(self.set.files)} file(s)."
        if missing:
            text += f" {missing} file(s) are missing or cannot be read; they stay in the set."
        self.status.setText(text)
        self._sync()

    def _sync(self):
        has = self.set is not None
        for key in ("add", "project", "print", "export", "refresh", "next", "previous"):
            self.buttons[key].setEnabled(has)
        for key in ("remove", "category", "sheet"):
            self.buttons[key].setEnabled(has and self._picked() is not None)

    # ---- the sheets ----
    def show_sheet(self, sheet) -> bool:
        if sheet.page is None or not os.path.isfile(sheet.path):
            W.QMessageBox.information(self, "Sets", f"That file is not there or cannot be read:\n{sheet.path}")
            return False
        self.main.open_at(sheet.path, sheet.page)
        cv = self.main.cv
        if cv and cv.doc.path and same_file(cv.doc.path, sheet.path):
            QtCore.QTimer.singleShot(0, lambda: cv.goto_page(min(sheet.page, cv.doc.page_count - 1)))
        self.select(sheet)
        return True

    def open_sheet(self, item=None):
        sheet = item.data(0, _Qt.UserRole) if isinstance(item, W.QTreeWidgetItem) else self._picked()
        if sheet:
            self.show_sheet(sheet)

    def select(self, sheet):
        walk = W.QTreeWidgetItemIterator(self.tree)
        while walk.value():
            found = walk.value().data(0, _Qt.UserRole)
            if found is not None and found.path == sheet.path and found.page == sheet.page:
                self.tree.setCurrentItem(walk.value())
                return
            walk += 1

    def step(self, delta) -> bool:
        """The next (1) or previous (-1) sheet of the list from the one on screen, across files."""
        order = sets.flat(self.groups)
        if not order:
            return False
        doc, cv = self.main.doc, self.main.cv
        here = None
        if doc and doc.path:
            page = cv.current_page()
            for i, sheet in enumerate(order):               # also from an older revision of a sheet in the list
                if any(s.page == page and same_file(s.path, doc.path) for s in (sheet, *sheet.older)):
                    here = i
                    break
        at = (0 if delta > 0 else len(order) - 1) if here is None else here + delta
        if not 0 <= at < len(order):
            self.main.statusBar().showMessage("That is the " + ("last" if delta > 0 else "first") + " sheet of the set.")
            return False
        return self.show_sheet(order[at])

    def _current_set(self):
        order = sets.flat(self.groups)
        if not order:
            W.QMessageBox.information(self, "Sets", "There are no sheets to use.")
            return None
        unsaved = [cv.doc.path for cv in self.main.documents()
                   if cv.doc.modified and cv.doc.path and any(same_file(cv.doc.path, s.path) for s in order)]
        if unsaved:
            W.QMessageBox.information(self, "Sets", f"{os.path.basename(unsaved[0])} has changes that are not saved. "
                                                    "Save it first.")
            return None
        try:
            doc, left = sets.combined(order)
        except _ERRORS as e:
            W.QMessageBox.warning(self, "Sets", str(e))
            return None
        if left:
            W.QMessageBox.warning(self, "Sets", "Left out:\n" + "\n".join(left[:20]))
        return doc

    def print_set(self):
        doc = self._current_set()
        if doc:
            try:
                run_print(self, doc, 0, status=self.main.statusBar().showMessage)
            finally:
                doc.doc.close()

    def export(self):
        path, _ = W.QFileDialog.getSaveFileName(self, "Export the set", "", "PDF (*.pdf)")
        path = path and save_name(self, path, ".pdf")
        if not path:
            return
        if any(same_file(path, e.path) for e in self.set.files) or any(
                cv.doc.path and same_file(path, cv.doc.path) for cv in self.main.documents()):
            return W.QMessageBox.warning(self, "Sets", "Choose a file that is not part of the set or open.")
        doc = self._current_set()
        if doc:
            try:
                doc.save(path)
                self.status.setText(f"Exported {doc.page_count} sheet(s).")
            except _ERRORS as e:
                W.QMessageBox.warning(self, "Sets", str(e))
            finally:
                doc.doc.close()


def window_of(window) -> SetsWindow:
    """The one Sets window of the main window, with the last set in it."""
    found = getattr(window, "sets_window", None)
    if found is None:
        found = window.sets_window = SetsWindow(window)
        last = window.prefs.get("last_set")
        if isinstance(last, str) and os.path.isfile(last):
            found.load(last)
    return found


def open_sets(window):
    found = window_of(window)
    found.show()
    found.raise_()
    found.activateWindow()


def step(window, delta):
    found = window_of(window)
    if found.set is None:
        open_sets(window)
    else:
        found.step(delta)
