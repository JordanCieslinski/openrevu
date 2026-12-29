"""Windows and menu actions for document features: protection, attachments, page stamps, repair, history,
pictures, image export and flags."""
from __future__ import annotations

import html
import os
import weakref

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import attachments, flags, history, image_export, pagemarks, pictures, protect
from .filesafety import PasswordRequired
from ._util import undo_step
from .gui_ops import ERRORS, plain
from .page_tools_ui import PageChoice, _ask, _buttons, _Dialog, _note


def _password_field():
    edit = W.QLineEdit()
    edit.setEchoMode(W.QLineEdit.Password)
    edit.setMinimumWidth(220)
    return edit


def _warn(parent, text, title="OpenRevu"):
    W.QMessageBox.warning(parent, title, plain(str(text)))


# ---------- protection ----------
class SecurityDialog(_Dialog):
    def __init__(self, parent, doc):
        super().__init__(parent)
        self.setWindowTitle("Security and passwords")
        self.doc, self.action = doc, None
        form = W.QFormLayout(self)
        form.addRow(_note(protect.describe(doc)))
        self.current = _password_field()
        if protect.is_protected(doc) and not doc._owner_pw:
            form.addRow("Current owner password", self.current)
        self.user, self.user2, self.owner, self.owner2 = (_password_field() for _ in range(4))
        form.addRow("Password to open (optional)", self.user)
        form.addRow("Repeat it", self.user2)
        form.addRow("Owner password", self.owner)
        form.addRow("Repeat it", self.owner2)
        form.addRow(W.QLabel("Without the owner password, people may:"))
        box = W.QWidget()
        grid = W.QGridLayout(box)
        grid.setContentsMargins(16, 0, 0, 0)
        self.checks = {}
        can = protect.allowed(doc)
        for i, (key, (label, _)) in enumerate(protect.ACTIONS.items()):
            check = self.checks[key] = W.QCheckBox(label)
            check.setChecked(key in can)
            grid.addWidget(check, i, 0)
        form.addRow(box)
        form.addRow(_note("The file is encrypted with AES-256 and saved. This cannot be undone, and the undo history "
                          "is cleared. Other PDF programs apply these limits; some tools ignore them, and OpenRevu "
                          "does not enforce them while you work."))
        form.setSizeConstraint(W.QLayout.SetMinimumSize)
        bb = W.QDialogButtonBox()
        self.save_button = bb.addButton("Save protected…", W.QDialogButtonBox.AcceptRole)
        self.remove_button = bb.addButton("Remove protection…", W.QDialogButtonBox.ActionRole)
        self.remove_button.setEnabled(protect.is_protected(doc))
        bb.addButton(W.QDialogButtonBox.Cancel)
        self.save_button.clicked.connect(lambda: self._finish("protect"))
        self.remove_button.clicked.connect(lambda: self._finish("remove"))
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.checks["print"].toggled.connect(self._sync)
        self.checks["annotate"].toggled.connect(self._sync)
        self._sync()

    def _sync(self):
        self.checks["print_hq"].setEnabled(self.checks["print"].isChecked())
        self.checks["form"].setEnabled(not self.checks["annotate"].isChecked())
        if self.checks["annotate"].isChecked():
            self.checks["form"].setChecked(True)

    def allowed(self):
        return {k for k, c in self.checks.items() if c.isChecked()}

    def check(self):
        """Raises when the fields cannot be used for self.action."""
        if self.action == "remove":
            return protect._check_owner(self.doc, self.current.text())
        if self.user.text() != self.user2.text() or self.owner.text() != self.owner2.text():
            raise ValueError("The two entries of a password differ.")
        protect.check(self.doc, self.user.text(), self.owner.text(), self.current.text())

    def _finish(self, action):
        self.action = action
        try:
            self.check()
        except ERRORS as e:
            return _warn(self, e)
        self.accept()


