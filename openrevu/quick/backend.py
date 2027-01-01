"""What QML talks to: the open document, the current tool, the pointer and the selection."""
from __future__ import annotations

import math
import os
import time
from collections import OrderedDict
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import Property, QObject, QStandardPaths, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QGuiApplication, QTextBlockFormat, QTextCursor

from openrevu import markup_shapes, measure_extend, measure_style, quantities, turn
from openrevu.core import Scale, parse_length
from openrevu.filesafety import FileChangedError, PasswordRequired, same_file
from openrevu.scale_setup import PRESETS

from . import clip, editor, grab, images, snapping, textbox
from .claude import Claude
from .commands import COMMANDS, NEEDS_DOCUMENT
from .dropper import Dropper
from .edgeslide import EdgeSlide
from .fillin import Forms
from .models import Rows
from .page_ops import PAGE_SIZES
from .page_tools import PageTools
from .render import RenderService
from .scaleflow import ScaleFlow
from .settings import Settings
from .stamps import Stamps
from .textselect import PageText
from .updates import Updates
from .view import PageView

SLOP = 4          # screen pixels before a press becomes a drag
GRAB = 8          # screen pixels around a handle or point
HANDLES_OUT, SMALL_BOX = 7, 44      # screen pixels, also in PageView.qml
TYPE_HERE = "Type, then click outside"
ZOOM_DRAG = 100   # screen pixels up or down that double or halve the zoom
ZOOM_STEP = 1.25  # one click of + or - on the zoom box
SNAP = 9          # screen pixels within which a corner or a crossing takes the pointer
SNAP_LINE = 6     # and a line
SNAP_PAGES = 8    # pages whose lines are kept
TEXT_PAGES = 30   # pages whose text is kept for selecting
NO_TEXT = "No selectable text on this page"
MAX_NEW_PAGES = 500


def local_path(value) -> str:
    if isinstance(value, QUrl):
        return value.toLocalFile() if value.isLocalFile() else value.toString()
    value = str(value)
    return QUrl(value).toLocalFile() if value.startswith("file:") else value


class Tab:
    """One open document and where it was left."""

    def __init__(self, ident, document, password=None, source="", untitled="", folder=""):
        self.id, self.document, self.password = ident, document, password
        self.source = source            # the picture it was made from, until it has been saved as a PDF
        self.untitled, self.folder = untitled, folder    # of a new blank document: its name, and where to save it
        self.selection: list = []
        self.text = None                # what is selected of the page text
        self.pages: set = set()         # picked in the sidebar
        self.anchor = 0                 # where a Shift-click starts from

    @property
    def name(self) -> str:
        path = self.document.path or self.source
        return Path(path).stem if path else self.untitled or "Untitled"

    @property
    def save_path(self) -> str:
        """Where Save As starts."""
        if self.document.path:
            return self.document.path
        if self.source:
            return str(Path(self.source).with_suffix(".pdf"))
        return str(Path(self.folder) / f"{self.untitled}.pdf") if self.untitled else ""

    def holds(self, path) -> bool:
        return same_file(path, self.document.path) or same_file(path, self.source)

    def close(self):
        self.document.clear_history()
        self.document.doc.close()


