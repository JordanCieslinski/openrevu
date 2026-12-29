"""The commands around the Markups List: columns, statuses and checkmarks."""
from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import markup_io
from . import markup_meta as meta
from . import markup_rows
from . import markup_shapes as ms
from . import takeoff
from ._util import undo_step
from .glass import round_menu
from .gui_ops import ERRORS
from .markup_edit import skipped_text
from .summary import Report


class StatusDialog(W.QDialog):
    """Add, rename, colour, reorder and remove the statuses of this document."""

    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.setWindowTitle("Statuses")
        layout = W.QVBoxLayout(self)
        layout.addWidget(W.QLabel("Statuses are stored in this document, so everyone who opens it sees them."))
        self.list = W.QListWidget()
        layout.addWidget(self.list)
        row = W.QGridLayout()
        for n, (text, fn) in enumerate((("Add…", self.add), ("Rename…", self.rename), ("Colour…", self.recolour),
                                        ("Move up", lambda: self.move(-1)), ("Move down", lambda: self.move(1)),
                                        ("Remove", self.remove))):
            b = W.QPushButton(text, autoDefault=False)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b, n // 3, n % 3)
        layout.addLayout(row)
        bb = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        layout.addWidget(bb)
        self.fill()

    def fill(self, current=None):
        current = current or self.current()
        self.list.clear()
        for name, colour in meta.statuses(self.win.doc):
            pm = QtGui.QPixmap(14, 14)
            pm.fill(QtGui.QColor(colour))
            item = W.QListWidgetItem(QtGui.QIcon(pm), name)
            self.list.addItem(item)
            if name == current:
                self.list.setCurrentItem(item)

    def current(self) -> str | None:
        item = self.list.currentItem()
        return item.text() if item else None

    def _do(self, fn, *args, current=None):
        try:
            result = fn(self.win.doc, *args)
        except ERRORS as e:
            self.win.statusBar().showMessage(str(e))
            return None
        self.win._after_change()
        self.fill(current)
        return result

    def add(self):
        name, ok = W.QInputDialog.getText(self, "Add status", "Name:")
        if ok and name.strip():
            colour = W.QColorDialog.getColor(QtGui.QColor("#00838f"), self, "Colour of the status")
            self._do(meta.add_status, name, colour.name() if colour.isValid() else "#757575",
                     current=" ".join(name.split()))

    def rename(self):
        old = self.current()
        if old is None:
            return
        name, ok = W.QInputDialog.getText(self, "Rename status", "Name:", text=old)
        if ok and name.strip() and name != old:
            n = self._do(meta.rename_status, old, name, current=" ".join(name.split()))
            if n:
                self.win.statusBar().showMessage(f"Renamed. {n} markup(s) changed.")

    def recolour(self):
        name = self.current()
        if name is None:
            return
        colour = W.QColorDialog.getColor(QtGui.QColor(meta.status_colour(self.win.doc, name)), self, "Colour of the status")
        if colour.isValid():
            self._do(meta.recolour_status, name, colour.name())

    def move(self, delta):
        if self.current() is not None:
            self._do(meta.move_status, self.current(), delta)

    def remove(self):
        name = self.current()
        if name is not None:
            n = self._do(meta.remove_status, name)
            if n:
                self.win.statusBar().showMessage(f"{n} markup(s) keep the status “{name}”.")


class ReportDialog(W.QDialog):
    """What the summary report holds and where it goes."""

    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Summary report")
        form = W.QFormLayout(self)
        self.scope = W.QComboBox()
        self.scope.addItems(window.scopes())
        form.addRow("Markups", self.scope)
        cols = markup_rows.columns(window.doc, any(c[0] == "space" for c in window.mk.all_cols))
        shown = [c[0] for c in window.mk.visible_columns()]
        self.columns = W.QListWidget(dragDropMode=W.QAbstractItemView.InternalMove)
        self.columns.setToolTip("Tick the columns to report; drag to reorder them.")
        self.columns.setMinimumHeight(220)
        for cid, title, _kind in sorted(cols, key=lambda c: shown.index(c[0]) if c[0] in shown else len(shown)):
            item = W.QListWidgetItem(title, self.columns)
            item.setData(QtCore.Qt.UserRole, cid)
            item.setCheckState(QtCore.Qt.Checked if cid in shown else QtCore.Qt.Unchecked)
        form.addRow("Columns", self.columns)
        self.sort, self.group = W.QComboBox(), W.QComboBox()
        self.sort.addItem("Page order", None)
        self.group.addItem("No grouping", None)
        for cid, title, _kind in cols:
            self.sort.addItem(title, cid)
            self.group.addItem(title, cid)
        form.addRow("Sort by", self.sort)
        self.descending = W.QCheckBox("Descending")
        form.addRow("", self.descending)
        form.addRow("Group by", self.group)
        self.format = W.QComboBox()
        for ext, name in (("pdf", "PDF"), ("csv", "CSV"), ("xlsx", "Excel"), ("xml", "XML")):
            self.format.addItem(name, ext)
        form.addRow("Format", self.format)
        self.pictures = W.QCheckBox("A picture of each markup", checked=True)
        self.append = W.QCheckBox("Add the report to the end of this PDF instead of saving a file")
        form.addRow("", self.pictures)
        form.addRow("", self.append)
        self.format.currentIndexChanged.connect(self._enable)
        self.append.toggled.connect(self._enable)
        bb = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _enable(self, *_):
        self.pictures.setEnabled(self.append.isChecked() or self.format.currentData() == "pdf")
        self.format.setEnabled(not self.append.isChecked())

    def chosen_columns(self) -> list:
        items = (self.columns.item(i) for i in range(self.columns.count()))
        return [i.data(QtCore.Qt.UserRole) for i in items if i.checkState() == QtCore.Qt.Checked]


