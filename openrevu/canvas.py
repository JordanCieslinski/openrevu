"""Continuous-scroll PDF canvas with markup tools, selection, move and resize."""
from __future__ import annotations

import os
import time
import weakref
from math import dist, sqrt

import pymupdf as fitz  # PyMuPDF
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import attachments, flags
from . import editcontent_ui, erase_ui, forms, links, markup_shapes, turn, views
from .core import UNITS, Document, Markup, Scale
from .form_ui import FormController, paint_highlights
from .geometry import SnapIndex, constrain, vertex_action, vertices
from .aids import AidTool, render as render_page
from .links_ui import LinkTool
from .rotate_handle import RotateHandle
from . import sequences
from . import quantities
from .count_ui import CountTool
from .dynfill_ui import FillOps
from .quantity_ui import RUN_TOOLS, add_run
from .measure_shapes import CUTOUT_TOOLS, MEASURE_SHAPES, RADIUS_TOOLS, SKETCH_TOOLS, MeasureShapes
from .tool_look import ToolLooks, depth_for
from .selection import SelectionOps
from .scale_prompt import confirm_boundary
from .shape_tools import GESTURE_TOOLS, OUTLINE_TOOLS, POINT_TOOLS, ShapeTools
from .spaces_ui import draw_space

GAP = 14
# Room above the first page and below the last one, so they can scroll clear of the floating glass capsules.
INSET = 46
# Canvas backdrop for each theme (the theme name is set on the application by appearance.py).
BACKDROPS = {"light": "#e2e2e4", "dark": "#161617"}
# Backdrop/detail rendering and anchored wheel previews adapted from mdouglass95's OpenRevu fork.
FULL_PAGE_PX = 8_000_000
BACKDROP_PX = 2_000_000
DETAIL_MARGIN = 0.25
SLOW_DETAIL_MS, SHARPEN_MS = 40, 90     # a sharp picture that takes longer waits until scrolling pauses
ZOOM_SETTLE_MS = 150
ZOOM_MIN, ZOOM_MAX = 0.10 * 96 / 72, 8 * 96 / 72  # toolbar's 10–800% in pixels per point
DRAG_TOOLS = {"Rectangle", "Ellipse", "Line", "Arrow", "Cloud", "Highlight", "Underline", "Strikeout",
              "Squiggly", "Calibrate", "Text", "Callout", "Redact", "RectArea", "EllipseArea", "Diameter",
              "Stamp", "Signature", "Viewport", "Snapshot", "Image", "Link", "CopyText", "Erase"}
POLY_TOOLS = {"Length", "Area", "Perimeter", "Volume", "Polyline", "Space", "ErasePolygon"} | RUN_TOOLS
ANGLE_TOOLS = {"Angle"}
ALL_TOOLS = ["Select", "Rectangle", "Ellipse", "Line", "Arrow", "Polyline", "Cloud", "Pen", "Highlight",
             "Underline", "Strikeout", "Squiggly", "Text", "Callout", "Note", "Flag", "Attach", "Stamp", "Signature", "Redact",
             "Calibrate", "Length", "Polyline", "Perimeter", "Area", "RectArea", "EllipseArea", "Volume",
             "Diameter", "Angle", "Count", "Erase", "ErasePolygon", "EditContent"]
HANDLE = 8
# tools that need a region with both a width and a height (a straight horizontal or vertical drag has no area)
AREA_TOOLS = {"Rectangle", "Ellipse", "Cloud", "Highlight", "Underline", "Strikeout", "Squiggly", "Text", "Callout",
              "Redact", "RectArea", "EllipseArea", "Viewport", "Snapshot", "CopyText", "Link", "Image", "Stamp", "Signature",
              "Erase"}


SNAP_TOOLS = POLY_TOOLS | ANGLE_TOOLS | POINT_TOOLS | {'Sequence', 'Dimension', 'Rectangle', 'Ellipse', 'Cloud', 'Line', 'Arrow', 'Diameter',
                                         'RectArea', 'EllipseArea', 'Viewport', 'Calibrate', 'Count'} | RADIUS_TOOLS \
    | CUTOUT_TOOLS | SKETCH_TOOLS | {'Fill'}


class Rendered:
    """A page picture, shared by the views of a document that show it alike. `area` is its place in the scene."""

    def __init__(self, pixmap, x, y, ratio):
        self.pixmap, self.x, self.y = pixmap, x, y
        self.width, self.height = pixmap.width() / ratio, pixmap.height() / ratio