class Backend(QObject):
    stateChanged = Signal()
    toolChanged = Signal()
    selectionChanged = Signal()
    overlayChanged = Signal()
    textChanged = Signal()
    draftSizeChanged = Signal()
    zoomBoxChanged = Signal()
    movableChanged = Signal()
    cueChanged = Signal()
    snappingChanged = Signal()
    appearanceChanged = Signal()
    markupsChanged = Signal()
    message = Signal(str)
    passwordNeeded = Signal(str, bool)          # path, the last try was wrong
    unlockQuestion = Signal(str, str)           # name, what it is protected against
    unsavedQuestion = Signal(str)
    replaceQuestion = Signal(str)
    scaleRequested = Signal(str)                # what was measured for calibration, or ""
    uiRequest = Signal(str)                     # things only the window can do
    aboutToSwitch = Signal()                    # another tab is about to be shown: finish what is being typed
    switched = Signal()                         # and now it is shown

    def __init__(self, parent=None):
        super().__init__(parent)
        self.document = None
        self.view = PageView(self)
        self.view.pageChanged.connect(self.stateChanged)
        self.view.moved.connect(self._view_moved)
        self.view.service.found.connect(self._found)
        self.view.service.text.connect(self._text_arrived)
        self._page_texts: OrderedDict = OrderedDict()      # (tab, page) -> PageText
        self._tsel = None               # {"page", "from", "to", "mode"}: the selected page text
        self._clicks: list = []         # the last two presses of the Pan tool
        self._zoom_box = None           # the point of the drawing the zoom box zooms about
        self._movable = False           # Pan is over a selected markup, which a drag would move
        self._locked = False            # the tool stays after placing
        self._placed: list = []         # the markups just placed, while they stay selected
        self._double = None             # (time, x, y) of a double-click on text
        self._tabs: list = []
        self._current = None
        self._next_tab = 0
        self._queue: list = []          # files waiting to be opened
        self._opening = False
        self._saving_as = None          # the tab the Save As dialog is for
        self._pasted = None             # (where markups were last pasted, how often there)
        self._copying = None            # and the tab the Save a Copy dialog is for
        self.tabs = Rows(["key", "name", "modified", "path"], self)
        self.stateChanged.connect(self._refresh_tabs)
        self.results = Rows(["key", "section", "title", "detail", "page"], self)
        self.marks = Rows(["key", "page", "xref", "name", "kind", "value", "color", "status"], self)
        self.totals = Rows(["key", "name", "value"], self)
        self._tool = "pan"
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
        self.settings = Settings()
        self._claude = Claude(self)
        self._stamps = Stamps(self)
        self._snapping = self.settings.get("snap", True) is not False
        self._snapper = None                            # the helper that reads lines, started when first wanted
        self._lines: OrderedDict = OrderedDict()        # (tab, page, rotation) -> snapping.PageSnap
        self._marks_at: dict = {}                       # (tab, page) -> (revision, snapping.MarkupPoints)
        self._cue = None                                # (world x, world y, kind) of what the pointer snapped to
        self._hover = None                              # where the pointer last was, to snap when lines arrive
        self.slide = EdgeSlide(self)
        saved = self.settings.get("appearance")
        self._appearance = saved if saved in ("system", "light", "dark") else "system"
        self._used_before = self.settings.get("folder") is not None      # as it was when the app started
        self._pending = None            # (tab, then, discard) while the unsaved-changes question is open
        self._replace = None            # (error, callable taking `force`)
        self._password_path = ""
        self._locked_tab = None         # the tab the question about unlocking is for, not shown yet
        self._calibration = None        # (page, p1, p2)
        self._search_id = 0
        self._search_query = ""
        self._hits: dict = {}
        self._markups_open = False
        self.scales = ScaleFlow(self)
        self.page_tools = PageTools(self)
        self.form_fields = Forms(self)
        self._dropper = Dropper(self)
        self._updates = Updates(self)
        self.reopen: list = []          # files that the next version opens again after an update
        self._build_overlay()

    # --- properties ---
    pageView = Property(QObject, lambda self: self.view, constant=True)
    claude = Property(QObject, lambda self: self._claude, constant=True)
    dropper = Property(QObject, lambda self: self._dropper, constant=True)
    stamps = Property(QObject, lambda self: self._stamps, constant=True)
    updates = Property(QObject, lambda self: self._updates, constant=True)
    tabRows = Property(QObject, lambda self: self.tabs, constant=True)
    tabIndex = Property(int, lambda self: self._tabs.index(self._current) if self._current else -1,
                        notify=stateChanged)
    savePath = Property(str, lambda self: self._save_path(), notify=stateChanged)
    saveUrl = Property(QUrl, lambda self: QUrl.fromLocalFile(self._save_path()), notify=stateChanged)
    saveFolder = Property(QUrl, lambda self: QUrl.fromLocalFile(str(Path(self._save_path()).parent)),
                          notify=stateChanged)
    searchResults = Property(QObject, lambda self: self.results, constant=True)
    markupRows = Property(QObject, lambda self: self.marks, constant=True)
    markupTotals = Property(QObject, lambda self: self.totals, constant=True)
    forms = Property(QObject, lambda self: self.form_fields, constant=True)
    pageTools = Property(QObject, lambda self: self.page_tools, constant=True)
    tileModel = Property(QObject, lambda self: self.view.tiles, constant=True)
    sheetModel = Property(QObject, lambda self: self.view.sheets, constant=True)
    scaling = Property(QObject, lambda self: self.scales, constant=True)
    edgeSlide = Property(QObject, lambda self: self.slide, constant=True)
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
    toolLocked = Property(bool, lambda self: self._locked, notify=toolChanged)
    snapping = Property(bool, lambda self: self._snapping, notify=snappingChanged)
    # just placed: the window must not move the page to show it beside the inspector
    selectionPlaced = Property(bool, lambda self: bool(self._placed) and self._selection == self._placed,
                               notify=selectionChanged)
    selection = Property("QVariantMap", lambda self: self._info, notify=selectionChanged)
    overlay = Property("QVariantMap", lambda self: self._overlay, notify=overlayChanged)
    textEdit = Property("QVariantMap", lambda self: self._text, notify=textChanged)
    draftSize = Property("QVariantList", lambda self: self._draft_size(), notify=draftSizeChanged)

    @Property(str, notify=stateChanged)
    def title(self):
        return self._current.name if self._current else ""

    def _save_path(self):
        tab = self._saving_as or self._current
        return tab.save_path if tab else ""

    @Property(str, notify=stateChanged)
    def filePath(self):
        return (self.document.path or "") if self.document else ""

    @Property(str, notify=stateChanged)
    def subtitle(self):
        if not self.document or not self.view.pages:
            return ""
        pno = min(self.view.currentPage, len(self.view.sheets.rows) - 1)
        number = self.view.sheets.rows[pno]["number"]
        label = number if number != str(pno + 1) else f"Page {number} of {len(self.view.pages)}"
        return f"{label} · {editor.scale_text(self.document, pno)}"

    def _set_appearance(self, value):
        if value in ("system", "light", "dark") and value != self._appearance:
            self._appearance = value
            self.settings.set("appearance", value)
            self.appearanceChanged.emit()

    appearance = Property(str, lambda self: self._appearance, _set_appearance, notify=appearanceChanged)

    @Property("QVariantList", constant=True)
    def commands(self):
        return [{"id": i, "title": t, "shortcut": k, "menu": m, "needsDocument": i in NEEDS_DOCUMENT}
                for i, t, k, m in COMMANDS]

    @Property("QVariantList", constant=True)
    def scalePresets(self):
        return list(PRESETS)

    @Property("QVariantList", constant=True)
    def pageSizes(self):
        return [name for name, _, _ in PAGE_SIZES]

    @Slot(result="QVariantMap")
    def newChoice(self):
        """The size and way round last chosen for a new PDF."""
        saved = self.settings.get("newSize")
        name, landscape = saved if isinstance(saved, list) and len(saved) == 2 else ("", False)
        names = self.pageSizes
        return {"size": names.index(name) if name in names else 0, "landscape": bool(landscape)}

    @Slot(int, bool, int)
    def newDocument(self, size, landscape, pages):
        """A new tab with blank pages. There is nothing to undo, and nothing to save until something is drawn."""
        if self._blocked() or not 0 <= size < len(PAGE_SIZES):
            return
        name, width, height = PAGE_SIZES[size]
        if landscape:
            width, height = height, width
        blank = fitz.open()
        for _ in range(min(max(pages, 1), MAX_NEW_PAGES)):
            blank.new_page(width=width, height=height)
        data = blank.tobytes()
        blank.close()
        self.settings.set("newSize", [name, landscape])
        taken = {t.name for t in self._tabs}
        number = 1
        while (untitled := f"Untitled {number}" if number > 1 else "Untitled") in taken:
            number += 1
        self._next_tab += 1
        tab = Tab(self._next_tab, self._from_bytes(data), untitled=untitled, folder=self._start_folder())
        self._tabs.append(tab)
        self._activate(tab)
        self.stateChanged.emit()

    # --- the walkthrough ---
    @Slot()
    def offerTour(self):
        """Show the walkthrough to someone new. Whoever has opened a file with an earlier version is not."""
        if self.settings.get("tourSeen") or self._used_before:
            return
        self.uiRequest.emit("tour")

    @Slot()
    def tourDone(self):
        self.settings.set("tourSeen", True)

    @Slot()
    def openSample(self):
        """A floor plan to look at and practise on, when nothing is open. It is in no file: saving asks where."""
        if self._tabs or self._blocked():
            return
        try:
            document = self._from_bytes((Path(__file__).parent / "sample.pdf").read_bytes())
            document.default_scale, document.page_scales = document._load_scales()
        except Exception as error:
            self.message.emit(f"Could not open the sample plan: {error}")
            return
        self._next_tab += 1
        tab = Tab(self._next_tab, document, untitled="Sample plan", folder=self._start_folder())
        self._tabs.append(tab)
        self._activate(tab)
        self.stateChanged.emit()

    @staticmethod
    def _from_bytes(data):
        """A document that is in no file yet."""
        document = editor.Drawing()
        document.doc.close()
        document.doc = fitz.open("pdf", data)
        document._invalidate_pages()
        return document

    def _start_folder(self):
        """Where a new document is offered to be saved: where the last file was, else Documents."""
        folder = self.settings.get("folder")
        if isinstance(folder, str) and os.path.isdir(folder):
            return folder
        return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())

    # --- tabs ---
    def _refresh_tabs(self):
        self.tabs.sync([{"key": t.id, "name": t.name, "modified": bool(t.document.modified),
                         "path": t.document.path or t.source} for t in self._tabs])

    def _activate(self, tab):
        """Show a tab (None: nothing is open), keeping the place of the one that was shown."""
        if tab is self._current:
            return
        self.aboutToSwitch.emit()
        self._leave()
        self._current = tab
        self.document = tab.document if tab else None
        self._search_id += 1
        self._search_query, self._hits = "", {}
        self.results.reset([])
        self.view.set_document(self.document, tab.password if tab else None, tab.id if tab else 0)
        before = self.page_tools.snapshot() if tab else None    # the pages as they were when it was left
        if tab and self.view.renew():               # its pages were changed while another tab was shown
            self.page_tools.follow(before)
            self._pages_changed()
            tab.text = None
        self._tsel = tab.text if tab and self._tool == "textSelect" else None
        if self._tsel:
            self._want_text(self._tsel["page"])
        self._selection = ([s for s in tab.selection if editor.find(self.document, *s)]
                           if tab and self._tool != "textSelect" else [])
        self._update_selection()
        self._refresh_marks()
        if not tab:
            self._tool, self._locked = "pan", False
            self.toolChanged.emit()
        self.page_tools.selectionChanged.emit()
        self.stateChanged.emit()
        self.switched.emit()

    def _finish_typing(self):
        """Put what is being typed into the document, before it is saved or asked whether it changed."""
        self.aboutToSwitch.emit()
        self.commitText(self._text.get("text", ""))

    def _leave(self):
        if not self._current:
            return
        self.commitText(self._text.get("text", ""))
        self._cancel_drag()
        self.closeZoomBox()
        self._dropper.stop()
        self._show_cue(None)
        self._stamps.hide_ghost()
        self.scales.leave()
        self._calibration = self._pointer = self._hover = None
        self._current.selection, self._selection = self._selection, []
        self._current.text, self._tsel = self._tsel, None
        self._clicks, self._double = [], None
        self._outlines, self._handles, self._handle_kind = [], [], ""

    def _remove(self, tab):
        index = self._tabs.index(tab)
        if tab is self._current:
            others = self._tabs[:index] + self._tabs[index + 1:]
            self._activate(others[min(index, len(others) - 1)] if others else None)
        self._tabs.remove(tab)
        self.view.forget(tab.id)
        self._drop_lines(tab.id)
        for key in [k for k in self._page_texts if k[0] == tab.id]:
            del self._page_texts[key]
        tab.close()
        self.stateChanged.emit()

    @Slot(int)
    def selectTab(self, index):
        if 0 <= index < len(self._tabs) and not self._blocked():
            self._activate(self._tabs[index])

    def _step_tab(self, step):
        if self._current:
            self.selectTab((self._tabs.index(self._current) + step) % len(self._tabs))

    @Slot(int)
    def closeTab(self, index):
        if 0 <= index < len(self._tabs) and not self._blocked():
            tab = self._tabs[index]
            if tab is self._current:
                self._finish_typing()
            self._guard(tab, lambda: self._remove(tab))

    # --- files ---
    def _blocked(self):
        """True while a question is open: the tab it is about must stay."""
        return bool(self._pending or self._replace or self._password_path or self._locked_tab or self._opening
                    or self.page_tools.waiting)

    def _guard(self, tab, then, discard=None):
        """Run `then` now, or after the person has answered about the unsaved changes of `tab`."""
        if not tab.document.modified:
            then()
            return True
        self._activate(tab)
        self._pending = (tab, then, discard or then)
        self.unsavedQuestion.emit(tab.name)
        return False

    @Slot(str)
    def answerUnsaved(self, answer):
        held, self._pending = self._pending, None
        if held is None:
            return
        tab, then, discard = held
        if answer == "save":
            self._activate(tab)
            if not tab.document.path:
                self._pending = held
                self._ask_save_as(tab)
                return
            self._save(tab.document.path, then=then)
        elif answer == "discard":
            discard()
        self._drain()

    @Slot(result=bool)
    def requestClose(self):
        """True if the window may close now."""
        return self._request_close(update=False)

    def closeForUpdate(self):
        """The same questions; once the window has closed, the new version takes over."""
        return self._request_close(update=True)

    def _request_close(self, update):
        if self._pending or self._replace:
            return False
        if self.page_tools.printing:
            self.message.emit("Printing is still going. Wait for it, or cancel it, before closing.")
            return False
        self._finish_typing()
        self._closing_for_update = update            # a Cancel needs nothing: the next request says it anew
        return self._close_all(set())

    def _close_all(self, discarded):
        """Ask about every changed tab in turn. Nothing is thrown away unless all of them are answered."""
        for tab in self._tabs:
            if tab.document.modified and tab not in discarded:
                def drop(tab=tab):
                    discarded.add(tab)
                    self._close_all(discarded)
                return self._guard(tab, lambda: self._close_all(discarded), drop)
        self._queue.clear()
        if self._closing_for_update:
            self.reopen = [tab.document.path for tab in self._tabs if tab.document.path]
            self._updates._say("swap")
        self.uiRequest.emit("close")
        return True

    @Slot("QVariant")
    def openFile(self, value):
        self.openFiles([value])

    @Slot("QVariantList")
    def openFiles(self, values):
        if hasattr(values, "toVariant"):
            values = values.toVariant()
        self._queue += [os.path.abspath(p) for p in map(local_path, values) if p]
        self._drain()

    def _drain(self):
        """Open the waiting files, each in its own tab, and show the last one."""
        if self._blocked():
            return
        self._opening = True
        shown, locked = None, ""
        try:
            while self._queue and not locked and not self._locked_tab:
                path = self._queue.pop(0)
                known = len(self._tabs)
                result = self._load(path, None)
                if result == "password":
                    locked = path
                elif result and len(self._tabs) > known and result.document.lock():
                    self._locked_tab = result
                elif result:
                    shown = result
            if shown:
                self._activate(shown)
                self.stateChanged.emit()
        finally:
            self._opening = False
        if locked:
            self._password_path = locked
            self.passwordNeeded.emit(os.path.basename(locked), False)
        elif self._locked_tab:
            self._ask_unlock()

    def _ask_unlock(self):
        tab = self._locked_tab
        text = f"It is protected against {tab.document.lock()}. The file itself changes only when you save."
        if tab.document.signed:
            text += " Its digital signature will no longer be valid."
        self.unlockQuestion.emit(tab.name, text)

    @Slot(bool)
    def answerUnlock(self, yes):
        tab, self._locked_tab = self._locked_tab, None
        if tab is None:
            return
        if yes:
            try:
                tab.document.unlock()
                tab.password = None
            except Exception as error:
                self.message.emit(f"Could not unlock {tab.name}: {error}")
        self._activate(tab)
        self.stateChanged.emit()
        self._drain()

    @Slot(str)
    def openWithPassword(self, password):
        path = self._password_path
        if not path:
            return
        result = self._load(path, password)
        if result == "password":
            self.passwordNeeded.emit(os.path.basename(path), True)
            return
        self._password_path = ""
        if result and result.document.lock():
            self._locked_tab = result
            self._ask_unlock()
            return
        if result:
            self._activate(result)
        self._drain()

    @Slot()
    def cancelPassword(self):
        self._password_path = ""
        self._drain()

    def _load(self, path, password):
        """The tab of a file, new or already open; "password" if one is needed, None if it cannot be opened."""
        for tab in self._tabs:
            if tab.holds(path):
                return tab
        source = ""
        try:
            if images.is_image(path):
                document = self._from_bytes(images.to_pdf(path))
                document.modified = True                    # it is not a PDF file yet
                source = path
            else:
                document = editor.Drawing(path, password)
            if document.page_count == 0:
                raise ValueError("the file has no pages")
        except PasswordRequired:
            return "password"
        except Exception as error:
            self.message.emit(f"Could not open {os.path.basename(path)}: {error}")
            return None
        return self._add_tab(path, document, password, source)

    def _add_tab(self, path, document, password=None, source=""):
        self.settings.set("folder", os.path.dirname(path))
        self._next_tab += 1
        tab = Tab(self._next_tab, document, password, source)
        self._tabs.append(tab)
        return tab

    @Slot()
    def save(self):
        if not self.document:
            return
        if not self.document.path:
            self._ask_save_as(self._current)
        else:
            self._save(self.document.path)

    def _ask_save_as(self, tab):
        self._activate(tab)
        self._saving_as = tab
        self.stateChanged.emit()
        self.uiRequest.emit("saveAs")

    @Slot("QVariant")
    def saveAs(self, value):
        path = local_path(value)
        if not path:
            self.cancelSaveAs()
            return
        tab, self._saving_as = self._saving_as or self._current, None
        if tab not in self._tabs:
            return
        then = None
        if self._pending and self._pending[0] is tab:
            then, self._pending = self._pending[1], None
        self._activate(tab)
        self._save(path, then=then)
        self._drain()

    @Slot()
    def cancelSaveAs(self):
        """The Save As dialog was closed: whatever was waiting for the save is off."""
        if self._pending and self._pending[0] is self._saving_as:      # not a question about another tab
            self._pending = None
        self._saving_as = None
        self._drain()

    def _cannot_write(self, path):
        """Why the shown document must not be written to `path`, or ""."""
        # Windows drops trailing dots and spaces from a name, and a link leads to another one
        real = os.path.realpath(path).rstrip(". ")
        if images.is_image(real):
            return "Choose a name ending in .pdf: a picture is never written over."
        if not real.lower().endswith(".pdf") and not same_file(path, self.document.path):
            return "Choose a name ending in .pdf."
        for tab in self._tabs:
            if tab is not self._current and tab.holds(path):
                return f"{tab.name} is open in another tab. Choose another name."
        return ""

    def _save(self, path, force=False, then=None):
        problem = self._cannot_write(path)
        if problem:
            self.message.emit(problem)
            return
        self._finish_typing()
        tab = self._current
        order, placed = self._selection_order(), self.selectionPlaced
        try:
            self.document.save(path, force=force)
        except FileChangedError as error:
            self._replace = (error, lambda e: self._on(tab, lambda: self._save(path, force=e, then=then)))
            self.replaceQuestion.emit(str(error))
            return
        except Exception as error:
            self.message.emit(f"Could not save: {error}")
            return
        self._current.source = ""
        self.settings.set("folder", os.path.dirname(os.path.abspath(path)))
        self.view.saved()
        self._restore_selection(order)                  # saving renumbers the objects in the file
        self._placed = list(self._selection) if placed else []
        self._update_selection()
        self._refresh_marks()
        self.stateChanged.emit()
        if then:
            then()

    def _on(self, tab, action):
        """Run `action` with `tab` shown, unless it has been closed."""
        if tab in self._tabs:
            self._activate(tab)
            action()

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
        tab, self._copying = self._copying or self._current, None
        if tab not in self._tabs or not path:
            return
        self._activate(tab)
        self._finish_typing()
        if same_file(path, self.document.path):
            self.message.emit("Choose another name: a copy cannot replace the open file.")
            return
        problem = self._cannot_write(path)
        if problem:
            self.message.emit(problem)
            return
        try:
            editor.save_copy(self.document, path, flatten=flatten, force=force)
        except FileChangedError as error:
            self._replace = (error, lambda e: self._on(tab, lambda: self.saveCopy(path, flatten, force=e)))
            self.replaceQuestion.emit(str(error))
        except Exception as error:
            self.message.emit(f"Could not save the copy: {error}")

    @Slot(bool)
    def answerReplace(self, yes):
        held, self._replace = self._replace, None
        if held and yes:
            held[1](held[0])
        self._drain()

    # --- commands and tools ---
    @Slot(str)
    def run(self, command):
        if command in NEEDS_DOCUMENT and not self.document:
            return
        view = self.view
        if command == "tool:stamp":
            self.uiRequest.emit("stamps")               # a stamp is picked from the list, then placed
        elif command.startswith("tool:"):
            self.setTool(command[5:])
        elif command in ("undo", "redo"):
            self._history(command)
        elif command == "new":
            if not self._blocked():
                self.uiRequest.emit("new")
        elif command.startswith("rotate"):
            pages = range(self.document.page_count) if command.startswith("rotateAll") else self.page_tools.pages()
            self._rotate(pages, -90 if command.endswith("Left") else 90 if command.endswith("Right") else 180)
        elif command == "claude":
            self._claude.toggle()
        elif self.page_tools.takes(command):
            self.page_tools.run(command)
        elif command == "delete":
            self.deleteSelection()
        elif command == "duplicate":
            self.duplicate()
        elif command == "copy":
            self.copy()
        elif command == "cut":
            self.copyMarkups(cut=True)
        elif command in ("paste", "pasteInPlace"):
            self.paste(command == "pasteInPlace")
        elif command == "selectAll" and self._tool == "textSelect":
            self._select_all_text()
        elif command == "selectAll":
            self._selection = [(view.currentPage, m.xref) for m in editor.markups(self.document, view.currentPage)]
            self._update_selection()
        elif command == "save":
            self.save()
        elif command == "saveAs":
            self._ask_save_as(self._current)
        elif command in ("saveCopy", "flattenCopy"):
            self._copying = self._current              # the dialog is for this tab, whatever is shown later
            self.uiRequest.emit(command)
        elif command == "closeTab":
            self.closeTab(self.tabIndex)
        elif command in ("nextTab", "previousTab"):
            self._step_tab(1 if command == "nextTab" else -1)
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
        elif command in ("nextPage", "previousPage"):
            view.page_step(1 if command == "nextPage" else -1)
        elif command == "snap":
            self._toggle_snapping()
        elif command == "scale":
            self._calibration = None
            self.scales.reset()
            self.scaleRequested.emit("")
        elif command.startswith("appearance"):
            self.appearance = command[len("appearance"):].lower()
        else:
            self.uiRequest.emit(command)

    @Slot(str)
    def setTool(self, tool):
        if tool not in editor.TOOLS or (not self.document and tool != "pan"):
            return
        if tool == "stamp" and not self._stamps.chosen:
            return
        self._dropper.stop()
        self._stamps.hide_ghost()
        self.commitText(self._text.get("text", ""))
        self._cancel_drag()
        self.closeZoomBox()
        self._show_cue(None)
        self._clicks = []
        self.slide.stop()
        if tool != self._tool:
            self._locked = False
        self._tool = tool
        self._tsel = None
        if tool not in ("pan", "select"):
            self._selection = []
        if tool == "textSelect" and self.view.pages:
            self._want_text(self.view.currentPage)
        self.toolChanged.emit()
        self._update_selection()                        # which handles show depends on the tool
        if tool in editor.SNAPPING:
            self._want_lines(self.view.currentPage)

    @Slot(str)
    def lockTool(self, tool):
        """Keep a tool after placing with it, until another is chosen or Esc."""
        self.setTool(tool)
        if self._tool == tool and tool not in editor.POINTING:
            self._locked = True
            self.toolChanged.emit()

    @Slot()
    def escape(self):
        if self._dropper.active:
            self._dropper.stop()
        elif self._text.get("active"):
            self.cancelText()
        elif self.form_fields.typing:
            self.form_fields.cancel()
        elif self._zoom_box:
            self.closeZoomBox()
        elif self._drag:
            self._cancel_drag()
            self.form_fields.unpick()
        elif self.form_fields.chosen:
            self.form_fields.unpick()
        elif self.page_tools.selected:
            self.page_tools.clear()
        elif self._draft:
            self._draft = None
            self._build_overlay()
        elif self.selectedText or (self._tsel and self._page_text(self._tsel["page"]) is None):
            self._tsel = None                       # one that shows nothing must not take the key
            self._build_overlay()
        elif self._selection:
            self._selection = []
            self._update_selection()
        elif self._tool != "pan":
            self.setTool("pan")

    # --- what new markups look like ---
    def _defaults(self, kind):
        value = self.settings.get("default/" + kind)
        value = dict(value) if isinstance(value, dict) else {}
        if kind in editor.MEASURES:
            value["format"] = self._styles().get(editor.MEASURES[kind])
        return value

    def _styles(self):
        """The ways of writing lengths (1), areas (2) and volumes (3) that were last chosen."""
        return {dim: self.settings.get(f"format/{dim}") for dim in (1, 2, 3)}

    def _keep_style(self, items, style):
        for m in items:
            r = m.measurement() and quantities.reported(m)
            if r and r[0] in quantities.DIMS:
                self.settings.set(f"format/{quantities.DIMS[r[0]]}", style)
                return

    @Slot(QObject, float)
    def setLineHeight(self, document, height):
        """Space the lines of the text editor as they will be on the page; TextArea has no property for it."""
        text = document.textDocument()
        cursor = QTextCursor(text)
        join = text.isUndoAvailable()               # undone together with the letter that changed the size
        if join:
            cursor.joinPreviousEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        spacing = QTextBlockFormat()
        spacing.setLineHeight(height, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
        cursor.mergeBlockFormat(spacing)
        if join:
            cursor.endEditBlock()

    @Slot()
    def setAsDefault(self):
        """New markups of the selected one's type take its colour, line, opacity and font size."""
        items = editor.selected(self.document, self._selection) if self.document else []
        box = textbox.one_box(items)
        m = box[0] if box else items[0] if len(items) == 1 else None
        kind = m and editor.type_of(m)
        if not kind:
            return
        self.settings.set("default/" + kind, editor.defaults_of(m))
        if m.measurement():
            self._keep_style([m], measure_style.current(m))
        self.message.emit(f"New {'text box' if kind == 'text' else kind} markups will look like this one.")

    # --- snapping ---
    def _toggle_snapping(self):
        self._snapping = not self._snapping
        self.settings.set("snap", self._snapping)
        self._show_cue(None)
        if self._snapping and (self._tool in editor.SNAPPING or self._handle_kind in ("box", "points")):
            self._want_lines(self.view.currentPage)
        self.snappingChanged.emit()
        self.message.emit("Snapping on" if self._snapping else "Snapping off")

    def _line_key(self, pno):
        return self._current.id, pno, self.document._page(pno).rotation

    def _want_lines(self, pno):
        """Have the helper read the lines of a page, unless they are here already."""
        if not (self._snapping and self._current and 0 <= pno < len(self.view.pages)):
            return
        key = self._line_key(pno)
        if key in self._lines:
            self._lines.move_to_end(key)
            return
        if self._snapper is None:
            self._snapper = RenderService(self, slot_size=1024)         # it draws nothing
            self._snapper.snapped.connect(self._lines_arrived)
        tab = self._current
        if self._snapper.key != tab.id:
            def data():                     # saving it out takes a while, so only when the pages have changed
                doc = tab.document.doc
                if doc.stream is not None and not self.view.reshaped(tab.id):
                    return bytes(doc.stream)
                return doc.tobytes()
            self._snapper.open(tab.id, data, tab.password)
        self._snapper.want_snap(pno, key[2])

    def _lines_arrived(self, tab, pno, rotation, data):
        self._lines[tab, pno, rotation] = snapping.PageSnap(data)
        while len(self._lines) > SNAP_PAGES:
            self._lines.popitem(last=False)
        if self._hover:                             # the pointer is waiting on this page: snap it now
            self.pointerMoved(*self._hover)

    def _drop_lines(self, tab):
        for store in (self._lines, self._marks_at):
            for key in [k for k in store if k[0] == tab]:
                del store[key]
        if self._snapper:
            self._snapper.forget(tab)

    def _markup_points(self, pno):
        key = self._current.id, pno
        stamp = self.document.revision, self.document.generation
        held = self._marks_at.get(key)
        if not held or held[0] != stamp:
            held = self._marks_at[key] = stamp, snapping.MarkupPoints(self.document, pno)
        return held[1]

    def _snap(self, pno, point, modifiers, dragged=0):
        """Where a point put at `point` goes: what it snaps to, or `point` itself. Shows the cue. `dragged` is the
        markup being reshaped, which cannot snap to itself."""
        if not self._snapping or modifiers & Qt.AltModifier.value:
            self._show_cue(None)
            return point
        self._want_lines(pno)
        radius = SNAP / self.view.zoom
        lines = self._lines.get(self._line_key(pno))
        found = lines.nearest(point, radius, SNAP_LINE / self.view.zoom) if lines else None
        mark = self._markup_points(pno).nearest(point, radius, dragged)
        if mark and (not found or found[1] in ("mid", "line") or mark[0] < math.dist(point, found[0])):
            found = mark[1], "end"
        width, height = self.view.pages[pno][2:]
        if not found or not (-0.01 <= found[0][0] <= width + 0.01 and -0.01 <= found[0][1] <= height + 0.01):
            self._show_cue(None)
            return point
        self._show_cue((*self.view.page_to_world(pno, found[0]), found[1]))
        return found[0]

    def _snaps_here(self):
        """Whether the point under the pointer is one the current tool places."""
        if self._tool not in editor.SNAPPING or self._text.get("active"):
            return False
        return self._tool != "callout" or not self._draft            # its tip, not its box

    def _snap_handle(self, drag, point, modifiers):
        """Where the pointer counts as being while a handle is dragged, so that what the handle moves lands on
        what it snapped to, however far off centre it was taken hold of."""
        gx, gy = drag["from"]
        if drag["kind"] == "points":
            hx, hy = drag["points"][drag["handle"]]
            wanted = self._snap(drag["page"], (hx + point[0] - gx, hy + point[1] - gy), modifiers, drag["xref"])
            if not self._cue:
                return point
            return gx + wanted[0] - hx, gy + wanted[1] - hy
        # A box handle sits on the annotation's box; what is drawn lies a little inside it.
        fx, fy = editor.HANDLES[drag["handle"]]
        inner, frame = drag["inner"], drag["frame"]
        hx, hy = inner[0] + fx * (inner[2] - inner[0]), inner[1] + fy * (inner[3] - inner[1])
        wanted = self._snap(drag["page"], (hx + point[0] - gx, hy + point[1] - gy), modifiers, drag["xref"])
        if not self._cue:
            return point
        move = [wanted[0] - hx, wanted[1] - hy]
        for axis, f in enumerate((fx, fy)):
            if frame and f != .5:                   # its points are stretched, so the gap to them is too
                edge, other = (frame[axis], frame[axis + 2]) if f == 0 else (frame[axis + 2], frame[axis])
                drawn = inner[axis] if f == 0 else inner[axis + 2]
                if abs(drawn - other) > 1e-6:
                    move[axis] *= (edge - other) / (drawn - other)
        return gx + move[0], gy + move[1]

    def _show_cue(self, cue):
        if cue != self._cue:
            self._cue = cue
            self.cueChanged.emit()

    @Property("QVariantMap", notify=cueChanged)
    def snapCue(self):
        x, y, kind = self._cue or (0.0, 0.0, "")
        return {"x": float(x), "y": float(y), "kind": kind}

    @Slot()
    def pointerLeft(self):
        self._dropper.left()
        self.slide.stop()
        self._hover = None
        self._stamps.hide_ghost()
        self._show_cue(None)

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
        if self._dropper.active:
            self._dropper.press(x, y)
            return
        if self._dropper.again(x, y):
            return
        self.page_tools.clear()                     # back on the drawing
        if self._text.get("active") or self._zoom_box:         # this click only finishes that
            self.commitText(self._text.get("text", ""))
            self.closeZoomBox()
            self._clicks, self._drag = [], None
            return
        self.form_fields.commit()                        # this click may be on the next field
        shift = bool(modifiers & Qt.ShiftModifier.value)
        self._hover = (x, y, modifiers)
        if self._tool != "pan":
            self._clicks = []
        if self._tool == "pan":
            before = list(self._selection), list(self._placed)
            held = not shift and self._press_handle(x, y)
            self._clicks = [*self._clicks[-1:], (x, y, self.view.to_world(x, y), before, held)]
            if not held:
                where = None if shift else self._on_selected(x, y)
                if where:                               # let go without dragging, it is a click all the same
                    self._drag = {"kind": "move", "page": where[0], "from": where[1], "screen": (x, y),
                                  "moved": False, "delta": (0.0, 0.0), "click": True}
                else:
                    self._drag = {"kind": "pan", "screen": (x, y), "last": (x, y), "moved": False, "shift": shift}
        elif self._tool == "textSelect":
            self._press_text(x, y, shift)
        elif self._tool == "select":
            self._press_select(x, y, shift)
        else:
            self._press_tool(x, y, modifiers)
        self._build_overlay()

    @Slot(float, float, int, result=bool)
    def pressRight(self, x, y, modifiers=0):
        """The right button with Pan or Select: dragging it draws a box that picks the markups it touches."""
        if self._dropper.active:
            self._dropper.stop()
            return False
        if not self.document or self._tool not in ("pan", "select") or self._drag:
            return False
        self.page_tools.clear()
        if self._text.get("active") or self._zoom_box:
            self.commitText(self._text.get("text", ""))
            self.closeZoomBox()
        where = self.view.page_at(*self.view.to_world(x, y), nearest=True)      # it may start beside the page
        if where is None:
            return False
        pno, point = self._point(x, y, where[0])
        self._clicks = []
        self._drag = {"kind": "marquee", "page": pno, "from": point, "to": point, "screen": (x, y), "moved": False,
                      "keep": list(self._selection) if modifiers & Qt.ShiftModifier.value else []}
        return True

    def _handles_out(self):
        """How far (screen pixels) the handles stand off a small text box, so that its words can be read and it can
        be taken hold of to move it. PageView draws them by the same rule."""
        if self._handle_kind != "textbox":
            return 0
        (x0, y0), (x1, y1) = self._handles[0], self._handles[4]
        return HANDLES_OUT if min(x1 - x0, y1 - y0) * self.view.zoom < SMALL_BOX else 0

    def _press_handle(self, x, y):
        """Start dragging the handle under the pointer. False if there is none."""
        out = self._handles_out()
        for i, (hx, hy) in enumerate(self._handles):
            sx, sy = self.view.to_screen(hx, hy)
            if out:
                fx, fy = editor.HANDLES[i]
                sx, sy = sx + (2 * fx - 1) * out, sy + (2 * fy - 1) * out
            if abs(sx - x) <= GRAB and abs(sy - y) <= GRAB:
                if self._handle_kind == "textbox":
                    self._press_box_handle(x, y, i)
                    return True
                pno, xref = self._selection[0]
                m = editor.find(self.document, pno, xref)
                if i == 2 and measure_extend.can_extend(m):
                    return self._press_extend(x, y, m)
                self._drag = {"kind": self._handle_kind, "page": pno, "xref": xref, "handle": i,
                              "from": self._point(x, y, pno)[1], "rect": tuple(m.rect),
                              "points": m.points() if self._handle_kind == "points" else [], "moved": False,
                              "screen": (x, y), "closed": m.kind == "Polygon",
                              "pulled": measure_extend.extension(m)}
                if self._handle_kind == "box":
                    # pen strokes and text boxes are not snapped
                    self._drag["keep"] = m.kind == "Stamp"
                    self._drag["snaps"] = m.kind not in ("Ink", "FreeText", "Stamp")
                    if self._drag["snaps"]:
                        self._drag["inner"] = snapping.base_rect(m)
                        self._drag["frame"] = snapping.vertex_bounds(m)
                return True
        return False

    def _press_extend(self, x, y, m):
        """Take the handle in the middle of a length's line. False where the line is too short to have one."""
        a, b = (self.view.page_to_screen(m.page_no, p) for p in m.points())
        if math.dist(a, b) < 5 * GRAB:
            return False
        self._drag = {"kind": "extend", "page": m.page_no, "xref": m.xref, "from": self._point(x, y, m.page_no)[1],
                      "points": m.points(), "base": measure_extend.extension(m), "moved": False, "screen": (x, y)}
        return True

    def _extension(self, drag):
        nx, ny = measure_extend.normal(drag["points"])
        dx, dy = drag["to"][0] - drag["from"][0], drag["to"][1] - drag["from"][1]
        return drag["base"] + dx * nx + dy * ny

    def _press_select(self, x, y, shift):
        if not shift and self._press_handle(x, y):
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
                          "moved": False, "keep": list(self._selection), "click": not shift}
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

    def _on_selected(self, x, y):
        """(page, point) when the pointer is on one of the selected markups, else None."""
        where = self._selection and self._point(x, y)
        if not where:
            return None
        here = [s for s in self._selection if s[0] == where[0]]
        hit = any(grab.on(m, where[1], self._tol()) for m in editor.selected(self.document, here))
        return where if hit else None

    movable = Property(bool, lambda self: self._movable, notify=movableChanged)

    def _set_movable(self, value):
        if value != self._movable:
            self._movable = value
            self.movableChanged.emit()

    def _click(self, x, y, shift):
        """A click of the Pan tool that did not drag: it fills in a form field or picks the markup under it."""
        if not shift and self.form_fields.click(x, y):
            return
        where = self._point(x, y)
        xref = where and editor.hit(self.document, where[0], where[1], self._tol())
        if xref is None:
            if not shift:
                self._selection = []
        else:
            group = editor.with_group(self.document, where[0], xref)
            if not shift:
                self._selection = group
            elif (where[0], xref) in self._selection:
                self._selection = [s for s in self._selection if s not in group]
            else:
                self._selection += [s for s in group if s not in self._selection]
        self._update_selection()

    def _pages_changed(self):
        """The pages themselves changed (turned, added): forget what was read from them."""
        for key in [k for k in self._page_texts if self._current and k[0] == self._current.id]:
            del self._page_texts[key]
        self._tsel = None
        self._hits = {}                             # found places are in the old coordinates
        self.closeZoomBox()
        self._show_cue(None)
        if self._current:
            self._drop_lines(self._current.id)

    def _renew_pages(self):
        """After a step that may have turned pages: lay them out and draw them again."""
        before = self.page_tools.snapshot()
        if not self.view.renew():
            self.view.refresh_rows()                # their names may have changed
            return
        self.page_tools.follow(before)
        self._pages_changed()
        if self._tool == "textSelect":
            self._want_text(self.view.currentPage)
        if self._search_query:
            self.search(self._search_query)

    # --- pages ---
    @Slot(str, result=bool)
    def goToPage(self, text):
        """Show the page with this label, or else with this number. False if there is none."""
        text = text.strip().casefold()
        rows = self.view.sheets.rows
        found = next((i for i, row in enumerate(rows) if row["number"].casefold() == text), None)
        if found is None and text.isdigit() and 1 <= int(text) <= len(rows):
            found = int(text) - 1
        if found is None:
            return False
        self.view.go_to(found)
        return True

    @Slot(int, result=str)
    def pageLabel(self, pno):
        """What the page is called: its label, or its number."""
        rows = self.view.sheets.rows
        return rows[pno]["number"] if 0 <= pno < len(rows) else ""

    def edit_pages(self, action, areas=None, raise_errors=False):
        """Run `action(document)`, a change to the pages themselves, as the window needs it done: what is half done
        is put away first, and afterwards the screen is drawn again. `areas` is where markups changed too (None:
        anywhere). Returns what `action` did. A failure is shown to the person and gives None; with `raise_errors`
        it is raised to the caller instead."""
        if not self.document or self._blocked():
            if raise_errors:
                raise RuntimeError("there is no document, or a question is waiting for an answer")
            return None
        self._finish_typing()
        self._cancel_drag()                         # and whatever was half drawn
        self._calibration = self._pointer = self._double = None
        self._clicks, self._selection = [], []
        self._update_selection()
        try:
            return action(self.document)
        except Exception as error:
            if raise_errors:
                raise
            text = str(error)
            self.message.emit(text[:1].upper() + text[1:])
            return None
        finally:
            self._renew_pages()                     # also after a failure: the document was opened again
            self._after_edit(areas)

    def _rotate(self, pages, degrees):
        pages = list(pages)
        self.edit_pages(lambda document: document.rotate_pages(pages, degrees), areas={})

    @Slot(int, int)
    def rotatePages(self, page, degrees):
        """Turn one page, or with -1 all of them, as one undo step."""
        if self.document and -1 <= page < self.document.page_count:
            self._rotate(range(self.document.page_count) if page < 0 else [page], degrees)

    # --- page text ---
    def _page_text(self, pno):
        """The text of a page, or None while it has not arrived."""
        return self._page_texts.get((self._current.id, pno)) if self._current else None

    def _want_text(self, pno):
        if self._current and self._page_text(pno) is None:
            self.view.service.want_text(pno)

    def _text_arrived(self, pno, lines):
        if not self._current:
            return
        self._page_texts[self._current.id, pno] = text = PageText(lines)
        if self._tsel and (self._current.id, self._tsel["page"]) in self._page_texts:
            self._page_texts.move_to_end((self._current.id, self._tsel["page"]))     # never drop the selected page
        while len(self._page_texts) > TEXT_PAGES:
            self._page_texts.popitem(last=False)
        if self._tsel and self._tsel["page"] == pno and not text:
            self._tsel = None
            self.message.emit(NO_TEXT)
        self._build_overlay()

    def _press_text(self, x, y, shift):
        where = self._point(x, y)
        if where is None:
            self._tsel = None
            return
        pno, point = where
        self._want_text(pno)
        text = self._page_text(pno)
        if text is not None and not text:
            self._tsel = None
            self.message.emit(NO_TEXT)
            return
        third, self._double = self._double, None
        if (third and time.monotonic() - third[0] < QGuiApplication.styleHints().mouseDoubleClickInterval() / 1000
                and math.hypot(third[1] - x, third[2] - y) <= GRAB):
            self._tsel = {"page": pno, "from": point, "to": point, "mode": "line"}
            return
        if shift and self._tsel and self._tsel["page"] == pno:
            found = self._text_range()
            if found and self._tsel["mode"] in ("word", "line", "all"):     # extend from what is selected
                self._tsel = {"page": pno, "from": None, "mode": "extend", "span": found[1:]}
            self._tsel["to"] = point
        else:
            self._tsel = {"page": pno, "from": point, "to": point, "mode": "char"}
        self._drag = {"kind": "text", "page": pno, "screen": (x, y), "moved": False}

    def _text_range(self):
        """(page text, start, end) of the selection, or None."""
        sel = self._tsel
        text = sel and self._page_text(sel["page"])
        if not text:
            return None
        if sel["mode"] == "extend":
            at = text.position(sel["to"])
            start, end = min(sel["span"][0], at), max(sel["span"][1], at)
        elif sel["mode"] == "all":
            start, end = 0, text.count
        elif sel["mode"] == "word":
            start, end = text.word(sel["from"])
        elif sel["mode"] == "line":
            start, end = text.line(sel["from"])
        else:
            start, end = sorted((text.position(sel["from"]), text.position(sel["to"])))
        return (text, start, end) if end > start else None

    def _select_all_text(self):
        pno = self.view.currentPage
        text = self._page_text(pno)
        if text is not None and not text:
            self.message.emit(NO_TEXT)
            return
        self._tsel = {"page": pno, "from": (0.0, 0.0), "to": (0.0, 0.0), "mode": "all"}
        self._want_text(pno)
        self._build_overlay()

    @Property(str, notify=overlayChanged)
    def selectedText(self):
        found = self._text_range()
        return found[0].text(*found[1:]) if found else ""

    @Slot()
    def copy(self):
        text = self.selectedText
        if text:
            QGuiApplication.clipboard().setText(text)
        else:
            self.copyMarkups()

    @Slot(str)
    def markText(self, kind):
        """Highlight, underline or strike out the selected text."""
        found = self._text_range()
        if not found or kind not in editor.TEXT_COLOURS:
            return
        pno = self._tsel["page"]
        try:
            _, areas = editor.mark_text(self.document, kind, pno, found[0].quads(*found[1:]), self._defaults(kind))
        except Exception as error:
            self.message.emit(str(error))
            return
        self._tsel = None
        self._after_edit(areas)
        self._build_overlay()

    def _press_box_handle(self, x, y, handle):
        box, leader = textbox.one_box(editor.selected(self.document, self._selection))
        size, pad, font = textbox.style(box)
        pno = box.page_no
        self._drag = {"kind": "textbox", "page": pno, "xref": box.xref, "leader": leader.xref if leader else 0,
                      "handle": handle, "from": self._point(x, y, pno)[1], "rect": tuple(box.rect), "size": size,
                      "pad": pad, "font": font, "text": box.comment, "turned": textbox.sideways(box),
                      "screen": (x, y), "moved": False}

    def _box_drag(self, drag):
        """(rectangle, font size) the text box would take if the drag ended here."""
        dx, dy = drag["to"][0] - drag["from"][0], drag["to"][1] - drag["from"][1]
        return textbox.drag(drag["rect"], drag["handle"], *editor.HANDLES[drag["handle"]], dx, dy, drag["size"],
                            drag["pad"], drag["font"], drag["text"], drag["turned"])

    def _press_tool(self, x, y, modifiers=0):
        tool = self._tool
        if tool in editor.FIELD_TOOLS:
            self.form_fields.press(x, y)
            return
        pno = self._draft[0] if self._draft else None
        where = self._point(x, y, pno)
        if where is None:
            return
        pno, point = where
        if tool in editor.CLICK_TOOLS and self._draft and len(self._draft[1]) >= 3:
            # on the pointer itself: snapping must not move a click away from the first point
            sx, sy = self.view.page_to_screen(pno, self._draft[1][0])
            if math.hypot(sx - x, sy - y) <= GRAB:
                self._show_cue(None)
                self._finish()
                return
        if self._snaps_here():
            point = self._snap(pno, point, modifiers)
            self._pointer = (x, y, point)
            # a corner reaches further than the first point does: landing on that point closes the shape too
            if (tool in editor.CLICK_TOOLS and self._draft and len(self._draft[1]) >= 3
                    and math.dist(point, self._draft[1][0]) <= 1 / self.view.zoom):
                self._show_cue(None)
                self._finish()
                return
        if tool in ("count", "note"):
            self._draft = (pno, [point])
            if tool == "count":
                self._finish()
            else:
                self._edit_text(pno, (point[0], point[1], point[0] + 180, point[1] + 48), "", create="note")
        elif tool in editor.CLICK_TOOLS:
            points = list(self._draft[1]) if self._draft else []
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
    @Slot(float, float, int)
    def pointerMoved(self, x, y, modifiers=0):
        if not self.document:
            return
        if self._dropper.active:
            self._dropper.moved(x, y)
            return
        self._hover = (x, y, modifiers)
        if self._tool == "stamp":
            self._move_ghost(x, y)
        drag = self._drag
        self._set_movable(bool(self._tool == "pan" and not drag and self._on_selected(x, y)))
        if drag and not drag["moved"]:
            sx, sy = drag["screen"]
            if math.hypot(x - sx, y - sy) < SLOP:
                return
            drag["moved"] = True
            if drag["kind"] == "move":
                self._lift(drag["page"])
            elif drag["kind"] == "textbox" and drag["handle"] in textbox.CORNERS:
                self.view.set_floating(drag["page"], {drag["xref"]})       # stretched as the corner is pulled
        self.form_fields.moved_over(x, y)
        if drag and drag["kind"] == "field":
            self.form_fields.dragged(x, y)
            return
        self.slide.pointer(x, y)                    # after the drag above is known to be one
        if drag and drag["kind"] == "pan":
            self.view.scroll_by(drag["last"][0] - x, drag["last"][1] - y)
            drag["last"] = (x, y)
            return
        if drag and drag["kind"] == "zoom":
            self.view.glide_zoom(2 ** ((drag["last"] - y) / ZOOM_DRAG), *drag["screen"], drag["world"], smooth=False)
            drag["last"] = y
            return
        if self._tool == "textSelect":
            hover = self._point(x, y, drag["page"] if drag else None)
            if hover:
                self._want_text(hover[0])
            if drag and self._tsel:                 # it is gone if the page turned out to have no text
                self._tsel["to"] = hover[1]
                self._build_overlay()
            return
        pno = drag["page"] if drag and "page" in drag else self._draft[0] if self._draft else None
        where = self._point(x, y, pno)
        if where is None:
            self._show_cue(None)                    # between pages
            return
        pno, point = where
        if drag and (drag["kind"] == "points" or drag.get("snaps")):
            point = self._snap_handle(drag, point, modifiers)
        elif self._snaps_here() and (not drag or drag["kind"] == "draw"):
            point = self._snap(pno, point, modifiers)         # before the first click too
        else:
            self._show_cue(None)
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
        elif drag and drag["kind"] in ("box", "points", "marquee", "textbox", "extend"):
            drag["to"] = point
        elif not self._draft:
            return
        self._build_overlay()

    def _move_ghost(self, x, y):
        """The chosen stamp under the pointer: at its natural size, or as large as has been dragged."""
        drag, draft = self._drag, self._draft
        where = self._point(x, y, draft[0] if draft else None)
        if where is None:
            self._stamps.hide_ghost()
            return
        pno, point = where
        sx, sy = drag["screen"] if drag else (x, y)
        if draft and drag and (drag["moved"] or math.hypot(x - sx, y - sy) >= SLOP):
            self._stamps.show_ghost(pno, draft[1][0], point)
        else:
            self._stamps.show_ghost(pno, point)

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
        if drag["kind"] == "pan":
            if not drag["moved"]:
                self._click(x, y, drag["shift"])
        elif drag["kind"] == "field":
            self.form_fields.dropped(drag)
        elif drag["kind"] == "zoom":
            if not drag["moved"]:
                self._open_zoom_box(drag["world"])
        elif drag["kind"] == "text":
            if not drag["moved"] and self._tsel and self._tsel["from"] == self._tsel["to"]:
                self._tsel = None                        # a plain click selects nothing
        elif drag["kind"] == "draw":
            if not self._draft:
                return
            pno, points = self._draft
            tool = self._tool
            if tool == "stamp":
                self._draft = None
                self._place_stamp(pno, points[0], points[-1] if drag["moved"] else None)
            elif tool == "callout":
                box = fitz.Rect(points[1], points[-1]).normalize()
                if box.width < 24 or box.height < 14:
                    box = fitz.Rect(points[1][0], points[1][1], points[1][0] + 150, points[1][1] + 36)
                self._edit_text(pno, tuple(box), "", create="callout", tip=points[0])
            elif tool == "text":
                box = fitz.Rect(points[0], points[-1]).normalize()
                dragged = box.width >= 24 and box.height >= 14
                if not dragged:
                    box = fitz.Rect(points[0][0], points[0][1], points[0][0] + 160, points[0][1] + 36)
                self._edit_text(pno, tuple(box), "", create="text", fill=dragged)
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
            elif drag.get("click"):
                self.form_fields.click(x, y)
        elif drag["moved"]:
            self._commit_drag(drag)
        elif drag.get("click"):
            self._click(x, y, False)
        if drag["kind"] in ("box", "points"):
            self._hover = None
            self._show_cue(None)
        self._build_overlay()

    def _commit_drag(self, drag):
        try:
            if drag["kind"] == "move":
                areas = editor.move(self.document, self._selection, *drag["delta"])
            elif drag["kind"] == "extend":
                if "to" not in drag:
                    return
                areas = editor.extend(self.document, drag["page"], drag["xref"], self._extension(drag))
            elif drag["kind"] == "textbox":
                if "to" not in drag:
                    return
                rect, size = self._box_drag(drag)
                areas = editor.resize_text(self.document, drag["page"], drag["xref"], rect, size, drag["leader"],
                                           editor.HANDLES[drag["handle"]])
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
        if drag.get("keep"):
            rect = editor.proportional(drag["rect"], rect, drag["handle"])
        return editor.resize(self.document, drag["page"], drag["xref"], rect) if commit else rect

    def _cancel_drag(self):
        drag, self._drag = self._drag, None
        self._show_cue(None)
        if drag and drag["kind"] in ("move", "textbox"):
            self.view.clear_floating(redraw={drag["page"]: [(0, 0, *self.view.pages[drag["page"]][2:])]})
        self._draft = None
        self._build_overlay()

    @Slot(float, float)
    @Slot(float, float, int)
    def doubleClick(self, x, y, modifiers=0):
        if not self.document or self._dropper.active or self._dropper.again(x, y):
            return
        if self._tool in ("pan", "select") and self.form_fields.over(x, y):
            return                                          # two clicks on a tick box: letting go is the second
        if self._tool == "pan":
            self._press_zoom(x, y)
            return
        if self._tool == "textSelect":
            self._drag = None
            where = self._point(x, y)
            if where:
                self._tsel = {"page": where[0], "from": where[1], "to": where[1], "mode": "word"}
                self._double = (time.monotonic(), x, y)
                self._want_text(where[0])
                self._build_overlay()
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
            self._cancel_drag()
            r = m.rect
            box = (r.x0, r.y0, r.x1, r.y1) if m.kind == "FreeText" else (r.x0, r.y0, r.x0 + 180, r.y0 + 48)
            self._edit_text(pno, box, m.comment, xref=m.xref)

    def _press_zoom(self, x, y):
        """The second press of a double-click with Pan. Held, dragging up or down zooms about this point; let go
        without dragging, the zoom box opens there."""
        self._drag = None                               # or letting go would count as another click
        clicks, self._clicks = self._clicks, []
        # not a double-click that began with another tool, closed something or took hold of a handle
        if len(clicks) < 2 or clicks[0][4] or math.hypot(clicks[0][0] - x, clicks[0][1] - y) > GRAB:
            return
        _, _, world, (selection, placed), _ = clicks[0]         # the first click may have selected and moved the page
        if self._selection != selection:
            self._selection, self._placed = selection, placed
            self._update_selection()
        self.view.set_reserve(0)
        self.view.set_headroom(0)
        self._drag = {"kind": "zoom", "screen": (x, y), "last": y, "world": world, "moved": False}

    # --- the zoom box ---
    @Property("QVariantMap", notify=zoomBoxChanged)
    def zoomBox(self):
        x, y = self._zoom_box or (0.0, 0.0)
        return {"active": self._zoom_box is not None, "x": float(x), "y": float(y)}

    def _open_zoom_box(self, world):
        self._zoom_box = world
        self.zoomBoxChanged.emit()

    @Slot()
    def closeZoomBox(self):
        if self._zoom_box:
            self._zoom_box = None
            self.zoomBoxChanged.emit()

    def _view_moved(self):
        """The zoom box goes when its point has been scrolled out of sight."""
        if not self._drag:                  # the page moved under a still pointer: the cue is no longer under it
            self._show_cue(None)
            if self._tool == "stamp" and self._stamps.ghost:
                self._move_ghost(*self._hover[:2]) if self._hover else self._stamps.hide_ghost()
        if self._zoom_box and not self.view.on_screen(*self._zoom_box):
            self.closeZoomBox()

    def _box_zoom(self, factor, smooth):
        if self._zoom_box:
            self.view.glide_zoom(factor, *self.view.to_screen(*self._zoom_box), self._zoom_box, smooth=smooth)

    @Slot(int)
    def zoomBoxStep(self, direction):
        self._box_zoom(ZOOM_STEP ** direction, not self._reduced_motion())

    @Slot(float)
    def zoomBoxDrag(self, up):
        """The pointer went `up` screen pixels while held inside the box."""
        self._box_zoom(2 ** (up / ZOOM_DRAG), False)

    @Slot(float, float)
    def middleDoubleClick(self, x, y):
        where = self.document and self.view.page_at(*self.view.to_world(x, y), nearest=True)
        if where:
            self.view.fit_page(pno=where[0])

    @Slot()
    def finish(self):
        """Enter: close the shape being drawn, or be done counting."""
        if self._tool == "count":
            self.setTool("pan")
        else:
            self._finish()

    def _finish(self, text=""):
        if not self._draft:
            return
        pno, points = self._draft
        tool = self._tool
        if not editor.enough(tool, points):
            return
        self._draft = None
        if tool == "scaleWindow":
            self.scales.picked(pno, points[0], points[-1])
        elif tool == "calibrate":
            self._calibration = (pno, points[0], points[-1])
            self.scaleRequested.emit(f"{math.dist(points[0], points[-1]) / 72:.2f} in on paper")
        else:
            self._create(tool, pno, points, text)
        self._build_overlay()

    def _create(self, tool, pno, points, text="", size=None):
        look = {**self._defaults(tool), **({"fontsize": size} if size else {})}
        try:
            xref, areas = editor.create(self.document, tool, pno, points, text, look)
        except Exception as error:
            self.message.emit(str(error))
            return
        self._after_create(tool, pno, xref, areas)

    def _after_create(self, tool, pno, xref, areas):
        if tool == self._tool and tool in editor.ONCE and not self._locked:
            self._tool = "pan"
            self._selection = editor.with_group(self.document, pno, xref)
            self._placed = list(self._selection)
            self._show_cue(None)
            self.toolChanged.emit()
        self._after_edit(areas)

    def _place_stamp(self, pno, start, end):
        self._stamps.hide_ghost()
        try:
            xref, rect = self._stamps.place(pno, start, end)
        except Exception as error:
            self.message.emit(f"Could not place the stamp: {error}")
            return
        self._after_create("stamp", pno, xref, {pno: [rect]})

    # --- text in place ---
    def _edit_text(self, pno, box, text, *, create="", tip=None, xref=0, fill=False):
        """`fill`: the letters are as large as the box allows, whatever is typed."""
        x, y = self.view.page_to_world(pno, box[:2])
        self._text = {"active": True, "text": text, "px": x, "py": y, "pw": box[2] - box[0], "ph": box[3] - box[1],
                      "page": pno, "box": list(box), "create": create, "tip": list(tip or ()), "xref": xref,
                      "filling": fill, **self._text_look(pno, create, xref)}
        self._text["limit"], self._text["font"] = self._text_limit(pno, box, create, xref)
        self.draftSizeChanged.emit()
        self.textChanged.emit()

    def _text_limit(self, pno, box, create, xref):
        """(how wide the box being typed in may grow, font). None if it keeps the size it has."""
        if create:
            return (box[2] - box[0] if create != "note" else None), None
        m = editor.find(self.document, pno, xref)
        if m is None or not textbox.is_box(m) or textbox.sideways(m):
            return None, None
        return textbox.limit(m), textbox.style(m)[2]

    def _draft_size(self):
        """Width and height (points) of the box being typed in, as big as its text will need on the page, and the
        size of its letters."""
        t = self._text
        if not t.get("active"):
            return [0.0, 0.0, 12.0]
        if not t.get("limit"):
            return [float(t["pw"]), float(t["ph"]), t["size"]]
        text, size = t["text"].strip() and t["text"] or TYPE_HERE, t["size"]
        if t["filling"]:
            size = textbox.filling(text, t["font"], t["pad"], t["pw"], t["ph"])
        return [float(v) for v in (*textbox.snug(text, t["font"], size, t["pad"], t["limit"]), size)]

    def _text_look(self, pno, create, xref):
        """Size, colours and padding (points) the text will have once it is on the page."""
        size, colour, fill, pad = 12.0, None, None, 2.0
        if create in ("text", "callout"):
            chosen = self._defaults(create)
            size = chosen.get("fontsize", 11.0 if create == "callout" else 12.0)
            colour, fill = chosen.get("color", (1, 0, 0)), chosen.get("fill", (1, 1, 1))
        elif not create:
            m = editor.find(self.document, pno, xref)
            if m and m.kind == "FreeText":
                look = markup_shapes.text_format(m)
                size, colour, fill = look["size"], look["color"], look["fill"]
                pad = textbox.style(m)[1]
                if not fill:                            # its own text would show through the one being typed
                    self.view.hide(pno, {xref}, tuple(m.rect))
                    fill = ()

        def web(c):
            return "" if not c or len(c) != 3 else "#" + "".join(f"{round(v * 255):02x}" for v in c)
        # "" is white paper; a box without a fill shows the drawing behind the typing
        ground = "transparent" if fill is not None and not len(fill) else web(fill)
        return {"size": float(size), "color": web(colour), "fill": ground, "pad": float(pad)}

    @Slot(str)
    def setDraftText(self, text):
        if self._text.get("active") and text != self._text["text"]:
            self._text["text"] = text
            self.draftSizeChanged.emit()

    @Slot(str)
    def commitText(self, text):
        self.form_fields.commit()                        # a form field being filled in
        state = self._text
        if not state.get("active"):
            return
        self._text = {"active": False}
        self.textChanged.emit()
        self.view.unhide()
        self._draft = None
        pno, box = state["page"], state["box"]
        if state["create"]:
            if text.strip():
                points = [box[:2], box[2:]]
                if state["create"] == "note":
                    points = [box[:2]]
                elif state["create"] == "callout":
                    points = [state["tip"], box[:2], box[2:]]
                size = textbox.filling(text, state["font"], state["pad"], state["pw"], state["ph"]) if state["filling"] else None
                self._create(state["create"], pno, points, text, size)
        elif editor.find(self.document, pno, state["xref"]):
            self._apply([(pno, state["xref"])], "comment", text)
        self._build_overlay()

    @Slot()
    def cancelText(self):
        if self._text.get("active"):
            self._text = {"active": False}
            self._draft = None
            self.view.unhide()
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
        self._show_cue(None)
        try:
            done = getattr(self.document, which)()
        except Exception as error:
            self.message.emit(f"Could not {which}: {error}")
            return
        if done:
            self.view.clear_floating()
            self._renew_pages()
            self._after_edit(None)

    @Slot()
    def deleteSelection(self):
        if self.form_fields.chosen and not self._drag:
            self.form_fields.remove()
            return
        if not self._selection:
            return
        try:
            areas = editor.delete(self.document, self._selection)
        except Exception as error:
            self.message.emit(str(error))
            return
        self._selection = []
        self._after_edit(areas)

    # --- copy and paste of markups ---
    def _take(self):
        """A description of the selected markups, or None. Says what cannot be copied."""
        taken = clip.take(self.document, self._selection)
        if taken[2]:
            self.message.emit("One markup cannot be copied." if taken[2] == 1 else f"{taken[2]} markups cannot be copied.")
        return taken

    def _paste(self, held, page, offset, label="paste"):
        try:
            made, areas = clip.paste(self.document, held, page, offset, label)
        except Exception as error:
            self.message.emit(f"Could not paste: {error}")
            self._after_edit(None)
            return
        if self._tool not in ("pan", "select"):
            self.setTool("pan")
        self._selection, self._placed = made, list(made)
        self._after_edit(areas)

    @Slot()
    def duplicate(self):
        if self.form_fields.chosen and not self._drag:
            self.form_fields.duplicate()
            return
        if not self._selection or self._drag:
            return
        held = self._take()[0]
        if held:
            self._paste(held, held["first"], (editor.NUDGE, editor.NUDGE), "duplicate")

    def copyMarkups(self, cut=False):
        if not self._selection or self._drag:
            return
        held, taken, left = self._take()
        if not held:
            return
        clip.clipboard, clip.latest, self._pasted = held, "markups", None
        if cut:
            self._selection = taken
            self.deleteSelection()
        if not left:
            count = len(held["items"])
            self.message.emit(f"{'Cut' if cut else 'Copied'} {count} markup{'' if count == 1 else 's'}.")

    def paste(self, in_place=False):
        """The copied markups under the pointer; where they were, if it is not over a page or `in_place`."""
        held = clip.clipboard
        if self._drag:
            return
        if not held:
            self.message.emit("Copy a markup first.")
            return
        self.commitText(self._text.get("text", ""))
        page, offset = self.view.currentPage, (0.0, 0.0)
        where = None if in_place or not self._hover else self._point(*self._hover[:2])
        if where:
            page, (x, y) = where
            x0, y0, x1, y1 = held["rect"]
            offset = x - (x0 + x1) / 2, y - (y0 + y1) / 2
        spot = (self._current.id, page, tuple(round(v) for v in offset))
        again = self._pasted[1] + 1 if self._pasted and self._pasted[0] == spot else 0
        self._pasted = spot, again
        step = 0 if in_place else again * editor.NUDGE      # pasted twice without moving: beside, not on top
        offset = clip.placed(held, self.view.pages[page][2:], (offset[0] + step, offset[1] + step))
        self._paste(held, page, offset)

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
        if name in ("color", "fill", "labelColor", "labelFill"):
            value = [round(float(v), 4) for v in value]
        if name == "format":                        # the last choice is what new measurements get
            self._keep_style(editor.selected(self.document, self._selection)[-1:], value)
        self._apply(self._selection, name, value)

    @Slot()
    def clearSelection(self):
        self._selection = []
        self._update_selection()

    # --- scale ---
    @Slot(str, str, result=str)
    def calibrate(self, length, unit):
        """Set the scale from the two points, where Set Scale asked for it (else on their page). Returns why it
        could not, or ""."""
        if not self._calibration:
            return "Draw a line of known length first."
        pno, a, b = self._calibration
        try:
            scale = Scale.from_calibration(a, b, parse_length(length, unit), unit)
        except Exception as error:
            return str(error)
        self._calibration = None
        self.scales.finish(scale, pno)
        return ""

    @Slot(str)
    def usePreset(self, name):
        if self.document and name in PRESETS:
            self._calibration = None
            self.scales.reset()
            self.scales.finish(PRESETS[name])

    # --- what is drawn over the pages ---
    def _update_selection(self):
        self._dropper.follow(self._selection)
        if self._selection != self._placed:
            self._placed = []
        self._info = editor.info(self.document, self._selection) if self.document and self._selection else {}
        self._outlines, self._handles, self._handle_kind = [], [], ""
        if self.document and self._selection:
            items = editor.selected(self.document, self._selection)
            for m in items:
                if m.kind in ("Line", "Polygon", "PolyLine") and m.subject != "Cloud":
                    points, closed = grab.drawn_path(m), m.kind == "Polygon"
                elif turn.angle(m):
                    points, closed = turn.corners(m), True
                else:
                    r = m.rect
                    points, closed = [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)], True
                self._outlines.append((m.page_no, points, closed))
            box = textbox.one_box(items)
            if (box or len(items) == 1) and self._tool in ("select", "pan"):
                m = box[0] if box else items[0]
                self._handle_kind = editor.can_resize(m)
                if box and self._handle_kind == "box":
                    self._handle_kind = "textbox"

                if self._handle_kind in ("box", "points"):
                    self._want_lines(m.page_no)
                if self._handle_kind == "points":
                    self._handles = [self.view.page_to_world(m.page_no, p) for p in m.points()]
                    if measure_extend.can_extend(m):        # a third, in the middle of the line as drawn
                        line = measure_extend.path(m)
                        a, b = (line[1], line[2]) if len(line) == 4 else line
                        self._handles.append(self.view.page_to_world(m.page_no, ((a[0] + b[0]) / 2,
                                                                                 (a[1] + b[1]) / 2)))
                elif self._handle_kind in ("box", "textbox"):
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
            elif "to" in drag and drag["kind"] == "textbox":
                (x0, y0, x1, y1), size = self._box_drag(drag)
                preview = self._world_path(drag["page"], [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True)
                if drag["handle"] in textbox.CORNERS:
                    self.view.stretch_floating(drag["page"], drag["rect"], (x0, y0, x1, y1))
                    label, label_x, label_y = f"{size:g} pt", self._pointer[0] + 14, self._pointer[1] + 16
                outlines, handles = [], []
            elif "to" in drag and drag["kind"] == "extend":
                line = measure_extend.shifted(drag["points"], self._extension(drag))
                preview = self._world_path(drag["page"], line, False)
                outlines, handles = [], []
            elif "to" in drag:
                shape = self._dragged_geometry(drag)
                if drag["kind"] == "points":
                    if drag.get("pulled"):
                        shape = measure_extend.shifted(shape, drag["pulled"])
                    preview = self._world_path(drag["page"], shape, drag["closed"])
                else:
                    x0, y0, x1, y1 = shape
                    preview = self._world_path(drag["page"], [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True)
                outlines, handles = [], []
        if self._draft and self.document:
            pno, points = self._draft
            blank = preview
            tool = self._tool
            shown = list(points)
            pointer = self._pointer[2] if self._pointer else None
            waiting = tool in editor.CLICK_TOOLS or (not drag and (tool in editor.TWO_POINT or tool == "callout"))
            if pointer and waiting:
                shown.append(pointer)
            if tool == "stamp":
                pass                                    # its ghost is the preview
            elif tool == "callout":
                if len(shown) > 2:
                    path, closed = editor.outline(tool, shown[1:])
                    preview = self._world_path(pno, path, closed)
                    outlines = [self._world_path(pno, shown[:2], False)]
                else:
                    preview = self._world_path(pno, shown, False)
            else:
                path, closed = editor.outline(tool, shown)
                preview = self._world_path(pno, path, closed)
            if self._text["active"]:                    # the editor shows the box, which may grow past the drag
                preview = blank
            label = editor.running_value(self.document, pno, tool, shown, self._styles())
            if label and self._pointer:
                label_x, label_y = self._pointer[0] + 14, self._pointer[1] + 16
        highlights, bar = [], []
        found = self._text_range()
        if found:
            pno = self._tsel["page"]
            for r in found[0].rects(*found[1:]):
                highlights.append([*self.view.page_to_world(pno, r[:2]), r[2] - r[0], r[3] - r[1]])
        if highlights and not (drag and drag["kind"] == "text"):
            bar = [min(h[0] for h in highlights), min(h[1] for h in highlights),
                   max(h[0] + h[2] for h in highlights), max(h[1] + h[3] for h in highlights)]
        if self._handle_kind == "textbox":
            handles = [[*h, 2 * fx - 1, 2 * fy - 1] for h, (fx, fy) in zip(handles, editor.HANDLES)]
        self._overlay = {"outlines": outlines, "handles": handles, "preview": preview, "label": label,
                         "labelX": label_x, "labelY": label_y, "marquee": marquee, "dx": offset[0], "dy": offset[1],
                         "highlights": highlights, "textBar": bar}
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
        self._selection, self._placed = editor.with_group(self.document, pno, xref), []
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
        self._claude.shutdown()                     # before the documents go
        self._stamps.shutdown()
        self.page_tools.shutdown()
        if self._snapper:
            self._snapper.shutdown(wait=0.2)        # it may be busy reading a page, and holds nothing to lose
        self.view.shutdown()
        for tab in self._tabs:
            tab.close()
        self._tabs, self._current, self.document = [], None, None