class ListActions:
    """Mixed into the main window."""

    def markup_commands(self) -> list:
        return [("Manage statuses…", self.manage_statuses),
                ("Add column…", self.add_column_dialog),
                ("Formula columns…", self.formula_columns),
                (None, None),
                ("Summary report…", self.summary_report),
                ("Export markups…", self.export_markups),
                ("Import markups…", self.import_markups)]

    def markups_for(self, scope) -> list:
        """The markups of a scope: "All markups", "Selected markups" or "Listed (filtered) markups"."""
        if scope.startswith("Selected"):
            return self.units()
        if scope.startswith("Listed"):
            return [r.m for r in self.mk.filtered_rows()]
        return ms.without_parts(self.doc.markups())

    def scopes(self) -> list:
        out = ["All markups"]
        if self.mk.is_filtered():
            out.insert(0, "Listed (filtered) markups")
        if self.units():
            out.insert(0, "Selected markups")
        return out

    def summary_report(self):
        if not self._need_doc():
            return
        dlg = ReportDialog(self)
        ok = dlg.exec_() == W.QDialog.Accepted
        dlg.deleteLater()
        if not ok:
            return
        path = None
        if not dlg.append.isChecked():
            ext = dlg.format.currentData()
            path, _ = W.QFileDialog.getSaveFileName(self, "Save the summary report", f"markup-report.{ext}",
                                                    f"{dlg.format.currentText()} (*.{ext})")
            if not path:
                return
            if not path.lower().endswith("." + ext):
                path += "." + ext
        items = self.markups_for(dlg.scope.currentText())
        W.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            report = Report(self.doc, items, dlg.chosen_columns(), dlg.sort.currentData(),
                            dlg.descending.isChecked(), dlg.group.currentData())
            if path:
                report.write(path, pictures=dlg.pictures.isChecked(), encryption=self.doc._encryption_kwargs())
        except ERRORS as e:
            return W.QMessageBox.warning(self, "Summary report", str(e))
        finally:
            W.QApplication.restoreOverrideCursor()
        if not path and self._run(report.append, structural=True, pictures=dlg.pictures.isChecked()) is None:
            return
        self.statusBar().showMessage(
            f"Summary report {'saved' if path else 'added to the PDF'}: {len(report.rows):,} markup(s).")

    def export_markups(self):
        if not self._need_doc():
            return
        scopes = self.scopes()
        scope = scopes[0]
        if len(scopes) > 1:
            scope, ok = W.QInputDialog.getItem(self, "Export markups", "Which markups:", scopes, 0, False)
            if not ok:
                return
        items = self.markups_for(scope)
        if not items:
            return self.statusBar().showMessage("There are no markups to export.")
        path, chosen = W.QFileDialog.getSaveFileName(
            self, "Export markups", "", "OpenRevu markups, everything (*.ormk);;XFDF for other programs (*.xfdf)")
        if not path:
            return
        if not path.lower().endswith((".ormk", ".xfdf")):
            path += ".xfdf" if "xfdf" in chosen else ".ormk"
        try:
            written, failed = markup_io.export(self.doc, items, path)
        except ERRORS as e:
            return W.QMessageBox.warning(self, "Export markups", str(e))
        text = f"Exported {written:,} markup(s)."
        if failed:
            text += f" {failed:,} of a type that cannot be exported were left out."
        self.statusBar().showMessage(text)
        if path.lower().endswith(".xfdf"):
            W.QMessageBox.information(self, "Export markups", text + "\n\n" + markup_io.XFDF_LOSES)

    def import_markups(self):
        if not self._need_doc():
            return
        path, _ = W.QFileDialog.getOpenFileName(self, "Import markups", "", "Markup files (*.ormk *.xfdf);;All files (*)")
        if not path:
            return
        offset, ok = W.QInputDialog.getInt(
            self, "Import markups", "Page offset (0 puts page 1 of the file on page 1; 2 puts it on page 3):",
            0, -100000, 100000)
        if not ok:
            return
        W.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)      # about 20 ms a markup
        try:
            try:
                result = markup_io.import_file(self.doc, path, offset)
            finally:
                W.QApplication.restoreOverrideCursor()
        except (markup_io.BadFile, OSError) as e:
            self.cv.reload()                  # the undo step reloaded the document: every handle is new
            self._after_change()
            return W.QMessageBox.warning(self, "Import markups", f"Nothing was imported: {e}.")
        self.cv.invalidate()
        self._after_change()
        self.statusBar().showMessage(markup_io.summary(result))

    def manage_statuses(self):
        if self._need_doc():
            dlg = StatusDialog(self)
            dlg.exec_()
            dlg.deleteLater()

    def formula_columns(self):
        if self._need_doc():
            takeoff.open_workspace(self).tabs.setCurrentIndex(0)

    def _header_menu(self, pos):
        header = self.mk_table.horizontalHeader()
        menu = W.QMenu(self)
        round_menu(menu)
        self.mk.header_menu(menu, header.logicalIndexAt(pos))
        if self.doc:
            menu.addAction("Add column…", self.add_column_dialog)
            menu.addAction("Formula columns…", self.formula_columns)
            editable = [c for c in self.doc.columns if c["type"] != "formula"]
            if editable:
                edit = menu.addMenu("Edit column")
                for c in editable:
                    edit.addAction(c["name"] + "…", lambda n=c["name"]: self.edit_column_dialog(n))
            if self.doc.columns:
                remove = menu.addMenu("Remove column")
                for c in self.doc.columns:
                    remove.addAction(c["name"], lambda n=c["name"]: self.remove_column(n))
        menu.exec_(header.mapToGlobal(pos))

    def add_column_dialog(self):
        if not self._need_doc():
            return
        v = self._form_dialog("Add a column", [("Name", ""), ("Type (text, number, choice, check, date)", "text"),
                                               ("Choices (commas; Paint=1.5 gives a number)", ""),
                                               ("Default value", "")])
        if v:
            name, kind, choices, default = (list(v.values()) + [""])[:4]
            if self._run(self.doc.add_column, name, kind.strip().lower(), choices.split(","), default) is not None:
                self.refresh_markups()

    def edit_column_dialog(self, name):
        col = next((c for c in self.doc.columns if c["name"] == name), None)
        if col is None:
            return
        values = col.get("values", {})
        fields = [("Default value", str(col.get("default", "")))]
        if col["type"] == "choice":
            fields.insert(0, ("Choices (commas; Paint=1.5 gives a number)",
                              ", ".join(f"{c}={values[c]:g}" if c in values else c for c in col["choices"])))
        v = self._form_dialog(f"Edit column {name}", fields)
        if v:
            answers = list(v.values())
            choices = answers[0].split(",") if len(answers) > 1 else ()
            if self._run(self.doc.set_column, name, choices, answers[-1]) is not None:
                self._cols_sig = None
                self.refresh_markups()

    def remove_column(self, name):
        if self._need_doc() and self._run(self.doc.remove_column, name) is not None:
            self.refresh_markups()

    def set_checks(self, keys, cid, on):
        """Tick or untick a checkmark column for several markups, as one undo step."""
        if not self.doc:
            return
        items = ms.without_parts(meta.expand(self.doc, keys))
        skipped = 0
        if cid != "check":                  # a custom column is data of the markup, which a lock protects
            free = [m for m in items if not ms.is_locked(m)]
            items, skipped = free, len(items) - len(free)
        try:
            with undo_step(self.doc):
                for m in items:
                    if cid == "check":
                        meta.set_checked(m, on)
                    else:
                        m.set_custom(cid[2:], "Yes" if on else "No")
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
            self.cv.reload()
        self._after_change()
        if skipped:
            self.statusBar().showMessage(skipped_text(skipped))

    # ---------- hidden markups ----------
    def _show_hidden_state(self):
        hidden = bool(self.doc and self.doc.hidden)
        self.hidden_note.setVisible(hidden)
        if hidden:
            text = "All markups hidden" if self.doc.hidden.visible is None else "Filtered-out markups hidden"
            self.hidden_note.setText(f"{text} · Show")
