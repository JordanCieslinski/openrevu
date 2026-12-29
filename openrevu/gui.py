"""PyQt5 application window, laid out after the Revu workflow:
start page, document tabs, tool-group toolbar, Properties toolbar, left/right panels, Markups List."""
from __future__ import annotations

import json
import os
import sys
import time

import pymupdf as fitz  # PyMuPDF
from PyQt5 import QtCore, QtGui, QtWidgets as W, sip

from . import __version__
from .glass import BUTTON, GlassOverlay, RailBar, add_glass_action, pref_on, round_menu  # noqa: F401  (add_glass_action re-exported)
from .appearance import HistoryCanvas as Canvas, install, prepare, tool_icon
from .icons import MEASURE_TOOLS
from . import compare_ui, markup_shapes as ms, overlay_ui
from ._util import undo_step
from .core import STATUSES, Document
from .gui_ops import ERRORS, FIELD_LABELS, DocumentOps, FormOps, parse_pages, plain  # noqa: F401
from .filesafety import same_file
from . import forms, recovery, takeoff, scale_setup, markup_style, stamp_ui, views, workspaces
from .mcp_bridge import McpBridge
from .page_panel import PageList, PageOpsUi
from .print_ui import run_print
from .stamp_library import StampLibrary
from .split_view import SplitView
from .projects import open_project
from .peer_ui import open_review
from .visual_search import start_search
from . import count_ui, quantities, quantity_ui
from .toolchest import ToolChest, snapshot

# tool groups shown as drop-down buttons (each remembers the last tool you used)
TOOL_GROUPS = {
    "Shapes": ["Rectangle", "Ellipse", "Line", "Arrow", "Polyline", "Polygon", "Arc", "Cloud", "PolyCloud",
               "CloudPlus", "Dimension", "Pen", "Eraser", "Painter"],
    "Text & Review": ["Text", "Callout", "Note", "Highlight", "Highlighter", "Underline", "Strikeout", "Squiggly"],
    "Stamp & Sign": ["Stamp", "Signature", "Redact"],
    "Insert": ["Image", "Snapshot", "CopyText", "Link"],
    "Measure": ["Calibrate", "Length", "Polylength", "Perimeter", "Area", "Fill", "RectArea", "EllipseArea", "Volume",
                "WallArea",
                "Diameter", "Radius", "Radius3", "Angle", "Count", "CutPolygon", "CutRect", "CutEllipse",
                "SketchRect", "SketchEllipse", "SketchLine", "SketchPolygon", "Viewport"],
}
LABELS = {"CopyText": "Copy text", "RectArea": "Rectangle area", "EllipseArea": "Ellipse area", "Fill": "Fill (room area)",
          "Calibrate": "Calibrate scale", "Length": "Length", "Viewport": "Viewport scale",
          "PolyCloud": "Cloud polygon", "CloudPlus": "Cloud+", "Highlighter": "Freehand highlighter",
          "Painter": "Format painter", "Radius": "Radius (centre, edge)", "Radius3": "Radius (three points)",
          "CutPolygon": "Cutout polygon", "CutRect": "Cutout rectangle", "CutEllipse": "Cutout ellipse",
          "SketchRect": "Sketch rectangle to scale", "WallArea": "Wall area", "SketchEllipse": "Sketch ellipse to scale",
          "SketchLine": "Sketch line to scale", "SketchPolygon": "Sketch polygon to scale"}
SHORTCUTS = {"Select": "V", "Pan": "H", "Rectangle": "R", "Ellipse": "E", "Line": "L", "Arrow": "A",
             "Polyline": "Y", "Cloud": "C", "Pen": "P", "Text": "T", "Callout": "O", "Note": "N",
             "Highlight": "I", "Stamp": "S", "Length": "M", "Count": "K", "Fill": "F",
             "Polygon": "Shift+P", "Arc": "Shift+C", "Dimension": "Shift+L", "CloudPlus": "Shift+K",
             "Highlighter": "Shift+I", "Eraser": "Shift+E", "Painter": "Shift+F",
             "Radius": "Shift+R", "CutPolygon": "Shift+X", "SketchRect": "Shift+S"}
PERSISTENT_TOOLS = {"Count", "Eraser", "Painter"}  # these stay active after each placement
MANAGE_STAMPS = "Manage stamps…"
STAMP_PAGES = "Apply to pages…"
STAMPS = ["APPROVED", "REVIEWED", "REJECTED", "DRAFT", "FOR CONSTRUCTION", "VOID", "AS BUILT", "CONFIDENTIAL"]
ZOOMS = [25, 50, 75, 100, 125, 150, 200, 300, 400]
TOOL_HINTS = {
    "Select": "Click a markup to select it. Drag to move. Drag the corner handle to resize. Right-click for more.",
    "Pan": "Drag to move the page. You can also drag with the middle mouse button.",
    "Calibrate": "Drag across a dimension that you know, then enter its real length.",
    "Length": "Click each point. Double-click to finish.",
    "Perimeter": "Click each corner. Double-click to finish.",
    "Polylength": "Click each point of an open run. Double-click to finish.",
    "WallArea": "Click along the wall. Double-click to finish. The height is the Height value.",
    "Area": "Click each corner. Double-click to finish.",
    "Volume": "Click each corner. Double-click to finish. The volume uses the Depth value.",
    "Polyline": "Click each point. Double-click to finish.",
    "Polygon": "Click each corner. Double-click or press Enter to close.",
    "PolyCloud": "Click each corner. Double-click or press Enter to close.",
    "CloudPlus": "Click each corner, double-click or press Enter, drag the text box, then type.",
    "Arc": "Click the start, the end, then a point on the curve.",
    "Dimension": "Drag, or click both ends, then type the text. Enter finishes.",
    "Highlighter": "Drag to highlight freehand.",
    "Eraser": "Drag over pen or highlighter lines. Esc ends.",
    "Painter": "Click the markup to copy from, then each markup to change. Esc ends.",
    "Angle": "Click three points. The second point is the vertex.",
    "Fill": "Click inside a closed room. Columns are subtracted.",
    "Viewport": "Drag a region that has its own scale, then enter the ratio (paper inches : real length : unit).",
    "Stamp": "Click or drag on the page to place the stamp.",
    "Image": "Click or drag on the page. You choose the picture next.",
    "Snapshot": "Drag a region. OpenRevu copies it to the clipboard as a picture.",
    "Link": "Drag a region. Then enter a web address or a page number.",
    "CopyText": "Drag over text. OpenRevu copies it to the clipboard.",
    "Redact": "Drag an area. Then use Document > Apply redactions to remove the content.",
    "Count": "Click each item to count; click a mark to remove it. Group, symbol and colour are in the toolbar.",
    "Radius": "Click the centre, then a point on the circle.",
    "Radius3": "Click three points along a curve, in order.",
    "CutPolygon": "Inside an area or volume, click each corner of the hole. Double-click or press Enter.",
    "CutRect": "Drag a rectangular hole inside an area or volume.",
    "CutEllipse": "Drag a round or oval hole inside an area or volume.",
    "SketchRect": "Click where the top left corner goes, then type width x height.",
    "SketchEllipse": "Click where the top left of its box goes, then type width x height.",
    "SketchLine": "Click the start, then type each side as length < angle (0 right, 90 up).",
    "SketchPolygon": "Click the first corner, then type each side as length < angle (0 right, 90 up).",
}
STYLE = """
QToolBar { border: 0; }
QTreeWidget::item { padding: 3px 0; }
"""


def native_key(seq: str) -> str:
    """A shortcut as this platform writes it (Command symbols on macOS)."""
    return QtGui.QKeySequence(seq).toString(QtGui.QKeySequence.NativeText)


def custom_text(v) -> str:
    """A custom column value as text that reads back to the same value (1234567 is not shown as 1.23457e+06)."""
    if v is None or v == "":
        return ""
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
    return str(v)


class Prefs:
    """User preferences (recent files, window layout). Kept in memory when OPENREVU_NO_SETTINGS is set."""

    def __init__(self):
        self.mem = {} if os.environ.get("OPENREVU_NO_SETTINGS") else None
        self.q = None if self.mem is not None else QtCore.QSettings("OpenRevu", "OpenRevu")

    def get(self, key, default=None):
        return self.mem.get(key, default) if self.mem is not None else self.q.value(key, default)

    def set(self, key, value):
        if self.mem is not None:
            self.mem[key] = value
        else:
            self.q.setValue(key, value)

    def recent(self) -> list[str]:
        v = self.get("recent", [])
        v = [v] if isinstance(v, str) else list(v or [])
        return [p for p in v if os.path.exists(p)]

    def add_recent(self, path: str):
        path = os.path.abspath(path)
        self.set("recent", ([path] + [p for p in self.recent() if p != path])[:10])


class StartPage(W.QWidget):
    """Shown when no document is open (like the Revu dashboard)."""
    open_requested = QtCore.pyqtSignal()
    images_requested = QtCore.pyqtSignal()
    file_requested = QtCore.pyqtSignal(str)

    def __init__(self, prefs: Prefs):
        super().__init__()
        self.prefs = prefs
        self.setObjectName("startPage")
        outer = W.QHBoxLayout(self)
        outer.addStretch(1)
        outer_col = W.QVBoxLayout()
        card = W.QFrame()
        card.setObjectName("startCard")
        col = W.QVBoxLayout(card)
        col.setContentsMargins(32, 32, 32, 32)
        col.setSpacing(16)
        title = W.QLabel("OpenRevu")
        title.setObjectName("startTitle")
        sub = W.QLabel("Mark up, measure, and review PDF drawings.")
        sub.setObjectName("startSub")
        col.addWidget(title)
        col.addWidget(sub)
        row = W.QHBoxLayout()
        self.btn_open = W.QPushButton(tool_icon("open", 22, "#ffffff"), " Open PDF…")
        self.btn_open.setProperty("primary", True)
        self.btn_images = W.QPushButton(tool_icon("images", 22), " New from images…")
        for b in (self.btn_open, self.btn_images):
            b.setMinimumHeight(38)
            b.setObjectName("startButton")
            row.addWidget(b)
        row.addStretch(1)
        col.addLayout(row)
        col.addWidget(W.QLabel("<b>Recent files</b>"))
        self.recent = W.QListWidget()
        self.recent.setObjectName("recentFiles")
        self.recent.setFrameShape(W.QFrame.NoFrame)
        self.recent.setMinimumWidth(380)
        col.addWidget(self.recent)
        tips = W.QLabel(
            "<b>Quick start</b><br>"
            "1. Open a PDF.<br>"
            "2. Pick a tool in the floating bar, or in the Tool Chest panel.<br>"
            "3. Click or drag on the page.<br>"
            "4. To measure: pick <i>Calibrate</i>, drag across a known dimension, then pick a measure tool.<br>"
            "<br><b>Keys</b>: V select · H pan · R rectangle · C cloud · T text · M length · F room fill · "
            f"{native_key('Ctrl+Z')} undo · {native_key('Ctrl+F')} search")
        tips.setObjectName("startTips")
        tips.setWordWrap(True)
        col.addWidget(tips)
        outer_col.addStretch(1)
        outer_col.addWidget(card)
        outer_col.addStretch(2)
        outer.addLayout(outer_col)
        outer.addStretch(1)
        self.btn_open.clicked.connect(self.open_requested)
        self.btn_images.clicked.connect(self.images_requested)
        self.recent.itemActivated.connect(lambda it: self.file_requested.emit(it.data(QtCore.Qt.UserRole)))
        self.refresh()

    def refresh(self):
        self.recent.clear()
        for p in self.prefs.recent():
            it = W.QListWidgetItem(f"{os.path.basename(p)}    —    {os.path.dirname(p)}")
            it.setData(QtCore.Qt.UserRole, p)
            self.recent.addItem(it)
        if not self.recent.count():
            it = W.QListWidgetItem("No recent files")
            it.setFlags(QtCore.Qt.NoItemFlags)
            self.recent.addItem(it)
        self.recent.setFixedHeight(min(210, 28 * self.recent.count() + 4))     # as tall as the list, no more


def mcp_command() -> list[str]:
    """The program Claude has to start: the one beside the packaged app, or the one of this Python."""
    suffix = ".exe" if sys.platform == "win32" else ""
    here = os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False):
        return [os.path.join(here, "OpenRevuMCP" + suffix)]
    for folder in (here, os.path.join(here, "Scripts")):
        script = os.path.join(folder, "openrevu-mcp" + suffix)
        if os.path.isfile(script):
            return [script]
    python = os.path.join(here, "python" + suffix) if suffix else sys.executable    # not pythonw: no stdio there
    return [python if os.path.isfile(python) else sys.executable, "-m", "openrevu.mcp_server"]


