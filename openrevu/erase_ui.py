"""The two Erase tools: a dragged rectangle or a clicked polygon."""
from __future__ import annotations

from PyQt5 import QtWidgets as W

from . import erase
from .layers_ui import confirm_signed


def erase_area(cv, pno, points):
    win = cv.main or cv.window()
    if not confirm_signed(win, "Erase content"):
        return cv.invalidate([pno])
    try:
        done = erase.erase(cv.doc, pno, points, force=True)
    except (ValueError, RuntimeError, PermissionError) as e:
        cv.reload()                                   # a rolled back step leaves new page objects
        return cv.status.emit(f"Nothing erased: {e}")
    cv.reload()
    parts = [t for n, t in ((done["letters"], f"{done['letters']} letter(s)"),
                            (done["lines"], f"{done['lines']} line(s) or shape(s)"),
                            (done["pictures"], "picture pixels")) if n]
    cv.status.emit(f"Erased {', '.join(parts)}. Undo brings them back.")
    cv._done([pno])
    if done["notes"]:                                   # too long for the status bar, and it matters
        W.QMessageBox.information(win, "Erase content", "\n\n".join(done["notes"]))


def finish_polygon(cv):
    if len(cv._pts) < 3:
        return cv.status.emit("Click at least three corners, then double-click or press Enter.")
    points, pno = list(cv._pts), cv._pg
    cv._reset()
    erase_area(cv, pno, points)
