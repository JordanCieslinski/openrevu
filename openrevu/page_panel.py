"""The Thumbnails panel: a list with drag and drop and its own shortcuts, and the page commands behind its menu.

PageList is the list (the window's ThumbList inherits it); PageOpsUi runs the commands. The model is page_clip."""
from __future__ import annotations

import os

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import page_clip
from ._util import undo_step
from .filesafety import PasswordRequired
from .glass import round_menu

MIME = "application/x-openrevu-pages"
_Qt = QtCore.Qt
_IMAGES = "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)"


def _key_command(ev) -> str | None:
    """The page command of a key event, if the panel has one for it."""
    for name, key in (("cut", QtGui.QKeySequence.Cut), ("copy", QtGui.QKeySequence.Copy),
                      ("paste", QtGui.QKeySequence.Paste)):
        if ev.matches(key):
            return name
    mods = ev.modifiers() & ~_Qt.KeypadModifier
    if mods == _Qt.ControlModifier and ev.key() == _Qt.Key_D:
        return "duplicate"
    if mods == _Qt.NoModifier and ev.key() in (_Qt.Key_Delete, _Qt.Key_Backspace):
        return "delete"
    return None


class PageList(W.QListWidget):
    """A thumbnail list, one item per page. Its shortcuts act on pages only while it has the focus,
    pages can be dragged to a new position, and selection and scroll position survive a refill."""

    def __init__(self, *args, **kwargs):
        self.ops: PageOpsUi | None = None
        super().__init__(*args, **kwargs)
        self.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(W.QAbstractItemView.DragDrop)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(False)                    # Qt's does not show a position in icon mode
        self._marker = W.QFrame(self.viewport(), autoFillBackground=True)
        self._marker.setBackgroundRole(QtGui.QPalette.Highlight)
        self._marker.hide()
        self._shown = None           # which document the items belong to
        self._kept = None            # (document, rows, scroll) while the list is being refilled
        self.want: list | None = None                        # pages to select after the next refill
        self.itemSelectionChanged.connect(self._note_document)

    # ---------- selection across refills ----------
    def rows(self) -> list[int]:
        return sorted(i.row() for i in self.selectedIndexes())

    def select_rows(self, rows):
        self.flush()
        self.clearSelection()
        rows = [r for r in rows if 0 <= r < self.count()]
        if rows:
            self.setCurrentRow(rows[0], QtCore.QItemSelectionModel.NoUpdate)
        for r in rows:
            self.item(r).setSelected(True)

    def _document(self):
        return self.ops and id(self.ops.get_doc())

    def _note_document(self):
        if self._kept is None:
            self._shown = self._document()

    def clear(self):
        # QListWidget.clear drops the selection before the model says it resets, so note both here.
        if self._kept is None:
            self._kept = self._shown, self.rows(), self.verticalScrollBar().value()
            QtCore.QTimer.singleShot(0, self._restore)
        super().clear()

    def flush(self):
        """Give a just refilled list its selection back now, before a command reads it."""
        if self._kept is not None and self.count():
            self._restore()

    def _restore(self):
        if self._kept is None:
            return
        (shown, rows, scroll), self._kept = self._kept, None
        want, self.want = self.want, None
        self._shown = self._document()
        if want is None and shown != self._shown:
            return
        self.select_rows(rows if want is None else want)
        self.doItemsLayout()
        self.verticalScrollBar().setValue(scroll)
        if want:
            self.scrollToItem(self.item(min(want[0], self.count() - 1)))

    # ---------- keys ----------
    def event(self, ev):
        # Claim the keys before the window's shortcuts for markups see them.
        if ev.type() == QtCore.QEvent.ShortcutOverride and self.ops and (
                _key_command(ev) or ev.matches(QtGui.QKeySequence.SelectAll)):
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        command = self.ops and _key_command(ev)
        if command:
            ev.accept()
            if not ev.isAutoRepeat():
                self.ops.command(command)
        else:
            super().keyPressEvent(ev)

    def contextMenuEvent(self, ev):
        if self.ops and self.ops.get_doc():
            build_menu(self.ops).exec_(ev.globalPos())

    # ---------- drag and drop ----------
    def startDrag(self, _actions):
        # The base class removes the dragged items after a move. Only the document may change the list.
        rows = self.rows()
        if not (rows and self.ops):
            return
        data = QtCore.QMimeData()
        data.setData(MIME, ",".join(map(str, rows)).encode())
        drag = QtGui.QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self.item(rows[0]).icon().pixmap(64, 64))
        drag.exec_(_Qt.CopyAction)

    def _payload(self, ev):
        """("pages", rows), ("files", paths) or None."""
        data = ev.mimeData()
        if not (self.ops and self.ops.get_doc()):
            return None
        if data.hasFormat(MIME):
            if ev.source() is not self:
                return None
            return "pages", [int(v) for v in bytes(data.data(MIME)).decode().split(",")]
        paths = [u.toLocalFile() for u in data.urls()]
        if paths and all(p.lower().endswith(".pdf") for p in paths):
            return "files", paths
        return None

    def insert_position(self, pos) -> int:
        """The page number a drop at `pos` (viewport coordinates) inserts before."""
        n = self.count()
        one_column = n < 2 or self.visualItemRect(self.item(1)).top() > self.visualItemRect(self.item(0)).top()
        for i in range(n):
            r = self.visualItemRect(self.item(i))
            if one_column and pos.y() < r.center().y():
                return i
            if not one_column and (pos.y() < r.top() or pos.y() <= r.bottom() and pos.x() < r.center().x()):
                return i
        return n

    def _show_marker(self, at):
        n = self.count()
        if not n:
            return
        after = at >= n
        r = self.visualItemRect(self.item(n - 1 if after else at))
        one_column = n < 2 or self.visualItemRect(self.item(1)).top() > self.visualItemRect(self.item(0)).top()
        if one_column:
            y = r.bottom() if after else r.top()
            self._marker.setGeometry(r.left() + 4, max(0, y - 1), r.width() - 8, 3)
        else:
            x = r.right() if after else r.left()
            self._marker.setGeometry(max(0, x - 1), r.top() + 4, 3, r.height() - 8)
        self._marker.show()
        self._marker.raise_()

    def dragEnterEvent(self, ev):
        self.dragMoveEvent(ev)

    def dragMoveEvent(self, ev):
        if self._payload(ev) is None:
            self._marker.hide()
            return ev.ignore()
        super().dragMoveEvent(ev)                            # scrolls when the pointer is near an edge
        self._show_marker(self.insert_position(ev.pos()))
        ev.setDropAction(_Qt.CopyAction)
        ev.accept()

    def dragLeaveEvent(self, ev):
        self._marker.hide()
        super().dragLeaveEvent(ev)

    def dropEvent(self, ev):
        self._marker.hide()
        payload = self._payload(ev)
        if payload is None:
            return ev.ignore()
        kind, value = payload
        at = self.insert_position(ev.pos())
        ev.setDropAction(_Qt.CopyAction)                     # the source must never remove anything itself
        ev.accept()
        super().dragLeaveEvent(QtGui.QDragLeaveEvent())      # stops the automatic scrolling
        ops = self.ops
        # after the drag has ended, so that refilling the list cannot pull items from under it
        QtCore.QTimer.singleShot(0, lambda: ops.move(value, at) if kind == "pages" else ops.insert_files(value, at))


