"""The Arrange commands of the window: multiply, offset, rotate, same width, height or size."""
from __future__ import annotations

from PyQt5 import QtWidgets as W

from . import arrange, markup_shapes
from .core import parse_length
from .gui_ops import ERRORS


def _fields(parent, title, rows, note=""):
    """A small dialog of labelled widgets. True if OK was pressed."""
    dialog = W.QDialog(parent)
    dialog.setWindowTitle(title)
    form = W.QFormLayout(dialog)
    for label, widget in rows:
        form.addRow(label, widget)
    if note:
        text = W.QLabel(note, wordWrap=True)
        form.addRow(text)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    dialog.setMinimumWidth(360)
    return dialog.exec_() == W.QDialog.Accepted


def ask_multiply(parent, unit):
    rows, columns = W.QSpinBox(minimum=1, maximum=100, value=1), W.QSpinBox(minimum=1, maximum=100, value=2)
    across, down = W.QLineEdit("0"), W.QLineEdit("0")
    if not _fields(parent, "Multiply", [("Rows", rows), ("Columns", columns), (f"Space across ({unit})", across),
                                        (f"Space down ({unit})", down)],
                   "The space is measured between one copy and the next, in the drawing's units."):
        return None
    return rows.value(), columns.value(), across.text(), down.text()


def ask_offset(parent, unit):
    distance = W.QLineEdit()
    side = W.QComboBox()
    side.addItem("Outside (open lines: above or left)", 1)
    side.addItem("Inside (open lines: below or right)", -1)
    if not _fields(parent, "Offset", [(f"Distance ({unit})", distance), ("Side", side)]):
        return None
    return distance.text(), side.currentData()


class ArrangeUi:
    """Mixed into the main window."""

    def add_arrange_actions(self, menu):
        for text, fn in (("Multiply…", self.multiply_markups), ("Offset…", self.offset_markups),
                         ("Rotate…", self.rotate_markups), (None, None),
                         ("Same width", lambda: self.same_size_markups("width")),
                         ("Same height", lambda: self.same_size_markups("height")),
                         ("Same size", lambda: self.same_size_markups("size"))):
            if text is None:
                menu.addSeparator()
            else:
                self._act(menu, text, fn)

    def _arrange_items(self, *, changes=True):
        """The selected markups, or None with a message. `changes`: the command alters them, so none may be locked."""
        if not self._need_doc():
            return None
        if not self.cv.selection:
            return self.statusBar().showMessage("Select a markup first.")
        if changes and any(map(markup_shapes.is_locked, self.cv.selection)):
            return self.statusBar().showMessage("This markup is locked. Unlock it first.")
        return list(self.cv.selection)

    def _arranged(self, fn, *args):
        """Run one command; redraw, keeping the selection. Returns its result, or False."""
        cv = self.cv
        keys = [(m.page_no, m.xref) for m in cv.selection]
        try:
            result = fn(self.doc, *args)
        except ERRORS as e:
            cv.reselect(keys)
            self._after_change()
            self.statusBar().showMessage(str(e)[0].upper() + str(e)[1:])
            return False
        cv.reselect(keys)
        self._after_change()
        return result

    def _length(self, text, pno, *, zero=False):
        """A typed distance in the drawing's units, as page points."""
        scale = self.doc.scale_for(pno)
        if zero and text.strip() in ("", "0"):
            return 0.0
        return parse_length(text, scale.unit) / scale.unit_per_pt

    def _scale_at(self, items):
        return self.doc.scale_at(items[0].page_no, [items[0].rect.tl, items[0].rect.br])

    def multiply_markups(self):
        items = self._arrange_items(changes=False)
        if not items:
            return
        scale = self._scale_at(items)
        answer = ask_multiply(self, scale.unit)
        if not answer:
            return
        rows, columns, across, down = answer
        try:
            gaps = [0.0 if t.strip() in ("", "0") else parse_length(t, scale.unit) / scale.unit_per_pt
                    for t in (across, down)]
        except ValueError as e:
            return self.statusBar().showMessage(str(e))
        done = self._arranged(arrange.multiply, items, rows, columns, *gaps)
        if done:
            note = f" {done[1]} markup(s) cannot be copied." if done[1] else ""
            self.statusBar().showMessage(f"Made {done[0]} copies.{note}")

    def offset_markups(self):
        items = self._arrange_items(changes=False)
        if not items:
            return
        items = markup_shapes.without_parts(items)
        reason = next(filter(None, map(arrange.offset_refusal, items)), None)
        if reason:
            return self.statusBar().showMessage(reason)
        scale = self._scale_at(items)
        answer = ask_offset(self, scale.unit)
        if not answer:
            return
        try:
            distance = parse_length(answer[0], scale.unit) / scale.unit_per_pt
        except ValueError as e:
            return self.statusBar().showMessage(str(e))
        if self._arranged(arrange.offset, items, distance, answer[1]):
            self.statusBar().showMessage("Offset copy made.")

    def rotate_markups(self):
        items = self._arrange_items()
        if not items:
            return
        reason = next(filter(None, (arrange.rotate_refusal(m, 90) for m in items)), None)
        if reason:
            return self.statusBar().showMessage(reason)
        degrees, ok = W.QInputDialog.getDouble(self, "Rotate", "Degrees clockwise (negative turns the other way):",
                                               90, -360, 360, 2)
        if ok:
            self._arranged(arrange.rotate, items, degrees)

    def same_size_markups(self, how):
        items = self._arrange_items()
        if not items:
            return
        done = self._arranged(arrange.same_size, items, how)
        if done:
            changed, skipped = done
            note = f" {skipped} left as they were." if skipped else ""
            self.statusBar().showMessage(f"Resized {changed} markup(s).{note}")
