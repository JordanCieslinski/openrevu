"""What QML talks to: the open document, the current tool, the pointer and the selection."""
from __future__ import annotations

import math
import os
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import Property, QObject, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QGuiApplication

from openrevu import turn
from openrevu.core import Document, Scale, parse_length
from openrevu.filesafety import FileChangedError, PasswordRequired
from openrevu.scale_setup import PRESETS

from . import editor
from .commands import COMMANDS, NEEDS_DOCUMENT
from .models import Rows
from .view import PageView

SLOP = 4          # screen pixels before a press becomes a drag
GRAB = 8          # screen pixels around a handle or point


def local_path(value) -> str:
    if isinstance(value, QUrl):
        return value.toLocalFile() if value.isLocalFile() else value.toString()
    value = str(value)
    return QUrl(value).toLocalFile() if value.startswith("file:") else value


class Backend(QObject):
    stateChanged = Signal()
    toolChanged = Signal()
    selectionChanged = Signal()
    overlayChanged = Signal()
    textChanged = Signal()
    appearanceChanged = Signal()
    markupsChanged = Signal()
    message = Signal(str)
    passwordNeeded = Signal(str, bool)          # path, the last try was wrong
    unsavedQuestion = Signal(str)
    replaceQuestion = Signal(str)
    scaleRequested = Signal(str)                # what was measured for calibration, or ""
    uiRequest = Signal(str)                     # things only the window can do

    def __init__(self, parent=None):
        super().__init__(parent)
        self.document = None
        self.view = PageView(self)
        self.view.pageChanged.connect(self.stateChanged)
        self.view.service.found.connect(self._found)
        self.results = Rows(["key", "section", "title", "detail", "page"], self)
        self.marks = Rows(["key", "page", "xref", "name", "kind", "value", "color", "status"], self)
        self.totals = Rows(["key", "name", "value"], self)
        self._tool = "select"
        self._selection: list = []
        self._info: dict = {}
        self._draft = None              # (page, [points]) of what is being drawn
        self._pointer = None            # (screen x, screen y, page point)
        self._drag = None
        self._outlines: list = []
        self._handles: list = []
        self._handle_kind = ""
        self._overlay: dict = {}
        self._text: dict = {"active": False}
        self._appearance = "system"
        self._pending = None            # what to do after the unsaved-changes question
        self._replace = None            # (error, callable taking `force`)
        self._password_path = ""
        self._calibration = None        # (page, p1, p2)
        self._search_id = 0
        self._search_query = ""
        self._hits: dict = {}
        self._markups_open = False
        self._build_overlay()

    # --- properties ---
    pageView = Property(QObject, lambda self: self.view, constant=True)
    searchResults = Property(QObject, lambda self: self.results, constant=True)
    markupRows = Property(QObject, lambda self: self.marks, constant=True)
    markupTotals = Property(QObject, lambda self: self.totals, constant=True)
    tileModel = Property(QObject, lambda self: self.view.tiles, constant=True)
    sheetModel = Property(QObject, lambda self: self.view.sheets, constant=True)
    reducedMotion = Property(bool, lambda self: self._reduced_motion(), notify=appearanceChanged)

    @staticmethod
    def _reduced_motion():
        hints = QGuiApplication.styleHints()
        try:
            return hints.accessibility().motionPreference() == Qt.MotionPreference.ReducedMotion
        except AttributeError:
            return False

    hasDocument = Property(bool, lambda self: self.document is not None, notify=stateChanged)
    modified = Property(bool, lambda self: bool(self.document and self.document.modified), notify=stateChanged)
    canUndo = Property(bool, lambda self: bool(self.document and self.document._undo), notify=stateChanged)
    canRedo = Property(bool, lambda self: bool(self.document and self.document._redo), notify=stateChanged)
    pageCount = Property(int, lambda self: len(self.view.pages), notify=stateChanged)
    tool = Property(str, lambda self: self._tool, notify=toolChanged)
    selection = Property("QVariantMap", lambda self: self._info, notify=selectionChanged)
    overlay = Property("QVariantMap", lambda self: self._overlay, notify=overlayChanged)
    textEdit = Property("QVariantMap", lambda self: self._text, notify=textChanged)

    @Property(str, notify=stateChanged)
    def title(self):
        if not self.document:
            return ""
        return Path(self.document.path).stem if self.document.path else "Untitled"

    @Property(str, notify=stateChanged)
    def filePath(self):
        return (self.document.path or "") if self.document else ""

    @Property(str, notify=stateChanged)
    def subtitle(self):
        if not self.document or not self.view.pages:
            return ""
        pno = min(self.view.currentPage, len(self.view.sheets.rows) - 1)
        number = self.view.sheets.rows[pno]["number"]
        label = number if not number.isdigit() else f"Page {number} of {len(self.view.pages)}"
        return f"{label} · {editor.scale_text(self.document, pno)}"

    def _set_appearance(self, value):
        if value in ("system", "light", "dark") and value != self._appearance:
            self._appearance = value
            self.appearanceChanged.emit()

    appearance = Property(str, lambda self: self._appearance, _set_appearance, notify=appearanceChanged)

    @Property("QVariantList", constant=True)
    def commands(self):
        return [{"id": i, "title": t, "shortcut": k, "menu": m, "needsDocument": i in NEEDS_DOCUMENT}
                for i, t, k, m in COMMANDS]

    @Property("QVariantList", constant=True)
    def scalePresets(self):
        return list(PRESETS)

    # --- files ---
    def _guard(self, then):
        """Run `then` now, or after the person has answered about unsaved changes."""
        if self.document and self.document.modified:
            self._pending = then
            self.unsavedQuestion.emit(self.title)
            return False
        then()
        return True

    @Slot(str)
    def answerUnsaved(self, answer):
        then, self._pending = self._pending, None
        if then is None or answer == "cancel":
            return
        if answer == "save":
            if not self.document.path:
                self._pending = then
                self.uiRequest.emit("saveAs")
                return
            self._save(self.document.path, then=then)
        else:
            self.document.modified = False
            then()

    @Slot(result=bool)
    def requestClose(self):
        """True if the window may close now."""
        return self._guard(lambda: self.uiRequest.emit("close"))

    @Slot("QVariant")
    def openFile(self, value):
        path = local_path(value)
        if path:
            self._guard(lambda: self._open(path, None))

    @Slot(str)
    def openWithPassword(self, password):
        if self._password_path:
            self._open(self._password_path, password)

    def _open(self, path, password):
        try:
            document = Document(path, password)
            if document.page_count == 0:
                raise ValueError("the file has no pages")
        except PasswordRequired:
            self._password_path = path
            self.passwordNeeded.emit(os.path.basename(path), password is not None)
            return
        except Exception as error:
            self.message.emit(f"Could not open {os.path.basename(path)}: {error}")
            return
        self._password_path = ""
        self._reset()
        old, self.document = self.document, document
        self.view.set_document(document, password)
        if old is not None:
            old.clear_history()
            old.doc.close()
        self.stateChanged.emit()
        self._refresh_marks()

    def _reset(self):
        self._draft = self._drag = self._calibration = None
        self._selection = []
        self._text = {"active": False}
        self.textChanged.emit()
        self.results.reset([])
        self._update_selection()

    @Slot()
    def save(self):
        if not self.document:
            return
        if not self.document.path:
            self.uiRequest.emit("saveAs")
        else:
            self._save(self.document.path)

    @Slot("QVariant")
    def saveAs(self, value):
        path = local_path(value)
        if self.document and path:
            then, self._pending = self._pending, None
            self._save(path, then=then)

    def _save(self, path, force=False, then=None):
        order = self._selection_order()
        try:
            self.document.save(path, force=force)
        except FileChangedError as error:
            self._replace = (error, lambda e: self._save(path, force=e, then=then))
            self.replaceQuestion.emit(str(error))
            return
        except Exception as error:
            self.message.emit(f"Could not save: {error}")
            return
        self._restore_selection(order)                  # saving renumbers the objects in the file
        self._update_selection()
        self._refresh_marks()
        self.stateChanged.emit()
        if then:
            then()

    def _selection_order(self):
        out = []
        for pno, xref in self._selection:
            refs = [m.xref for m in editor.markups(self.document, pno)]
            if xref in refs:
                out.append((pno, refs.index(xref)))
        return out

    def _restore_selection(self, order):
        self._selection = []
        for pno, index in order:
            items = editor.markups(self.document, pno)
            if index < len(items):
                self._selection.append((pno, items[index].xref))

    @Slot("QVariant", bool)
    def saveCopy(self, value, flatten, force=False):
        path = local_path(value)
        if not self.document or not path:
            return
        if self.document.path and os.path.exists(path) and os.path.samefile(path, self.document.path):
            self.message.emit("Choose another name: a copy cannot replace the open file.")
            return
        try:
            editor.save_copy(self.document, path, flatten=flatten, force=force)
        except FileChangedError as error:
            self._replace = (error, lambda e: self.saveCopy(path, flatten, force=e))
            self.replaceQuestion.emit(str(error))
        except Exception as error:
            self.message.emit(f"Could not save the copy: {error}")

    @Slot(bool)
    def answerReplace(self, yes):
        held, self._replace = self._replace, None
        if held and yes:
            held[1](held[0])

    # --- commands and tools ---
    @Slot(str)
    def run(self, command):
        if command in NEEDS_DOCUMENT and not self.document:
            return
        view = self.view
        if command.startswith("tool:"):
            self.setTool(command[5:])
        elif command in ("undo", "redo"):
            self._history(command)
        elif command == "delete":
            self.deleteSelection()
        elif command == "duplicate":
            self.duplicate()
        elif command == "selectAll":
            self._selection = [(view.currentPage, m.xref) for m in editor.markups(self.document, view.currentPage)]
            self._update_selection()
        elif command == "save":
            self.save()
        elif command == "fitWidth":
            view.fit_width()
        elif command == "fitPage":
            view.fit_page()
        elif command == "zoomIn":
            view.set_zoom(view.zoom * 1.25)
        elif command == "zoomOut":
            view.set_zoom(view.zoom / 1.25)
        elif command == "actualSize":
            view.set_zoom(1.0)
        elif command == "scale":
            self._calibration = None
            self.scaleRequested.emit("")
        elif command.startswith("appearance"):
            self.appearance = command[len("appearance"):].lower()
        else:
            self.uiRequest.emit(command)

    @Slot(str)
    def setTool(self, tool):
        if tool not in editor.TOOLS or (not self.document and tool != "select"):
            return
        self.commitText(self._text.get("text", ""))
        self._draft = None
        self._tool = tool
        if tool != "select" and self._selection:
            self._selection = []
            self._update_selection()
        self.toolChanged.emit()
        self._build_overlay()

    @Slot()
    def escape(self):
        if self._text.get("active"):
            self.cancelText()
        elif self._drag:
            self._cancel_drag()
        elif self._draft:
            self._draft = None
            self._build_overlay()
        elif self._tool != "select":
            self.setTool("select")
        elif self._selection:
            self._selection = []
            self._update_selection()

    # --- the pointer, in viewport coordinates ---
    def _tol(self):
        return 6 / max(self.view.zoom, 0.01)

    def _point(self, x, y, pno=None):
        """(page, point) under the pointer; with `pno`, on that page even when the pointer has left it."""
        wx, wy = self.view.to_world(x, y)
        if pno is not None:
            px, py, w, h = self.view.pages[pno]
            return pno, (min(max(wx - px, 0.0), w), min(max(wy - py, 0.0), h))
        return self.view.page_at(wx, wy)

    @Slot(float, float, int)
    def press(self, x, y, modifiers=0):
        if not self.document:
            return
        if self._text.get("active"):
            self.commitText(self._text.get("text", ""))
        shift = bool(modifiers & Qt.ShiftModifier.value)
        if self._tool == "select":
            self._press_select(x, y, shift)
        else:
            self._press_tool(x, y)
        self._build_overlay()

    def _press_select(self, x, y, shift):
        if len(self._selection) == 1 and not shift:
            for i, (hx, hy) in enumerate(self._handles):
                sx, sy = self.view.to_screen(hx, hy)
                if abs(sx - x) <= GRAB and abs(sy - y) <= GRAB:
                    pno, xref = self._selection[0]
                    m = editor.find(self.document, pno, xref)
                    self._drag = {"kind": self._handle_kind, "page": pno, "xref": xref, "handle": i,
                                  "from": self._point(x, y, pno)[1], "rect": tuple(m.rect),
                                  "points": m.points() if self._handle_kind == "points" else [], "moved": False,
                                  "screen": (x, y), "closed": m.kind == "Polygon"}
                    return
        where = self._point(x, y)
        if where is None:
            if not shift and self._selection:
                self._selection = []
                self._update_selection()
            return
        pno, point = where
        xref = editor.hit(self.document, pno, point, self._tol())
        if xref is None:
            if not shift and self._selection:
                self._selection = []
                self._update_selection()
            self._drag = {"kind": "marquee", "page": pno, "from": point, "to": point, "screen": (x, y),
                          "moved": False, "keep": list(self._selection)}
            return
        group = editor.with_group(self.document, pno, xref)
        if shift:
            if (pno, xref) in self._selection:
                self._selection = [s for s in self._selection if s not in group]
                self._update_selection()
                return
            self._selection += [s for s in group if s not in self._selection]
            self._update_selection()
        elif (pno, xref) not in self._selection:
            self._selection = group
            self._update_selection()
        self._drag = {"kind": "move", "page": pno, "from": point, "screen": (x, y), "moved": False,
                      "delta": (0.0, 0.0)}

    def _press_tool(self, x, y):
        tool = self._tool
        pno = self._draft[0] if self._draft else None
        where = self._point(x, y, pno)
        if where is None:
            return
        pno, point = where
        if tool in ("count", "note"):
            self._draft = (pno, [point])
            if tool == "count":
                self._finish()
            else:
                self._edit_text(pno, (point[0], point[1], point[0] + 180, point[1] + 48), "", create="note")
        elif tool in editor.CLICK_TOOLS:
            points = list(self._draft[1]) if self._draft else []
            if len(points) >= 3:
                sx, sy = self.view.page_to_screen(pno, points[0])
                if math.hypot(sx - x, sy - y) <= GRAB:
                    self._finish()
                    return
            if not points or math.dist(points[-1], point) > 1 / self.view.zoom:
                points.append(point)
            self._draft = (pno, points)
        elif tool == "callout" and not self._draft:
            self._draft = (pno, [point])
        elif tool == "callout":
            self._draft = (pno, [self._draft[1][0], point])
            self._drag = {"kind": "draw", "screen": (x, y), "moved": False}
        elif tool in editor.TWO_POINT and self._draft:
            self._draft = (pno, [self._draft[1][0], point])
            self._finish()
        else:
            self._draft = (pno, [point])
            self._drag = {"kind": "draw", "screen": (x, y), "moved": False}

    @Slot(float, float)
    def pointerMoved(self, x, y):
        if not self.document:
            return
        drag = self._drag
        if drag and not drag["moved"]:
            sx, sy = drag["screen"]
            if math.hypot(x - sx, y - sy) < SLOP:
                return
            drag["moved"] = True
            if drag["kind"] == "move":
                self._lift(drag["page"])
        pno = drag["page"] if drag and "page" in drag else self._draft[0] if self._draft else None
        where = self._point(x, y, pno)
        if where is None:
            return
        point = where[1]
        self._pointer = (x, y, point)
        if drag and drag["kind"] == "draw" and self._draft:
            points = self._draft[1]
            if self._tool == "pen":
                if math.dist(points[-1], point) >= 1.5 / self.view.zoom:
                    points.append(point)
            elif self._tool == "callout":
                self._draft = (pno, [points[0], points[1], point])
            else:
                self._draft = (pno, [points[0], point])
        elif drag and drag["kind"] == "move":
            drag["delta"] = (point[0] - drag["from"][0], point[1] - drag["from"][1])
        elif drag and drag["kind"] in ("box", "points", "marquee"):
            drag["to"] = point
        elif not self._draft:
            return
        self._build_overlay()

    def _lift(self, pno):
        xrefs, blended = set(), False
        for m in editor.selected(self.document, [s for s in self._selection if s[0] == pno]):
            xrefs.update(part.xref for part in editor.family(m))
            blended = blended or m.kind == "Highlight"
        # alone on a clear background a highlight would hide what is under it
        self.view.set_floating(pno, xrefs, 0.5 if blended else 1.0)

    @Slot(float, float)
    def release(self, x, y):
        drag, self._drag = self._drag, None
        if not drag:
            return
        if drag["kind"] == "draw":
            if not self._draft:
                return
            pno, points = self._draft
            tool = self._tool
            if tool == "callout":
                box = fitz.Rect(points[1], points[-1]).normalize()
                if box.width < 24 or box.height < 14:
                    box = fitz.Rect(points[1][0], points[1][1], points[1][0] + 150, points[1][1] + 36)
                self._edit_text(pno, tuple(box), "", create="callout", tip=points[0])
            elif tool == "text":
                box = fitz.Rect(points[0], points[-1]).normalize()
                if box.width < 24 or box.height < 14:
                    box = fitz.Rect(points[0][0], points[0][1], points[0][0] + 160, points[0][1] + 36)
                self._edit_text(pno, tuple(box), "", create="text")
            elif editor.enough(tool, points):
                self._finish()
            elif tool not in editor.TWO_POINT:          # a stray click; a two-point tool waits for the second
                self._draft = None
        elif drag["kind"] == "marquee":
            if drag["moved"]:
                pno = drag["page"]
                rect = fitz.Rect(drag["from"], drag["to"]).normalize()
                found = editor.inside(self.document, pno, rect)
                self._selection = drag["keep"] + [s for s in found if s not in drag["keep"]]
                self._update_selection()
        elif drag["moved"]:
            self._commit_drag(drag)
        self._build_overlay()

    def _commit_drag(self, drag):
        try:
            if drag["kind"] == "move":
                areas = editor.move(self.document, self._selection, *drag["delta"])
            else:
                if "to" not in drag:
                    return
                areas = self._dragged_geometry(drag, commit=True)
        except Exception as error:
            self.view.clear_floating(redraw=None)
            self.view.changed()
            self.message.emit(str(error))
            self._after_edit({})
            return
        self.view.clear_floating(redraw=areas)
        self._after_edit(None if drag["kind"] == "move" else areas, redrawn=drag["kind"] == "move")

    def _dragged_geometry(self, drag, commit=False):
        dx, dy = drag["to"][0] - drag["from"][0], drag["to"][1] - drag["from"][1]
        if drag["kind"] == "points":
            points = [tuple(p) for p in drag["points"]]
            px, py = points[drag["handle"]]
            points[drag["handle"]] = (px + dx, py + dy)
            return editor.reshape(self.document, drag["page"], drag["xref"], points) if commit else points
        rect = editor.resized(drag["rect"], drag["handle"], dx, dy)
        return editor.resize(self.document, drag["page"], drag["xref"], rect) if commit else rect

    def _cancel_drag(self):
        drag, self._drag = self._drag, None
        if drag and drag["kind"] == "move":
            self.view.clear_floating(redraw={drag["page"]: [(0, 0, *self.view.pages[drag["page"]][2:])]})
        self._draft = None
        self._build_overlay()

    @Slot(float, float)
    def doubleClick(self, x, y):
        if not self.document:
            return
        if self._tool in editor.CLICK_TOOLS:
            self._finish()
            return
        if self._tool != "select":
            return
        where = self._point(x, y)
        if where is None:
            return
        pno, point = where
        xref = editor.hit(self.document, pno, point, self._tol())
        m = xref and editor.find(self.document, pno, xref)
        if m and m.kind in ("FreeText", "Text") and not m.measurement():
            self._drag = None
            r = m.rect
            box = (r.x0, r.y0, r.x1, r.y1) if m.kind == "FreeText" else (r.x0, r.y0, r.x0 + 180, r.y0 + 48)
            self._edit_text(pno, box, m.comment, xref=m.xref)

    @Slot()
    def finish(self):
        self._finish()

    def _finish(self, text=""):
        if not self._draft:
            return
        pno, points = self._draft
        tool = self._tool
        if not editor.enough(tool, points):
            return
        self._draft = None
        if tool == "calibrate":
            self._calibration = (pno, points[0], points[-1])
            self.scaleRequested.emit(f"{math.dist(points[0], points[-1]) / 72:.2f} in on paper")
        else:
            self._create(tool, pno, points, text)
        self._build_overlay()

    def _create(self, tool, pno, points, text=""):
        try:
            _, areas = editor.create(self.document, tool, pno, points, text)
        except Exception as error:
            self.message.emit(str(error))
            return
        self._after_edit(areas)

    # --- text in place ---
    def _edit_text(self, pno, box, text, *, create="", tip=None, xref=0):
        x, y = self.view.page_to_world(pno, box[:2])
        self._text = {"active": True, "text": text, "px": x, "py": y, "pw": box[2] - box[0], "ph": box[3] - box[1],
                      "page": pno, "box": list(box), "create": create, "tip": list(tip or ()), "xref": xref}
        self.textChanged.emit()

    @Slot(str)
    def setDraftText(self, text):
        if self._text.get("active"):
            self._text["text"] = text

    @Slot(str)
    def commitText(self, text):
        state = self._text
        if not state.get("active"):
            return
        self._text = {"active": False}
        self.textChanged.emit()
        self._draft = None
        pno, box = state["page"], state["box"]
        if state["create"]:
            if text.strip():
                points = [box[:2], box[2:]]
                if state["create"] == "note":
                    points = [box[:2]]
                elif state["create"] == "callout":
                    points = [state["tip"], box[:2], box[2:]]
                self._create(state["create"], pno, points, text)
        elif editor.find(self.document, pno, state["xref"]):
            self._apply([(pno, state["xref"])], "comment", text)
        self._build_overlay()

    @Slot()
    def cancelText(self):
        if self._text.get("active"):
            self._text = {"active": False}
            self._draft = None
            self.textChanged.emit()
            self._build_overlay()

    # --- edits ---
    def _after_edit(self, areas, redrawn=False):
        if not redrawn:
            self.view.changed(areas)
        self._selection = [s for s in self._selection if editor.find(self.document, *s)]
        self._update_selection()
        self._refresh_marks()
        self.stateChanged.emit()

    def _history(self, which):
        self.commitText(self._text.get("text", ""))
        self._draft = self._drag = None
        try:
            done = getattr(self.document, which)()
        except Exception as error:
            self.message.emit(f"Could not {which}: {error}")
            return
        if done:
            self.view.clear_floating()
            self._after_edit(None)

    @Slot()
    def deleteSelection(self):
        if not self._selection:
            return
        try:
            areas = editor.delete(self.document, self._selection)
        except Exception as error:
            self.message.emit(str(error))
            return
        self._selection = []
        self._after_edit(areas)

    @Slot()
    def duplicate(self):
        if not self._selection:
            return
        try:
            made, areas, skipped = editor.duplicate(self.document, self._selection)
        except Exception as error:
            self.message.emit(str(error))
            return
        if made:
            self._selection = made
        self._after_edit(areas)
        if skipped:
            self.message.emit("Stamps, and some measurements, cannot be duplicated yet.")

    def _apply(self, selection, name, value):
        try:
            areas = editor.set_property(self.document, selection, name, value)
        except Exception as error:
            self.message.emit(str(error))
            self._update_selection()
            return
        if areas is not None:
            self._after_edit(areas)

    @Slot(str, "QVariant")
    def setSelectionProperty(self, name, value):
        if not self._selection:
            return
        if hasattr(value, "toVariant"):
            value = value.toVariant()
        if name in ("color", "fill"):
            value = [round(float(v), 4) for v in value]
        self._apply(self._selection, name, value)

    @Slot()
    def clearSelection(self):
        self._selection = []
        self._update_selection()

    # --- scale ---
    @Slot(str, str, result=str)
    def calibrate(self, length, unit):
        """Set the scale of the page from the two points. Returns why it could not, or ""."""
        if not self._calibration:
            return "Draw a line of known length first."
        pno, a, b = self._calibration
        try:
            scale = Scale.from_calibration(a, b, parse_length(length, unit), unit)
            self.document.set_scale(scale, page=pno)
        except Exception as error:
            return str(error)
        self._calibration = None
        self._after_edit({})
        self.setTool("select")
        return ""

    @Slot(str)
    def usePreset(self, name):
        if self.document and name in PRESETS:
            self._calibration = None
            self.document.set_scale(PRESETS[name], page=self.view.currentPage)
            self._after_edit({})

    # --- what is drawn over the pages ---
    def _update_selection(self):
        self._info = editor.info(self.document, self._selection) if self.document and self._selection else {}
        self._outlines, self._handles, self._handle_kind = [], [], ""
        if self.document and self._selection:
            items = editor.selected(self.document, self._selection)
            for m in items:
                if m.kind in ("Line", "Polygon", "PolyLine") and m.subject != "Cloud":
                    points, closed = m.points(), m.kind == "Polygon"
                elif turn.angle(m):
                    points, closed = turn.corners(m), True
                else:
                    r = m.rect
                    points, closed = [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)], True
                self._outlines.append((m.page_no, points, closed))
            if len(items) == 1:
                m = items[0]
                self._handle_kind = editor.can_resize(m)
                if self._handle_kind == "points":
                    self._handles = [self.view.page_to_world(m.page_no, p) for p in m.points()]
                elif self._handle_kind == "box":
                    r = m.rect
                    self._handles = [self.view.page_to_world(m.page_no, (r.x0 + fx * r.width, r.y0 + fy * r.height))
                                     for fx, fy in editor.HANDLES]
        self.selectionChanged.emit()
        self._build_overlay()

    def _world_path(self, pno, points, closed):
        out = [self.view.page_to_world(pno, p) for p in points]
        if closed and out:
            out.append(out[0])
        return [[float(x), float(y)] for x, y in out]

    def _build_overlay(self):
        outlines = [self._world_path(*o) for o in self._outlines]
        handles = [list(h) for h in self._handles]
        preview, label, marquee, offset = [], "", [], [0.0, 0.0]
        label_x = label_y = 0.0
        drag = self._drag
        if drag and drag.get("moved"):
            if drag["kind"] == "move":
                offset = list(drag["delta"])
                handles = []
            elif drag["kind"] == "marquee":
                r = fitz.Rect(drag["from"], drag["to"]).normalize()
                marquee = [*self.view.page_to_world(drag["page"], (r.x0, r.y0)), r.width, r.height]
            elif "to" in drag:
                shape = self._dragged_geometry(drag)
                if drag["kind"] == "points":
                    preview = self._world_path(drag["page"], shape, drag["closed"])
                else:
                    x0, y0, x1, y1 = shape
                    preview = self._world_path(drag["page"], [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True)
                outlines, handles = [], []
        if self._draft and self.document:
            pno, points = self._draft
            tool = self._tool
            shown = list(points)
            pointer = self._pointer[2] if self._pointer else None
            waiting = tool in editor.CLICK_TOOLS or (not drag and (tool in editor.TWO_POINT or tool == "callout"))
            if pointer and waiting:
                shown.append(pointer)
            if tool == "callout":
                if len(shown) > 2:
                    path, closed = editor.outline(tool, shown[1:])
                    preview = self._world_path(pno, path, closed)
                    outlines = [self._world_path(pno, shown[:2], False)]
                else:
                    preview = self._world_path(pno, shown, False)
            else:
                path, closed = editor.outline(tool, shown)
                preview = self._world_path(pno, path, closed)
            label = editor.running_value(self.document, pno, tool, shown)
            if label and self._pointer:
                label_x, label_y = self._pointer[0] + 14, self._pointer[1] + 16
        self._overlay = {"outlines": outlines, "handles": handles, "preview": preview, "label": label,
                         "labelX": label_x, "labelY": label_y, "marquee": marquee, "dx": offset[0], "dy": offset[1]}
        self.overlayChanged.emit()

    @Property("QVariantList", notify=selectionChanged)
    def selectionBounds(self):
        """[x, y, width, height] in world units around the selection, or []."""
        points = [p for o in self._outlines for p in self._world_path(*o)]
        if not points:
            return []
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]

    # --- markups list ---
    @Slot(bool)
    def setMarkupsOpen(self, value):
        self._markups_open = value
        self._refresh_marks()

    def _refresh_marks(self):
        if not self._markups_open:
            return
        if not self.document:
            self.marks.reset([])
            self.totals.reset([])
            return
        self.marks.sync(editor.rows(self.document))
        self.totals.sync([{"key": i, **t} for i, t in enumerate(editor.totals(self.document))])
        self.markupsChanged.emit()

    @Slot(int, int)
    def goToMarkup(self, pno, xref):
        m = self.document and editor.find(self.document, pno, xref)
        if not m:
            return
        self.view.go_to(pno, tuple(m.rect))
        self._selection = editor.with_group(self.document, pno, xref)
        self._update_selection()

    # --- search ---
    @Slot(str)
    def search(self, query):
        self._search_id += 1
        self._search_query = query = query.strip()
        self._hits = {}
        rows = []
        needle = query.casefold()
        for ident, title, key, _ in COMMANDS:
            if (not query or needle in title.casefold()) and (self.document or ident not in NEEDS_DOCUMENT):
                if ident != "search":
                    rows.append({"key": "c:" + ident, "section": "Commands", "title": title, "detail": key, "page": -1})
        rows = rows[:6 if query else 8]
        if query and self.document:
            for row in editor.markup_matches(self.document, query, 12):
                rows.append({"key": "m:" + row["key"], "section": "Markups", "title": row["name"],
                             "detail": f"Page {row['page'] + 1}", "page": row["page"]})
            self.view.service.search(self._search_id, query)
        self.results.reset(rows)

    def _found(self, ident, hits):
        if ident != self._search_id or not self.document:
            return
        rows = list(self.results.rows)
        for pno, rect, snippet in hits:
            key = f"t:{len(self._hits)}"
            self._hits[key] = (pno, rect)
            rows.append({"key": key, "section": "Text on pages", "title": " ".join(snippet.split()),
                         "detail": f"Page {pno + 1}", "page": pno})
        self.results.sync(rows)

    @Slot(str)
    def activateResult(self, key):
        kind, _, rest = key.partition(":")
        if kind == "c":
            self.run(rest)
        elif kind == "m" and self.document:
            pno, xref = map(int, rest.split(":"))
            self.goToMarkup(pno, xref)
        elif kind == "t" and key in self._hits:
            pno, rect = self._hits[key]
            self.view.go_to(pno, rect)
            x, y = self.view.page_to_world(pno, rect[:2])
            self._selection = []
            self._update_selection()
            self._overlay = {**self._overlay, "marquee": [x, y, rect[2] - rect[0], rect[3] - rect[1]]}
            self.overlayChanged.emit()

    def shutdown(self):
        self.view.shutdown()
        if self.document:
            self.document.clear_history()
            self.document.doc.close()
            self.document = None