class ThumbDelegate(W.QStyledItemDelegate):
    """A page picture with a hairline edge and its number. The selection is one rounded shape around both."""

    def paint(self, painter, option, index):
        picture = index.data(QtCore.Qt.DecorationRole)
        label = str(index.data(QtCore.Qt.DisplayRole) or "")
        box = QtCore.QRect(option.rect.x(), option.rect.y() + 6, option.rect.width(), 100)
        full = picture.availableSizes()[0] if picture else QtCore.QSize(77, 100)
        size = full.scaled(100, 100, QtCore.Qt.KeepAspectRatio)     # actualSize() overshoots on scaled screens
        page = QtCore.QRect(QtCore.QPoint(box.center().x() - size.width() // 2, box.bottom() + 1 - size.height()), size)
        metrics = option.fontMetrics
        text = QtCore.QRect(option.rect.x(), box.bottom() + 4, option.rect.width(), metrics.height())
        label = metrics.elidedText(label, QtCore.Qt.ElideRight, text.width() - 8)
        selected = bool(option.state & W.QStyle.State_Selected)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if selected:
            width = max(page.width(), metrics.horizontalAdvance(label)) + 12
            shape = QtCore.QRect(box.center().x() - width // 2, page.top() - 5, width, text.bottom() - page.top() + 8)
            shape = shape.intersected(option.rect)          # never leaves paint behind outside its item
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(option.palette.highlight())
            painter.drawRoundedRect(shape, 6, 6)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
        if picture:
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            painter.drawPixmap(page, picture.pixmap(full))
        edge = QtGui.QColor(option.palette.color(QtGui.QPalette.Text))
        edge.setAlpha(70)
        painter.setPen(QtGui.QPen(edge, 0))                  # one device pixel at every screen scale
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawRect(page.adjusted(-1, -1, 0, 0))
        painter.setPen(option.palette.color(QtGui.QPalette.HighlightedText if selected else QtGui.QPalette.Text))
        painter.drawText(text, QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop, label)
        painter.restore()


class ThumbList(PageList):
    """Page thumbnails: one centred column, and more as the panel widens."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.setItemDelegate(ThumbDelegate(self))
        self.cell = QtCore.QSize(124, 128)

    def resizeEvent(self, ev):
        # ask the bar itself: on a Mac it is wider than the style's general answer
        bar = max(self.verticalScrollBar().sizeHint().width(), self.style().pixelMetric(W.QStyle.PM_ScrollBarExtent))
        room = self.maximumViewportSize().width() - bar - 2
        room = max(108, room)                       # always leave room for the scroll bar, so it cannot oscillate
        cell = QtCore.QSize(room // max(1, room // 124), 128)
        if cell != self.cell:
            self.cell = cell
            self.setGridSize(cell)
            for i in range(self.count()):
                self.item(i).setSizeHint(QtCore.QSize(cell.width() - 2, 126))
        super().resizeEvent(ev)


class Main(SplitView, DocumentOps, FormOps, W.QMainWindow):
    active_canvas_changed = QtCore.pyqtSignal()     # Main.cv is another canvas, or none

    def __init__(self, path=None, prefs=None):
        super().__init__()
        self.setWindowTitle("OpenRevu")
        self.resize(1480, 920)
        self.setStyleSheet(STYLE)
        self.prefs = prefs or Prefs()
        prepare(self.prefs)
        self.clipboard: dict | None = None
        self.chest = ToolChest()
        self.stamp_library = StampLibrary()
        self._stamp_text, self._custom_stamp = STAMPS[0], None
        self._has_measures = False                 # the open document has measurement markups
        self.mcp = McpBridge(self)                 # off until the user turns it on, at every start
        self.color = (1.0, 0.0, 0.0)
        self.fill_color = None
        self._rows: list = []
        self._hits: list = []
        self._hits_doc = None                      # the document the search results are in
        self._busy = False
        self.start = StartPage(self.prefs)
        self.stack = W.QStackedWidget()
        self.stack.addWidget(self.start)
        self.stack.addWidget(self._init_split())        # self.tabs, the first pane
        self.setCentralWidget(self.stack)
        self.start.open_requested.connect(self.open_dialog)
        self.start.images_requested.connect(self.new_from_images)
        self.start.file_requested.connect(self.open)
        self._build_panels()
        self._build_menus()
        self._build_toolbars()
        self._build_statusbar()
        self.mcp.state_changed.connect(self._claude_state)
        self.mcp.activity.connect(self._claude_activity)
        self.setAcceptDrops(True)
        g, s = self.prefs.get("geometry"), self.prefs.get("state")
        if g and s:
            self.restoreGeometry(g)
            self.restoreState(s)
        self._sync_central()
        self.act_snap.setEnabled(False)
        self.statusBar().showMessage("Open a PDF to begin (Ctrl+O)")
        self._autosave_rev: dict = {}           # document id -> the revision that was last written
        self.autosave_timer = QtCore.QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave_now)
        self.autosave_timer.start(int(float(os.environ.get("OPENREVU_AUTOSAVE_SECONDS", "60")) * 1000))
        if path:
            self.open(path)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not getattr(self, "_styled", False):
            self._styled = True
            # Bars and capsules built after the theme was applied only take the stylesheet once on screen.
            self.setStyleSheet(self.styleSheet())

    # ---------- current document ----------
    @property
    def cv(self) -> Canvas | None:
        return self.pane.canvas()

    @property
    def doc(self) -> Document | None:
        return self.cv.doc if self.cv else None

    # the bars of the active pane
    @property
    def glass(self):
        return self.pane.glass

    @property
    def zoom_box(self):
        return self.pane.zoom_box

    @property
    def page_spin(self):
        return self.pane.page_spin

    @property
    def page_lbl(self):
        return self.pane.page_lbl

    def autosave_now(self) -> int:
        """Write a snapshot of every document with unsaved changes. Returns how many were written."""
        n = 0
        for cv in self.documents():                     # once each, however many views show it
            d = cv.doc
            if not d.modified or self._autosave_rev.get(d.recovery_id) == d.revision:
                continue
            try:
                recovery.write(d.recovery_id, d._snapshot(), d.path, self.doc_name(d), bool(d._password))
                self._autosave_rev[d.recovery_id] = d.revision
                n += 1
            except (OSError, ValueError, RuntimeError) as e:     # snapshot failures must not interrupt editing
                self.statusBar().showMessage(f"Autosave failed: {e}")
        return n

    def offer_recovery(self) -> int:
        """After a crash: offer to restore the documents that had unsaved changes. Returns how many were restored."""
        from .filesafety import PasswordRequired
        own = {cv.doc.recovery_id for cv in self.canvases()}
        try:
            found = recovery.entries(own)
        except OSError as e:
            self.statusBar().showMessage(f'Recovery folder unavailable: {e}')
            return 0
        if not found:
            return 0
        names = "\n".join(f"  {m['title']}  ({time.strftime('%Y-%m-%d %H:%M', time.localtime(m['time']))})" for m in found)
        box = W.QMessageBox(self)
        box.setWindowTitle("Recover unsaved work")
        box.setTextFormat(QtCore.Qt.PlainText)
        box.setIcon(W.QMessageBox.Question)
        box.setText(f"OpenRevu closed unexpectedly last time. It saved {len(found)} document(s) with unsaved changes:\n{names}")
        restore = box.addButton("Recover", W.QMessageBox.AcceptRole)
        discard = box.addButton("Discard", W.QMessageBox.DestructiveRole)
        box.addButton("Ask me later", W.QMessageBox.RejectRole)
        box.exec_()
        if box.clickedButton() is discard:
            for m in found:
                self._remove_recovery(m["id"])
            return 0
        if box.clickedButton() is not restore:
            return 0
        n = 0
        for m in found:
            pw = None
            while True:
                try:
                    d = Document(m["file"], pw)
                    break
                except PasswordRequired:
                    pw, ok = W.QInputDialog.getText(self, "Password", f"Password for {m['title']}:", W.QLineEdit.Password)
                    if not ok:
                        d = None
                        break
                except (OSError, MemoryError) as e:
                    W.QMessageBox.warning(self, 'Recover', f"{m['title']} could not be opened. Snapshot kept: {e}")
                    d = None
                    break
                except Exception as e:
                    W.QMessageBox.warning(self, 'Recover', f"{m['title']} could not be recovered: {e}\n"
                                          f"Snapshot kept at {m['file']}. Choose Discard to remove it.")
                    d = None
                    break
            if d is None:
                continue
            d.path = None                  # saving asks for a file name: never overwrite the snapshot or the original silently
            d.suggested_path = m.get("path")
            d._disk = None  # no trusted baseline for the original: require confirmation
            if d._permissions is not None:
                d.credential_notice = 'A recovered PDF may not retain passwords that were not supplied at open.'
            d.modified = True
            self._attach(d, f"{m['title']} (recovered)")
            self._update_titles(d)
            d.recovery_id = m["id"]              # keep the snapshot until the user saves or closes: a second crash must not lose it
            self._autosave_rev[m["id"]] = -1     # and write a fresh one (with this session's id) at the next autosave
            n += 1
        return n

    def commit_form(self, cv=None) -> bool:
        """Write a form value that is still being typed. False (and a message) if it was refused: do not go on."""
        cv = cv or self.cv
        if cv is not None:
            cv.commit_text()
        if cv is None or cv.forms.commit():
            return True
        W.QMessageBox.warning(self, "Form field", plain(cv.last_form_error or "That value was not accepted."))
        return False

    def _need_doc(self) -> bool:
        if not self.cv:
            self.statusBar().showMessage("No document is open.")
            return False
        return self.commit_form()

    def _run(self, fn, *a, structural=False, msg=None, **kw):
        """Run a document operation. Show errors in a dialog and refresh the window."""
        if structural and getattr(self, 'peer_dialog', None) and self.peer_dialog.cv \
                and self.peer_dialog.cv.doc is self.doc:
            W.QMessageBox.information(self, 'Peer review', 'Disconnect the review before changing the page layout.')
            return None
        if not self.commit_form():
            return None
        gen = self.cv.doc.generation
        try:
            r = fn(*a, **kw)
        except ERRORS as e:
            W.QMessageBox.warning(self, "OpenRevu", plain(str(e)))
            if self.cv.doc.generation != gen:      # the failed operation was rolled back: the page objects are new
                self.cv.reload()
                self._after_change()
            return None
        if structural:
            self.cv.reload()
        else:
            self.cv.invalidate()
        self._after_change()
        if msg:
            self.statusBar().showMessage(msg)
        return True if r is None else r

    def _sync_central(self):
        docks = (self.left_dock, self.right_dock, self.d_markups)
        if hasattr(self, "props_bar"):
            self.props_bar.setEnabled(bool(self.tabs.count()))  # nothing to edit on the start page
        if self.tabs.count():
            self.stack.setCurrentIndex(1)
            if getattr(self, "_saved_dock_vis", None):  # bring the panels back after the start page
                for d, vis in zip(docks, self._saved_dock_vis):
                    d.setVisible(vis)
                self._saved_dock_vis = None
        else:
            self.stack.setCurrentIndex(0)
            if getattr(self, "_saved_dock_vis", None) is None:
                self._saved_dock_vis = [not d.isHidden() for d in docks]
                for d in docks:
                    d.hide()
            self.start.refresh()
            self.setWindowTitle("OpenRevu")
        for pane in self.panes:
            if pane.glass:
                pane.glass.sync()

    def restoreState(self, state, version=0):
        """A layout saved by an earlier version put the property controls on a second row. Keep one row."""
        ok = super().restoreState(state, version)
        if ok and hasattr(self, "props_bar"):
            self.removeToolBarBreak(self.props_bar)
        return ok

    # ---------- panels ----------
    def _side_tabs(self):
        t = W.QTabWidget()
        t.setObjectName("sideTabs")
        t.setTabBar(RailBar())
        t.setTabPosition(W.QTabWidget.West)
        t.setDocumentMode(True)
        t.setIconSize(QtCore.QSize(22, 22))
        return t

    @staticmethod
    def _add_panel(tabs, widget, name, icon_name):
        """Icon-only tab. The name is kept in the tab data and the tooltip."""
        # Qt turns the contents of a west-side tab 90 degrees counter-clockwise; turn the icon back so it reads upright
        pm = tool_icon(icon_name, 22).pixmap(22, 22).transformed(QtGui.QTransform().rotate(90), QtCore.Qt.SmoothTransformation)
        if widget.layout():
            widget.layout().setContentsMargins(8, 8, 8, 8)
            widget.layout().setSpacing(8)
        i = tabs.addTab(widget, QtGui.QIcon(pm), "")
        tabs.setTabToolTip(i, name)
        tabs.tabBar().setTabData(i, name)
        return i

    @staticmethod
    def panel_name(tabs, i) -> str:
        return tabs.tabBar().tabData(i) or ""

    @staticmethod
    def _align_headers(table, numbers=()):
        """Headers on the left, over the text; on the right, over numbers."""
        table.horizontalHeader().setDefaultAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        for c in numbers:
            table.horizontalHeaderItem(c).setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

    def _plain_table(self, table, stretch, numbers=()):
        """No grid, and columns sized to the panel: one takes what is left, the others fit their contents."""
        table.setShowGrid(False)
        head = table.horizontalHeader()
        head.setMinimumSectionSize(28)
        head.setSectionResizeMode(W.QHeaderView.ResizeToContents)
        head.setSectionResizeMode(stretch, W.QHeaderView.Stretch)
        self._align_headers(table, numbers)

    def _dock(self, title, widget, area):
        d = W.QDockWidget(title, self)
        d.setObjectName(title)
        widget.setAttribute(QtCore.Qt.WA_StyledBackground)     # paints the panel colour under the title
        d.setWidget(widget)
        d.setFeatures(W.QDockWidget.DockWidgetClosable | W.QDockWidget.DockWidgetMovable)
        self.addDockWidget(area, d)
        return d

    def _build_panels(self):
        # ---- left: Thumbnails, Bookmarks, Search, Layers
        self.left_tabs = self._side_tabs()
        self.thumbs = ThumbList(viewMode=W.QListView.IconMode, iconSize=QtCore.QSize(100, 100),
                                gridSize=QtCore.QSize(124, 128), resizeMode=W.QListView.Adjust,
                                movement=W.QListView.Static, wordWrap=True)
        self.thumbs.itemClicked.connect(lambda it: self.cv and self.cv.goto_page(self.thumbs.row(it)))
        self._add_panel(self.left_tabs, self.thumbs, "Thumbnails", "thumbnails")
        self.page_ops = PageOpsUi(self.thumbs, lambda: self.doc, self._page_op, lambda: self.cv.current_page(),
                                  print_pages=lambda rows: self.print_doc(rows, True),
                                  status=self.statusBar().showMessage)

        bw = W.QWidget()
        bl = W.QVBoxLayout(bw)
        self.toc = W.QTreeWidget(headerHidden=True)
        self.toc.itemClicked.connect(lambda it, _: self.cv and self.cv.goto_page(it.data(0, QtCore.Qt.UserRole) - 1))
        bl.addWidget(self.toc)
        row = W.QHBoxLayout()
        for text, icon, tip, fn in (("Add", "add", "Add a bookmark for the current page", self.add_bookmark),
                                    ("Remove", "delete", "Remove the selected bookmark", self.remove_bookmark),
                                    ("Auto", "auto", "Make bookmarks from the sheet numbers", self.auto_bookmarks)):
            b = W.QPushButton(tool_icon(icon, 18), text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        bl.addLayout(row)
        self._add_panel(self.left_tabs, bw, "Bookmarks", "bookmark")

        sw = W.QWidget()
        sl = W.QVBoxLayout(sw)
        self.search_edit = W.QLineEdit(placeholderText="Search text, then press Enter")
        self.search_edit.returnPressed.connect(self.do_search)
        self.search_list = W.QListWidget()
        self.search_list.itemClicked.connect(self._goto_hit)
        sl.addWidget(self.search_edit)
        sl.addWidget(self.search_list)
        self._add_panel(self.left_tabs, sw, "Search", "search")

        lw = W.QWidget()
        ll = W.QVBoxLayout(lw)
        self.layer_list = W.QListWidget()
        self.layer_list.itemChanged.connect(self._layer_toggled)
        ll.addWidget(W.QLabel("Tick a layer to show it."))
        ll.addWidget(self.layer_list)
        self._add_panel(self.left_tabs, lw, "Layers", "layers")
        shw = W.QWidget()
        shl = W.QVBoxLayout(shw)
        self.sheets_table = W.QTableWidget(0, 5)
        self.sheets_table.setHorizontalHeaderLabels(["Page", "Sheet", "Title", "Discipline", "Rev"])
        self.sheets_table.verticalHeader().hide()
        self._plain_table(self.sheets_table, stretch=2)
        self.sheets_table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.sheets_table.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.sheets_table.setToolTip("Double-click Sheet, Title, or Discipline to edit. Click a row to go to the page.")
        self.sheets_table.itemChanged.connect(self._sheet_edited)
        self.sheets_table.itemSelectionChanged.connect(self._sheet_selected)
        shl.addWidget(self.sheets_table)
        srow = W.QGridLayout()          # two by two, so the panel can be narrow
        for n, (text, icon, tip, fn) in enumerate((("Detect", "auto", "Find the sheet numbers and titles", self.detect_sheets),
                                    ("Revision", "add", "Add a revision to the selected sheets", self.add_revision_dialog),
                                    ("Index", "sheets", "Insert a sheet index page with links", self.insert_index_page),
                                    ("Slip", "open", "Replace sheets with a new version and keep the markups", self.slip_sheet_dialog))):
            b = W.QPushButton(tool_icon(icon, 18), text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            srow.addWidget(b, n // 2, n % 2)
        shl.addLayout(srow)
        bexp = W.QPushButton("Export sheet list (CSV)…")
        bexp.clicked.connect(self.export_sheet_csv)
        shl.addWidget(bexp)
        self._add_panel(self.left_tabs, shw, "Sheets", "sheets")
        self.left_tabs.currentChanged.connect(lambda _i: self.refresh_sheets())
        self.left_dock = self._dock("Panels", self.left_tabs, QtCore.Qt.LeftDockWidgetArea)

        # ---- right: Properties, Tool Chest, Measurements
        self.right_tabs = self._side_tabs()
        pw = W.QWidget()
        pouter = W.QVBoxLayout(pw)
        pform = W.QWidget()
        pl = W.QFormLayout(pform)
        pl.setContentsMargins(0, 0, 0, 0)
        pouter.addWidget(pform)
        pouter.addStretch(1)
        self.p_subject = W.QLineEdit()
        self.p_comment = W.QPlainTextEdit(maximumHeight=80)
        self.p_status = W.QComboBox()
        self.p_status.addItems([s or "(none)" for s in STATUSES])
        self.p_replies = W.QListWidget(maximumHeight=110)
        self.p_reply = W.QLineEdit(placeholderText="Write a reply, then press Enter")
        self.p_info = W.QLabel("Select a markup to see its properties.")
        self.p_info.setWordWrap(True)
        self.p_info.setStyleSheet("color: #666;")
        pl.addRow(self.p_info)
        self.p_custom_form = W.QFormLayout()          # one editor for each custom column
        self.p_custom_editors: dict = {}
        self._cols_sig = None
        for lbl, w in (("Subject", self.p_subject), ("Comment", self.p_comment), ("Status", self.p_status)):
            pl.addRow(lbl, w)
        pl.addRow(self.p_custom_form)
        for lbl, w in (("Replies", self.p_replies), ("", self.p_reply)):
            pl.addRow(lbl, w)
        self._build_shape_props(pl)
        self.measure_props = quantity_ui.MeasureProps(self)
        pl.insertRow(pl.getWidgetPosition(self.p_replies)[0], self.measure_props)
        self.p_subject.editingFinished.connect(lambda: self._prop(lambda m: m.set_subject(self.p_subject.text())))
        self.p_comment.installEventFilter(self)
        self.p_status.activated.connect(lambda i: self._prop(lambda m: m.set_status(STATUSES[i])))
        self.p_reply.returnPressed.connect(self._add_reply)
        self._add_panel(self.right_tabs, pw, "Properties", "properties")

        self.chest_tree = W.QTreeWidget(headerHidden=True, iconSize=QtCore.QSize(20, 20))
        self.chest_tree.itemClicked.connect(self._chest_clicked)
        cw = W.QWidget()
        cl = W.QVBoxLayout(cw)
        cl.addWidget(self.chest_tree)
        row = W.QHBoxLayout()
        for text, icon, tip, fn in (("Add selected", "add", "Save the selected markup as a tool", self.chest_add),
                                    ("Remove", "delete", "Remove the selected tool from My Tools", self.chest_remove)):
            b = W.QPushButton(tool_icon(icon, 18), text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        cl.addLayout(row)
        self._add_panel(self.right_tabs, cw, "Tool Chest", "toolchest")
        self._refresh_chest()

        mw = W.QWidget()
        ml = W.QVBoxLayout(mw)
        self.scale_lbl = W.QLabel()
        self.scale_lbl.setWordWrap(True)
        ml.addWidget(self.scale_lbl)
        row = W.QHBoxLayout()
        for text, icon, tip, fn in (("Calibrate", "Calibrate", "Drag across a known dimension", lambda: self.set_tool("Calibrate")),
                                    ("Ratio…", "measure", "Set the scale as a ratio", self.scale_ratio),
                                    ("Viewport", "Viewport", "Give a region of the page its own scale", lambda: self.set_tool("Viewport"))):
            b = W.QPushButton(tool_icon(icon, 18), text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        ml.addLayout(row)
        self.meas_table = W.QTableWidget(0, 4, editTriggers=W.QAbstractItemView.NoEditTriggers)
        self.meas_table.setHorizontalHeaderLabels(["Subject", "Items", "Total", "Unit"])
        self.meas_table.verticalHeader().hide()
        self._plain_table(self.meas_table, stretch=0, numbers=(1, 2))
        ml.addWidget(self.meas_table)
        b = W.QPushButton('Takeoff && estimates…')
        b.setToolTip('Formulas, assemblies, spaces and legends')
        b.clicked.connect(lambda: takeoff.open_workspace(self))
        ml.addWidget(b)
        b = W.QPushButton("Export summary (CSV)…")
        b.clicked.connect(lambda: self._export("summary"))
        ml.addWidget(b)
        self._add_panel(self.right_tabs, mw, "Measurements", "measure")
        self.right_dock = self._dock("Properties and Tools", self.right_tabs, QtCore.Qt.RightDockWidgetArea)

        # ---- bottom: Markups List
        mkw = W.QWidget()
        mkl = W.QVBoxLayout(mkw)
        mkl.setContentsMargins(8, 4, 8, 4)
        mkl.setSpacing(4)
        frow = W.QHBoxLayout()
        self.mk_filter = W.QLineEdit(placeholderText="Filter markups…")
        self.mk_status = W.QComboBox()
        self.mk_status.addItems(["Any status"] + [s or "(none)" for s in STATUSES])
        self.totals = W.QLabel()
        frow.addWidget(self.mk_filter, 2)
        frow.addWidget(self.mk_status)
        frow.addWidget(self.totals, 3)
        mkl.addLayout(frow)
        self.mk_table = W.QTableWidget(0, 7, selectionBehavior=W.QAbstractItemView.SelectRows,
                                       editTriggers=W.QAbstractItemView.NoEditTriggers, sortingEnabled=True)
        self.mk_table.setHorizontalHeaderLabels(["Page", "Subject", "Type", "Author", "Status", "Comment", "Value"])
        self.mk_table.horizontalHeader().setStretchLastSection(True)
        self.mk_table.verticalHeader().hide()
        self.mk_table.verticalHeader().setDefaultSectionSize(22)
        self.mk_table.horizontalHeader().setSectionResizeMode(W.QHeaderView.Interactive)   # the user can widen a column
        self.mk_table.setWordWrap(False)
        self.mk_table.setShowGrid(False)
        self._align_headers(self.mk_table, (6,))
        self.mk_table.setTextElideMode(QtCore.Qt.ElideRight)
        self.mk_table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.mk_table.customContextMenuRequested.connect(self._table_menu)
        self.mk_table.itemSelectionChanged.connect(self._table_select)
        hh = self.mk_table.horizontalHeader()
        hh.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        hh.customContextMenuRequested.connect(self._header_menu)
        hh.setToolTip("Right-click to add or remove a column")
        self._filter_timer = QtCore.QTimer(self, singleShot=True, interval=150)
        self._filter_timer.timeout.connect(self.refresh_markups)
        self.mk_filter.textChanged.connect(self._filter_changed)
        self.mk_status.currentIndexChanged.connect(self.refresh_markups)
        mkl.addWidget(self.mk_table)
        self.d_markups = self._dock("Markups List", mkw, QtCore.Qt.BottomDockWidgetArea)
        self.resizeDocks([self.left_dock, self.right_dock], [230, 290], QtCore.Qt.Horizontal)
        self.resizeDocks([self.d_markups], [160], QtCore.Qt.Vertical)      # about three rows

    def _build_shape_props(self, pl):
        """Hatch, text format, order and lock rows. Only those that apply are put into the form, above Replies:
        a QFormLayout keeps the spacing of a hidden row."""
        def row(*widgets):
            box = W.QWidget()
            line = W.QHBoxLayout(box)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(4)
            for w, stretch in widgets:
                line.addWidget(w, stretch)
            return box

        def toggle(text, tip, key, font):
            b = W.QToolButton(text=text, checkable=True)
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            f = b.font()
            getattr(f, font)(True)
            b.setFont(f)
            b.setMinimumWidth(28)
            b.clicked.connect(lambda on: self.format_selection(**{key: on}))
            return b

        self.p_hatch = W.QComboBox()
        for name in (None, *ms.HATCHES):
            self.p_hatch.addItem(name.capitalize() if name else "None", name)
        self.p_hatch.activated.connect(lambda i: self.set_hatch(self.p_hatch.itemData(i)))
        self.p_font = W.QComboBox()
        for key, label in markup_style.FONT_LABELS.items():
            self.p_font.addItem(label, key)
        self.p_font.activated.connect(lambda i: self.format_selection(font=self.p_font.itemData(i)))
        self.p_size = W.QDoubleSpinBox(minimum=1, maximum=288, decimals=1, suffix=" pt")
        self.p_size.setKeyboardTracking(False)
        self.p_size.setAccessibleName("Text size")
        self.p_size.valueChanged.connect(lambda v: self.format_selection(size=v))
        self.p_bold = toggle("B", "Bold", "bold", "setBold")
        self.p_italic = toggle("I", "Italic", "italic", "setItalic")
        self.p_italic.setStyleSheet('font-family: "Times New Roman", serif')     # a bare slanted stroke reads as "/"
        self.p_align = W.QComboBox()
        for name in ms.ALIGN:
            self.p_align.addItem(name.capitalize(), name)
        self.p_align.setAccessibleName("Text alignment")
        self.p_align.activated.connect(lambda i: self.format_selection(align=self.p_align.itemData(i)))
        self.p_front, self.p_back = W.QPushButton("To front"), W.QPushButton("To back")
        self.p_front.clicked.connect(lambda: self.reorder_selection(True))
        self.p_back.clicked.connect(lambda: self.reorder_selection(False))
        self.p_locked = W.QCheckBox("Locked")
        self.p_locked.clicked.connect(self.lock_selection)
        self.p_text_row = row((self.p_bold, 0), (self.p_italic, 0), (self.p_align, 1))
        self.p_order_row = row((self.p_front, 1), (self.p_back, 1))
        self.p_form, self._shape_shown = pl, []
        self._shape_rows = [(W.QLabel(label), w) for label, w in
                            (("Hatch", self.p_hatch), ("Font", self.p_font), ("Size", self.p_size),
                             ("Style", self.p_text_row), ("Order", self.p_order_row), ("", self.p_locked))]
        for pair in self._shape_rows:
            for w in pair:
                w.setParent(self.p_replies.parentWidget())
                w.hide()

    def _show_shape_rows(self, wanted):
        if wanted == self._shape_shown:
            return
        for label, w in self._shape_rows:
            if w in self._shape_shown:
                self.p_form.takeRow(w)
                label.hide()
                w.hide()
        at = self.p_form.getWidgetPosition(self.p_replies)[0]
        for label, w in self._shape_rows:
            if w in wanted:
                self.p_form.insertRow(at, label, w)
                label.show()
                w.show()
                at += 1
        self._shape_shown = wanted

    def _load_shape_props(self, m):
        try:
            hatch = m is not None and ms.can_hatch(m)
            fmt = m is not None and markup_style.text_formats(m)
            wanted = [self.p_hatch] if hatch else []
            if fmt:
                wanted += [self.p_font, self.p_size, self.p_text_row]
            if m is not None:
                wanted += [self.p_order_row, self.p_locked]
            self._show_shape_rows(wanted)
            if hatch:
                self.p_hatch.setCurrentIndex(self.p_hatch.findData((ms.hatch_of(m) or {}).get("pattern")))
            if fmt:
                self.p_size.blockSignals(True)
                self.p_font.setCurrentIndex(self.p_font.findData(fmt["font"]))
                self.p_size.setValue(fmt["size"])
                self.p_size.blockSignals(False)
                self.p_bold.setChecked(fmt["bold"])
                self.p_italic.setChecked(fmt["italic"])
                self.p_align.setVisible("align" in fmt)
                if "align" in fmt:
                    self.p_align.setCurrentIndex(self.p_align.findData(fmt["align"]))
            if m is not None:
                self.p_locked.setChecked(ms.is_locked(m))
        except (RuntimeError, ValueError):      # a stale handle: the selection is about to be refreshed
            pass

    # ---------- hatch, text format, order, lock, format painter ----------
    def set_hatch(self, pattern):
        def apply(m):
            old = ms.hatch_of(m) or {}
            ms.set_hatch(m, pattern, **{k: old[k] for k in ("color", "spacing", "width") if pattern and k in old})
        self._prop(apply)

    def format_selection(self, **kw):
        self._prop(lambda m: ms.format_text(m, **kw))

    def reorder_selection(self, front):
        if not (self.cv and self.cv.selection and self.commit_form()):
            return
        keys = [(m.page_no, m.xref) for m in self.cv.selection]
        try:
            (ms.bring_to_front if front else ms.send_to_back)(self.doc, self.cv.selection)
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
        self.cv.reselect(keys)                  # reordering reloads the document: old handles are stale
        self._after_change()

    def lock_selection(self, locked):
        if not (self.cv and self.cv.selection and self.commit_form()):
            return
        items = self.cv.selection
        try:
            with undo_step(self.doc):
                for m in items:
                    ms.set_locked(m, locked)
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
            return self.cv.reload()
        self.cv.invalidate([items[0].page_no])
        self._after_change()
        self.statusBar().showMessage("Locked." if locked else "Unlocked.")

    def start_painter(self):
        """Format painter; the selected markup, if there is one, is the one to copy from."""
        if not self._need_doc():
            return
        source = self._selected()
        self.set_tool("Painter")
        if source is not None:
            self.cv.paint_from(source)

    def show_panel(self, name: str):
        """Bring a panel to the front: Thumbnails, Bookmarks, Search, Layers, Properties, Tool Chest, Measurements."""
        for tabs, dock in ((self.left_tabs, self.left_dock), (self.right_tabs, self.right_dock)):
            for i in range(tabs.count()):
                if self.panel_name(tabs, i) == name:
                    dock.show()
                    tabs.setCurrentIndex(i)
                    return
        if name == "Markups List":
            self.d_markups.show()

    def eventFilter(self, obj, ev):
        if obj is self.p_comment and ev.type() == QtCore.QEvent.FocusOut:
            self._prop(lambda m: m.set_comment(self.p_comment.toPlainText()), only_if_changed=True)
        return super().eventFilter(obj, ev)

    # ---------- menus ----------
    def _act(self, menu, text, fn, key=None, icon=None, role=W.QAction.NoRole):
        a = menu.addAction(text)
        a.setMenuRole(role)     # macOS moves entries by their words ("Properties", "Settings") unless told not to
        a.triggered.connect(lambda _=False, f=fn: f())
        if key:
            a.setShortcut(QtGui.QKeySequence(key))
        if icon is not None:
            a.setIcon(icon)
        return a

    def _build_menus(self):
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self._act(f, "Open…", self.open_dialog, "Ctrl+O", tool_icon("open"))
        self._act(f, "Projects && revisions…", lambda: open_project(self))
        self._act(f, 'Peer review…', lambda: open_review(self))
        self._act(f, "New from images…", self.new_from_images)
        self._act(f, "Save", self.save, "Ctrl+S", tool_icon("save"))
        self._act(f, "Save As…", self.save_as, "Ctrl+Shift+S")
        self._act(f, "Save encrypted copy…", self.save_encrypted)
        self._act(f, "Optimize / compress copy…", self.optimize)
        self._act(f, "Export as PDF/A…", self.export_pdfa)
        f.addSeparator()
        self._act(f, "Import Bluebeam tool set (.btx)…", self.import_btx)
        self._act(f, "Export page as PNG…", self.export_png)
        self._act(f, "Export Markup Summary (PDF)…", self.export_summary_pdf)
        self._act(f, "Export markups list (CSV)…", lambda: self._export("csv"))
        self._act(f, "Export measurement summary (CSV)…", lambda: self._export("summary"))
        self._act(f, "Print…", self.print_doc, "Ctrl+P", tool_icon("print"))
        f.addSeparator()
        self.act_claude = self._act(f, "Allow Claude to connect", self._toggle_claude)
        self.act_claude.setCheckable(True)
        self._act(f, "How to connect Claude…", self.show_claude_help)
        f.addSeparator()
        self._act(f, "Close tab", lambda: self.close_tab(self.pane.currentIndex()), "Ctrl+W")
        self._act(f, "Quit", self.close, "Ctrl+Q", role=W.QAction.QuitRole)

        e = mb.addMenu("&Edit")
        self.act_undo = self._act(e, "Undo", self.undo, "Ctrl+Z", tool_icon("undo"))
        self.act_redo = self._act(e, "Redo", self.redo, "Ctrl+Y", tool_icon("redo"))
        e.addSeparator()
        self._act(e, "Cut markup", self.cut_markup, "Ctrl+X")
        self._act(e, "Copy markup", self.copy_markup, "Ctrl+C", tool_icon("copy"))
        self._act(e, "Paste markup", self.paste_markup, "Ctrl+V")
        self._act(e, "Duplicate markup", self.duplicate_selected, "Ctrl+D", tool_icon("duplicate"))
        self._act(e, "Delete markup", self.delete_selected, "Delete", tool_icon("delete"))
        self._act(e, "Format painter", self.start_painter, icon=tool_icon("Painter"))
        self._act(e, "Flip horizontally", lambda: self.cv and self.cv.flip_selection(True))
        self._act(e, "Flip vertically", lambda: self.cv and self.cv.flip_selection(False))
        e.addSeparator()
        self._act(e, "Find…", lambda: (self.show_panel("Search"), self.search_edit.setFocus()), "Ctrl+F", tool_icon("search"))
        self._act(e, "Next result", self.next_hit, "F3")

        self._act(e, "Find and count symbols…", lambda: start_search(self))

        v = mb.addMenu("&View")
        self._build_split_menu(v.addMenu("Split view"))
        self.act_snap = self._act(v, "Snap to drawing (F8)", lambda: self.cv and self.cv.set_snap_enabled(self.act_snap.isChecked()))
        self.act_snap.setCheckable(True)
        self.act_snap.setToolTip('Hold Alt to bypass snapping. Shift constrains angles to 45° increments.')
        self.act_highlight = self._act(v, "Highlight form fields", self._toggle_highlight)
        self.act_highlight.setCheckable(True)
        self.act_highlight.setChecked(pref_on(self.prefs.get("highlight_fields", "on")))
        v.addSeparator()
        self._act(v, "Zoom in", lambda: self.cv and self.cv.set_zoom(self.cv.zoom * 1.25), "Ctrl+=", tool_icon("zoom-in"))
        self._act(v, "Zoom out", lambda: self.cv and self.cv.set_zoom(self.cv.zoom / 1.25), "Ctrl+-", tool_icon("zoom-out"))
        self._act(v, "Fit width", lambda: self.cv and self.cv.fit_width(), "Ctrl+0", tool_icon("fit-width"))
        self._act(v, "Fit page", lambda: self.cv and self.cv.fit_page(), "Ctrl+9", tool_icon("fit-page"))
        self._act(v, "Next page", lambda: self.cv and self.cv.step_page(1), "PgDown")
        self._act(v, "Previous page", lambda: self.cv and self.cv.step_page(-1), "PgUp")
        self.views = views.Views(self, v)
        v.addSeparator()
        for i, name in enumerate(("Thumbnails", "Bookmarks", "Search", "Layers"), 1):
            self._act(v, f"{name} panel", lambda n=name: self.show_panel(n), f"Alt+{i}")
        for i, name in enumerate(("Properties", "Tool Chest", "Measurements"), 5):
            self._act(v, f"{name} panel", lambda n=name: self.show_panel(n), f"Alt+{i}")
        self._act(v, "Markups List", lambda: self.show_panel("Markups List"), "Alt+9")
        v.addSeparator()
        for d in (self.left_dock, self.right_dock, self.d_markups):
            v.addAction(d.toggleViewAction())

        d = mb.addMenu("&Document")
        pages = d.addMenu("Pages")
        for text, fn in (("Insert blank page…", self.insert_blank), ("Insert pages from PDF…", self.insert_pdf),
                         ("Insert image as page…", self.insert_image), ("Delete pages…", self.delete_pages),
                         ("Rotate pages…", self.rotate_pages), ("Move page…", self.move_page),
                         ("Extract pages…", self.extract_pages), ("Split document…", self.split_doc),
                         ("Crop page…", self.crop_page), ("Set page labels…", self.page_labels)):
            self._act(pages, text, fn)
        stamping = d.addMenu("Stamp pages")          # text and pictures written onto the pages themselves
        for text, fn in (("Header / footer…", self.header_footer), ("Watermark (text)…", self.watermark),
                         ("Watermark (image)…", self.watermark_image), ("Bates numbering…", self.bates),
                         ("Apply stamp to pages…", self.apply_stamp_to_pages)):
            self._act(stamping, text, fn)
        d.addSeparator()
        for text, fn in (("Flatten markups", self.flatten), ("Unflatten…", self.unflatten),
                         ("Grayscale…", self.grayscale),
                         ("Apply redactions", self.apply_redactions),
                         ("Redact text matches…", self.redact_text), ("OCR (needs tesseract)…", self.ocr),
                         ("Auto-bookmark sheets", self.auto_bookmarks), ("Auto-link sheet references", self.auto_links),
                         ("Properties…", self.metadata), ("Compare documents…", lambda: compare_ui.compare_documents(self)),
                         ("Compare to a difference PDF…", self.compare),
                         ("Overlay pages…", lambda: overlay_ui.overlay_pages(self)),
                         ("Overlay layers…", lambda: overlay_ui.overlay_layers(self)),
                         ("Layers…", self.layers_dialog)):
            self._act(d, text, fn)
        d.addSeparator()
        self._build_forms_menu(d.addMenu("Forms"))

        m = mb.addMenu("&Measure")
        self._act(m, "Calibrate scale (drag a known length)", lambda: self.set_tool("Calibrate"))
        self._act(m, 'Scale presets…', self.scale_preset)
        self._act(m, "Set scale by ratio…", self.scale_ratio)
        self._act(m, "Add viewport scale (drag a region)", lambda: self.set_tool("Viewport"))
        for title, names in (("Radius", ("Radius", "Radius3")), ("Cut out of an area", ("CutPolygon", "CutRect", "CutEllipse")),
                             ("Sketch to scale", ("SketchRect", "SketchEllipse", "SketchLine", "SketchPolygon"))):
            sub = m.addMenu(title)
            for n in names:
                self._act(sub, LABELS[n], lambda n=n: self.set_tool(n), icon=tool_icon(n))
        self.act_arch = self._act(m, "Show feet and inches (12' 6 1/2\")", self.toggle_arch_units)
        self.act_arch.setCheckable(True)
        self._act(m, "Units and precision…", lambda: quantity_ui.units_dialog(self))
        self._act(m, "Manage scales…", self.show_scales)
        self._act(m, 'Remove viewport…', self.remove_viewport)
        self._act(m, "Measurement summary…", self.show_summary)
        m.addSeparator()
        self._act(m, "Takeoff && estimates…", lambda: takeoff.open_workspace(self))
        self._act(m, "Find and count symbols…", lambda: start_search(self))

        s = mb.addMenu("&Sign")
        markup_style.add_stamp_action(self, s)
        self._act(s, "Place visual signature", lambda: self.set_tool("Signature"))
        self._act(s, "Digitally sign (PKCS#12)…", self.digital_sign)
        self._act(s, "Verify signatures…", self.verify_signatures)
        s.addSeparator()
        self._act(s, MANAGE_STAMPS, self.manage_stamps)

        h = mb.addMenu("&Help")
        self._act(h, "About", lambda: W.QMessageBox.about(
            self, "OpenRevu", f"OpenRevu {__version__}\nFree PDF markup, measurement, and review tool.\nAGPL-3.0-or-later."),
            role=W.QAction.AboutRole)

        install(self, v)
        workspaces.install(self, v)
        for menu in mb.findChildren(W.QMenu):
            round_menu(menu)

    def _build_split_menu(self, menu):
        qt = QtCore.Qt
        self._act(menu, "Split side by side", lambda: self.split_view(qt.Horizontal), "Ctrl+2")
        # Command+H hides the program on a Mac
        self._act(menu, "Split top and bottom", lambda: self.split_view(qt.Vertical),
                  "Ctrl+Shift+H" if sys.platform == "darwin" else "Ctrl+H")
        menu.addSeparator()
        self.act_split = self._act(menu, "Open split", self.toggle_split, "F6")

    def _sync_split_actions(self):
        self.act_split.setText("Close split" if self.split_open else "Open split")

    def _build_forms_menu(self, menu):
        add = menu.addMenu("Add field")
        if sys.platform != "darwin":           # the macOS menu bar lines ticks up itself
            add.menuAction().setIcon(self._blank_icon())
        for kind, label in FIELD_LABELS.items():
            self._act(add, label, lambda k=kind: self.add_field(k))
        self._act(menu, "Field properties…", self.field_properties)
        self._act(menu, "Duplicate", self.duplicate_field)
        self._act(menu, "Delete", self.delete_field)
        self._act(menu, "Set tab order…", self.set_tab_order)
        menu.addSeparator()
        self._act(menu, "Reset form", self.reset_form)
        self._act(menu, "Import data…", self.import_form_data)
        self._act(menu, "Export data…", self.export_form_data)
        menu.addSeparator()
        self.act_edit_fields = self._act(menu, "Edit fields", self.toggle_field_mode)
        self.act_edit_fields.setCheckable(True)

    # ---------- toolbars ----------
    def _make_tool_action(self, name: str) -> W.QAction:
        label = LABELS.get(name, name)
        a = W.QAction(tool_icon(name), label, self)
        a.setCheckable(True)
        tip = TOOL_HINTS.get(name, "")
        key = SHORTCUTS.get(name)
        if key:
            a.setShortcut(QtGui.QKeySequence(key))
        a.setToolTip(f"{label}" + (f" ({key})" if key else "") + (f"\n{tip}" if tip else ""))
        a.triggered.connect(lambda _=False, n=name: self.set_tool(n))
        self.addAction(a)  # keeps the shortcut active even when the drop-down menu is closed
        return a

    def _build_toolbars(self):
        self.tool_group = W.QActionGroup(self)
        self.tool_actions: dict[str, W.QAction] = {}
        self.group_buttons: dict[str, W.QToolButton] = {}
        self.tool_to_group: dict[str, str] = {}

        tb = self.addToolBar("Main")
        tb.setObjectName("Main")
        tb.setMovable(False)
        tb.setIconSize(QtCore.QSize(20, 20))
        for icon, text, fn, tip in (("open", "Open", self.open_dialog, f"Open ({native_key('Ctrl+O')})"),
                                    ("save", "Save", self.save, f"Save ({native_key('Ctrl+S')})")):
            a = tb.addAction(tool_icon(icon), text)
            a.setToolTip(tip)
            a.triggered.connect(lambda _=False, f=fn: f())
        tb.addSeparator()
        ua = tb.addAction(tool_icon("undo"), "Undo")
        ua.setToolTip(f"Undo ({native_key('Ctrl+Z')})")
        ua.triggered.connect(lambda: self.undo())
        ra = tb.addAction(tool_icon("redo"), "Redo")
        ra.setToolTip(f"Redo ({native_key('Ctrl+Y')})")
        ra.triggered.connect(lambda: self.redo())
        for a in (tb.actions()):
            if not a.isSeparator():
                tb.widgetForAction(a).setAccessibleName(a.text())

        # ---- the drawing tools and the zoom/page controls float over the canvas
        self.tabs.glass = GlassOverlay(self, self.tabs)
        tools = self.glass.tools
        button = self._bar_button

        for name in ("Select", "Pan"):
            a = self._make_tool_action(name)
            self.tool_group.addAction(a)
            self.tool_actions[name] = a
            tools.add(button(a), None if name == "Select" else 1, a)
        self.tool_actions["Select"].setChecked(True)
        tools.separator(1)
        for rank, (title, names) in enumerate(TOOL_GROUPS.items(), 2):
            btn = W.QToolButton()
            btn.setPopupMode(W.QToolButton.MenuButtonPopup)
            btn.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
            btn.setIconSize(QtCore.QSize(20, 20))
            btn.setFixedSize(BUTTON + 12, BUTTON)
            menu = W.QMenu(title, btn)
            round_menu(menu)
            for n in names:
                a = self._make_tool_action(n)
                self.tool_group.addAction(a)
                self.tool_actions[n] = a
                self.tool_to_group[n] = title
                menu.addAction(a)
            btn.setMenu(menu)
            btn.setDefaultAction(self.tool_actions[names[0]])
            btn.setToolTip(f"{title}: click to use the current tool, or open the list.")
            btn.setAccessibleName(f"{title} tools")
            self.group_buttons[title] = btn
            # Measure is the last to leave the bar: it is what takeoffs need.
            tools.add(btn, 2 if title == "Measure" else rank + 1, menu.menuAction())

        self._build_nav(self.tabs)
        self._activate.watch(self.tabs.glass.nav)

        # ---- Properties toolbar (beside the file buttons)
        pt = self.addToolBar("Properties")
        self.props_bar = pt
        pt.setObjectName("PropertiesBar")
        pt.setMovable(False)
        pt.setIconSize(QtCore.QSize(20, 20))
        pt.addWidget(self._icon_label("line-colour", "Line colour"))
        self.btn_stroke = W.QToolButton()
        self.btn_stroke.setObjectName("swatch")
        self.btn_stroke.setFixedSize(28, 22)
        self.btn_stroke.setToolTip("Line colour (applies to the selected markup, or to new markups)")
        self.btn_stroke.setAccessibleName("Line colour")
        self.btn_stroke.clicked.connect(self.pick_stroke)
        pt.addWidget(self.btn_stroke)
        pt.addWidget(self._icon_label("fill-colour", "Fill colour"))
        self.btn_fill = W.QToolButton()
        self.btn_fill.setObjectName("swatch")
        self.btn_fill.setFixedSize(36, 22)
        self.btn_fill.setPopupMode(W.QToolButton.InstantPopup)
        self.btn_fill.setAccessibleName("Fill colour")
        fm = W.QMenu(self.btn_fill)
        round_menu(fm)
        fm.addAction("No fill", lambda: self._set_fill(None))
        fm.addAction("Choose colour…", self.pick_fill)
        self.btn_fill.setMenu(fm)
        self.btn_fill.setToolTip("Fill colour for rectangles, ellipses, and the selected markup")
        pt.addWidget(self.btn_fill)
        self.w_width = W.QDoubleSpinBox(minimum=0.25, maximum=40, singleStep=0.5, value=1.5, prefix="Width ")
        self.w_opacity = W.QDoubleSpinBox(minimum=0.05, maximum=1, singleStep=0.05, value=1.0, prefix="Opacity ")
        for w in (self.w_width, self.w_opacity):
            w.setObjectName("propField")                      # arrow keys and the wheel still step the value
            w.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
            w.setMinimumWidth(92)                             # and as wide as its text needs in this font
            w.setSizePolicy(W.QSizePolicy.Minimum, W.QSizePolicy.Fixed)
            w.setKeyboardTracking(False)
            pt.addWidget(w)
        self.w_width.valueChanged.connect(lambda v: self._set_numeric("width", v))
        self.w_opacity.valueChanged.connect(lambda v: self._set_numeric("opacity", v))
        pt.addSeparator()
        self.act_keep = pt.addAction(tool_icon("keep"), "Keep tool")
        self.act_keep.setCheckable(True)
        self.act_keep.setToolTip("Keep the tool selected after you place a markup.\nOff: the tool returns to Select, so you can adjust the markup.")
        pt.widgetForAction(self.act_keep).setAccessibleName("Keep tool")
        self.opt_separator = pt.addSeparator()      # only there while tool options follow it
        # tool options, shown only when relevant
        self.opt_stamp_lbl = W.QLabel(" Stamp ")
        self.w_stamp = W.QComboBox(editable=True)
        self.w_stamp.setInsertPolicy(W.QComboBox.NoInsert)
        self.w_stamp.setIconSize(QtCore.QSize(52, 20))
        self.w_stamp.setMinimumWidth(250)            # room for a picture and a name
        self.w_stamp.setMaxVisibleItems(24)
        self.w_stamp.wheelEvent = self._stamp_wheel          # "Manage stamps…" is last: keep it in sight
        self.w_stamp.setSizeAdjustPolicy(W.QComboBox.AdjustToContents)
        self._fill_stamp_combo()
        self.opt_group_lbl = W.QLabel(" Count group ")
        self.w_group = W.QLineEdit("Count")
        self.w_group.setMaximumWidth(120)
        self.w_depth = W.QDoubleSpinBox(minimum=0.001, maximum=1e6, value=1.0, decimals=3, prefix="Depth ")
        self.opt_widgets = {"Stamp": [pt.addWidget(self.opt_stamp_lbl), pt.addWidget(self.w_stamp)],
                            "Count": [pt.addWidget(self.opt_group_lbl), pt.addWidget(self.w_group)],
                            "Volume": [pt.addWidget(self.w_depth)]}
        self.opt_widgets["WallArea"] = self.opt_widgets["Volume"]
        self.opt_widgets["Count"] += count_ui.build_toolbar(self, pt)
        self.w_stamp.currentTextChanged.connect(self._stamp_changed)
        self.w_stamp.currentIndexChanged.connect(self._stamp_changed)
        self.w_stamp.activated.connect(self._stamp_activated)
        self.w_group.textChanged.connect(lambda t: self._each_canvas("count_group", t))
        self.w_depth.valueChanged.connect(lambda v: self._each_canvas("depth", v))
        self._paint_swatch(self.btn_stroke, self.color)
        self._paint_swatch(self.btn_fill, None)
        self._show_tool_options("Select")

    @staticmethod
    def _bar_button(action):
        b = W.QToolButton()
        b.setDefaultAction(action)
        b.setIconSize(QtCore.QSize(20, 20))
        b.setAccessibleName(action.text())
        return b

    def _build_overlay(self, pane):
        """The bars of the second pane: its own zoom and page controls. The drawing tools move to it."""
        pane.glass = GlassOverlay(self, pane, tools=False)
        self._build_nav(pane)
        self._activate.watch(pane.glass.nav)

    def _build_nav(self, pane):
        """The zoom and page bar of one pane. Each control acts on the canvas of that pane."""
        nav, button, cv = pane.glass.nav, self._bar_button, pane.canvas

        def command(text, icon, tip, fn):
            a = W.QAction(tool_icon(icon), text, self)
            a.setToolTip(tip)
            a.triggered.connect(lambda _=False, f=fn: cv() and f(cv()))
            return a

        zo = command("Zoom out", "zoom-out", f"Zoom out ({native_key('Ctrl+-')})", lambda c: c.set_zoom(c.zoom / 1.25))
        nav.add(button(zo), 3, zo)
        box = pane.zoom_box = W.QComboBox(editable=True)
        box.setFixedWidth(82)
        box.addItems([f"{z}%" for z in ZOOMS])
        box.setCurrentText("100%")
        box.setAccessibleName("Zoom level")
        box.activated.connect(lambda _i: self._zoom_from_box(pane))
        box.lineEdit().editingFinished.connect(lambda: self._zoom_from_box(pane))
        nav.add(box)
        zi = command("Zoom in", "zoom-in", f"Zoom in ({native_key('Ctrl+=')})", lambda c: c.set_zoom(c.zoom * 1.25))
        nav.add(button(zi), 3, zi)
        for text, icon, tip, fn in (("Fit width", "fit-width", f"Fit width ({native_key('Ctrl+0')})", lambda c: c.fit_width()),
                                    ("Fit page", "fit-page", f"Fit page ({native_key('Ctrl+9')})", lambda c: c.fit_page())):
            a = command(text, icon, tip, fn)
            nav.add(button(a), 4, a)
        nav.separator(2)
        pv = command("Previous page", "page-up", "Previous page (PgUp)", lambda c: c.step_page(-1))
        nav.add(button(pv), 2, pv)
        spin = pane.page_spin = W.QSpinBox(minimum=1, maximum=1)
        spin.setFixedWidth(52)
        spin.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
        spin.setAlignment(QtCore.Qt.AlignCenter)
        spin.setAccessibleName("Page number")
        spin.setToolTip("Page number")
        pane.page_lbl = W.QLabel(" / 0 ")
        nav.add(spin)
        nav.add(pane.page_lbl, 0)          # the page total gives way only when nothing else can
        nx = command("Next page", "page-down", "Next page (PgDown)", lambda c: c.step_page(1))
        nav.add(button(nx), 2, nx)
        spin.editingFinished.connect(lambda: cv() and cv().goto_page(spin.value() - 1))

    @staticmethod
    def _icon_label(icon_name, tip):
        lbl = W.QLabel()
        lbl.setPixmap(tool_icon(icon_name, 18).pixmap(18, 18))
        lbl.setToolTip(tip)
        lbl.setContentsMargins(4, 0, 0, 0)
        return lbl

    @staticmethod
    def _paint_swatch(btn, rgb):
        if rgb is None:          # no fill: the field colour of the theme with a slashed circle
            pal = W.QApplication.palette()
            btn.setStyleSheet("background: %s; color: %s;" % (pal.base().color().name(), pal.text().color().name()))
            btn.setText("Ø")
        else:
            btn.setText("")
            btn.setStyleSheet("background-color: rgb(%d,%d,%d);" % tuple(int(v * 255) for v in rgb))

    def _show_tool_options(self, tool: str):
        self.opt_separator.setVisible(tool in self.opt_widgets)
        shown = self.opt_widgets.get(tool, [])
        for acts in self.opt_widgets.values():
            for a in acts:
                a.setVisible(a in shown)
        self.w_depth.setPrefix("Height " if tool == "WallArea" else "Depth ")

    def _each_canvas(self, attr, value):
        for w in self.canvases():
            setattr(w, attr, value)

    def _zoom_from_box(self, pane=None):
        pane = pane or self.pane
        cv = pane.canvas()
        if not cv:
            return
        try:
            pct = float(pane.zoom_box.currentText().strip().rstrip("%"))
        except ValueError:
            return self._update_nav(pane)
        cv.set_zoom(max(10.0, min(800.0, pct)) / 100.0 * 96 / 72)

    # ---------- status bar ----------
    def _build_statusbar(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.lbl_claude = W.QLabel()                    # only there while the connection is on
        self.lbl_claude.setStyleSheet("padding: 0 10px;")
        sb.addPermanentWidget(self.lbl_claude)
        self.lbl_claude.hide()
        self.lbl_scale, self.lbl_page, self.lbl_zoom = W.QLabel(), W.QLabel(), W.QLabel()
        for lbl in (self.lbl_scale, self.lbl_page, self.lbl_zoom):
            lbl.setStyleSheet("padding: 0 10px;")
            sb.addPermanentWidget(lbl)

    def _update_status_widgets(self):
        cv = self.cv
        if not cv:
            for lbl in (self.lbl_scale, self.lbl_page, self.lbl_zoom):
                lbl.setText("")
            return
        d, p = cv.doc, cv.current_page()
        scale_setup.update_scale_labels(self, d, p, warn=cv.tool in MEASURE_TOOLS or self._has_measures)
        self.lbl_page.setText(f"Page {p + 1} of {d.page_count}")
        self.lbl_zoom.setText(f"{round(cv.zoom * 72 / 96 * 100)}%")
        self._update_nav(self.pane)

    def _update_nav(self, pane):
        """The zoom and page bar of one pane."""
        cv = pane.canvas()
        if not cv:
            return
        d = cv.doc
        pane.zoom_box.blockSignals(True)
        pane.zoom_box.setCurrentText(f"{round(cv.zoom * 72 / 96 * 100)}%")
        pane.zoom_box.blockSignals(False)
        pane.page_spin.blockSignals(True)
        pane.page_spin.setMaximum(max(1, d.page_count))
        pane.page_spin.setValue(cv.current_page() + 1)
        pane.page_spin.blockSignals(False)
        pane.page_lbl.setText(f" / {d.page_count} ")

    def _canvas_moved(self, cv):
        """A view scrolled or zoomed. It may be the one in the pane that is not active."""
        pane = self.pane_of(cv)
        if pane is None or pane.canvas() is not cv:
            return
        if pane is self.pane:
            self._update_status_widgets()
        else:
            self._update_nav(pane)
        if self.split_open:                                 # the tab names the sheet that shows
            title = self._tab_title(cv)
            if pane.tabText(pane.indexOf(cv)) != title:
                pane.setTabText(pane.indexOf(cv), title)


    # ---------- tabs / files ----------
    def open_dialog(self):
        ps, _ = W.QFileDialog.getOpenFileNames(self, "Open PDF", "", "PDF (*.pdf)")
        for p in ps:
            self.open(p)

    def open(self, path, password=None):
        from .filesafety import PasswordRequired
        path = os.fspath(path)
        already = [w for w in self.canvases() if same_file(w.doc.path, path)]
        if already:
            here = next((w for w in already if self.pane_of(w) is self.pane), None)
            if here is not None:
                self.pane.setCurrentWidget(here)
            else:                               # open in the other pane: show the same document here too
                view = self._make_view(already[0].doc)
                self._add_view(self.pane, view)
                self._update_titles(view.doc)
                self._refit_later([view])
            return
        while True:
            try:
                d = Document(path, password)
                break
            except PasswordRequired:
                password, ok = W.QInputDialog.getText(self, "Password", f"Password for {os.path.basename(path)}:", W.QLineEdit.Password)
                if not ok:
                    return
            except Exception as e:  # unreadable or corrupt file
                return W.QMessageBox.critical(self, "Open failed", str(e))
        self.prefs.add_recent(path)
        self._attach(d, os.path.basename(path))
        if d._permissions is not None:
            self.statusBar().showMessage('Encrypted PDF. Separate exports may replace unknown passwords. '
                                         'Permission flags are retained on Save, not enforced by this editor.')

    def _attach(self, d: Document, title):
        """Show a newly opened document in the active pane."""
        d.recovery_id = recovery.new_id()
        cv = self._make_view(d)
        pane = self.pane
        i = pane.addTab(cv, title)
        self._add_close_button(pane, i, cv)
        pane.setCurrentIndex(i)
        self._sync_central()
        if self.split_open:
            self._update_titles(d)
        self.refresh_all()

        def fit():                                  # start at page width, like Revu
            if not sip.isdeleted(cv):
                self._fit_quietly(cv)

        QtCore.QTimer.singleShot(0, fit)
        self.statusBar().showMessage(f"{title}: {d.page_count} page(s). Pick a tool from the toolbar.")
        QtCore.QTimer.singleShot(0, lambda: self._form_notes(cv))     # after the messages about opening

    def _make_view(self, d: Document) -> Canvas:
        """A canvas on `d`, wired to the window and set up like the others. Not yet in a pane."""
        cv = Canvas(d)
        cv.status.connect(self.statusBar().showMessage)
        cv.snap_changed.connect(self.act_snap.setChecked)
        cv.changed.connect(self._after_change)
        cv.selection_changed.connect(self._load_props)
        cv.page_changed.connect(lambda _i, c=cv: self._canvas_moved(c))
        cv.zoom_changed.connect(lambda _z, c=cv: self._canvas_moved(c))
        cv.repainted.connect(lambda pages, c=cv: self._mirror(c, pages, False))
        cv.reloaded.connect(lambda c=cv: self._mirror(c, None, True))
        cv.tool_done.connect(self._tool_done)
        cv.tool_ended.connect(lambda: self.set_tool("Select"))
        cv.context_requested.connect(self._canvas_menu)
        cv.escaped.connect(self.views.leave_full_screen)
        cv.form_changed.connect(lambda c=cv: self._form_filled(c))
        cv.field_mode_changed.connect(self._sync_field_actions)
        cv.field_drawn.connect(lambda kind, pno, rect, c=cv: self._field_drawn(c, kind, pno, rect))
        cv.field_moved.connect(lambda field, rect, c=cv: self._field_moved(c, field, rect))
        cv.field_request.connect(self._field_request)
        cv.field_menu.connect(self.show_field_menu)
        cv.set_highlight_fields(self.act_highlight.isChecked())
        cv.stamp_library, cv.custom_stamp = self.stamp_library, self._custom_stamp
        cv.color, cv.fill, cv.width, cv.opacity = self.color, self.fill_color, self.w_width.value(), self.w_opacity.value()
        cv.stamp_text, cv.count_group, cv.depth = self._stamp_text, self.w_group.text(), self.w_depth.value()
        count_ui.apply_to(self, cv)
        cv.set_tool(next((n for n, a in self.tool_actions.items() if a.isChecked()), "Select"))
        self._activate.watch(cv)
        return cv

    def _add_close_button(self, pane, i, cv):
        """A close button that follows the theme (Qt's own cross is always dark)."""
        side = W.QTabBar.LeftSide if sys.platform == "darwin" else W.QTabBar.RightSide
        b = W.QPushButton(tool_icon("close", 14), "")
        b.setObjectName("tabClose")
        b.setFixedSize(18, 18)
        b.setIconSize(QtCore.QSize(12, 12))
        b.setFocusPolicy(QtCore.Qt.NoFocus)
        b.setToolTip(f"Close tab ({native_key('Ctrl+W')})")
        b.setAccessibleName("Close tab")
        b.clicked.connect(lambda _=False: self.close_view(cv))
        b.installEventFilter(self._activate)
        pane.tabBar().setTabButton(i, side, b)

    def new_from_images(self):
        ps, _ = W.QFileDialog.getOpenFileNames(self, "Images", "", "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)")
        if ps:
            try:
                self._attach(Document.from_images(ps), "Untitled")
            except ERRORS as e:
                W.QMessageBox.warning(self, "OpenRevu", str(e))

    def close_tab(self, i):
        """Close tab `i` of the active pane."""
        if i >= 0:
            self.close_view(self.pane.widget(i))

    def _ask_to_save(self, doc) -> bool:
        """For a document that is about to close. False: the user kept it open."""
        if not doc.modified:
            return True
        r = W.QMessageBox.question(self, "Unsaved changes", "Save changes before you close?",
                                   W.QMessageBox.Save | W.QMessageBox.Discard | W.QMessageBox.Cancel)
        if r == W.QMessageBox.Cancel:
            return False
        if r != W.QMessageBox.Save:
            return True
        self._deselect(doc)                       # a save renumbers objects
        return self._save(doc)

    def close_view(self, cv, *, every_view=False, ask=True) -> bool:
        """Close one tab, or every view of its document. Saving is asked about only with the last view."""
        if not self.commit_form(cv):
            return False
        d = cv.doc
        views = self.canvases_for(d) if every_view else [cv]
        if len(views) == len(self.canvases_for(d)):
            if ask and not self._ask_to_save(d):
                return False
            self._remove_recovery(d.recovery_id)
            self._autosave_rev.pop(d.recovery_id, None)
            d.clear_history()
        for v in views:
            self._remove_view(v)
        self._views_removed()
        self._sync_central()
        if not self.tabs.count():
            self._pane_tab_changed(self.tabs)
        return True

    def keyPressEvent(self, ev):
        if ev.key() == QtCore.Qt.Key_Escape and self.isFullScreen():    # Esc from a side panel
            return self.views.leave_full_screen()
        super().keyPressEvent(ev)

    def closeEvent(self, ev):
        if self.split_open:
            # Ask about every document before closing any: Cancel leaves the split as it was.
            for cv in self.documents():
                if not (all(self.commit_form(v) for v in self.canvases_for(cv.doc)) and self._ask_to_save(cv.doc)):
                    return ev.ignore()
                cv.reload()                              # saving renumbered its objects
            while self.canvases():
                if not self.close_view(self.canvases()[0], every_view=True, ask=False):
                    return ev.ignore()
        while self.canvases():
            if not self.close_view(self.canvases()[0], every_view=True):
                return ev.ignore()
        self.mcp.stop()
        self.views.leave_full_screen()                  # the saved layout is the windowed one
        self.prefs.set("geometry", self.saveGeometry())
        self.prefs.set("state", self.saveState())
        ev.accept()

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        at = self.mapToGlobal(ev.pos())
        for pane in self.panes:                          # a file dropped on a pane opens there
            if pane.rect().contains(pane.mapFromGlobal(at)):
                self.set_active_pane(pane)
        for u in ev.mimeData().urls():
            if u.toLocalFile().lower().endswith(".pdf"):
                self.open(u.toLocalFile())

    def _save(self, d: Document, *, save_as=False) -> bool:
        from .filesafety import FileChangedError
        path = None if save_as else d.path
        force = False
        notice = d.credential_notice
        try:
            while True:
                if not path:
                    path, _ = W.QFileDialog.getSaveFileName(self, "Save As" if save_as else "Save",
                                                            d.suggested_path or "", "PDF (*.pdf)")
                    if not path:
                        return False
                    save_as = True
                try:
                    d.save(path, force=force)
                    break
                except FileChangedError as error:
                    box = W.QMessageBox(self)
                    box.setWindowTitle("Digitally signed PDF" if error.signed else "File changed on disk")
                    box.setIcon(W.QMessageBox.Warning)
                    box.setTextFormat(QtCore.Qt.PlainText)
                    box.setText(str(error))
                    copy = box.addButton("Save As…", W.QMessageBox.AcceptRole)
                    overwrite = box.addButton("Save anyway" if error.signed else "Overwrite", W.QMessageBox.DestructiveRole)
                    box.addButton("Cancel", W.QMessageBox.RejectRole)
                    box.setDefaultButton(copy)
                    box.exec_()
                    if box.clickedButton() is overwrite:
                        force = error  # approve just the version we warned about
                    elif box.clickedButton() is copy:
                        path, force, save_as = None, False, True
                    else:
                        return False
            if save_as:
                self._update_titles(d)
                self.prefs.add_recent(path)
        except ERRORS as e:
            W.QMessageBox.warning(self, "Save failed", str(e))
            return False
        self._autosave_rev.pop(d.recovery_id, None)
        self.statusBar().showMessage(("Saved. " + notice) if notice else "Saved")
        self._remove_recovery(d.recovery_id)
        return True

    def _remove_recovery(self, key):
        try:
            recovery.remove(key)
        except OSError as e:
            self.statusBar().showMessage(f'Could not remove old recovery snapshot: {e}')

    def _deselect(self, doc):
        for cv in self.canvases_for(doc):
            cv.select(None)

    def save(self):
        if self._need_doc():
            self._deselect(self.doc)  # a save renumbers objects, so drop the selection
            if self._save(self.doc):
                self.cv.reload()
                self._after_change()

    def save_as(self):
        if self._need_doc():
            self._deselect(self.doc)
            if self._save(self.doc, save_as=True):
                self.cv.reload()
                self._after_change()

    def save_encrypted(self):
        if not self._need_doc():
            return
        pw, ok = W.QInputDialog.getText(self, "Encrypt", "Password to open the copy:", W.QLineEdit.Password)
        if ok and pw:
            p, _ = W.QFileDialog.getSaveFileName(self, "Save encrypted copy", "", "PDF (*.pdf)")
            if p:
                self._run(self.doc.save_encrypted, p, pw, msg="Encrypted copy saved")

    def optimize(self):
        if self._need_doc():
            p, _ = W.QFileDialog.getSaveFileName(self, "Optimized copy", "", "PDF (*.pdf)")
            if p:
                self.cv.select(None)                    # saving an optimized copy renumbers the open document
                r = self._run(self.doc.optimize, p)
                self.cv.reload()
                if r:
                    self.statusBar().showMessage(f"{r[0]:,} to {r[1]:,} bytes")

    def _export(self, kind):
        if self._need_doc():
            p, _ = W.QFileDialog.getSaveFileName(self, "Export CSV", f"{kind}.csv", "CSV (*.csv)")
            if p:
                self._run(self.doc.export_csv if kind == "csv" else self.doc.export_summary_csv, p)

    def export_png(self):
        if self._need_doc():
            p, _ = W.QFileDialog.getSaveFileName(self, "Export PNG", "page.png", "PNG (*.png)")
            if p:
                self._run(self.doc.export_png, self.cv.current_page(), p, 200)

    def print_doc(self, selected=None, only_selected=False):
        if not self._need_doc():
            return
        self.thumbs.flush()
        run_print(self, self.doc, self.cv.current_page(), self.thumbs.rows() if selected is None else selected,
                  self.statusBar().showMessage, only_selected=only_selected)

    # ---------- tools & the Properties toolbar ----------
    def set_tool(self, name, announce=True):
        if self.cv:
            self.cv.commit_text(keep_tool=True)
        if name in self.tool_actions:
            self.tool_actions[name].setChecked(True)
        grp = self.tool_to_group.get(name)
        if grp:
            self.group_buttons[grp].setDefaultAction(self.tool_actions[name])
        for w in self.canvases():
            w.set_tool(name)
        self._show_tool_options(name)
        self._update_status_widgets()                       # measuring tools warn about an unset scale
        if announce:  # a silent switch keeps the result message of the tool that just finished
            hint = TOOL_HINTS.get(name, "")
            self.statusBar().showMessage(f"{LABELS.get(name, name)}. {hint}".strip())

    def _tool_done(self):
        """After a markup is placed, go back to Select (as in Revu) unless the tool is kept."""
        cv = self.cv
        if cv and cv.tool not in PERSISTENT_TOOLS and not self.act_keep.isChecked():
            self.set_tool("Select", announce=False)

    def toggle_arch_units(self):
        if not self._need_doc():
            return self.act_arch.setChecked(False)
        style = "feet-inches" if self.act_arch.isChecked() else "decimal"
        if self._run(self.doc.set_unit_style, style, self.doc.fraction) is not None:
            self.refresh_markups()
            self.statusBar().showMessage("Lengths in feet and inches." if style == "feet-inches" else "Decimal lengths.")

    def _selected(self):
        return self.cv.selected if self.cv else None

    def pick_stroke(self):
        c = W.QColorDialog.getColor(QtGui.QColor(*[int(v * 255) for v in self.color]), self)
        if c.isValid():
            self._set_stroke((c.redF(), c.greenF(), c.blueF()))

    def pick_fill(self):
        c = W.QColorDialog.getColor(parent=self)
        if c.isValid():
            self._set_fill((c.redF(), c.greenF(), c.blueF()))

    def _set_stroke(self, rgb):
        """Selected markup if there is one, otherwise the default for new markups."""
        if self._selected() is not None:
            if not self._prop(lambda m: m.set_colors(stroke=rgb)):
                return
        else:
            self.color = rgb
            self._each_canvas("color", rgb)
        self._paint_swatch(self.btn_stroke, rgb)

    def _set_fill(self, rgb):
        if self._selected() is not None:
            if rgb is None or not self._prop(lambda m: m.set_colors(fill=rgb)):
                return
        else:
            self.fill_color = rgb
            self._each_canvas("fill", rgb)
        self._paint_swatch(self.btn_fill, rgb)

    def _set_numeric(self, attr, value):
        if self._busy:
            return
        m = self._selected()
        if m is not None:
            self._prop((lambda m: m.set_width(value)) if attr == "width" else (lambda m: m.set_opacity(value)))
        else:
            self._each_canvas(attr, value)

    # ---------- refresh ----------
    def _title(self):
        """The name of the active document, starred if it has unsaved changes."""
        d = self.doc
        return ("*" if d and d.modified else "") + (self.doc_name(d) if d else "Untitled")

    # ---------- forms ----------
    def _form_filled(self, cv):
        """A value was written in `cv`, which need not be the tab in front any more."""
        # while tabs switch, the current index is already the new one and the current widget still the old one
        if (cv is self.cv and self.pane.indexOf(cv) == self.pane.currentIndex()) \
                or (cv is not self.cv and self.split_open and cv.doc is self.doc):
            self._after_change()
        else:
            self._update_titles(cv.doc)

    def _sync_field_actions(self):
        self.act_edit_fields.setChecked(bool(self.cv and self.cv.field_mode == "edit"))

    def _field_request(self, what):
        self.field_properties() if what == "properties" else self.delete_field()

    def _toggle_highlight(self):
        on = self.act_highlight.isChecked()
        self.prefs.set("highlight_fields", "on" if on else "off")
        for cv in self.canvases():
            cv.set_highlight_fields(on)

    def _form_notes(self, cv):
        """Once for each document: what OpenRevu cannot do with its form."""
        if sip.isdeleted(cv) or self.pane_of(cv) is None:
            return
        try:
            if forms.is_dynamic_xfa(cv.doc):
                box = W.QMessageBox(W.QMessageBox.Information, "XFA form", forms.XFA_MESSAGE, W.QMessageBox.Ok, self)
                box.setTextFormat(QtCore.Qt.PlainText)
                box.setAttribute(QtCore.Qt.WA_DeleteOnClose)
                box.setModal(False)          # nothing waits for the answer, so nothing is blocked
                box.show()
            elif forms.has_scripts(cv.doc):
                self.statusBar().showMessage("This PDF has scripts. Calculations are kept but not run.")
        except (RuntimeError, ValueError):
            pass

    # ---------- stamps ----------
    def _stamp_icon(self, name):
        try:
            picture = stamp_ui._pixmap(self.stamp_library.preview(name, 208), 104, 40)
        except stamp_ui.ERRORS:
            return QtGui.QIcon()
        icon = QtGui.QIcon(picture)
        icon.addPixmap(picture, QtGui.QIcon.Selected)          # no highlight tint over the stamp's colours
        return icon

    def _fill_stamp_combo(self):
        box = self.w_stamp
        box.blockSignals(True)
        box.clear()
        box.addItems(STAMPS)
        names = self.stamp_library.names()
        if names:
            box.insertSeparator(box.count())
            for name in names:
                box.addItem(self._stamp_icon(name), name, "library")
        box.insertSeparator(box.count())
        box.addItem(STAMP_PAGES, "pages")
        box.addItem(MANAGE_STAMPS, "manage")
        if self._custom_stamp not in names:
            self._custom_stamp = None
        self._show_stamp()
        box.lineEdit().setCursorPosition(0)
        box.blockSignals(False)

    def _show_stamp(self):
        """Put the stamp in use back into the combo box."""
        box = self.w_stamp
        for i in range(box.count()):
            if self._custom_stamp and box.itemData(i) == "library" and box.itemText(i) == self._custom_stamp:
                return box.setCurrentIndex(i)
        i = box.findText(self._stamp_text)
        box.setCurrentIndex(i) if i >= 0 and box.itemData(i) is None else box.setEditText(self._stamp_text)

    def _stamp_changed(self, *_):
        box = self.w_stamp
        i, text = box.currentIndex(), box.currentText()
        kind = box.itemData(i) if i >= 0 and box.itemText(i) == text else None     # typed text is its own stamp
        if kind in ("manage", "pages"):
            return
        if kind is not None:
            box.lineEdit().setCursorPosition(0)      # a long name is shown from its start
        self._custom_stamp = text if kind == "library" else None
        if kind != "library":
            self._stamp_text = text
        self._each_canvas("custom_stamp", self._custom_stamp)
        self._each_canvas("stamp_text", self._stamp_text)

    def _stamp_wheel(self, e):
        box = self.w_stamp                  # the wheel goes through the stamps but never opens "Manage stamps…"
        if e.angleDelta().y() < 0 and box.currentIndex() >= box.count() - 4:
            return e.accept()
        W.QComboBox.wheelEvent(box, e)

    def _stamp_activated(self, i):
        if self.w_stamp.itemData(i) == "manage":
            self._show_stamp()
            QtCore.QTimer.singleShot(0, self.manage_stamps)       # once the list has closed
        elif self.w_stamp.itemData(i) == "pages":
            self._show_stamp()
            QtCore.QTimer.singleShot(0, self.apply_stamp_to_pages)

    def manage_stamps(self):
        stamp_ui.manage_stamps(self)

    def library_changed(self):
        self._fill_stamp_combo()
        self._each_canvas("custom_stamp", self._custom_stamp)
        self._refresh_chest()

    def arm_custom_stamp(self, name):
        """The next click or drag with the Stamp tool places this stamp of the library."""
        if name not in self.stamp_library.names():
            return self.statusBar().showMessage(f"There is no stamp named '{name}' any more.")
        self._custom_stamp = name
        self._show_stamp()
        self.w_stamp.lineEdit().setCursorPosition(0)
        self._each_canvas("custom_stamp", name)
        if not self.cv:
            return self.statusBar().showMessage("Open a document to place the stamp.")
        self.set_tool("Stamp", announce=False)
        self.statusBar().showMessage(f"Click or drag on the page to place '{name}'.")

    # ---------- Claude ----------
    def _toggle_claude(self):
        if not self.act_claude.isChecked():
            return self.mcp.stop()
        if not self.mcp.start():
            W.QMessageBox.warning(self, "Claude", plain(self.mcp.error))

    def _claude_state(self, on):
        self.act_claude.setChecked(on)          # setChecked does not trigger the action, so this cannot loop
        self.lbl_claude.setText("Claude can connect" if on else "")
        self.lbl_claude.setVisible(on)

    def _claude_activity(self, text):
        if text.startswith("Claude:"):
            self.lbl_claude.setText("Claude connected")
        self.statusBar().showMessage(text)

    def claude_help_dialog(self):
        command = mcp_command()
        line = 'claude mcp add openrevu -- ' + " ".join(f'"{c}"' if i == 0 or " " in c else c
                                                       for i, c in enumerate(command))
        entry = {"command": command[0], **({"args": command[1:]} if command[1:] else {})}
        config = json.dumps({"mcpServers": {"openrevu": entry}}, indent=2)
        dlg = W.QDialog(self)
        dlg.setWindowTitle("Connect Claude")
        dlg.setFixedWidth(640)
        layout = W.QVBoxLayout(dlg)
        intro = "Set this up once. Then turn on File ▸ Allow Claude to connect whenever Claude should work with you."
        if command[1:] or not getattr(sys, "frozen", False):
            intro += ' Running from source also needs this once, in the OpenRevu folder: pip install -e ".[mcp]"'
        layout.addWidget(W.QLabel(intro, wordWrap=True))
        dlg.fields = []
        for title, text, lines in (("Claude Code: run this in a terminal", line, 1),
                                   ("Claude Desktop: add to claude_desktop_config.json", config,
                                    config.count("\n") + 1)):
            layout.addWidget(W.QLabel(title))
            field = W.QPlainTextEdit(text, readOnly=True)
            field.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
            if lines == 1:
                field.setFixedHeight(3 * field.fontMetrics().lineSpacing() + 12)
            else:
                field.setFixedHeight((lines + 1) * field.fontMetrics().lineSpacing() + 12)
                field.setLineWrapMode(W.QPlainTextEdit.NoWrap)
            layout.addWidget(field)
            copy = W.QPushButton("Copy", autoDefault=False)
            copy.clicked.connect(lambda _=False, t=text: W.QApplication.clipboard().setText(t))
            row = W.QHBoxLayout()
            row.addStretch(1)
            row.addWidget(copy)
            layout.addLayout(row)
            dlg.fields.append((field, copy))
        close = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        close.rejected.connect(dlg.reject)
        layout.addWidget(close)
        dlg.resize(640, layout.totalHeightForWidth(640))       # the wrapped text needs its full height
        return dlg

    def show_claude_help(self):
        dlg = self.claude_help_dialog()
        dlg.exec_()
        dlg.deleteLater()

    def _after_change(self):
        takeoff.refresh(self)
        self._catch_up_views()
        if self.doc:
            self.act_arch.setChecked(self.doc.unit_style == "feet-inches")  # undo and redo can change the style
        self.refresh_sheets()
        self.refresh_markups()
        self._load_props()
        self._update_status_widgets()
        if self.split_open:
            self._update_titles()
        elif self.cv:
            self._update_titles(self.doc)

    def refresh_all(self):
        self.act_snap.setChecked(bool(self.cv and self.cv.snap_enabled))
        self.act_snap.setEnabled(bool(self.cv))
        self.refresh_markups()
        self.refresh_thumbs()
        self.refresh_toc()
        self.refresh_layers()
        self.refresh_sheets()
        self._load_props()
        self._update_status_widgets()
        d = self.doc
        self.act_arch.setChecked(bool(d) and d.unit_style == "feet-inches")
        self.setWindowTitle(f"OpenRevu — {d.path}" if d and d.path else "OpenRevu")

    def _filter_changed(self, text):
        if text and self.mk_filter.hasFocus():
            self._filter_timer.start()
        else:
            self.refresh_markups()

    def refresh_markups(self):
        self._filter_timer.stop()
        self._rows = []
        t = self.mk_table
        t.setSortingEnabled(False)
        t.setRowCount(0)
        self.meas_table.setRowCount(0)
        d = self.doc
        cols = d.columns if d else []
        markups = list(d.markups()) if d else []
        spaces = takeoff.spaces(d, markups) if d else {}
        headers = ["Page", "Subject", "Type", "Author", "Status", "Comment", "Value"] + [c["name"] for c in cols]
        if spaces:
            headers.append('Space')
        items = ms.without_parts(markups)
        extra, found = quantities.extra_columns(items, d)
        headers += extra
        t.setColumnCount(len(headers))
        t.setHorizontalHeaderLabels(headers)
        self._align_headers(t, (6,))
        if d:
            q, st = self.mk_filter.text().lower(), self.mk_status.currentIndex()
            totals, groups = {}, {}
            for m in items:
                r = quantities.reported(m)
                if r:
                    kind, value, unit = r
                    totals[kind, unit] = totals.get((kind, unit), 0) + value
                    key = m.subject, kind, unit
                    n, subtotal = groups.get(key, (0, 0))
                    groups[key] = n + 1, subtotal + value
                status = m.status
                if st and STATUSES[st - 1] != status:
                    continue
                val = quantities.text(m)
                cv = takeoff.values(m)
                row = [str(m.page_no + 1), m.subject, m.kind, m.author, status, m.comment, val] \
                    + [custom_text(cv.get(c["name"])) for c in cols]
                if spaces:
                    row.append(takeoff.space_for(m, spaces))
                more = found.get((m.page_no, m.xref), {})
                row += [quantities.column_text(more.get(h)) for h in extra]
                if q and q not in " ".join(row).lower():
                    continue
                i = t.rowCount()
                t.insertRow(i)
                for c, txt in enumerate(row):
                    it = W.QTableWidgetItem(txt)
                    it.setToolTip(txt)                 # the full text, when the column is too narrow
                    if c == 6:
                        it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                    if c == 0:
                        it.setData(QtCore.Qt.UserRole, len(self._rows))
                        it.setData(QtCore.Qt.DisplayRole, int(txt))
                    t.setItem(i, c, it)
                self._rows.append(m)
            for k, ((subj, kind, unit), (n, tot)) in enumerate(sorted(groups.items())):
                self.meas_table.insertRow(k)
                for c, v in enumerate((subj, str(n), quantities.number(d, kind, tot, unit),
                                       takeoff.unit_text(kind, unit, d))):
                    item = W.QTableWidgetItem(v)
                    item.setToolTip(v)
                    if c in (1, 2):
                        item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                    self.meas_table.setItem(k, c, item)
        t.setSortingEnabled(True)
        if not getattr(self, "_mk_widths_set", False):
            for col, width in enumerate((60, 140, 90, 90, 90, 260, 100)):
                t.setColumnWidth(col, width)
            self._mk_widths_set = True
        self._has_measures = bool(d) and bool(totals)
        self._rebuild_custom_fields()
        if d:
            lines = [f"{k.title()}: {d.fmt(k, v, u)}" for (k, u), v in sorted(totals.items())]
            self.totals.setText("Totals — " + ("; ".join(lines) if lines else "no measurements yet"))
        else:
            self.totals.setText("")

    def _table_select(self):
        rows = self.mk_table.selectionModel().selectedRows()
        if rows and self.cv:
            idx = self.mk_table.item(rows[0].row(), 0).data(QtCore.Qt.UserRole)
            m = self._rows[idx]
            self.cv.select(m)
            self.cv.goto_page(m.page_no, max(0, m.rect.y0 - 80))

    def refresh_thumbs(self):
        self.thumbs.clear()
        d = self.doc
        if not d:
            return
        for i in range(d.page_count):
            item = W.QListWidgetItem(f"{d.page_label(i) or i + 1}")
            item.setTextAlignment(QtCore.Qt.AlignHCenter)
            item.setSizeHint(QtCore.QSize(self.thumbs.cell.width() - 2, 126))     # placed right before it has a picture
            self.thumbs.addItem(item)
        self._thumb_next = 0
        self._thumb_doc = d
        QtCore.QTimer.singleShot(0, self._thumb_tick)

    def _thumb_tick(self):
        d = getattr(self, "_thumb_doc", None)
        if d is None or d is not self.doc or self.thumbs.count() != d.page_count:
            return
        for _ in range(4):
            i = self._thumb_next
            if i >= d.page_count:
                break
            try:
                pix = d.thumbnail(i, 100)
            except Exception:
                return
            img = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
            self.thumbs.item(i).setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(img.copy())))
            self._thumb_next += 1
        if self._thumb_next < d.page_count:
            QtCore.QTimer.singleShot(5, self._thumb_tick)

    def refresh_toc(self):
        self.toc.clear()
        d = self.doc
        if not d:
            return
        stack: list = []
        for lvl, title, page in d.toc():
            item = W.QTreeWidgetItem([title])
            item.setData(0, QtCore.Qt.UserRole, max(1, page))
            while len(stack) >= lvl:
                stack.pop()
            (stack[-1] if stack else self.toc.invisibleRootItem()).addChild(item)
            stack.append(item)
        self.toc.expandAll()

    def refresh_layers(self):
        self.layer_list.blockSignals(True)
        self.layer_list.clear()
        d = self.doc
        layers = d.layers() if d else []
        if d and not layers:
            it = W.QListWidgetItem("This PDF has no layers.")
            it.setFlags(QtCore.Qt.NoItemFlags)
            self.layer_list.addItem(it)
        for l in layers:
            it = W.QListWidgetItem(l["text"] or f"Layer {l['number']}")
            it.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(QtCore.Qt.Checked if l["on"] else QtCore.Qt.Unchecked)
            it.setData(QtCore.Qt.UserRole, l["number"])
            self.layer_list.addItem(it)
        self.layer_list.blockSignals(False)

    def refresh_sheets(self):
        """Fill the Sheets table. This reads text from every page, so it runs only while the panel is visible."""
        if self.panel_name(self.left_tabs, self.left_tabs.currentIndex()) != "Sheets" or self.left_dock.isHidden():
            return
        t = self.sheets_table
        if not getattr(self, "_sheets_widened", False):       # the table needs more room than the other panels
            self._sheets_widened = True
            if self.left_dock.width() < 390:
                self.resizeDocks([self.left_dock], [400], QtCore.Qt.Horizontal)
        keep = set(self.sheets_selected_pages())
        t.blockSignals(True)
        t.setRowCount(0)
        d = self.doc
        for r in (d.sheet_table() if d else []):
            i = t.rowCount()
            t.insertRow(i)
            info = d.sheet_info(r["page"] - 1, detect=False)
            vals = [str(r["page"]), r["number"], r["title"], r["discipline"], r["revision"]]
            for c, v in enumerate(vals):
                it = W.QTableWidgetItem(v)
                if c in (0, 4):
                    it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
                if c in (1, 2, 3):
                    it.setToolTip(v)                  # the full text, when the column is narrow
                if c == 4 and info["revisions"]:
                    it.setToolTip("\n".join(f"{x['rev']}  {x['date']}  {x['description']}" for x in info["revisions"]))
                t.setItem(i, c, it)
            if r["page"] - 1 in keep:  # selectRow would drop the earlier rows, so add each row to the selection
                t.selectionModel().select(t.model().index(i, 0), QtCore.QItemSelectionModel.Select | QtCore.QItemSelectionModel.Rows)
        t.blockSignals(False)
        if not getattr(self, "_sheet_widths_set", False):
            hh = t.horizontalHeader()
            hh.setSectionResizeMode(W.QHeaderView.Interactive)
            hh.setSectionResizeMode(2, W.QHeaderView.Stretch)    # the title takes the room that is left, so no scrolling
            hh.setStretchLastSection(False)
            for col, width in ((0, 40), (1, 66), (3, 96), (4, 40)):
                t.setColumnWidth(col, width)
            self._sheet_widths_set = True

    def sheets_selected_pages(self) -> list[int]:
        return sorted({int(self.sheets_table.item(i.row(), 0).text()) - 1 for i in self.sheets_table.selectedIndexes()})

    def _sheet_selected(self):
        pages = self.sheets_selected_pages()
        if pages and self.cv:
            self.cv.goto_page(pages[0])

    def _sheet_edited(self, item):
        if not self.cv or item.column() not in (1, 2, 3):
            return
        pno = int(self.sheets_table.item(item.row(), 0).text()) - 1
        field = ("number", "title", "discipline")[item.column() - 1]
        self._run(self.doc.set_sheet, pno, **{field: item.text()})
        self.refresh_sheets()              # also puts the old value back when the edit was rejected (a duplicate number)

    def export_sheet_csv(self):
        if self._need_doc():
            p, _ = W.QFileDialog.getSaveFileName(self, "Export sheet list", "sheets.csv", "CSV (*.csv)")
            if p:
                self._run(self.doc.export_sheet_index_csv, p)

    def _layer_toggled(self, item):
        if self.cv and item.data(QtCore.Qt.UserRole) is not None:
            on = item.checkState() == QtCore.Qt.Checked
            self._run(self.doc.set_layer, item.data(QtCore.Qt.UserRole), on, structural=True)

    # ---------- properties panel ----------
    def _load_props(self):
        m = self._selected()
        panel = (self.p_subject, self.p_comment, self.p_status, self.p_reply)
        for w in panel + (self.w_width, self.w_opacity):
            w.blockSignals(True)
        self._busy = True
        for w in panel:
            w.setEnabled(m is not None)
        self.p_replies.clear()
        if m is not None:
            try:
                self.p_info.setText(f"{m.kind} on page {m.page_no + 1}" + (f"\n{quantities.text(m)}" if m.measurement() else ""))
                self.p_subject.setText(m.subject)
                self.p_comment.setPlainText(m.comment)
                self.p_status.setCurrentIndex(STATUSES.index(m.status) if m.status in STATUSES else 0)
                colors = m.annot.colors
                if colors.get("stroke"):
                    self._paint_swatch(self.btn_stroke, tuple(colors["stroke"]))
                self._paint_swatch(self.btn_fill, tuple(colors["fill"]) if colors.get("fill") else None)
                self.w_width.setValue(m.annot.border.get("width", 1) or 1)
                self.w_opacity.setValue(m.annot.opacity if m.annot.opacity >= 0 else 1)
                for a, t in m.replies():
                    self.p_replies.addItem(f"{a}: {t}")
                cv = takeoff.values(m)
                for name, (col, ed) in self.p_custom_editors.items():
                    val = custom_text(cv.get(name, ""))
                    ed.blockSignals(True)
                    (ed.setCurrentText if isinstance(ed, W.QComboBox) else ed.setText)(val)
                    ed.blockSignals(False)
                    ed.setEnabled(True)
            except Exception:
                pass
        else:
            for _col, ed in self.p_custom_editors.values():
                ed.setEnabled(False)
            self.p_info.setText("Select a markup to see its properties.")
            self.p_subject.clear()
            self.p_comment.clear()
            self._paint_swatch(self.btn_stroke, self.color)
            self._paint_swatch(self.btn_fill, self.fill_color)
            self.w_width.setValue(self.cv.width if self.cv else 1.5)
            self.w_opacity.setValue(self.cv.opacity if self.cv else 1.0)
        self._load_shape_props(m)
        self.measure_props.load(m)
        self._busy = False
        for w in panel + (self.w_width, self.w_opacity):
            w.blockSignals(False)

    def _prop(self, fn, only_if_changed=False):
        m = self._selected()
        if m is None:
            return
        if only_if_changed and self.p_comment.toPlainText() == m.comment:
            return
        try:
            fn(m)
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
            return self._load_props()          # put the stored value back into the field that was refused
        self.cv.invalidate([m.page_no])
        self._after_change()
        return True

    def _rebuild_custom_fields(self):
        """One editor per custom column in the Properties panel. Rebuilt only when the columns change."""
        cols = self.doc.columns if self.doc else []
        sig = repr(cols)
        if sig == self._cols_sig:
            return
        self._cols_sig = sig
        while self.p_custom_form.rowCount():
            self.p_custom_form.removeRow(0)
        self.p_custom_editors = {}
        for col in cols:
            if col["type"] == "choice":
                ed = W.QComboBox()
                ed.addItems([""] + col["choices"])
                ed.activated.connect(lambda _i, n=col["name"], e=ed: self._commit_custom(n, e.currentText()))
            else:
                ed = W.QLineEdit(placeholderText="number" if col["type"] == "number" else "")
                if col['type'] == 'formula':
                    ed.setReadOnly(True)
                else:
                    ed.editingFinished.connect(lambda n=col["name"], e=ed: self._commit_custom(n, e.text()))
            ed.setEnabled(False)
            self.p_custom_form.addRow(col["name"], ed)
            self.p_custom_editors[col["name"]] = (col, ed)

    def _commit_custom(self, name, text):
        """Save a custom value, but only if it changed. (editingFinished also fires when the field just loses focus.)"""
        m = self._selected()
        if m is None or text.strip() == custom_text(m.custom().get(name)):
            return
        self._prop(lambda mk: mk.set_custom(name, text))

    def _header_menu(self, pos):
        if not self._need_doc():
            return
        menu = W.QMenu(self)
        menu.addAction(tool_icon("add"), "Add column…").triggered.connect(self.add_column_dialog)
        menu.addAction('Formula columns…', lambda: takeoff.open_workspace(self).tabs.setCurrentIndex(0))
        if self.doc.columns:
            rm = menu.addMenu(tool_icon("delete"), "Remove column")
            for c in self.doc.columns:
                rm.addAction(c["name"]).triggered.connect(lambda _=False, n=c["name"]: self.remove_column(n))
        menu.exec_(self.mk_table.horizontalHeader().mapToGlobal(pos))

    def add_column_dialog(self):
        if not self._need_doc():
            return
        v = self._form_dialog("Add a column", [("Name", ""), ("Type (text, number, choice)", "text"), ("Choices (separate with commas)", "")])
        if v and self._run(self.doc.add_column, v["Name"], v["Type (text, number, choice)"].strip().lower(),
                           v["Choices (separate with commas)"].split(",")) is not None:
            self.refresh_markups()

    def remove_column(self, name):
        if self._need_doc() and self._run(self.doc.remove_column, name) is not None:
            self.refresh_markups()

    def export_summary_pdf(self):
        if not self._need_doc():
            return
        mode, ok = W.QInputDialog.getItem(self, "Markup Summary", "Include a picture of each markup?", ["Yes", "No"], 0, False)
        if not ok:
            return
        p, _ = W.QFileDialog.getSaveFileName(self, "Save the Markup Summary", "markup-summary.pdf", "PDF (*.pdf)")
        if p:
            n = self._run(self.doc.export_markup_summary, p, mode == "Yes")
            if n is not None:
                self.statusBar().showMessage(f"Markup Summary saved: {n} markup(s).")

    def _add_reply(self):
        m = self._selected()
        if m is not None and self.p_reply.text().strip():
            self.doc.add_reply(m, self.p_reply.text().strip())
            self.p_reply.clear()
            self.cv.invalidate([m.page_no])
            self._after_change()

    # ---------- context menus ----------
    def build_context_menu(self, markup, pno=None, pt=None) -> W.QMenu:
        """Menu for a markup (or for empty page space when markup is None)."""
        menu = W.QMenu(self)
        round_menu(menu)
        if markup is not None and self.cv and pt is not None and not markup.is_cutout:
            cutout = self.cv.cutout_under(markup, pt)
            if cutout is not None:
                menu.addAction(tool_icon("delete"), "Delete cutout").triggered.connect(
                    lambda: (self.cv.select(cutout), self.cv.delete_selection()))
                menu.addSeparator()
        if markup is not None and markup.is_cutout:
            menu.addAction(tool_icon("delete"), "Delete cutout").triggered.connect(self.delete_selected)
            return menu
        if markup is None:
            a = menu.addAction("Paste here")
            a.setEnabled(self.clipboard is not None)
            a.triggered.connect(lambda: self.paste_markup(pno, pt))
            markup_style.add_context_actions(self, menu, None, pno, pt)
            return menu
        self.cv.add_selection_actions(menu, pt)
        markup_style.add_context_actions(self, menu, markup, pno, pt)
        quantity_ui.context_actions(self, menu, markup)
        count_ui.context_actions(self, menu, markup)
        menu.addAction(tool_icon("properties"), "Properties").triggered.connect(lambda: self.show_panel("Properties"))
        menu.addSeparator()
        menu.addAction(tool_icon("copy"), "Copy").triggered.connect(self.copy_markup)
        menu.addAction(tool_icon("duplicate"), "Duplicate").triggered.connect(lambda: (self.copy_markup(), self.paste_markup()))
        menu.addAction(tool_icon("delete"), "Delete").triggered.connect(self.delete_selected)
        menu.addAction("Flatten selected…").triggered.connect(lambda _=False: self.flatten(selected=True))
        menu.addSeparator()
        sm = menu.addMenu("Set status")
        round_menu(sm)
        for s in STATUSES:
            a = sm.addAction(s or "(none)")
            a.setCheckable(True)
            a.setChecked(markup.status == s)
            a.triggered.connect(lambda _=False, st=s: self._prop(lambda m: m.set_status(st)))
        menu.addAction(tool_icon("reply"), "Reply…").triggered.connect(self._reply_dialog)
        menu.addSeparator()
        menu.addAction(tool_icon("toolchest"), "Add to Tool Chest…").triggered.connect(self.chest_add)
        return menu

    def _canvas_menu(self, markup, gpos, pno, pt):
        self.build_context_menu(markup, pno, pt).exec_(gpos)

    def _table_menu(self, pos):
        rows = self.mk_table.selectionModel().selectedRows()
        row = self.mk_table.rowAt(pos.y())
        if row < 0 or not self.cv:
            return
        self.mk_table.selectRow(row)
        m = self._selected()
        if m is not None:
            self.build_context_menu(m).exec_(self.mk_table.viewport().mapToGlobal(pos))

    def _reply_dialog(self):
        m = self._selected()
        if m is None:
            return
        t, ok = W.QInputDialog.getText(self, "Reply", "Reply:")
        if ok and t.strip():
            self.doc.add_reply(m, t.strip())
            self.cv.invalidate([m.page_no])
            self._after_change()

    # ---------- edit ----------
    def _reload_history(self):
        painter = self.cv._painter                 # the format painter keeps its source across Undo
        self.cv.reload(); self._after_change(); self.refresh_thumbs(); self.refresh_toc(); self.refresh_layers()
        self.cv._painter = painter

    def undo(self):
        if self._need_doc():
            if self.doc.undo():
                self._reload_history()
            else:
                self.statusBar().showMessage("Nothing to undo.")

    def redo(self):
        if self._need_doc():
            if self.doc.redo():
                self._reload_history()
            else:
                self.statusBar().showMessage("Nothing to redo.")

    def copy_markup(self) -> bool:
        m = self._selected()
        if m is None:
            return False
        try:
            self.clipboard = snapshot(m)
        except (*ERRORS, TypeError, OverflowError):
            self.statusBar().showMessage(f"A {m.subject or m.kind} markup cannot be copied. Place a new one instead.")
            return False
        return True

    def cut_markup(self):
        if self.cv and len(self.cv.selection) > 1 and not self.cv.single_markup():
            return self.statusBar().showMessage("Select a single markup to cut.")
        if self.cv and self.cv.selected and ms.is_locked(self.cv.selected):
            return self.statusBar().showMessage(markup_style.LOCKED)
        if self.copy_markup():                  # nothing is removed that could not be copied
            self.cv.delete_selection()

    def duplicate_selected(self):
        if self.cv and self.cv.field_mode:
            return self.duplicate_field()
        if self.copy_markup():
            self.paste_markup()

    def paste_markup(self, pno=None, pt=None):
        """Paste the copied markup: at a clicked point if given, otherwise offset slightly on the current page."""
        if not (self._need_doc() and self.clipboard):
            return
        page = self.cv.current_page() if pno is None else pno
        off = (12, 12) if pt is None else (pt[0] - self.clipboard["rect"][0], pt[1] - self.clipboard["rect"][1])
        self._run(ms.paste_markup, self.doc, page, self.clipboard, off, msg="Pasted")

    def delete_selected(self):
        if self.cv and self.cv.field_mode:
            if self.cv.picked_field() is not None:
                self.delete_field()
        elif self.cv:
            self.cv.delete_selection()

    # ---------- bookmarks / tool chest / search ----------
    def add_bookmark(self):
        if self._need_doc():
            t, ok = W.QInputDialog.getText(self, "Bookmark", "Title:")
            if ok and t:
                if self._run(self.doc.add_bookmark, t, self.cv.current_page()):
                    self.refresh_toc()

    def remove_bookmark(self):
        it = self.toc.currentItem()
        if it and self._need_doc():
            toc = [e for e in self.doc.toc() if not (e[1] == it.text(0) and e[2] == it.data(0, QtCore.Qt.UserRole))]
            if self._run(self.doc.set_toc, toc):
                self.refresh_toc()

    def _refresh_chest(self):
        self.chest_tree.clear()
        sets = dict(TOOL_GROUPS)
        for title, names in sets.items():
            top = W.QTreeWidgetItem([title])
            top.setFlags(QtCore.Qt.ItemIsEnabled)
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            self.chest_tree.addTopLevelItem(top)
            for n in names:
                it = W.QTreeWidgetItem([LABELS.get(n, n)])
                it.setIcon(0, tool_icon(n))
                it.setData(0, QtCore.Qt.UserRole, ("tool", n))
                top.addChild(it)
            top.setExpanded(title in ("Shapes", "Measure"))
        stamps = W.QTreeWidgetItem(["Stamps"])
        stamps.setFlags(QtCore.Qt.ItemIsEnabled)
        sf = stamps.font(0); sf.setBold(True); stamps.setFont(0, sf)
        self.chest_tree.addTopLevelItem(stamps)
        for s in STAMPS:
            it = W.QTreeWidgetItem([s])
            it.setIcon(0, tool_icon("Stamp"))
            it.setData(0, QtCore.Qt.UserRole, ("stamp", s))
            stamps.addChild(it)
        for name in self.stamp_library.names():
            it = W.QTreeWidgetItem([name])
            try:     # as a pixmap, so the row is as wide as the stamp and tool icons keep their size
                it.setData(0, QtCore.Qt.DecorationRole,
                           stamp_ui._pixmap(self.stamp_library.preview(name, 144), 72, 30))
            except stamp_ui.ERRORS as e:
                it.setToolTip(0, str(e))
            it.setData(0, QtCore.Qt.UserRole, ("custom", name))
            stamps.addChild(it)
        mine = W.QTreeWidgetItem(["My Tools"])
        mine.setFlags(QtCore.Qt.ItemIsEnabled)
        mf = mine.font(0); mf.setBold(True); mine.setFont(0, mf)
        self.chest_tree.addTopLevelItem(mine)
        for name in sorted(self.chest.items):
            it = W.QTreeWidgetItem([name])
            it.setData(0, QtCore.Qt.UserRole, ("saved", name))
            mine.addChild(it)
        mine.setExpanded(True)
        self.chest_my = mine

    def _chest_clicked(self, item, _col=0):
        data = item.data(0, QtCore.Qt.UserRole)
        if not data:
            item.setExpanded(not item.isExpanded())
            return
        kind, value = data
        if kind == "tool":
            self.set_tool(value)
        elif kind == "stamp":
            self.w_stamp.setCurrentIndex(self.w_stamp.findText(value))        # the built-in one comes first
            self._stamp_changed()
            self.set_tool("Stamp")
        elif kind == "custom":
            self.arm_custom_stamp(value)
        elif kind == "saved":
            self._arm_chest(value)

    def chest_add(self):
        m = self._selected()
        if m is None:
            return self.statusBar().showMessage("Select a markup first.")
        if not self.chest.can_add(m):
            return self.statusBar().showMessage(f"A {m.subject or m.kind} markup cannot be saved as a tool.")
        n, ok = W.QInputDialog.getText(self, "Tool Chest", "Name:", text=m.subject)
        if ok and n:
            try:
                self.chest.add(n, m)
            except (ValueError, OSError) as exc:
                return W.QMessageBox.warning(self, 'Tool Chest', str(exc))
            self._refresh_chest()
            self.show_panel("Tool Chest")

    def import_btx(self):
        p, _ = W.QFileDialog.getOpenFileName(self, "Bluebeam tool set", "", "Bluebeam tool sets (*.btx);;All files (*)")
        if not p:
            return
        try:
            res = self.chest.import_btx(p)
        except (ValueError, OSError) as e:
            return W.QMessageBox.warning(self, "Import tool set", str(e))
        self._refresh_chest()
        self.show_panel("Tool Chest")
        box = W.QMessageBox(self)
        box.setWindowTitle("Import tool set")
        box.setIcon(W.QMessageBox.Information if res.imported else W.QMessageBox.Warning)
        box.setText(res.summary())
        if res.skipped:
            box.setInformativeText("Some tools could not be imported. Press Show Details to see why.")
            box.setDetailedText("\n".join(f"{n}: {why}" for n, why in res.skipped))
        box.exec_()

    def chest_remove(self):
        it = self.chest_tree.currentItem()
        data = it.data(0, QtCore.Qt.UserRole) if it else None
        if data and data[0] == "saved":
            self.chest.remove(data[1])
            self._refresh_chest()
        else:
            self.statusBar().showMessage("Select one of your own tools under My Tools.")

    def _arm_chest(self, name):
        if not self.cv:
            return

        def place(pno, pt):
            self.cv.tool_chest_item = None
            self._run(self.chest.place, self.doc, name, pno, pt)

        self.cv.tool_chest_item = place
        self.statusBar().showMessage(f"Click on the page to place '{name}'.")

    def do_search(self):
        if not self._need_doc() or not self.search_edit.text():
            return
        self._hits, self._hits_doc = self.doc.search(self.search_edit.text()), self.doc
        self.search_list.clear()
        for p, r in self._hits:
            self.search_list.addItem(f"Page {p + 1}   ({r.x0:.0f}, {r.y0:.0f})")
        self.cv.set_hits(self._hits)
        self.statusBar().showMessage(f"{len(self._hits)} match(es)")
        if self._hits:
            self._goto_hit_idx(0)

    def _goto_hit_idx(self, i):
        p, r = self._hits[i]
        if self.split_open:
            if self.doc is not self._hits_doc:
                return self.statusBar().showMessage("These results are from another PDF. Press Enter to search this one.")
            self.cv.set_hits(self._hits)
        self.search_list.setCurrentRow(i)
        self.cv.goto_page(p, max(0, r.y0 - 100))

    def _goto_hit(self, it):
        self._goto_hit_idx(self.search_list.row(it))

    def next_hit(self):
        if self._hits:
            self._goto_hit_idx((self.search_list.currentRow() + 1) % len(self._hits))


def install_excepthook(parent_getter=lambda: None):
    """Show unexpected errors in a dialog. Without this, PyQt5 aborts the whole program on an error in an event handler."""
    import traceback

    busy = {"on": False}

    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        sys.stderr.write(text)
        if busy["on"] or W.QApplication.instance() is None:
            return
        busy["on"] = True
        try:
            box = W.QMessageBox(parent_getter())
            box.setIcon(W.QMessageBox.Critical)
            box.setWindowTitle("OpenRevu")
            box.setText("OpenRevu hit an unexpected problem.")
            box.setInformativeText("You can keep working. Press Ctrl+S to save, or use Undo if something looks wrong.")
            box.setDetailedText(text)
            box.exec_()
        finally:
            busy["on"] = False

    sys.excepthook = hook
    return hook


def selftest() -> int:
    """Open a file, draw, measure, save, and reopen, in a window that is never shown. Used to check a build.
    Returns 0 on success. Prints what failed otherwise."""
    import tempfile
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["OPENREVU_NO_SETTINGS"] = "1"
    from .core import Scale
    app = W.QApplication.instance() or W.QApplication(["openrevu"])
    steps = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["OPENREVU_RECOVERY_DIR"] = os.path.join(tmp, "rec")
            src = os.path.join(tmp, "t.pdf")
            d = fitz.open()
            d.new_page(width=612, height=792).insert_text((72, 100), "OpenRevu self-test", fontsize=18)
            d.save(src)
            win = Main(src)
            win.resize(1200, 800)
            win.show()
            app.processEvents()
            steps.append("window")
            win.doc.set_scale(Scale("ft", 1 / 12))
            win.doc.add_rect(0, fitz.Rect(100, 150, 200, 220))
            win.doc.add_length(0, [(100, 300), (172, 300)])
            win.doc.add_stamp(0, fitz.Rect(300, 100, 460, 150), "OK")
            win.cv.invalidate()
            app.processEvents()
            steps.append("markup")
            assert win.doc.takeoff()[("length", "ft")] == 6.0
            win.save()
            steps.append("save")
            again = Document(src)
            assert len(again.markups()) == 3 and again.scale.unit == "ft"
            assert tool_icon("Stamp").pixmap(24, 24).toImage().pixelColor(12, 12) is not None
            steps.append("reopen")
            win.tabs.removeTab(0)
    except Exception as e:  # noqa: BLE001 - report any failure
        print(f"self-test FAILED after {', '.join(steps) or 'nothing'}: {type(e).__name__}: {e}")
        return 1
    print("self-test passed: " + ", ".join(steps))
    return 0


class FileOpener(QtCore.QObject):
    """macOS hands over files opened in Finder as events, not as arguments."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.FileOpen and ev.file():
            path = ev.file()
            QtCore.QTimer.singleShot(0, lambda: self.window.open(path))
            return True
        return False


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) > 1 and argv[1] in ("--version", "-V"):
        print(f"OpenRevu {__version__}")
        return 0
    if len(argv) > 1 and argv[1] == "--selftest":
        return selftest()
    if W.QApplication.instance() is None:
        W.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling)
        W.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps)
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = W.QApplication(argv)
    app.setStyle("Fusion")
    win = Main(argv[1] if len(argv) > 1 else None)
    install_excepthook(lambda: win)
    app.installEventFilter(FileOpener(win))
    for extra in argv[2:]:
        win.open(extra)
    win.show()
    QtCore.QTimer.singleShot(300, win.offer_recovery)     # after the window is on screen
    return app.exec_()