class PageOpsUi:
    """The page commands, with their dialogs.

    get_doc()      -> the current Document, or None
    run(fn, *a)    -> run a change of the page layout, then refresh the window. Returns None if it failed
                      (after showing the error).
    current_page() -> 0-based page shown in the view; used when nothing is selected
    print_pages    -> print_pages(rows), for "Print selected pages"
    status         -> status(text), for messages"""

    def __init__(self, view: PageList, get_doc, run, current_page, print_pages=None, status=None):
        self.view, self.get_doc, self.run, self.current_page = view, get_doc, run, current_page
        self.print_pages, self.status = print_pages, status or (lambda _text: None)
        view.ops = self
        view.setContextMenuPolicy(_Qt.DefaultContextMenu)

    # ---------- helpers ----------
    @property
    def doc(self):
        return self.get_doc()

    def rows(self) -> list[int]:
        self.view.flush()
        return self.view.rows() or ([self.current_page()] if self.doc else [])

    def _after(self) -> int:
        return self.rows()[-1] + 1

    def _change(self, select, fn, *args, **kwargs):
        """Run a page change and select `select` (page numbers) once the list has been refilled."""
        self.view.want = list(select)
        result = self.run(fn, *args, **kwargs)
        if result is None:
            self.view.want = None
        return result

    def _try(self, fn, *args, **kwargs):
        """For actions that do not change the document."""
        try:
            return fn(*args, **kwargs)
        except (ValueError, IndexError, RuntimeError, OSError, KeyError) as exc:
            W.QMessageBox.warning(self.view, "OpenRevu", str(exc))
            return None

    def _ask(self, title, text) -> bool:
        return W.QMessageBox.question(self.view, title, text, W.QMessageBox.Yes | W.QMessageBox.Cancel,
                                      W.QMessageBox.Yes) == W.QMessageBox.Yes

    def _allow_protected(self, protected) -> bool:
        doc = self.doc
        if not protected or doc._permissions is not None:
            return True
        return self._ask("Protected pages", "These pages come from a password-protected PDF. This document has no "
                         "password, so they will be saved without one. Continue?")

    def command(self, name):
        if self.doc and self.doc.page_count:
            getattr(self, name)()

    # ---------- clipboard ----------
    def cut(self):
        rows = self.rows()
        if self._change([min(rows[0], self.doc.page_count - len(rows) - 1)], page_clip.cut, self.doc, rows):
            self.status(f"Cut {len(rows)} page(s)")

    def copy(self):
        clip = self._try(page_clip.copy, self.doc, self.rows())
        if clip:
            self.status(f"Copied {clip.count} page(s)")

    def paste(self):
        clip = page_clip.clipboard
        if clip is None:
            return self.status("No pages have been copied.")
        if self._allow_protected(clip.protected):
            at = self._after()
            self._change(range(at, at + clip.count), page_clip.paste, self.doc, at, clip)

    def duplicate(self):
        rows = self.rows()
        self._change(range(rows[-1] + 1, rows[-1] + 1 + len(rows)), page_clip.duplicate, self.doc, rows)

    # ---------- remove, extract, replace ----------
    def delete(self):
        rows, doc = self.rows(), self.doc
        marks = self._try(page_clip.markup_count, doc, rows) or 0
        if marks and len(rows) < doc.page_count and not self._ask(
                "Delete pages", f"Delete {len(rows)} page(s)? They carry {marks} markup(s).\n\nYou can undo this."):
            return
        # page_clip.delete returns nothing, which `run` reports as success
        self._change([min(rows[0], doc.page_count - len(rows) - 1)], page_clip.delete, doc, rows)

    def _extract_options(self, count):
        """(remove them from this document, one file per page), or None if cancelled."""
        box = W.QDialog(self.view.window())
        box.setWindowTitle("Extract pages")
        form = W.QVBoxLayout(box)
        form.addWidget(W.QLabel(f"Extract {count} page(s) to a new PDF."))
        remove = W.QCheckBox("Remove them from this document afterwards")
        each = W.QCheckBox("One file per page")
        each.setEnabled(count > 1)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        for widget in (remove, each, buttons):
            form.addWidget(widget)
        if box.exec_() != W.QDialog.Accepted:
            return None
        return remove.isChecked(), each.isChecked()

    def extract(self):
        rows, doc = self.rows(), self.doc
        options = self._extract_options(len(rows))
        if options is None:
            return
        remove, each = options
        stem = os.path.splitext(doc.path or doc.suggested_path or "pages.pdf")[0]
        path, _ = W.QFileDialog.getSaveFileName(self.view, "Extract pages to", stem + "_pages.pdf", "PDF (*.pdf)")
        if not path:
            return
        kw = dict(delete_after=remove, one_per_page=each)
        if remove:
            paths = self._change([min(rows[0], doc.page_count - len(rows) - 1)], page_clip.extract, doc, rows, path, **kw)
        else:
            paths = self._try(page_clip.extract, doc, rows, path, **kw)
        if paths:
            self.status(f"Extracted {len(rows)} page(s) to {len(paths)} file(s)")

    def _source_pdf(self, path):
        """The password of `path` ("" if none), or None if it cannot be used."""
        password = ""
        while True:
            try:
                with fitz.open(path) as pdf:
                    if pdf.needs_pass and not pdf.authenticate(password):
                        raise PasswordRequired("password required or incorrect")
                break
            except PasswordRequired:
                password, ok = W.QInputDialog.getText(self.view, "Password", f"Password of {os.path.basename(path)}:",
                                                      W.QLineEdit.Password)
                if not ok:
                    return None
            except (ValueError, RuntimeError, OSError) as exc:
                W.QMessageBox.warning(self.view, "OpenRevu", str(exc))
                return None
        protected = self._try(page_clip.is_protected, path, password)
        return password if protected is not None and self._allow_protected(protected) else None

    def replace(self):
        rows = self.rows()
        path, _ = W.QFileDialog.getOpenFileName(self.view, "Replace pages with", "", "PDF (*.pdf)")
        if not path:
            return
        password = self._source_pdf(path)
        if password is None:
            return
        question = "Keep the markups of the replaced pages?"
        with fitz.open(path) as pdf:
            if password:
                pdf.authenticate(password)
            if len(pdf) < len(rows):
                question += (f"\n\nThe new file has only {len(pdf)} page(s): the markups of the other "
                             f"{len(rows) - len(pdf)} selected page(s) are removed either way.")
        keep = W.QMessageBox.question(self.view, "Replace pages", question,
                                      W.QMessageBox.Yes | W.QMessageBox.No | W.QMessageBox.Cancel, W.QMessageBox.Yes)
        if keep != W.QMessageBox.Cancel:
            self._change([rows[0]], page_clip.replace, self.doc, rows, path, password or None,
                         keep_markups=keep == W.QMessageBox.Yes)

    # ---------- insert ----------
    def insert_blank(self):
        at, doc = self._after(), self.doc
        size = doc.doc[at - 1].rect                          # the size of the sheet before it
        self._change([at], page_clip.insert_blank, doc, at, size.width, size.height)

    def insert_files(self, paths, at):
        for path in paths:
            password = self._source_pdf(path)
            if password is None:
                return
            before = self.doc.page_count
            if self._change([at], page_clip.insert_file, self.doc, path, at, password or None) is None:
                return
            at += self.doc.page_count - before

    def insert_pdf(self):
        path, _ = W.QFileDialog.getOpenFileName(self.view, "Insert pages from", "", "PDF (*.pdf)")
        if path:
            self.insert_files([path], self._after())

    def insert_image(self):
        path, _ = W.QFileDialog.getOpenFileName(self.view, "Insert image", "", _IMAGES)
        if path:
            at = self._after()
            self._change([at], page_clip.insert_image, self.doc, path, at)

    # ---------- arrange ----------
    def rotate(self, degrees):
        rows = self.rows()
        self._change(rows, self.doc.rotate_pages, rows, degrees)

    def move(self, rows, at):
        start = at - sum(r < at for r in rows)
        self._change(range(start, start + len(rows)), page_clip.move, self.doc, rows, at)

    def move_to(self):
        rows, n = self.rows(), self.doc.page_count
        last = n - len(rows) + 1
        position, ok = W.QInputDialog.getInt(self.view, "Move pages", f"Move {len(rows)} page(s) to position:",
                                             min(rows[0] + 1, last), 1, last)
        if ok:
            others = [i for i in range(n) if i not in rows]
            at = others[position - 1] if position - 1 < len(others) else n
            self.move(rows, at)

    def _crop_margins(self):
        """(left, top, right, bottom) in inches, or None if cancelled."""
        box = W.QDialog(self.view.window())
        box.setWindowTitle("Crop pages")
        form = W.QFormLayout(box)
        spins = []
        for name in ("Left", "Top", "Right", "Bottom"):
            spins.append(W.QDoubleSpinBox(maximum=200, decimals=3, singleStep=0.25, suffix=" in"))
            form.addRow(f"Trim {name.lower()}", spins[-1])
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        form.addRow(buttons)
        return [s.value() for s in spins] if box.exec_() == W.QDialog.Accepted else None

    def crop(self):
        rows, doc = self.rows(), self.doc
        margins = self._crop_margins()
        if not margins or not any(margins):
            return
        left, top, right, bottom = (m * 72 for m in margins)

        def crop_all():
            with undo_step(doc):
                for p in rows:
                    r = doc.doc[p].rect
                    if left + right >= r.width - 1 or top + bottom >= r.height - 1:
                        raise ValueError(f"the margins leave nothing of page {p + 1}")
                    doc.crop_page(p, fitz.Rect(left, top, r.width - right, r.height - bottom))

        self._change(rows, crop_all)

    def label(self):
        rows, doc = self.rows(), self.doc
        hint = "Label:" if len(rows) == 1 else "First label (the following pages count up):"
        text, ok = W.QInputDialog.getText(self.view, "Page label", hint, text=doc.page_label(rows[0]) or str(rows[0] + 1))
        if ok:
            self._change(rows, page_clip.set_labels, doc, rows, text)

    # ---------- output ----------
    def export_images(self):
        rows, doc = self.rows(), self.doc
        if len(rows) == 1:
            path, _ = W.QFileDialog.getSaveFileName(self.view, "Export page as image", f"page_{rows[0] + 1:03d}.png",
                                                    "PNG (*.png)")
            targets = [path] if path else []
        else:
            folder = W.QFileDialog.getExistingDirectory(self.view, "Export images to")
            targets = [os.path.join(folder, f"page_{p + 1:03d}.png") for p in rows] if folder else []
            if any(os.path.exists(t) for t in targets) and not self._ask("Export images",
                                                                        "Replace the images already in this folder?"):
                return
        for page, path in zip(rows, targets):
            if self._try(doc.export_png, page, path, 200) is None:
                return
        if targets:
            self.status(f"Exported {len(targets)} image(s)")

    def select(self, start, step):
        self.view.select_rows(range(start, self.view.count(), step))