def security(window):
    if not window._need_doc():
        return
    doc = window.doc
    dlg = SecurityDialog(window, doc)
    try:
        if dlg.exec_() != W.QDialog.Accepted:
            return
        current, user, owner, actions = dlg.current.text(), dlg.user.text(), dlg.owner.text(), dlg.allowed()
        action = dlg.action
    finally:
        dlg.deleteLater()
    path, _ = W.QFileDialog.getSaveFileName(window, "Save", doc.path or doc.suggested_path or "", "PDF (*.pdf)")
    if not path:
        return
    if action == "remove":
        def write(p, force=False):
            protect.unprotect(doc, p, current, force=force)
    else:
        def write(p, force=False):
            protect.protect(doc, p, user, owner, actions, current, force=force)
    window._deselect(doc)
    if window._save(doc, path=path, write=write):
        window.cv.reload()
        window._after_change()
        window.statusBar().showMessage("Saved without protection." if action == "remove" else "Saved with protection.")


# ---------- attachments ----------
def _plain_tip(text) -> str:
    """A tooltip that shows untrusted text as text, not as markup."""
    return "<qt>" + html.escape(" ".join(str(text).split())) + "</qt>" if text else ""


def _size_text(n):
    if n is None:
        return "?"
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.1f} KB" if n >= 1024 else f"{n} bytes"


class AttachmentsDialog(W.QDialog):
    """Stays open beside the drawing and follows the current document."""

    def __init__(self, window):
        super().__init__(window)
        self.window_, self.items = window, []
        self.setWindowTitle("Attachments")
        layout = W.QVBoxLayout(self)
        note = W.QLabel("Files stored inside this PDF. Open only files you trust.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = W.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Size", "Where", "Description"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(W.QHeaderView.ResizeToContents)
        head.setStretchLastSection(True)
        layout.addWidget(self.table)
        row = W.QHBoxLayout()
        self.buttons = {}
        for key, text, fn in (("add", "Add file…", self.add), ("save", "Save as…", self.save_as),
                              ("open", "Save and open…", self.save_and_open), ("delete", "Delete", self.delete),
                              ("show", "Show on page", self.show_on_page)):
            b = self.buttons[key] = W.QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        row.addStretch(1)
        layout.addLayout(row)
        self.table.itemSelectionChanged.connect(self._sync)
        self.resize(720, 340)
        self.refresh()

    @property
    def doc(self):
        return self.window_.doc

    def refresh(self):
        at = self.table.currentRow()
        try:
            self.items = attachments.items(self.doc) if self.doc else []
        except (*ERRORS, AssertionError) as e:
            self.items = []
            self.window_.statusBar().showMessage(f"The attachments cannot be read: {e}")
        self.table.setRowCount(len(self.items))
        for row, it in enumerate(self.items):
            where = "Document" if it.page is None else f"Page {it.page + 1}"
            for col, text in enumerate((it.name, _size_text(it.size), where, it.note)):
                cell = W.QTableWidgetItem(" ".join(text.split()) if col != 1 else text)
                cell.setToolTip(_plain_tip(text))
                self.table.setItem(row, col, cell)
        if self.items:
            self.table.selectRow(max(0, min(at, len(self.items) - 1)))
        self._sync()

    def current(self):
        rows = self.table.selectionModel().selectedRows()
        return self.items[rows[0].row()] if rows else None

    def _sync(self):
        it = self.current()
        self.buttons["add"].setEnabled(bool(self.doc))
        for key in ("save", "open", "delete"):
            self.buttons[key].setEnabled(it is not None)
        self.buttons["show"].setEnabled(it is not None and it.page is not None)

    def _changed(self):
        self.window_.cv.invalidate()
        self.window_._after_change()
        self.refresh()

    def add(self):
        if not self.window_._need_doc():
            return
        doc = self.doc
        paths, _ = W.QFileDialog.getOpenFileNames(self, "Attach files", "", "All files (*)")
        if not paths or self.doc is not doc:
            return
        try:
            with undo_step(doc, label="Attach files"):
                for p in paths:
                    attachments.add(doc, p)
        except ERRORS as e:
            _warn(self, e)
        self._changed()

    def save_as(self):
        """Ask where, and write the file there. Returns the path, or None."""
        it, doc = self.current(), self.doc
        if it is None:
            return None
        name = attachments.safe_name(it.name)
        path, _ = W.QFileDialog.getSaveFileName(self, "Save attachment", name, "All files (*)")
        if not path:
            return None
        if attachments.is_program(name) or attachments.is_program(os.path.basename(path)):
            answer = W.QMessageBox.warning(
                self, "Program file", plain(f"{os.path.basename(path)} is a type that can run programs. It may harm this "
                                            "computer. Save it only if you trust who sent this PDF."),
                W.QMessageBox.Save | W.QMessageBox.Cancel, W.QMessageBox.Cancel)
            if answer != W.QMessageBox.Save:
                return None
        try:
            path = attachments.save_out(doc, it, path)
        except ERRORS as e:
            _warn(self, e)
            return None
        self.window_.statusBar().showMessage(f"Saved {os.path.basename(path)}.")
        return path

    def save_and_open(self):
        it = self.current()
        if it is None:
            return
        if attachments.is_program(it.name):
            return _warn(self, "OpenRevu does not open program files. Use Save as if you need the file.")
        path = self.save_as()
        if path and not attachments.is_program(os.path.basename(path)):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))

    def delete(self):
        it = self.current()
        if it is None or not self.window_._need_doc():
            return
        self.window_._deselect(self.doc)
        try:
            attachments.delete(self.doc, it)
        except ERRORS as e:
            _warn(self, e)
        self._changed()

    def show_on_page(self):
        it = self.current()
        if it is not None and it.page is not None and self.window_.cv:
            self.window_.cv.goto_page(it.page)


