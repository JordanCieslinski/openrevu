"""The window's switches for the drawing aids: View menu entries, status bar buttons and the grid spacing."""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets as W

from .aids import Aids
from .appearance import tool_icon
from .core import parse_length

TOGGLES = {"snap_markups": ("Snap to markups", "Snap points to the corners and ends of markups"),
           "snap_grid": ("Snap to grid", "Snap points to the grid"),
           "grid": ("Show grid", "Draw the grid over the page (screen only)"),
           "rulers": ("Show rulers", "Rulers along the top and left, in the drawing's units"),
           "dim": ("Dim the page content", "Fade the drawing so that the markups stand out (screen only)"),
           "thick": ("Thicken thin lines", "Draw hairlines of the drawing thicker (screen only)")}
IN_STATUS_BAR = ("snap_markups", "snap_grid", "grid", "rulers")
STATUS_STYLE = ("QToolButton { border: 1px solid transparent; border-radius: 5px; padding: 1px 2px; }"
                "QToolButton:hover { border-color: palette(mid); }"
                "QToolButton:checked { border-color: palette(highlight); background: palette(midlight); }")
ICONS = {"content": "SnapContent", "snap_markups": "SnapMarkups", "snap_grid": "SnapGrid", "grid": "Grid",
         "rulers": "Rulers"}


class AidsUi:
    """Mixed into the main window."""

    def add_aid_actions(self, menu):
        self.aids = Aids()
        self.aids.load(self.prefs.get("aids"))
        self.aid_actions = {}
        for key, (text, tip) in TOGGLES.items():
            if key in ("grid", "dim"):
                menu.addSeparator()
            action = self.aid_actions[key] = self._act(menu, text, lambda k=key: self._toggle_aid(k))
            action.setCheckable(True)
            action.setChecked(getattr(self.aids, key))
            action.setToolTip(tip)
        self._act(menu, "Grid spacing…", self.ask_grid_spacing)

    def build_aid_buttons(self, bar):
        self.aid_buttons = {}
        self.act_snap.setToolTip("Snap to the drawing (F8). Alt bypasses snapping; Shift holds 45° angles.")
        for key, action in (("content", self.act_snap), *((k, self.aid_actions[k]) for k in IN_STATUS_BAR)):
            action.setIcon(tool_icon(ICONS[key], 18))
            action.setIconVisibleInMenu(False)          # the menu keeps its tick
            button = self.aid_buttons[key] = W.QToolButton()
            button.setDefaultAction(action)
            button.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
            button.setIconSize(QtCore.QSize(18, 18))
            button.setFocusPolicy(QtCore.Qt.NoFocus)
            button.setStyleSheet(STATUS_STYLE)
            bar.addPermanentWidget(button)

    def _toggle_aid(self, key):
        self.set_aid(key, self.aid_actions[key].isChecked())

    def set_aid(self, key, value):
        setattr(self.aids, key, value)
        if key in self.aid_actions:
            self.aid_actions[key].setChecked(bool(value))
        self.prefs.set("aids", self.aids.saved())
        for cv in self.canvases():
            cv.apply_aids()

    def ask_grid_spacing(self):
        unit = self.doc.scale_for(self.cv.current_page()).unit if self.cv else "drawing units"
        text, ok = W.QInputDialog.getText(self, "Grid spacing", f"Space between grid lines ({unit}):",
                                          text=f"{self.aids.spacing:g}")
        if not ok:
            return
        try:
            value = parse_length(text, unit if self.cv else "in")
        except ValueError as e:
            return self.statusBar().showMessage(str(e))
        self.set_aid("spacing", float(value))
        self.statusBar().showMessage(f"Grid spacing {value:g} {unit}.")