def build_menu(ops: PageOpsUi) -> W.QMenu:
    """The menu for the selected pages."""
    menu = W.QMenu(ops.view)
    rows, doc = ops.rows(), ops.doc

    def add(parent, text, fn, keys=None, enabled=True):
        action = parent.addAction(text + (f"\t{QtGui.QKeySequence(keys).toString(QtGui.QKeySequence.NativeText)}"
                                          if keys else ""))
        action.setEnabled(enabled)
        action.triggered.connect(lambda _checked=False: fn())
        return action

    some = bool(rows)
    spare = some and len(rows) < doc.page_count              # a document keeps at least one page
    add(menu, "Cut", ops.cut, "Ctrl+X", spare)
    add(menu, "Copy", ops.copy, "Ctrl+C", some)
    add(menu, "Paste after", ops.paste, "Ctrl+V", page_clip.clipboard is not None)
    add(menu, "Duplicate", ops.duplicate, "Ctrl+D", some)
    menu.addSeparator()
    add(menu, "Delete", ops.delete, "Del", spare)
    add(menu, "Extract…", ops.extract, enabled=some)
    add(menu, "Replace…", ops.replace, enabled=some)
    insert = menu.addMenu("Insert")
    add(insert, "Blank page", ops.insert_blank)
    add(insert, "Pages from PDF…", ops.insert_pdf)
    add(insert, "Image…", ops.insert_image)
    menu.addSeparator()
    rotate = menu.addMenu("Rotate")
    for text, degrees in (("Left", -90), ("Right", 90), ("180°", 180)):
        add(rotate, text, lambda d=degrees: ops.rotate(d))
    add(menu, "Crop…", ops.crop, enabled=some)
    add(menu, "Move to…", ops.move_to, enabled=spare)
    add(menu, "Page label…", ops.label, enabled=some)
    menu.addSeparator()
    add(menu, "Export as image…", ops.export_images, enabled=some)
    add(menu, "Print selected pages…", lambda: ops.print_pages(rows), enabled=some and ops.print_pages is not None)
    select = menu.addMenu("Select")
    add(select, "All pages", lambda: ops.select(0, 1), "Ctrl+A")
    add(select, "Odd pages", lambda: ops.select(0, 2))
    add(select, "Even pages", lambda: ops.select(1, 2))
    round_menu(menu)
    return menu