def show_attachments(window):
    if not window._need_doc():
        return
    dlg = getattr(window, "attachments_dialog", None)
    if dlg is None:
        dlg = window.attachments_dialog = AttachmentsDialog(window)
    dlg.refresh()
    dlg.show()
    dlg.raise_()


# ---------- history ----------
class HistoryDialog(W.QDialog):
    """The steps of the current document. A click goes to the state right after that step."""

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle("Undo history")
        layout = W.QVBoxLayout(self)
        note = W.QLabel("Click a step to go back or forward to it. Greyed steps have been undone.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.list = W.QListWidget()
        for signal in (self.list.itemClicked, self.list.itemActivated):     # later: _go rebuilds the list
            signal.connect(lambda item: QtCore.QTimer.singleShot(0, lambda row=self.list.row(item): self._go(row)))
        layout.addWidget(self.list)
        self.resize(340, 420)
        self._seen = None
        self.refresh()

    def refresh(self):
        d = self.window_.doc
        seen = d and (id(d), d.revision, d.generation, len(d._undo), len(d._redo))
        if seen == self._seen and self.list.count():
            return
        self._seen = seen
        self.list.clear()
        if not d:
            return
        done, undone = history.steps(d)
        self.list.addItem("Oldest state kept")
        self.list.addItems(done + undone)
        grey = self.palette().brush(QtGui.QPalette.Disabled, QtGui.QPalette.Text)
        for i in range(len(done) + 1, self.list.count()):
            self.list.item(i).setForeground(grey)
        self.list.setCurrentRow(len(done))
        self.list.scrollToItem(self.list.currentItem())

    def _go(self, row):
        window = self.window_
        if not window._need_doc():
            return
        delta = row - len(window.doc._undo)
        if delta:
            try:
                window.doc.jump(delta)
            except ERRORS as e:
                return _warn(self, e)
            window._reload_history()
        self.refresh()


def show_history(window):
    if not window._need_doc():
        return
    dlg = getattr(window, "history_dialog", None)
    if dlg is None:
        dlg = window.history_dialog = HistoryDialog(window)
    dlg.refresh()
    dlg.show()
    dlg.raise_()


def refresh_windows(window):
    """Called after each change and when another document comes to the front."""
    for name in ("history_dialog", "attachments_dialog"):
        dlg = getattr(window, name, None)
        if dlg is not None and dlg.isVisible():
            dlg.refresh()


# ---------- save all ----------
def save_all(window) -> bool:
    """Save every changed document. Stops if one is cancelled or fails."""
    saved = 0
    for cv in window.documents():
        d = cv.doc
        if not all(window.commit_form(v) for v in window.canvases_for(d)):
            return False
        if not d.modified:
            continue
        window._deselect(d)
        if d.path is None:                              # show which one asks for a name
            window.pane_of(cv).setCurrentWidget(cv)
        ok = window._save(d)
        for v in window.canvases_for(d):
            v.reload()
        if not ok:
            window._after_change()
            window.statusBar().showMessage(f"Save All stopped. {saved} saved.")
            return False
        saved += 1
    window._after_change()
    window.statusBar().showMessage(f"Saved {saved} document(s)." if saved else "Nothing needed saving.")
    return True


# ---------- headers, footers, watermarks, Bates numbers ----------
def _summary(entry):
    params = next(iter(entry["pages"].values()))[0]
    if entry["kind"] == "header_footer":
        return "  ".join(t for t in params["header"] + params["footer"] if t)
    if entry["kind"] == "watermark":
        return params["text"]
    if entry["kind"] == "watermark_image":
        return f"{params['scale']:.0%} of the page width"
    low = min(v[0]["number"] for v in entry["pages"].values())
    return f"{params['prefix']}{low:0{int(params['digits'])}d} onwards"


def _pages_text(pages):
    runs = []
    for p in sorted(pages):
        if runs and runs[-1][1] == p - 1:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    return ", ".join(str(a + 1) if a == b else f"{a + 1}-{b + 1}" for a, b in runs)


class PageStampsDialog(_Dialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_, self.entries = window, []
        self.setWindowTitle("Edit headers, watermarks and Bates numbers")
        layout = W.QVBoxLayout(self)
        layout.addWidget(_note("These were added with OpenRevu and can be changed or taken off. Text already part of "
                               "the drawing, or added by other programs, is not listed."))
        self.table = W.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Type", "Pages", "Content"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setMinimumSize(620, 220)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(W.QHeaderView.ResizeToContents)
        head.setStretchLastSection(True)
        layout.addWidget(self.table)
        row = W.QHBoxLayout()
        self.edit_button, self.remove_button = W.QPushButton("Edit…"), W.QPushButton("Remove")
        self.picture_button, close = W.QPushButton("Change picture…"), W.QPushButton("Close")
        for b, fn in ((self.edit_button, self.edit), (self.picture_button, self.change_picture),
                      (self.remove_button, self.remove), (close, self.accept)):
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, f=fn: f())
        for b in (self.edit_button, self.picture_button, self.remove_button):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)
        self.table.itemSelectionChanged.connect(self._sync)
        self.refresh()

    def refresh(self):
        at = self.table.currentRow()
        self.entries = pagemarks.found(self.window_.doc)
        self.table.setRowCount(len(self.entries))
        for row, e in enumerate(self.entries):
            for col, text in enumerate((pagemarks.KINDS[e["kind"]], _pages_text(e["pages"]),
                                        " ".join(_summary(e).split()))):
                self.table.setItem(row, col, W.QTableWidgetItem(text))
        if self.entries:
            self.table.selectRow(max(0, min(at, len(self.entries) - 1)))
        self._sync()

    def current(self):
        rows = self.table.selectionModel().selectedRows()
        return self.entries[rows[0].row()] if rows else None

    def _sync(self):
        e = self.current()
        self.edit_button.setEnabled(e is not None)
        self.remove_button.setEnabled(e is not None)
        self.picture_button.setVisible(e is not None and e["kind"] == "watermark_image")

    def _apply(self, fn, *a, **kw):
        if self.window_._run(fn, self.window_.doc, *a, **kw) is not None:
            self.window_.refresh_thumbs()
        self.refresh()

    def remove(self):
        e = self.current()
        if e:
            self._apply(pagemarks.remove, e["group"])

    def change_picture(self):
        e = self.current()
        if not e:
            return
        path, _ = W.QFileDialog.getOpenFileName(self, "Watermark image", "", "Images (*.png *.jpg *.jpeg)")
        if path:
            self._apply(pagemarks.edit, e["group"], image_path=path)

    def edit(self):
        e = self.current()
        if not e:
            return
        p = next(iter(e["pages"].values()))[0]
        ask = self.window_._form_dialog
        try:
            if e["kind"] == "header_footer":
                names = [f"{a} {b}" for a in ("Header", "Footer") for b in ("left", "centre", "right")]
                v = ask("Header / footer — tokens {page} {pages} {date}", list(zip(names, p["header"] + p["footer"])))
                changes = v and {"header": [v[n] for n in names[:3]], "footer": [v[n] for n in names[3:]]}
            elif e["kind"] == "watermark":
                v = ask("Watermark", [("Text", p["text"])])
                changes = v and {"text": v["Text"]}
            elif e["kind"] == "watermark_image":
                v = ask("Image watermark", [("Width, % of the page", f"{p['scale'] * 100:g}")])
                changes = v and {"scale": float(v["Width, % of the page"]) / 100}
            else:
                low = min(q[0]["number"] for q in e["pages"].values())
                v = ask("Bates numbering", [("Prefix", p["prefix"]), ("Start", str(low)), ("Digits", str(p["digits"]))])
                changes = v and {"prefix": v["Prefix"], "number": int(v["Start"]), "digits": int(v["Digits"])}
        except ValueError:
            return _warn(self, "Enter a number.")
        if changes:
            self._apply(pagemarks.edit, e["group"], **changes)


