"""The Sequence tool's settings and the Renumber command."""
from __future__ import annotations

from dataclasses import asdict

from PyQt5 import QtWidgets as W

from . import sequences
from .arrange_ui import _fields


def ask_numbering(parent, current, title):
    prefix = W.QLineEdit(current.prefix, maxLength=40)
    start = W.QSpinBox(minimum=-999999999, maximum=999999999, value=current.start)
    step = W.QSpinBox(minimum=-1000000, maximum=1000000, value=current.step)
    digits = W.QSpinBox(minimum=1, maximum=12, value=current.digits)
    if not _fields(parent, title, [("Prefix (for example A-)", prefix), ("First number", start), ("Step", step),
                                   ("Digits", digits)]):
        return None
    return sequences.Numbering(prefix.text(), start.value(), step.value(), digits.value())


class SequenceUi:
    """Mixed into the main window."""
    _numbering = None

    @property
    def numbering(self):
        if self._numbering is None:
            try:
                self._numbering = sequences.Numbering(**self.prefs.get("sequence"))
            except (TypeError, ValueError):
                self._numbering = sequences.Numbering()
        return self._numbering

    def _set_numbering(self, value):
        self._numbering = value
        self.prefs.set("sequence", asdict(value))
        for cv in self.canvases():
            cv.numbering = value

    def sequence_settings(self):
        try:
            value = ask_numbering(self, self.numbering, "Sequence settings")
        except ValueError as e:
            return self.statusBar().showMessage(str(e))
        if value:
            self._set_numbering(value)
            next_one = value.text(sequences.next_number(self.doc, value) if self.doc else value.start)
            self.statusBar().showMessage(f"The next label is {next_one}.")

    def renumber_markups(self):
        items = self._arrange_items(changes=False)
        if not items:
            return
        try:
            value = ask_numbering(self, self.numbering, "Renumber the selection")
        except ValueError as e:
            return self.statusBar().showMessage(str(e))
        if value:
            done = self._arranged(sequences.renumber, items, value)
            if done:
                self._set_numbering(value)
                self.statusBar().showMessage(f"Renumbered {done} label(s).")