class Canvas(ToolLooks, AidTool, LinkTool, RotateHandle, SelectionOps, ShapeTools, MeasureShapes, CountTool, FillOps,
             W.QGraphicsView):
    snap_changed = QtCore.pyqtSignal(bool)
    status = QtCore.pyqtSignal(str)
    changed = QtCore.pyqtSignal()          # document content changed
    selection_changed = QtCore.pyqtSignal()
    page_changed = QtCore.pyqtSignal(int)
    zoom_changed = QtCore.pyqtSignal(float)
    tool_done = QtCore.pyqtSignal()  # a markup was placed with the current tool
    tool_ended = QtCore.pyqtSignal()  # Esc put down a tool that stays selected
    context_requested = QtCore.pyqtSignal(object, QtCore.QPoint, int, tuple)  # markup|None, global pos, page, pdf point
    view_changed = QtCore.pyqtSignal()     # what is on screen moved or was rendered again
    form_changed = QtCore.pyqtSignal()     # a form value was filled in
    file_requested = QtCore.pyqtSignal(str, int)   # open a PDF that a link names, at this page
    numbering = sequences.Numbering()       # of the Sequence tool
    main = None                             # the main window, when a view belongs to one
    field_mode_changed = QtCore.pyqtSignal()
    field_drawn = QtCore.pyqtSignal(str, int, object)     # kind, page, visual rect of a new field
    field_moved = QtCore.pyqtSignal(object, object)       # Field, new visual rect
    field_request = QtCore.pyqtSignal(str)                # "properties" or "delete", for the picked field
    field_menu = QtCore.pyqtSignal(object, QtCore.QPoint)
    moved = QtCore.pyqtSignal()            # the user scrolled or zoomed
    jumped = QtCore.pyqtSignal()           # the view went to a page
    repainted = QtCore.pyqtSignal(object)  # drawn again after a change: the pages, or None for all
    reloaded = QtCore.pyqtSignal()         # laid out again after a change
    escaped = QtCore.pyqtSignal()          # Esc with nothing to cancel or deselect
    made = QtCore.pyqtSignal(int, list)    # a drawing tool made markups: page, their xrefs
    number = QtCore.pyqtSignal(int)        # a number key 1-9, as 0-8: the tool of the Tool Chest to pick

    def __init__(self, doc: Document):
        super().__init__()
        self.setScene(W.QGraphicsScene(self))
        self.apply_theme()
        self.setFrameShape(W.QFrame.NoFrame)
        corner = W.QWidget()                                  # where the scroll bars meet: more backdrop
        corner.setObjectName("scrollCorner")
        corner.setAttribute(QtCore.Qt.WA_StyledBackground)
        self.setCornerWidget(corner)
        self.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)
        self.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        self.doc = doc
        self.zoom, self.tool = 1.25, "Select"
        self.page_layout = "single"            # a key of views.LAYOUTS
        self.color = (1.0, 0.0, 0.0)
        self.width, self.opacity = 1.5, 1.0
        self.fill = None  # fill colour for new rectangles/ellipses; None = no fill
        self.stamp_text, self.count_group, self.depth = "APPROVED", "Count", 1.0
        self.selection: tuple[Markup, ...] = ()
        self.snap_enabled = False
        self._snap_page = self._snap_index = self._cue = None
        self.setMouseTracking(True)
        self.tool_chest_item = None  # callable(pno, pt) when placing a tool chest item
        self.look = None             # the Tool Chest tool whose look new markups take
        self._rects: list[QtCore.QRectF] = []
        self._pix: dict[int, W.QGraphicsPixmapItem] = {}
        self._detail: dict[int, W.QGraphicsPixmapItem] = {}
        self._held: dict = {}                  # (layer, page) -> the Rendered that an item shows
        self._dpr = 0.0
        self._overlay: list = []
        self._hits: list = []
        self._hit_items: list = []
        self._pg = None
        self._start = None
        self._pts: list = []
        self._init_shape_tools()
        self._init_measure_shapes()
        self._mode = None   # move, resize, vertex, marquee, or pan
        self._last = None
        self._cur_page = 0
        self._zooming = False  # scrollbar values are transient during preview and layout
        self._quiet = 0        # while set, scrolling is not the user's and is not passed on
        self._seen = None      # the document state that is on screen
        self._page_ids: list = []
        self._wheel_zoom = None
        self._settle_timer = QtCore.QTimer(self, singleShot=True, interval=ZOOM_SETTLE_MS)
        self._settle_timer.timeout.connect(self._settle_wheel_zoom)
        self._scrolling, self._detail_ms = False, 0.0
        self._sharpen = QtCore.QTimer(self, singleShot=True, interval=SHARPEN_MS)
        self._sharpen.timeout.connect(self.render_visible)
        # forms: filled in place; `field_mode` is None, "edit", or ("add", kind)
        self.forms_enabled, self.highlight_fields = True, True
        self.field_mode = self.picked = self._fstart = None
        self.last_form_error = ""
        self.custom_stamp, self.stamp_library = None, None     # a stamp of the library to place instead of text
        self.forms = FormController(doc, self.viewport(), self._field_viewport_rect,
                                    zoom=lambda: self.zoom * self.transform().m11(), parent=self)
        self.forms.changed.connect(self._form_filled)
        self.forms.error.connect(self._form_error)
        self.forms.navigated.connect(self.reveal_field)
        self.forms.activated.connect(self._field_activated)
        self.view_changed.connect(self.forms.reposition)
        self.view_changed.connect(self._place_editor)
        self.view_changed.connect(self._place_entry)
        self.horizontalScrollBar().valueChanged.connect(self._scrolled)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        for bar in (self.horizontalScrollBar(), self.verticalScrollBar()):
            bar.valueChanged.connect(self._moved_by_user)
        self.relayout()
        self.set_tool("Select")

    def apply_theme(self):
        app = W.QApplication.instance()
        self.setBackgroundBrush(QtGui.QColor(BACKDROPS.get(app.property("openrevu-theme"), BACKDROPS["light"])))
        self.viewport().update()

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        # A soft edge lifts each sheet off the neutral backdrop.
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(10, 18, 34, 12))
        for page in self._rects:
            if page.adjusted(-6, -6, 6, 8).intersects(rect):
                for i in (1, 3, 5):
                    painter.drawRoundedRect(page.adjusted(-i, -i + 1, i, i + 2), i, i)

    def set_tool(self, name: str):
        self.forms.commit()                  # a refused value keeps its editor open
        self.commit_text(keep_tool=True)
        if self.field_mode:
            self.set_field_mode(None)        # choosing any tool ends editing of fields
        self.look = None
        self.tool = name
        self._link = None
        self._reset()
        if name == 'Select':
            self._draw_selection()
        self.tool_chest_item = None
        self._tool_cursor()
        self._fill_mode(name)

    def _tool_cursor(self):
        shapes = {"Select": QtCore.Qt.ArrowCursor, "Pan": QtCore.Qt.OpenHandCursor, "Note": QtCore.Qt.PointingHandCursor}
        self.viewport().setCursor(shapes.get(self.tool, QtCore.Qt.CrossCursor))

    # ---------- layout & rendering ----------
    def relayout(self):
        if self._wheel_zoom:
            return self._settle_wheel_zoom()
        self._cue = None
        self.scene().clear()
        self._pix.clear()
        self._detail.clear()
        self._held.clear()
        self._overlay.clear()
        self._hit_items.clear()
        self._rects = []
        self._page_ids = []
        self._seen = self._stamp()
        sizes = []
        for p in self.doc.doc:
            self._page_ids.append(p.xref)
            sizes.append((p.rect.width * self.zoom, p.rect.height * self.zoom))
        y, maxw = GAP, max((w for w, _ in sizes), default=0)
        width = maxw if self.page_layout == "single" else 2 * maxw + GAP
        for row in views.rows(len(sizes), self.page_layout):
            for i, column in row:
                w, h = sizes[i]                # a pair meets at the spine in the middle
                x = (width - w) / 2 if column is None else width / 2 + GAP / 2 if column else width / 2 - GAP / 2 - w
                self._rects.append(QtCore.QRectF(x, y, w, h))
            y += max(sizes[i][1] for i, _ in row) + GAP
        maxw = width
        self._cur_page = max(0, min(self._cur_page, len(self._rects) - 1))
        for r in self._rects:
            self.scene().addRect(r, QtGui.QPen(QtCore.Qt.NoPen), QtGui.QBrush(QtCore.Qt.white)).setZValue(0)
        self.scene().setSceneRect(-GAP, -INSET, maxw + 2 * GAP, y + 2 * INSET)
        self.render_visible()
        self._draw_selection()
        self._draw_hits()

    def _visible_pages(self, vr, margin=1.0):
        pad = vr.height() * margin
        top, bot = vr.top() - pad, vr.bottom() + pad
        return [i for i, r in enumerate(self._rects) if r.bottom() >= top and r.top() <= bot]

    def _scrolled(self, *_):
        self._scrolling = True
        try:
            self.render_visible()
        finally:
            self._scrolling = False

    def render_visible(self):
        if self._zooming:
            return
        view = self.mapToScene(self.viewport().rect()).boundingRect()
        want = set(self._visible_pages(view))
        for i in self._pix.keys() - want:
            self._drop_page(i)
        dpr = max(1.0, self.devicePixelRatioF())
        if dpr != self._dpr:                       # another screen: what was rendered is too coarse or too fine
            self._dpr = dpr
            for i in list(self._pix):
                self._drop_page(i)
        for i in want:
            page = self._rects[i]
            pixels = page.width() * page.height() * dpr ** 2
            large = pixels > FULL_PAGE_PX
            if i not in self._pix:
                scale = self.zoom * dpr
                if large:
                    scale *= sqrt(BACKDROP_PX / pixels)
                self._pix[i] = self._add_pixmap(i, scale, 1)
            if large:
                self._render_detail(i, view, dpr)
        self.view_changed.emit()

    def _render_detail(self, i, view, dpr):
        page = self._rects[i]
        seen = view.intersected(page)
        old = self._detail.get(i)
        if seen.isEmpty() or (old and old.sceneBoundingRect().contains(seen)):
            return
        if self._scrolling and self._detail_ms > SLOW_DETAIL_MS:
            return self._sharpen.start()            # meanwhile the coarse picture of the page shows
        start = time.perf_counter()
        dx, dy = view.width() * DETAIL_MARGIN, view.height() * DETAIL_MARGIN
        area = view.adjusted(-dx, -dy, dx, dy).intersected(page)
        clip = fitz.Rect(*self._to_pdf(i, area.topLeft()), *self._to_pdf(i, area.bottomRight()))
        if old:
            self.scene().removeItem(old)
        self._held.pop((2, i), None)
        self._detail[i] = self._add_pixmap(i, self.zoom * dpr, 2, clip, seen)
        took = (time.perf_counter() - start) * 1000
        if took > 2:                                # not one that another view had made
            self._detail_ms = took

    def _render_key(self, i, scale, layer):
        """What a picture depends on, apart from the part of the page it shows."""
        d = self.doc
        return (d.generation, d.revision, getattr(d, "_render_epoch", 0), d.hidden, i, layer, round(scale, 5),
                round(scale / self.zoom, 4), self.aids.dim, self.aids.thick)

    def _add_pixmap(self, i, scale, layer, clip=None, seen=None):
        """Put a picture of page `i` in the scene: one that another view of the document made, if it covers
        `seen` (the part that shows; the whole page without `clip`), else a new one."""
        shared = getattr(self.doc, "_renders", None)
        if shared is None:
            shared = self.doc._renders = weakref.WeakValueDictionary()
        ratio = scale / self.zoom
        key = self._render_key(i, scale, layer)
        made = None
        if clip is None:
            made = shared.get(key)
        else:
            origin = self._rects[i].topLeft()
            for k, r in list(shared.items()):
                if k[:-1] == key and QtCore.QRectF(origin.x() + r.x / ratio, origin.y() + r.y / ratio,
                                                   r.width, r.height).contains(seen):
                    made = r
                    break
        if made is None:
            pix = render_page(self.doc, i, scale, clip, dim=self.aids.dim, thick=self.aids.thick)
            img = QtGui.QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
            qpix = QtGui.QPixmap.fromImage(img.copy())
            qpix.setDevicePixelRatio(ratio)
            made = Rendered(qpix, pix.x, pix.y, ratio)
            shared[key if clip is None else (*key, (pix.x, pix.y, pix.width, pix.height))] = made
        self._held[layer, i] = made
        item = self.scene().addPixmap(made.pixmap)
        # MuPDF rounds the clip out to integer device pixels. Use its actual origin.
        item.setPos(self._rects[i].topLeft() + QtCore.QPointF(made.x, made.y) / ratio)
        item.setZValue(layer)
        return item

    def _drop_page(self, i):
        for layer, cache in ((1, self._pix), (2, self._detail)):
            if i in cache:
                self.scene().removeItem(cache.pop(i))
                self._held.pop((layer, i), None)

    def invalidate(self, pages=None, *, shared=False):
        """Re-render pages (all if None) after an edit. `shared`: another view of the document has already
        rendered it since the change, so its pictures may be used."""
        if not shared:
            self.doc._render_epoch = getattr(self.doc, "_render_epoch", 0) + 1
        self._snap_index = self._snap_page = None
        self._clear_cue()
        if self._wheel_zoom:
            return self._settle_wheel_zoom()
        for i in list(self._pix) if pages is None else pages:
            self._drop_page(i)
        self.render_visible()
        self._draw_selection()
        self._seen = self._stamp()
        self.repainted.emit(pages)

    def reload(self):
        """Layout changed (pages added/removed/rotated/zoomed)."""
        self._quiet += 1
        try:
            self._reload()
        finally:
            self._quiet -= 1
        self.reloaded.emit()

    def _reload(self):
        self._reset()
        self._snap_index = self._snap_page = None
        if self.selection:
            wanted = {(m.page_no, m._xref) for m in self.selection}
            self.selection = self._primary_last([m for m in self.doc.markups() if (m.page_no, m.xref) in wanted])
            self.selection_changed.emit()
        self.picked = self.picked_field()
        self.relayout()

    # ---------- a second view of the same document ----------
    def _stamp(self):
        return self.doc.generation, self.doc.revision

    def stale(self) -> bool:
        """The document changed and this view has not drawn it yet."""
        return self._seen != self._stamp()

    def catch_up(self):
        if self.stale():
            self.follow()

    def follow(self, pages=None, structural=False):
        """Draw a change that was made through another view. No handle from before it is kept."""
        keys = [(m.page_no, m._xref) for m in self.selection]
        self.selection = ()
        self._quiet += 1
        try:
            if structural or self._seen[0] != self.doc.generation:
                old, page = self._page_ids, self._cur_page
                offset = self.verticalScrollBar().value() - self._rects[page].top() if self._rects else 0
                self._painter = None
                self.reload()
                self._stay_on(old, page, offset)
            else:
                self.invalidate(pages, shared=True)
                found = {}
                for pno in {pno for pno, _ in keys}:
                    found.update({(pno, m.xref): m for m in self.doc.markups(page_no=pno)})
                self.selection = self._primary_last([found[k] for k in keys if k in found])
                self._draw_selection()
        finally:
            self._quiet -= 1
        self.viewport().update()

    def _stay_on(self, old, page, offset):
        """Keep showing the same sheet after pages were added, removed or moved."""
        new = self._page_ids
        if new == old or page >= len(old) or not (set(new) <= set(old) or set(old) <= set(new)):
            return
        if old[page] in new:
            page = new.index(old[page])
        else:                                           # it was deleted: the page now in its place
            page, offset = min(page, len(new) - 1), -GAP - INSET
        self.verticalScrollBar().setValue(int(self._rects[page].top() + offset))
        self._cur_page = page
        self.render_visible()

    def _moved_by_user(self):
        if not (self._zooming or self._quiet):
            self.moved.emit()

    def _on_scroll(self):
        if self._zooming:
            return
        self._scrolled()
        c = self.mapToScene(self.viewport().rect().center())
        here = lambda r: r.top() - GAP / 2 <= c.y() <= r.bottom() + GAP / 2  # noqa: E731
        if self.page_layout != "single" and self._cur_page < len(self._rects) and here(self._rects[self._cur_page]):
            return                             # the right page of a pair stays the current one
        for i, r in enumerate(self._rects):
            if here(r):
                if i != self._cur_page:
                    self._cur_page = i
                    self.page_changed.emit(i)
                break

    def resizeEvent(self, e):
        self._quiet += 1
        try:
            super().resizeEvent(e)
            self._place_rulers()
            self.render_visible()
        finally:
            self._quiet -= 1

    def goto_page(self, i, y_offset=0.0):
        self._settle_wheel_zoom()
        i = max(0, min(len(self._rects) - 1, i))
        self._quiet += 1
        try:
            self.verticalScrollBar().setValue(int(self._rects[i].top() - GAP - INSET + y_offset * self.zoom))
            if self.page_layout != "single":
                self._show_across(self._rects[i])
        finally:
            self._quiet -= 1
        self._cur_page = i
        self.render_visible()
        self.page_changed.emit(i)
        if not self._quiet:
            self.jumped.emit()

    def _show_across(self, r):
        """Scroll sideways as little as shows the page; its left edge if it is wider than the view."""
        bar, view = self.horizontalScrollBar(), self.viewport().width()
        left = bar.value() + self.mapFromScene(r.topLeft()).x() - GAP
        right = left + r.width() + 2 * GAP
        if right - left > view or left < bar.value():
            bar.setValue(int(left))
        elif right > bar.value() + view:
            bar.setValue(int(right - view))

    def current_page(self) -> int:
        return self._cur_page

    def step_page(self, step):
        """The next or previous page, or pair of pages."""
        if self.page_layout == "single" or not self._rects:
            return self.goto_page(self._cur_page + step)
        rows = views.rows(len(self._rects), self.page_layout)
        at = next(k for k, row in enumerate(rows) if any(i == self._cur_page for i, _ in row))
        self.goto_page(rows[max(0, min(len(rows) - 1, at + step))][0][0])

    def set_page_layout(self, mode):
        if mode == self.page_layout:
            return
        self._settle_wheel_zoom()
        self.commit_text()
        page = self._cur_page
        self.page_layout = mode
        self._reset()
        self.relayout()
        self.fit_width() if mode != "single" else self._zoom_to(self.zoom, self.viewport().rect().center(), None)
        self.goto_page(page)

    def width_zoom(self, pixels) -> float:
        """The zoom at which the widest row fits a viewport `pixels` wide."""
        widest = max(p.rect.width for p in self.doc.doc)
        if self.page_layout == "single":
            return (pixels - 2 * GAP) / widest
        return (pixels - 3 * GAP) / (2 * widest)

    def set_zoom(self, z, anchor=None):
        pos = self.viewport().rect().center() if anchor is None else anchor
        self._zoom_to(z, pos, self._doc_point(pos))

    def _doc_point(self, pos):
        if not self._rects:
            return None
        sp = self.mapToScene(pos)
        # In a side margin, still anchor to the page at this height.
        def away(n):
            r = self._rects[n]
            y = max(r.top() - sp.y(), sp.y() - r.bottom())
            return y if self.page_layout == "single" else (max(y, 0), max(r.left() - sp.x(), sp.x() - r.right()))
        i = min(range(len(self._rects)), key=away)
        return i, self._to_pdf(i, sp)

    def _put_under(self, pos, keep):
        if keep is None or keep[0] >= len(self._rects):
            return
        at = self.viewportTransform().map(self._to_scene(*keep))
        for bar, delta in ((self.horizontalScrollBar(), at.x() - pos.x()),
                           (self.verticalScrollBar(), at.y() - pos.y())):
            bar.setValue(bar.value() + round(delta))

    def _zoom_to(self, z, pos, keep):
        self._settle_timer.stop()
        self._wheel_zoom = None
        self._zooming = True
        try:
            self.resetTransform()
            self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, z))
            self.relayout()
            self._put_under(pos, keep)
        finally:
            self._zooming = False
        self._on_scroll()
        self.zoom_changed.emit(self.zoom)
        self._moved_by_user()

    def fit_page(self):
        if self.doc.page_count:
            pg = self.doc.doc[self._cur_page].rect
            vp = self.viewport()
            inset = INSET if vp.height() > 6 * INSET else 0
            wide = self.width_zoom(vp.width()) if self.page_layout != "single" else (vp.width() - 2 * GAP) / pg.width
            z = min(wide, (vp.height() - 2 * (GAP + inset)) / pg.height)
            self._zoom_to(z, QtCore.QPoint(vp.width() // 2, GAP + inset), (self._cur_page, (pg.width / 2, 0)))
            self._centre_pair()

    def fit_width(self):
        if self.doc.page_count:
            self.set_zoom(self.width_zoom(self.viewport().width()))
            self._centre_pair()

    def _centre_pair(self):
        if self.page_layout != "single":
            bar = self.horizontalScrollBar()
            bar.setValue((bar.minimum() + bar.maximum()) // 2)

    # ---------- coordinates ----------
    def page_at(self, scene_pt):
        for i, r in enumerate(self._rects):
            if r.adjusted(0, -GAP / 2, 0, GAP / 2).contains(scene_pt):
                return i
        return None

    def _to_pdf(self, pno, scene_pt):
        r = self._rects[pno]
        return ((scene_pt.x() - r.left()) / self.zoom, (scene_pt.y() - r.top()) / self.zoom)

    def _to_scene(self, pno, pt):
        r = self._rects[pno]
        return QtCore.QPointF(r.left() + pt[0] * self.zoom, r.top() + pt[1] * self.zoom)

    def _srect(self, pno, rect):
        return QtCore.QRectF(self._to_scene(pno, (rect[0], rect[1])), self._to_scene(pno, (rect[2], rect[3]))).normalized()

    # ---------- overlays ----------
    def _clear_overlay(self):
        for it in self._overlay:
            if it.scene():
                self.scene().removeItem(it)
        self._overlay.clear()

    def _draw_selection(self):
        self._clear_overlay()
        pen = QtGui.QPen(QtGui.QColor(0, 120, 255), 1, QtCore.Qt.DashLine)
        try:
            for m in self.selection:
                if turn.angle(m):
                    self._overlay.append(self.scene().addPolygon(self._outline_of(m), pen))
                    continue
                r = self._srect(m.page_no, m.rect).adjusted(-3, -3, 3, 3)
                self._overlay.append(self.scene().addRect(r, pen))
            if self.selection and self.single_markup() and not markup_shapes.is_locked(self.selected):
                m = self.selected
                handles = [self._to_scene(m.page_no, p) for p in vertices(m)]
                if len(self.selection) == 1 and not m.is_cutout:
                    handles.insert(0, self._resize_spot(m))
                for pt in handles:
                    box = QtCore.QRectF(pt.x() - HANDLE / 2, pt.y() - HANDLE / 2, HANDLE, HANDLE)
                    self._overlay.append(self.scene().addRect(box, QtGui.QPen(pen.color()), QtGui.QBrush(QtCore.Qt.white)))
            self._draw_rotate_handle()
        except (RuntimeError, ValueError, IndexError):
            self.selection = ()
            return self._clear_overlay()
        for it in self._overlay:
            it.setZValue(10)

    def _outline_of(self, m, grow=3.0, shift=(0, 0)):
        """The turned outline of a markup in scene coordinates, `grow` screen pixels outside it."""
        return QtGui.QPolygonF([self._to_scene(m.page_no, (x + shift[0], y + shift[1]))
                                for x, y in turn.corners(m, grow=grow / self.zoom)])

    def _resize_spot(self, m):
        """Where the resize handle is: the lower right corner, which turns with a turned markup."""
        if turn.angle(m):
            return self._outline_of(m)[2]
        return self._srect(m.page_no, m.rect).adjusted(-3, -3, 3, 3).bottomRight()

    def _resized(self, m, dx, dy):
        """The rectangle a drag of the resize handle by (dx, dy) gives, along the markup's own sides."""
        r = turn.box(m)
        dx, dy = turn.turned((dx, dy), (0, 0), -turn.angle(m))
        return fitz.Rect(r.x0, r.y0, max(r.x1 + dx, r.x0 + 2), max(r.y1 + dy, r.y0 + 2))

    def set_hits(self, hits):
        self._hits = hits
        self._draw_hits()

    def _draw_hits(self):
        for it in self._hit_items:
            if it.scene():
                self.scene().removeItem(it)
        self._hit_items = []
        for pno, rect in self._hits:
            if pno < len(self._rects):
                it = self.scene().addRect(self._srect(pno, rect), QtGui.QPen(QtCore.Qt.NoPen),
                                          QtGui.QBrush(QtGui.QColor(255, 200, 0, 110)))
                it.setZValue(5)
                self._hit_items.append(it)

    def set_snap_enabled(self, enabled):
        self.snap_enabled = bool(enabled)
        self._clear_cue()
        self.snap_changed.emit(self.snap_enabled)
        self.status.emit('Vector snapping on (Alt to bypass)' if enabled else 'Vector snapping off')

    def _clear_cue(self):
        if self._cue is not None:
            self.scene().removeItem(self._cue)
            self._cue = None

    def leaveEvent(self, ev):
        self._clear_cue()
        super().leaveEvent(ev)

    def _precision(self, pno, pt, modifiers, anchor=None, show=False):
        self._clear_cue()
        if self.tool not in SNAP_TOOLS and self._mode != 'vertex':
            return pt
        kind = None
        raw = pt
        if self.snap_enabled and not modifiers & QtCore.Qt.AltModifier:
            if self._snap_page != pno:
                try:
                    self._snap_index = SnapIndex(self.doc._page(pno))
                except Exception as exc:
                    self._snap_index = None
                    self.status.emit(f'Cannot extract vectors: {exc}')
                self._snap_page = pno
            if self._snap_index is not None:
                pt, kind = self._snap_index.nearest(pt, 8 / self.zoom)
        if not modifiers & QtCore.Qt.AltModifier:
            pt, kind = self._snap_aids(pno, raw, pt, kind, 8 / self.zoom)
        if anchor and modifiers & QtCore.Qt.ShiftModifier:
            constrained = constrain(anchor, pt)
            if not kind or dist(pt, constrained) > 1e-6:
                kind = '45° lock'
            pt = constrained
        if show and kind:
            color = QtGui.QColor('#087e45' if kind == 'Endpoint' else '#bd3600')
            self._cue = self.scene().addRect(-5, -5, 10, 10, QtGui.QPen(color, 2))
            self._cue.setPos(self._to_scene(pno, pt))
            self._cue.setZValue(20)
            label = W.QGraphicsSimpleTextItem(kind, self._cue)
            label.setBrush(color)
            label.setPos(9, -22)
        return pt

    def _quantity(self, pno, xref):
        """A measurement as the document shows it, for the status bar."""
        return quantities.text(self._markup(pno, xref))

    # ---------- mouse ----------
    def mousePressEvent(self, ev):
        self._settle_wheel_zoom()
        self.commit_text()                   # a press outside the text editor finishes it
        sp = self.mapToScene(ev.pos())
        if self.page_layout != "single" and ev.button() != QtCore.Qt.MiddleButton:
            at = self.page_at(sp)              # the page of a pair that is worked on is the current one
            if at is not None and at != self._cur_page:
                self._cur_page = at
                self.page_changed.emit(at)
        if ev.button() == QtCore.Qt.MiddleButton:
            self._mode, self._last = "pan", ev.pos()
            return
        if ev.button() != QtCore.Qt.LeftButton:
            return super().mousePressEvent(ev)
        pno = self.page_at(sp)
        if self.field_mode:
            return self._press_field(ev, pno, sp)
        if self.tool in ("Select", "Pan") and pno is not None and self._fill_click(pno, self._to_pdf(pno, sp)):
            return
        if self.tool == "Pan":
            self._mode, self._last = "pan", ev.pos()
            self._click = (ev.pos(), pno, self._to_pdf(pno, sp) if pno is not None else None)
            self.viewport().setCursor(QtCore.Qt.ClosedHandCursor)
            return
        if pno is None:
            return
        pt = self._to_pdf(pno, sp)
        if self.tool_chest_item:
            self.tool_chest_item(pno, pt)
            return
        t = self.tool
        if t == "Select":
            return self._press_select(ev, pno, pt, sp)
        if t == "EditContent":
            return editcontent_ui.press(self, pno, pt)
        if t == "Link" and self._press_link(pno, pt, sp):
            return
        if t == "Lasso":
            self._mode, self._pg, self._pts = "lasso", pno, [pt]
            return
        if t in GESTURE_TOOLS:
            return self._press_shape(pno, pt, ev.modifiers())
        if self._outline is not None:
            return self._press_box(pno, pt)
        if self._pg is not None and self._pg != pno and (self._pts or self._start):
            return  # multi-click tools stay on one page
        self._pg = pno
        pt = self._precision(pno, pt, ev.modifiers(), self._pts[-1] if self._pts else None, True)
        if t in MEASURE_SHAPES:
            return self._press_measure(pno, pt)
        if t in DRAG_TOOLS or t == "Pen":
            self._start, self._pts = pt, [pt]
        elif t in POLY_TOOLS or t in ANGLE_TOOLS or t in POINT_TOOLS:
            if self._pts and dist(self._pts[-1], pt) < 1e-5:
                return
            self._pts.append(pt)
            if t in ANGLE_TOOLS and len(self._pts) == 3:
                self._finish_angle()
            elif t == "Arc" and len(self._pts) == 3:
                self._finish_arc()
            else:
                self._preview()
        elif t == "Sequence":
            label = sequences.place(self.doc, pno, pt, self.numbering, self.color)
            self.status.emit(f"Placed {label}")
            self._done([pno])
        elif t == "Count":
            self._count_click(pno, self._to_pdf(pno, sp), pt)
        elif t == "Flag":
            with self._making(pno):
                flags.add(self.doc, pno, self._to_pdf(pno, sp))
            self._done([pno])
        elif t == "Attach":
            path, _ = W.QFileDialog.getOpenFileName(self, "Attach a file to the page", "", "All files (*)")
            if not path:
                return
            try:
                with self._making(pno):
                    attachments.add_markup(self.doc, pno, self._to_pdf(pno, sp), path)
            except (ValueError, OSError, RuntimeError) as e:
                return self.status.emit(f"Cannot attach that file: {e}")
            self._done([pno])
        elif t == "Note":
            text, ok = W.QInputDialog.getText(self, "Note", "Text:")
            if ok:
                with self._making(pno):
                    self.doc.add_note(pno, pt, text)
                self._done([pno])

    def _press_select(self, ev, pno, pt, sp):
        toggle = bool(ev.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier))
        if not toggle and self._press_rotate(pno, pt, sp):
            return
        if (not toggle and self.selection and self.selected.page_no == pno and self.single_markup()
                and not markup_shapes.is_locked(self.selected) and not self.selected.is_cutout):
            if ev.modifiers() & QtCore.Qt.AltModifier:
                action = vertex_action(self.selected, pt, HANDLE / self.zoom)
                if action:
                    return self._apply_vertex_action(action)
            for i, vertex in enumerate(vertices(self.selected)):
                if dist(vertex, pt) * self.zoom <= HANDLE / 2 + 1:
                    self._mode, self._start, self._pg, self._vertex = 'vertex', pt, pno, i
                    return
            spot = self._resize_spot(self.selected)
            corner = QtCore.QRectF(spot.x() - HANDLE, spot.y() - HANDLE, 2 * HANDLE, 2 * HANDLE)
            if len(self.selection) == 1 and corner.contains(sp):
                self._mode, self._start, self._pg = "resize", pt, pno
                return
        hit = self.doc.markup_at(pno, pt, tol=4 / self.zoom)
        if toggle:
            if hit:
                self.select(hit, toggle=True)
            else:
                self._mode, self._start, self._pg = 'marquee', pt, pno
            return
        if hit:
            hit = self._cutout_click(hit, pt)
        self.select(hit, preserve=True)
        if hit:
            if any(map(markup_shapes.is_locked, self.selection)):
                return self.status.emit("This markup is locked. Unlock it first.")
            if hit.is_cutout:
                return self.status.emit("Cutout selected. Delete removes it and restores the quantity.")
            self._mode, self._start, self._pg = "move", pt, pno
        else:
            self._mode, self._last = "pan", ev.pos()
            self._click = (ev.pos(), pno, pt)

    def _vertex_points(self, sp, ev):
        pts = vertices(self.selected)
        i = self._vertex
        anchor = pts[i - 1 if i else 1]
        pts[i] = self._precision(self._pg, self._to_pdf(self._pg, sp), ev.modifiers(), anchor, True)
        return pts

    def mouseMoveEvent(self, ev):
        if self._mode == 'content':
            return editcontent_ui.drag(self, self._to_pdf(self._pg, self.mapToScene(ev.pos())))
        if self._mode == "pan":
            d = ev.pos() - self._last
            self._last = ev.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - d.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - d.y())
            return
        sp = self.mapToScene(ev.pos())
        if self._mode in ('field-add', 'field-move', 'field-size'):
            return self._preview_field(sp)
        if self._mode in ('link-move', 'link-size'):
            return self._preview_link(sp)
        if self._mode == 'rotate':
            return self._preview_rotate(sp, ev.modifiers())
        if self._mode == 'lasso':
            return self._preview_lasso(sp)
        if self.text_editor:
            return
        if self._outline is not None:
            if self._start is not None:
                self._preview_box(self._box_rect(self._start, self._to_pdf(self._pg, sp)))
            return
        if self._mode is None and not (self._start or self._pts):
            self._hover_field(sp)
        if self._mode == 'vertex' and self.selected:
            pts = self._vertex_points(sp, ev)
            self._pts = pts + (pts[:1] if self.selected.kind == 'Polygon' else [])
            return self._preview()
        if self._mode in ('marquee', 'move', 'resize'):
            cur = self._to_pdf(self._pg, sp)
            dx, dy = cur[0] - self._start[0], cur[1] - self._start[1]
            if self._mode == 'marquee':
                rects = [fitz.Rect(self._start, cur).normalize()]
            elif self._mode == 'move':
                rects = [m.rect + (dx, dy) * 2 for m in self.selection if not turn.angle(m)]
            elif self.selected and turn.angle(self.selected):
                rects = []
            elif self.selected:
                rects = [self._resized(self.selected, dx, dy)]
            else:
                return
            self._clear_overlay()
            self._preview_turned(dx, dy)
            touching = self._mode == 'marquee' and cur[0] < self._start[0]        # right to left: dashed
            for r in rects:
                pen = QtGui.QPen(QtGui.QColor(0, 120, 255), 1.5, QtCore.Qt.DashLine if touching else QtCore.Qt.SolidLine)
                it = self.scene().addRect(self._srect(self._pg, r), pen)
                it.setZValue(10)
                self._overlay.append(it)
            return
        if not (self._start or self._pts):
            pno = self.page_at(sp)
            if pno is not None and self.tool in SNAP_TOOLS:
                self._precision(pno, self._to_pdf(pno, sp), ev.modifiers(), show=True)
            else:
                self._clear_cue()
            return super().mouseMoveEvent(ev)
        anchor = self._start or self._pts[-1]
        cur = self._precision(self._pg, self._to_pdf(self._pg, sp), ev.modifiers(), anchor, True)
        if self._start:
            freehand = self.tool in ("Pen", "Highlighter", "Eraser")
            self._pts = self._pts + [cur] if freehand else [self._start, cur]
            self._preview()
        elif self._pts:
            self._preview(cur)

    def _preview_turned(self, dx, dy):
        """The outlines of turned markups while they are moved or resized."""
        outlines = []
        if self._mode == 'move':
            outlines = [self._outline_of(m, 0, (dx, dy)) for m in self.selection if turn.angle(m)]
        elif self._mode == 'resize' and self.selected and turn.angle(self.selected):
            m = self.selected
            r, new, by = turn.box(m), self._resized(m, dx, dy), turn.angle(m)
            cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            outlines = [QtGui.QPolygonF([self._to_scene(self._pg, turn.turned(tuple(p), (cx, cy), by))
                                         for p in (new.tl, new.tr, new.br, new.bl)])]
        for outline in outlines:
            item = self.scene().addPolygon(outline, QtGui.QPen(QtGui.QColor(0, 120, 255), 1.5))
            item.setZValue(10)
            self._overlay.append(item)

    def mouseDoubleClickEvent(self, ev):
        sp = self.mapToScene(ev.pos())
        pno = self.page_at(sp)
        field = self.forms.hit(pno, self._to_pdf(pno, sp)) if pno is not None and self.forms_enabled else None
        if self.field_mode:
            if field is not None and ev.button() == QtCore.Qt.LeftButton:
                self.picked, self._mode = field, None
                self.field_request.emit("properties")
            return
        if field is not None and self.tool in ("Select", "Pan") and ev.button() == QtCore.Qt.LeftButton:
            self._fill_click(pno, self._to_pdf(pno, sp))       # a second click, not an edit of a markup under it
            return
        if self.tool == "Link" and self.picked_link():
            self._reset()
            return self.edit_link()
        if self.tool == "Select":
            if self.selected and self.selected.kind == "Text":
                if markup_shapes.is_locked(self.selected):
                    return self.status.emit("This markup is locked. Unlock it first.")
                text, ok = W.QInputDialog.getMultiLineText(self, "Edit text", "Text:", self.selected.comment)
                if ok:
                    self.selected.set_comment(text)
                    self._done([self.selected.page_no])
            elif self.selected:
                self._mode = None
                self.edit_text(self.selected)
            return
        if self.tool in OUTLINE_TOOLS:
            return self._finish_points()
        if self.tool == "CutPolygon":
            return self._finish_cut_polygon()
        if self.tool == "ErasePolygon" and self._pts and self._pg is not None:
            return erase_ui.finish_polygon(self)
        if self.tool in POLY_TOOLS and self._pts and self._pg is not None:
            pts, pno, t, d = list(self._pts), self._pg, self.tool, self.doc
            self._reset()
            need = 3 if t in ("Area", "Perimeter", "Volume", "Space") else 2
            if need == 3 and pts[0] == pts[-1]:
                pts.pop()  # clicking the first snapped vertex explicitly closes the outline
            if t == "Space":
                self.invalidate([pno])
                return draw_space(self, pno, pts) if len(pts) >= need else None
            if len(pts) < need or (t != 'Polyline' and not confirm_boundary(self, d, pno, pts)):
                return self.invalidate([pno])
            c = self.color
            with self._making(pno):
                depth = depth_for(self.look, d.scale_at(pno, pts).unit, self.depth)
                if t == "Polyline":
                    d.add_polyline(pno, pts, c, self.width)
                elif t == "Length":
                    xref = d.add_length(pno, pts)[0].xref
                elif t in RUN_TOOLS:
                    xref = add_run(d, t, pno, pts, depth).xref
                elif t == "Perimeter":
                    xref = d.add_perimeter(pno, pts)[0].xref
                elif t == "Area":
                    xref = d.add_area(pno, pts)[0].xref
                else:
                    xref = d.add_area(pno, pts, depth=depth)[0].xref
            name = {"WallArea": "Wall area"}.get(t, t)
            self.status.emit("Polyline added" if t == "Polyline" else f"{name}: {self._quantity(pno, xref)}")
            self._done([pno])

    def mouseReleaseEvent(self, ev):
        if self._mode == 'content':
            return editcontent_ui.release(self, self._to_pdf(self._pg, self.mapToScene(ev.pos())))
        if self._mode in ('field-add', 'field-move', 'field-size'):
            return self._release_field(self.mapToScene(ev.pos()))
        if self._mode in ('link-move', 'link-size'):
            return self._release_link(self.mapToScene(ev.pos()))
        if self._mode == 'rotate':
            return self._release_rotate(self.mapToScene(ev.pos()), ev.modifiers())
        if self._mode == 'lasso':
            return self._release_lasso(ev.modifiers())
        if self._mode == 'vertex':
            sp = self.mapToScene(ev.pos())
            moved = dist(self._start, self._to_pdf(self._pg, sp)) * self.zoom > 1
            pts = self._vertex_points(sp, ev) if moved and self.selected else None
            self._reset()
            if pts:
                self.set_vertices(pts)
            else:
                self._draw_selection()
            return
        mode, self._mode = self._mode, None
        if mode == "pan":
            if self.tool == "Pan":
                self.viewport().setCursor(QtCore.Qt.OpenHandCursor)
            click, self._click = getattr(self, "_click", None), None
            if click and click[1] is not None and (ev.pos() - click[0]).manhattanLength() <= 4 and self.tool in ("Select", "Pan"):
                self._follow_link(click[1], click[2])     # a click that did not drag
            return
        sp = self.mapToScene(ev.pos())
        if mode in ('marquee', 'move', 'resize'):
            pno, start = self._pg, self._start
            cur = self._to_pdf(pno, sp)
            self._reset()
            if mode == 'marquee':
                return self._marquee(pno, fitz.Rect(start, cur).normalize(), inside=cur[0] >= start[0])
            dx, dy = cur[0] - start[0], cur[1] - start[1]
            if abs(dx) + abs(dy) <= 0.5 or not self.selected:
                return self._draw_selection()
            if mode == 'move':
                self.move_selection(dx, dy)
            else:
                self._edit_selection(lambda m: m.resize(self._resized(m, dx, dy)))
            return
        if self.tool in MEASURE_SHAPES:
            if self._pg is not None and self.tool not in SKETCH_TOOLS:
                self._release_measure(sp, ev.modifiers())
            return
        if not (self._start and self._pg is not None):
            return
        if self._outline is not None:
            return self._release_box(sp)
        if self.tool in GESTURE_TOOLS:
            return self._release_shape(sp, ev.modifiers())
        a = self._start
        b = self._precision(self._pg, self._to_pdf(self._pg, sp), ev.modifiers(), a)
        pts, pno, self._start, self._pts = self._pts, self._pg, None, []
        self._clear_overlay()
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 3 and self.tool not in ("Stamp", "Signature", "Image"):
            return self.invalidate([pno])
        self._commit_drag(pno, a, b, pts)
        self._pg = None

    def _commit_drag(self, pno, a, b, pts):
        r, t = fitz.Rect(a, b).normalize(), self.tool
        if t == "Stamp" and self.custom_stamp:
            return self._place_custom_stamp(pno, a, r)
        if t in AREA_TOOLS and (r.width < 1 or r.height < 1) and not (t in ("Stamp", "Signature", "Image") and r.width < 20):
            self.status.emit("Drag a region with some width and some height. A straight horizontal or vertical drag has no area.")
            return self.invalidate([pno])
        if t in ('RectArea', 'EllipseArea', 'Diameter') and not confirm_boundary(self, self.doc, pno, [a, b]):
            return self.invalidate([pno])
        try:
            with self._making(pno):
                self._create_markup(pno, a, b, pts)
        except (ValueError, RuntimeError) as e:     # a failure here must not end the program
            self.status.emit(f"Cannot place that markup: {e}")
            self.invalidate([pno])

    def _create_markup(self, pno, a, b, pts):
        r, t, d, c = fitz.Rect(a, b).normalize(), self.tool, self.doc, self.color
        w, op = self.width, self.opacity
        if t == "Rectangle": d.add_rect(pno, r, c, w, fill=self.fill, opacity=op)
        elif t == "Ellipse": d.add_ellipse(pno, r, c, w, fill=self.fill, opacity=op)
        elif t == "Line": d.add_line(pno, a, b, c, w)
        elif t == "Arrow": d.add_line(pno, a, b, c, w, arrow=True)
        elif t == "Cloud": d.add_cloud(pno, r, c, w)
        elif t == "Highlight": d.add_highlight(pno, r, c if c != (1.0, 0.0, 0.0) else (1, 1, 0))
        elif t == "Underline": d.add_underline(pno, r)
        elif t == "Strikeout": d.add_strikeout(pno, r)
        elif t == "Squiggly": d.add_squiggly(pno, r)
        elif t == "Pen": d.add_freehand(pno, pts, c, w)
        elif t == "Erase":
            return erase_ui.erase_area(self, pno, [a, b])
        elif t == "Redact":
            d.mark_redaction(pno, r)
            self.status.emit("Redaction marked — use Document ▸ Apply redactions to remove content permanently")
        elif t in ("Text", "Callout"):
            return self.new_text(pno, r, t)
        elif t == "Stamp":
            if r.width < 20:
                r = fitz.Rect(a[0], a[1], a[0] + 160, a[1] + 48)
            d.add_stamp(pno, r, self.stamp_text, c if c != (1.0, 0.0, 0.0) else (0, 0.5, 0))
        elif t == "Signature":
            if r.width < 20:
                r = fitz.Rect(a[0], a[1], a[0] + 180, a[1] + 54)
            d.add_signature_text(pno, r)
        elif t == "RectArea": xref = d.add_rect_area(pno, r)[0].xref; self.status.emit(f"Area: {self._quantity(pno, xref)}")
        elif t == "EllipseArea": xref = d.add_ellipse_area(pno, r)[0].xref; self.status.emit(f"Area: {self._quantity(pno, xref)}")
        elif t == "Diameter": xref = d.add_diameter(pno, a, b)[0].xref; self.status.emit(f"Diameter: {self._quantity(pno, xref)}")
        elif t == "Snapshot":
            pix = d.render(pno, 2.0, clip=r)
            img = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888).copy()
            img.setDotsPerMeterX(round(144 / 0.0254))        # so that pasting it keeps its size
            W.QApplication.clipboard().setImage(img)
            self.status.emit(f"Snapshot copied to the clipboard ({img.width()} x {img.height()} px). Paste it into another program.")
            return self.invalidate([pno])
        elif t == "CopyText":
            text = d._page(pno).get_text("text", clip=d._ru(pno, r), sort=True).strip()
            if not text:
                self.status.emit("There is no text in that region. A scanned page needs OCR first (Document > OCR).")
            else:
                W.QApplication.clipboard().setText(text)
                self.status.emit(f"Copied {len(text)} characters to the clipboard.")
            return self.invalidate([pno])
        elif t == "Image":
            path, _ = W.QFileDialog.getOpenFileName(self, "Choose an image", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)")
            if not path:
                return self.invalidate([pno])
            try:
                if r.width < 20:   # a click: keep the picture's own proportions
                    pm = fitz.Pixmap(path)
                    w0 = min(200.0, pm.width)
                    r = fitz.Rect(a[0], a[1], a[0] + w0, a[1] + w0 * pm.height / pm.width)
                d.add_image_stamp(pno, r, path)
            except Exception as e:  # the image libraries raise many different types for a bad file
                self.status.emit(f"Cannot use that image: {e}")
                return self.invalidate([pno])
        elif t == "Link":
            self._add_link(pno, r)
            return self._done([pno])
        elif t == "Calibrate":
            if self._calibrate(pno, a, b):
                self._done(None)
            return
        elif t == "Viewport":
            from .scale_prompt import scale_choice, viewport_scale
            try:
                sc = viewport_scale(self)
                if sc is None:
                    return
                choice = scale_choice(self, d, [pno])
                if choice is None:
                    return
                d.add_viewport(pno, r, sc, recalculate=choice)
                self.status.emit("Viewport added: measurements inside it use its own scale")
                self._done(None)
            except ValueError as e:
                self.status.emit(f"Invalid viewport: {e}")
            return
        self._done([pno])

    def _place_custom_stamp(self, pno, a, r):
        """A click centres the stamp at its natural size; a drag fits it inside the box. A tiny drag is a click."""
        where = a if r.width < 20 or r.height < 8 else r
        try:
            with self._making(pno):
                self.stamp_library.place(self.doc, self.custom_stamp, pno, where)
        except (KeyError, OSError, ValueError, RuntimeError) as e:
            self.status.emit(f"Cannot place that stamp: {e.args[0] if isinstance(e, KeyError) else e}")
            return self.invalidate([pno])
        self._done([pno])

    def _finish_angle(self):
        pts, pno = list(self._pts), self._pg
        self._reset()
        try:
            with self._making(pno):
                _, deg = self.doc.add_angle(pno, *pts)
            self.status.emit(f"Angle: {deg:.2f}°")
        except ValueError as e:
            self.status.emit(str(e))
        self._done([pno])

    def _add_link(self, pno, r):
        """Ask for a page number, web address or PDF file, and make the dragged region a link."""
        text, ok = W.QInputDialog.getText(self, "Link", "Page number, web address (https://…) or PDF file:")
        text = text.strip().strip('"')
        if not ok or not text:
            return
        try:
            if text.isdigit():
                n = int(text)
                if not 1 <= n <= self.doc.page_count:
                    return self.status.emit(f"There is no page {n}. The document has {self.doc.page_count} page(s).")
                self.doc.add_link_goto(pno, r, n - 1)
                return self.status.emit(f"Link to page {n} added. Click it in a PDF viewer to follow it.")
            if text.lower().endswith(".pdf") and "://" not in text:
                path = links.resolve_file(text, self.doc.path)
                if os.path.isabs(text):
                    text = links.file_spec(path, self.doc.path)
                links.add(self.doc, pno, r, {"kind": "file", "path": text, "page": 0})
                return self.status.emit(f"Link to {text} added.")
            try:
                address = links.safe_address(text)
            except ValueError:
                return self.status.emit("A link needs a page number or an address that starts with http://, https://, or mailto:")
            self.doc.add_link_uri(pno, r, address)
            self.status.emit(f"Link to {address} added.")
        except ValueError as e:
            self.status.emit(f"Cannot add the link: {e}.")

    def _calibrate(self, pno, a, b):
        ln, ok = W.QInputDialog.getDouble(self, "Calibrate", "Real length of the dragged segment:", 10, 1e-6, 1e9, 3)
        if not ok:
            return
        unit, ok = W.QInputDialog.getItem(self, "Calibrate", "Unit:", list(UNITS), 4, False)
        if not ok:
            return
        try:
            sc = Scale.from_calibration(a, b, ln, unit)
        except ValueError as e:
            return self.status.emit(str(e))
        from .scale_prompt import scale_choice, scale_targets
        target = scale_targets(self, self.doc, pno)
        if target is None:
            return
        pages, kwargs, scope = target
        choice = scale_choice(self, self.doc, pages)
        if choice is None:
            return
        self.doc.set_scale(sc, **kwargs, recalculate=choice)
        self.status.emit(f"Scale set: {ln} {unit} = {fitz.Point(a).distance_to(b):.1f} pt ({scope.lower()})")
        return True

    def _reset(self):
        self._content = None                 # the page picture chosen by the Edit page content tool
        self._mode = None
        self._clear_cue()
        self._pts, self._start, self._pg = [], None, None
        self._clear_overlay()
        self._reset_shape_tools()
        self._reset_measure_shapes()

    def cancel(self):
        self._reset()
        self.tool_chest_item = None

    def _preview(self, extra=None):
        self._clear_overlay()
        if self._pg is None:
            return
        pts = self._pts + ([extra] if extra else [])
        if not pts:
            return
        sp = [self._to_scene(self._pg, p) for p in pts]
        if self._mode != 'vertex' and (self._measure_preview(sp) or self._shape_preview(sp)):
            return
        path = QtGui.QPainterPath()
        if self.tool in ("Rectangle", "Cloud", "Highlight", "Underline", "Strikeout", "Squiggly", "Text", "Callout",
                         "Redact", "RectArea", "Stamp", "Signature", "Erase") and len(sp) == 2:
            path.addRect(QtCore.QRectF(sp[0], sp[1]).normalized())
        elif self.tool in ("Ellipse", "EllipseArea") and len(sp) == 2:
            path.addEllipse(QtCore.QRectF(sp[0], sp[1]).normalized())
        else:
            path.moveTo(sp[0])
            for p in sp[1:]:
                path.lineTo(p)
        it = self.scene().addPath(path, QtGui.QPen(QtGui.QColor(0, 120, 255), 1.5, QtCore.Qt.DashLine))
        it.setZValue(10)
        self._overlay.append(it)

    def _done(self, pages):
        self.invalidate(pages)
        self.changed.emit()
        if self.tool not in ("Select", "Pan"):
            self.tool_done.emit()

    def contextMenuEvent(self, ev):
        if self.tool == "EditContent":
            return editcontent_ui.menu(self, ev)
        sp = self.mapToScene(ev.pos())
        pno = self.page_at(sp)
        if pno is None:
            return
        pt = self._to_pdf(pno, sp)
        hit = self.doc.markup_at(pno, pt, tol=4 / self.zoom)
        field = self.forms.hit(pno, pt) if self.forms_enabled else None
        if field is not None and (self.field_mode or hit is None):
            self.picked = field
            self.viewport().update()
            return self.field_menu.emit(field, ev.globalPos())
        if hit is not None:
            self.select(hit, preserve=True)
        self.context_requested.emit(hit, ev.globalPos(), pno, pt)

    def wheelEvent(self, ev):
        if not ev.modifiers() & QtCore.Qt.ControlModifier:
            self._settle_wheel_zoom()
            return super().wheelEvent(ev)
        ev.accept()
        # one notch of a mouse wheel is 120; a trackpad sends many small steps
        self._zoom_by(1.15 ** (max(-120, min(120, ev.angleDelta().y())) / 120), ev.pos())

    def viewportEvent(self, ev):
        if ev.type() == QtCore.QEvent.NativeGesture and ev.gestureType() == QtCore.Qt.ZoomNativeGesture:
            self._zoom_by(max(.5, min(2.0, 1 + ev.value())), ev.pos())       # a pinch on a Mac trackpad
            return True
        return super().viewportEvent(ev)

    def _zoom_by(self, factor, pos):
        """Zoom around a viewport point: a quick preview now, a sharp page when the wheel or fingers rest."""
        now = self._wheel_zoom[0] if self._wheel_zoom else self.zoom
        z = max(ZOOM_MIN, min(ZOOM_MAX, now * factor))
        if z == now:
            return
        # Reuse the original anchor to avoid accumulating scrollbar rounding errors.
        keep = self._wheel_zoom[2] if self._wheel_zoom and pos == self._wheel_zoom[1] else self._doc_point(pos)
        self._wheel_zoom = z, pos, keep
        self._zooming = True
        self.setTransform(QtGui.QTransform.fromScale(z / self.zoom, z / self.zoom))
        self._put_under(pos, keep)
        self._settle_timer.start()
        self.view_changed.emit()

    def _settle_wheel_zoom(self):
        if self._wheel_zoom:
            self._zoom_to(*self._wheel_zoom)

    def delete_picture(self):
        editcontent_ui.delete(self)

    def keyPressEvent(self, ev):
        if ev.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace) and self.tool == "EditContent" and self._content:
            return editcontent_ui.delete(self)
        qt, key, mods = QtCore.Qt, ev.key(), ev.modifiers()
        arrows = {qt.Key_Left: (-1, 0), qt.Key_Right: (1, 0), qt.Key_Up: (0, -1), qt.Key_Down: (0, 1)}
        if key == qt.Key_Escape and self.field_mode:
            self.set_field_mode(None)
            self.status.emit("Finished editing fields.")
        elif key in (qt.Key_Delete, qt.Key_Backspace) and self.field_mode:
            self.field_request.emit("delete")
        elif key in (qt.Key_Delete, qt.Key_Backspace) and self.picked_link():
            self.delete_link()
        elif key == qt.Key_Escape:
            self._link = None
            idle = not self.drawing() and self._mode is None
            if idle and not self.selection and not self.tool_chest_item and self.tool not in ("Painter", "Eraser"):
                self.escaped.emit()
            self.cancel()
            self.select(None)
            if idle and self.tool in ("Painter", "Eraser"):
                self.tool_ended.emit()
        elif key in (qt.Key_Return, qt.Key_Enter) and self.tool in OUTLINE_TOOLS:
            self._finish_points()
        elif key in (qt.Key_Return, qt.Key_Enter) and self.tool == "CutPolygon":
            self._finish_cut_polygon()
        elif key in (qt.Key_Return, qt.Key_Enter) and self.tool == "ErasePolygon" and self._pts:
            erase_ui.finish_polygon(self)
        elif key == qt.Key_F8:
            self.set_snap_enabled(not self.snap_enabled)
        elif key == qt.Key_G and mods & qt.ControlModifier:
            self.ungroup_selection() if mods & qt.ShiftModifier else self.group_selection()
        elif ev.matches(QtGui.QKeySequence.SelectAll):
            self.select_all()
        elif qt.Key_1 <= key <= qt.Key_9 and not int(mods) & ~int(qt.KeypadModifier) and self._keys_free():
            self.number.emit(key - qt.Key_1)
        elif key in arrows and self.selected and self.tool == 'Select':
            step = 10 if mods & qt.ShiftModifier else 1
            dx, dy = arrows[key]
            self.move_selection(dx * step, dy * step)
        elif key in (qt.Key_Delete, qt.Key_Backspace) and self.selected is not None:
            self.delete_selection()
        else:
            super().keyPressEvent(ev)

    # ---------- forms ----------
    def focusNextPrevChild(self, forward):
        """Tab and Shift+Tab move through the form fields while the view has the focus."""
        if self.hasFocus() and self.forms_enabled and not self.field_mode and self.tool in ("Select", "Pan") \
                and self._tab_to_field(1 if forward else -1):
            return True
        return super().focusNextPrevChild(forward)

    def _tab_to_field(self, step):
        order = [f for f in self.forms.fields() if f.kind not in ("button", "signature") and not f.hidden
                 and not f.readonly]
        if not order:
            return False
        here = self.picked_field()
        at = next((i for i, f in enumerate(order) if here and f.key == here.key), None)
        if at is None:
            page = self.current_page()
            near = [f for f in order if (f.page >= page if step > 0 else f.page <= page)]
            target = (near[0] if step > 0 else near[-1]) if near else order[0 if step > 0 else -1]
        else:
            target = order[(at + step) % len(order)]
        self.picked = target
        self.select(None)
        self.reveal_field(target)
        return self.forms.begin(target)

    def reveal_field(self, field):
        """Scroll a field into view, clear of the floating bars."""
        self._settle_wheel_zoom()
        self.picked = field
        if field.page < len(self._rects):
            margin = min(2 * INSET + 8, self.viewport().height() // 3)      # the bars are INSET in and about as tall
            self.ensureVisible(self._srect(field.page, field.rect), 20, margin)

    def _field_viewport_rect(self, pno, rect):
        if pno >= len(self._rects):
            return QtCore.QRect()
        return self.mapFromScene(self._srect(pno, rect)).boundingRect()

    def _fill_click(self, pno, pt) -> bool:
        if not self.forms_enabled:
            return False
        field = self.forms.hit(pno, pt)
        if field is None:
            self.forms.click(pno, pt)        # commits a pending value
            return self.forms.editing        # a refused value keeps the click from doing anything else
        self.select(None)                    # Delete must not reach a markup while a field has the focus
        self.picked = field
        return self.forms.click(pno, pt)

    def _form_filled(self):
        self.invalidate()
        self.form_changed.emit()

    def _form_error(self, message):
        self.last_form_error = message
        self.status.emit(message)

    def _field_activated(self, field):
        self.status.emit("This is a signature field. Use Sign ▸ Digitally sign to sign the saved file."
                         if field.kind == "signature" else "OpenRevu does not run button actions.")

    def picked_field(self):
        """The picked field as it is now, or None."""
        if self.picked is None:
            return None
        try:
            return forms.resolve(self.doc, self.picked)
        except KeyError:
            return None

    def set_field_mode(self, mode) -> bool:
        """None, "edit" (select, move and resize fields), or ("add", kind) (drag a new one)."""
        if mode and not self.forms.commit():
            return False
        if mode:
            self.select(None)
        else:
            self.picked = None
        self._reset()
        self.field_mode = mode
        if mode == "edit":
            self.viewport().setCursor(QtCore.Qt.ArrowCursor)
        elif mode:
            self.viewport().setCursor(QtCore.Qt.CrossCursor)
        else:
            self._tool_cursor()
        self.viewport().setToolTip("")
        self.viewport().update()
        self.field_mode_changed.emit()
        return True

    def set_highlight_fields(self, on):
        self.highlight_fields = bool(on)
        self.viewport().update()

    def _on_handle(self, field, sp):
        corner = self._srect(field.page, field.rect).bottomRight()
        return abs(sp.x() - corner.x()) <= HANDLE and abs(sp.y() - corner.y()) <= HANDLE

    def _hover_field(self, sp):
        if not (self.forms_enabled and (self.field_mode == "edit" or not self.field_mode
                                        and self.tool in ("Select", "Pan"))):
            return
        pno = self.page_at(sp)
        field = self.forms.hit(pno, self._to_pdf(pno, sp)) if pno is not None else None
        if self.field_mode:
            picked = self.picked_field()
            if picked is not None and self._on_handle(picked, sp):
                shape = QtCore.Qt.SizeFDiagCursor
            else:
                shape = QtCore.Qt.SizeAllCursor if field else QtCore.Qt.ArrowCursor
            self.viewport().setCursor(shape)
            self.viewport().setToolTip(QtCore.Qt.convertFromPlainText(field.name) if field else "")
        elif field is None or field.readonly:
            self._tool_cursor()
        else:
            self.viewport().setCursor(QtCore.Qt.IBeamCursor if field.kind == "text" else QtCore.Qt.PointingHandCursor)

    def _press_field(self, ev, pno, sp):
        if pno is None or not self.forms.commit():
            return
        pt = self._to_pdf(pno, sp)
        if self.field_mode != "edit":
            self._mode, self._pg, self._fstart = "field-add", pno, pt
            return
        picked = self.picked_field()
        if picked is not None and picked.page == pno and self._on_handle(picked, sp):
            self._mode, self._pg, self._fstart = "field-size", pno, pt
            return
        self.picked = self.forms.hit(pno, pt)
        if self.picked is not None:
            self._mode, self._pg, self._fstart = "field-move", pno, pt
        else:
            self._mode, self._last, self._click = "pan", ev.pos(), None
        self.viewport().update()

    def _field_box(self, sp):
        """The rectangle of the field being drawn, moved or resized, kept on the page."""
        x, y = self._to_pdf(self._pg, sp)
        dx, dy = x - self._fstart[0], y - self._fstart[1]
        page = self.doc.doc[self._pg].rect
        if self._mode == "field-add":
            return fitz.Rect(self._fstart, (x, y)).normalize() & page
        r = fitz.Rect(self.picked.rect)
        if self._mode == "field-size":
            return fitz.Rect(r.x0, r.y0, max(min(r.x1 + dx, page.x1), r.x0 + 6), max(min(r.y1 + dy, page.y1), r.y0 + 6))
        dx, dy = min(max(dx, -r.x0), page.x1 - r.x1), min(max(dy, -r.y0), page.y1 - r.y1)
        return r + (dx, dy, dx, dy)

    def _preview_field(self, sp):
        self._clear_overlay()
        it = self.scene().addRect(self._srect(self._pg, self._field_box(sp)), QtGui.QPen(QtGui.QColor(0, 120, 255), 1.5))
        it.setZValue(10)
        self._overlay.append(it)

    def _release_field(self, sp):
        mode, pno, box = self._mode, self._pg, self._field_box(sp)
        x, y = self._to_pdf(pno, sp)
        moved = (abs(x - self._fstart[0]) + abs(y - self._fstart[1])) * self.zoom > 3
        self._reset()
        if mode == "field-add":
            kind = self.field_mode[1]
            if box.width < 6 or box.height < 6:       # a click: a field of the usual size
                w, h = (16, 16) if kind in forms.TOGGLES else (150, 60) if kind in ("list", "signature") else (150, 22)
                page = self.doc.doc[pno].rect
                x0, y0 = max(0, min(x, page.x1 - w)), max(0, min(y, page.y1 - h))
                box = fitz.Rect(x0, y0, x0 + w, y0 + h)
            self.field_drawn.emit(kind, pno, box)
        elif moved and self.picked is not None:
            self.field_moved.emit(self.picked, box)
        self.viewport().update()

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        self._paint_grid(painter, rect)
        self._paint_links(painter, rect)
        self._paint_fill(painter)
        if not (self.highlight_fields or self.field_mode):
            return
        try:
            shown = [f for i, page in enumerate(self._rects) if page.intersects(rect)
                     for f in self.forms.fields(i)]
            picked = self.picked_field() if self.field_mode else None
        except (RuntimeError, ValueError, KeyError, IndexError):
            return                                    # a damaged form must not stop the page from painting
        if not shown:
            return
        if self.highlight_fields:
            paint_highlights(painter, shown, lambda f: self._srect(f.page, f.rect), self.palette())
        if not self.field_mode:
            return
        painter.save()
        blue = QtGui.QColor(0, 120, 255)
        painter.setBrush(QtCore.Qt.NoBrush)
        for f in shown:
            if f.hidden:
                continue
            chosen = picked is not None and f.key == picked.key
            pen = QtGui.QPen(blue, 1.5 if chosen else 1, QtCore.Qt.SolidLine if chosen else QtCore.Qt.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            box = self._srect(f.page, f.rect)
            painter.drawRect(box)
            if chosen:
                painter.setBrush(QtCore.Qt.white)
                painter.drawRect(QtCore.QRectF(box.right() - HANDLE / 2, box.bottom() - HANDLE / 2, HANDLE, HANDLE))
                painter.setBrush(QtCore.Qt.NoBrush)
        painter.restore()