def edit_page_stamps(window):
    if not window._need_doc():
        return
    if not pagemarks.found(window.doc):
        return window.statusBar().showMessage("There is no header, footer, watermark or Bates number added by OpenRevu.")
    dlg = PageStampsDialog(window)
    try:
        dlg.exec_()
    finally:
        dlg.deleteLater()


# ---------- repair ----------
class ReportDialog(W.QDialog):
    def __init__(self, parent, title, text, accept_text=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = W.QVBoxLayout(self)
        box = W.QPlainTextEdit(text)
        box.setReadOnly(True)
        box.setLineWrapMode(W.QPlainTextEdit.WidgetWidth)
        layout.addWidget(box)
        bb = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        if accept_text:
            bb.addButton(accept_text, W.QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        layout.addWidget(bb)
        self.resize(620, 420)


def repair_pdf(window, path=None):
    """Ask for a damaged file and a new name, rebuild, report, and offer to open the result."""
    from . import repair
    if not path:
        path, _ = W.QFileDialog.getOpenFileName(window, "Damaged PDF to repair", "", "PDF (*.pdf);;All files (*)")
    if not path:
        return None
    stem = os.path.splitext(path)[0]
    output, _ = W.QFileDialog.getSaveFileName(window, "Save the repaired copy as", stem + "-repaired.pdf", "PDF (*.pdf)")
    if not output:
        return None
    password = None
    while True:
        W.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            report, error = repair.repair(path, output, password), None
        except PasswordRequired:
            report, error = None, "password"
        except (*ERRORS, AssertionError, MemoryError) as e:
            report, error = None, str(e) or "The file could not be repaired."
        finally:
            W.QApplication.restoreOverrideCursor()
        if error != "password":
            break
        password, ok = W.QInputDialog.getText(window, "Password", f"Password for {os.path.basename(path)}:",
                                              W.QLineEdit.Password)
        if not ok:
            return None
    if report is None:
        _warn(window, error, "Repair failed")
        return None
    dlg = ReportDialog(window, "Repair report", report.text(), "Open repaired file")
    try:
        if dlg.exec_() == W.QDialog.Accepted:
            window.open(output, password)
    finally:
        dlg.deleteLater()
    return report


def open_failed(window, path, error):
    if not os.path.isfile(path) or isinstance(error, OSError):
        return W.QMessageBox.critical(window, "Open failed", plain(str(error)))
    box = W.QMessageBox(W.QMessageBox.Critical, "Open failed", plain(str(error)), W.QMessageBox.Close, window)
    box.setInformativeText("OpenRevu can try to rebuild the file as a new copy. The original is not changed.")
    repair_button = box.addButton("Repair…", W.QMessageBox.AcceptRole)
    box.exec_()
    if box.clickedButton() is repair_button:
        repair_pdf(window, path)


# ---------- pictures ----------
def has_picture() -> bool:
    mime = W.QApplication.clipboard().mimeData()
    return mime is not None and mime.hasImage()


def watch_clipboard(window):
    window._picture_newer = False
    ref = weakref.ref(window)               # the clipboard outlives the window

    def changed():
        if ref() is not None:
            ref()._picture_newer = True

    W.QApplication.clipboard().dataChanged.connect(changed)


def _png(image):
    """(PNG bytes, width and height in points) of a QImage."""
    if image.isNull():
        raise ValueError("there is no picture on the clipboard")
    if image.width() * image.height() > pictures.MAX_PIXELS:
        raise ValueError(f"the picture has more than {pictures.MAX_PIXELS // 1_000_000} million pixels")
    dpi = min(600, max(72, image.dotsPerMeterX() * 0.0254))
    data = QtCore.QByteArray()
    buffer = QtCore.QBuffer(data)
    buffer.open(QtCore.QIODevice.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("the picture on the clipboard cannot be read")
    return bytes(data), image.width() * 72 / dpi, image.height() * 72 / dpi


def paste_picture(window, pno=None, pt=None) -> bool:
    """Paste the system clipboard's picture if it was copied after the last markup. True if that was tried."""
    if not has_picture() or (window.clipboard and not window._picture_newer):
        return False
    if not window._need_doc():
        return True
    doc, cv = window.doc, window.cv
    pno = cv.current_page() if pno is None else pno
    try:
        data, width, height = _png(W.QApplication.clipboard().image())
    except ValueError as e:
        _warn(window, e)
        return True
    rect = pictures.fit(doc.doc[pno].rect, width, height, pt)
    window._run(pictures.add, doc, pno, data, rect, msg="Picture pasted")
    return True


def _on_markup(window, markup, fn, *a):
    """Run a picture change and keep the markup selected."""
    cv = window.cv
    key = (markup.page_no, markup.xref)
    cv.select(None)

    def change():
        fn(next(m for m in window.doc.markups(page_no=key[0]) if m.xref == key[1]), *a)

    window._run(change)


def crop_picture(window, markup):
    dlg = _Dialog(window)
    dlg.setWindowTitle("Crop picture")
    form = W.QFormLayout(dlg)
    spins = []
    for side in ("Left", "Top", "Right", "Bottom"):
        spin = W.QDoubleSpinBox(minimum=0, maximum=99, decimals=1, suffix=" %")
        form.addRow(f"{side}, cut off", spin)
        spins.append(spin)
    form.addRow(_note("The cut-off parts stay inside the file and can be restored. If they must not be in the "
                      "file, paste a snapshot of the part you want instead."))
    bb = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    form.setSizeConstraint(W.QLayout.SetMinimumSize)
    form.addRow(bb)
    try:
        if dlg.exec_() == W.QDialog.Accepted:
            if any(s.value() for s in spins):
                _on_markup(window, markup, pictures.crop, *(s.value() / 100 for s in spins))
    finally:
        dlg.deleteLater()


def replace_picture(window, markup):
    path, _ = W.QFileDialog.getOpenFileName(window, "Replace picture", "",
                                            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)")
    if not path:
        return
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return _warn(window, e)
    _on_markup(window, markup, pictures.replace, data)


def context_actions(window, menu, markup):
    if markup.kind == "FileAttachment":
        menu.addAction("Attachments…").triggered.connect(lambda _=False: show_attachments(window))
    if len(window.units() or [markup]) != 1 or not pictures.is_picture(markup):
        return
    a = menu.addAction("Crop picture…")
    a.triggered.connect(lambda _=False: crop_picture(window, markup))
    b = menu.addAction("Restore whole picture")
    b.setEnabled(pictures.is_cropped(markup))
    b.triggered.connect(lambda _=False: _on_markup(window, markup, pictures.restore))
    c = menu.addAction("Replace picture…")
    c.triggered.connect(lambda _=False: replace_picture(window, markup))


# ---------- pages as pictures ----------
class ExportImagesDialog(_Dialog):
    def __init__(self, parent, doc, current):
        super().__init__(parent)
        self.setWindowTitle("Export pages as images")
        self.doc = doc
        form = W.QFormLayout(self)
        self.kind = W.QComboBox()
        for key, label in image_export.FORMATS.items():
            self.kind.addItem(label.split(" (")[0], key)
        form.addRow("Format", self.kind)
        self.scope = PageChoice(doc.page_count, current)
        self.scope.one.setChecked(True)
        form.addRow("Pages", self.scope)
        self.dpi = W.QSpinBox(minimum=image_export.MIN_DPI, maximum=image_export.MAX_DPI, value=150, suffix=" dpi")
        form.addRow("Resolution", self.dpi)
        self.note = _note("")
        self.note.setMinimumHeight(self.note.fontMetrics().lineSpacing() * 4)
        form.addRow(self.note)
        _buttons(self, form, "Export…")
        self.ok = self.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.Ok)
        self.scope.changed.connect(self._sync)
        self.scope.text.textChanged.connect(self._sync)
        self.dpi.valueChanged.connect(self._sync)
        self._sync()

    def pages(self):
        chosen = self.scope.pages()
        return list(range(self.doc.page_count)) if chosen is None else chosen

    def _sync(self, *_):
        try:
            pages, dpi = self.pages(), self.dpi.value()
            image_export.check(self.doc, pages, dpi)
            w, h = max((image_export.pixels(self.doc.doc[p].rect, dpi) for p in pages), key=lambda s: s[0] * s[1])
            text = f"{len(pages)} file(s). Largest page: {w} x {h} pixels."
            if len(pages) > 1:
                text += " The page number is added to each file name."
            self.ok.setEnabled(True)
        except (ValueError, IndexError) as e:
            text = str(e)
            self.ok.setEnabled(False)
        self.note.setText(text)

    def options(self):
        return dict(pages=self.pages(), dpi=self.dpi.value(), kind=self.kind.currentData())


def export_images(window):
    if not window._need_doc():
        return
    doc = window.doc
    options = _ask(window, ExportImagesDialog(window, doc, window.cv.current_page()))
    if options is None or window.doc is not doc:
        return
    kind, pages = options["kind"], options["pages"]
    stem = os.path.splitext(os.path.basename(doc.path or "page"))[0]
    path, _ = W.QFileDialog.getSaveFileName(window, "Export images", f"{stem}.{kind}", image_export.FORMATS[kind])
    if not path:
        return
    if os.path.splitext(path)[1].lower() not in {"png": (".png",), "jpg": (".jpg", ".jpeg"), "tif": (".tif", ".tiff")}[kind]:
        path += "." + kind
    targets = image_export.names(path, pages, doc.page_count)
    existing = [t for t in targets if len(targets) > 1 and os.path.exists(t)]
    if existing and W.QMessageBox.question(window, "Replace files", f"{len(existing)} of these files already exist. "
                                           "Replace them?") != W.QMessageBox.Yes:
        return
    bar = W.QProgressDialog("Exporting…", "Cancel", 0, len(pages), window)
    bar.setWindowModality(QtCore.Qt.WindowModal)

    def progress(done, total):
        bar.setValue(done)
        W.QApplication.processEvents()
        return not bar.wasCanceled()

    try:
        written = image_export.export(doc, pages, path, options["dpi"], kind, progress)
        window.statusBar().showMessage(f"Exported {len(written)} of {len(pages)} page(s).")
    except (*ERRORS, MemoryError) as e:
        _warn(window, str(e) or "There is not enough memory for this page. Use a lower dpi.")
    finally:
        bar.close()
        bar.deleteLater()


# ---------- flags ----------
def show_flag(window, markup):
    cv = window.cv
    pno, xref = markup.page_no, markup.xref
    cv.goto_page(pno)
    m = next((m for m in window.doc.markups(page_no=pno) if m.xref == xref), None)
    if m is not None:
        cv.centerOn(cv._srect(pno, m.rect).center())
        cv.select(m)
        window.statusBar().showMessage(f"Flag {flags.number(window.doc.doc, xref)}, page {pno + 1}.")


def step_flag(window, back=False):
    if not window._need_doc():
        return
    cv = window.cv
    chosen = cv.selected
    found = flags.step(window.doc, chosen and (chosen.page_no, chosen.xref), cv.current_page(), back)
    if found is None:
        return window.statusBar().showMessage("This document has no page flags.")
    show_flag(window, found[1])


def list_flags(window):
    if not window._need_doc():
        return
    found = flags.flags(window.doc)
    if not found:
        return window.statusBar().showMessage("This document has no page flags.")
    dlg = W.QDialog(window)
    dlg.setWindowTitle("Page flags")
    layout = W.QVBoxLayout(dlg)
    box = W.QListWidget()
    for n, m in found:
        box.addItem(f"Flag {n}  —  page {m.page_no + 1}")
    layout.addWidget(box)
    bb = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    bb.button(W.QDialogButtonBox.Ok).setText("Go to")
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    box.itemActivated.connect(lambda _: dlg.accept())
    layout.addWidget(bb)
    box.setCurrentRow(0)
    dlg.resize(280, 360)
    try:
        if dlg.exec_() == W.QDialog.Accepted and box.currentRow() >= 0:
            show_flag(window, found[box.currentRow()][1])
    finally:
        dlg.deleteLater()


def flags_menu(window, menu):
    for text, key, fn in (("Place flag", None, lambda: window.set_tool("Flag")),
                          ("Next flag", "F4", lambda: step_flag(window)),
                          ("Previous flag", "Shift+F4", lambda: step_flag(window, back=True)),
                          ("Flag list…", None, lambda: list_flags(window))):
        window._act(menu, text, fn, key)
