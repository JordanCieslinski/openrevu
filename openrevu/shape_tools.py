"""Canvas gestures for the markup-shape tools, and the in-place editor for markup text.

Mixed into Canvas. Nothing is written to the document until a gesture is complete (for a dimension or a Cloud+,
until its text is committed), so each one is a single undo step and Esc leaves nothing behind.
"""
from __future__ import annotations

from math import dist

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import markup_rich, markup_shapes as ms, markup_text_ui, spell_ui, turn
from ._util import undo_step
from .form_ui import EditorSignals, _STYLE

Qt = QtCore.Qt
# tools that collect clicked points; the first three close with a double-click or Enter
OUTLINE_TOOLS = {"Polygon", "PolyCloud", "CloudPlus"}
POINT_TOOLS = OUTLINE_TOOLS | {"Arc"}
STROKE_TOOLS = {"Highlighter", "Eraser"}          # freehand: the whole drag is collected
GESTURE_TOOLS = STROKE_TOOLS | {"Dimension", "Painter"}
ERASER_PX = 8                                     # eraser radius on screen
HIGHLIGHT_WIDTH = 12
ERRORS = (ValueError, IndexError, RuntimeError, KeyError)


class ShapeTools:
    """Needs the canvas attributes doc, zoom, tool, color, width, opacity, fill and its drawing helpers."""

    def _init_shape_tools(self):
        self._outline = None          # (page, points) of a Cloud+ whose text box is still to be placed
        self._painter = None          # (page, xref) of the format painter's source
        self.text_editor = self._text_job = None

    def _reset_shape_tools(self):
        self.cancel_text()
        self._outline = self._painter = None

    def drawing(self) -> bool:
        """True while a markup is being drawn or its text typed."""
        return bool(self._start is not None or self._pts or self._outline is not None or self.text_editor
                    or self._sketch)

    def _markup(self, pno, xref):
        return next((m for m in self.doc.markups(page_no=pno) if m.xref == xref), None)

    # ---------- point tools ----------
    def _finish_points(self):
        """Close an outline (double-click or Enter)."""
        if self.tool not in OUTLINE_TOOLS or self._outline is not None or not self._pts:
            return
        pts, pno, tool = list(self._pts), self._pg, self.tool
        if len(pts) > 3 and dist(pts[0], pts[-1]) < 1e-5:
            pts.pop()                                    # clicking the first point again closes the outline
        if len(pts) < 3:
            return self.status.emit("Click at least three corners, then double-click or press Enter.")
        self._reset()
        if tool == "CloudPlus":
            self._outline, self._pg = (pno, pts), pno
            self._preview_box()
            return self.status.emit("Drag the text box for the Cloud+. Esc cancels.")
        add = self.doc.add_polygon if tool == "Polygon" else self.doc.add_cloud_polygon
        self._place(pno, lambda: add(pno, pts, self.color, self.width, self.fill, self.opacity))

    def _finish_arc(self):
        (start, end, through), pno = self._pts, self._pg   # clicked: start, end, then a point on the curve
        self._reset()
        self._place(pno, lambda: self._faded(self.doc.add_arc(pno, start, through, end, self.color, self.width)))

    def _faded(self, annot):
        """Give a markup just made the opacity of the toolbar; call inside the step that made it."""
        if self.opacity < 1:
            annot.set_opacity(self.opacity)
            annot.update()
        return annot

    def _place(self, pno, make):
        """Create a markup as one undo step and finish the tool."""
        try:
            with self._making(pno), undo_step(self.doc):
                make()
        except ERRORS as e:
            self.status.emit(f"Cannot place that markup: {e}")
            return self.invalidate([pno])
        self._done([pno])

    # ---------- drag and click gestures ----------
    def _press_shape(self, pno, pt, modifiers):
        if self.tool == "Painter":
            return self._paint_click(pno, pt)
        if self._pg is not None and self._pg != pno and self._pts:
            return                                       # a dimension's two ends are on one page
        self._pg = pno
        if self.tool == "Dimension" and self._pts:       # the second of two clicks
            self._start = self._pts[0]
            return
        pt = self._precision(pno, pt, modifiers, None, True)
        self._start, self._pts = pt, [pt]
        if self.tool in STROKE_TOOLS:
            self._preview()

    def _release_shape(self, sp, modifiers):
        pno, a = self._pg, self._start
        b = self._precision(pno, self._to_pdf(pno, sp), modifiers, a)
        if self.tool == "Dimension":
            self._start = None
            if dist(a, b) * self.zoom < 4:               # a click: wait for the second point
                self._pts = [a]
                return
            self._reset()
            self._pg = pno
            self._pts = [a, b]
            self._preview()
            return self._type_dimension(pno, a, b)
        pts, tool = list(self._pts), self.tool
        if dist(pts[-1], b) * self.zoom > 0.5:
            pts.append(b)
        self._reset()
        if tool == "Eraser":
            try:
                changed = ms.erase(self.doc, pno, pts, ERASER_PX / self.zoom)
            except ERRORS as e:
                self.status.emit(f"Cannot erase: {e}")
                return self.reload()
            if changed:
                self._done([pno])
            return
        if len(pts) < 2:
            return                                       # a click draws nothing
        color = self.color if self.color != (1.0, 0.0, 0.0) else (1, 0.9, 0)
        self._place(pno, lambda: self.doc.add_highlighter(pno, pts, color, HIGHLIGHT_WIDTH))

    # ---------- the Cloud+ text box ----------
    def _box_rect(self, a, b):
        pno = self._outline[0]
        page = self.doc.doc[pno].rect
        r = fitz.Rect(a, b).normalize()
        if r.width < 30 or r.height < 14:                # a click: a box of the usual size
            x, y = max(0, min(b[0], page.x1 - 150)), max(0, min(b[1], page.y1 - 40))
            r = fitz.Rect(x, y, x + 150, y + 40)
        return r & page

    def _press_box(self, pno, pt):
        if pno == self._outline[0] and not self.text_editor:
            self._start = pt

    def _preview_box(self, rect=None):
        pno, pts = self._outline
        self._clear_overlay()
        path = self._cloud_path([self._to_scene(pno, p) for p in pts])
        if rect is not None:
            path.addRect(self._srect(pno, rect))
        self._add_preview(path)

    def _release_box(self, sp):
        pno = self._outline[0]
        rect = self._box_rect(self._start, self._to_pdf(pno, sp))
        self._start = None
        self._preview_box(rect)
        self._open_editor({"kind": "cloudplus", "page": pno, "pts": self._outline[1], "rect": rect},
                          rect, "", 11, multiline=True)

    def _type_dimension(self, pno, a, b):
        mx, my = self._to_pdf(pno, (self._to_scene(pno, a) + self._to_scene(pno, b)) / 2)
        self._open_editor({"kind": "dimension", "page": pno, "pts": (a, b)},
                          fitz.Rect(mx, my, mx, my), "", 10)

    # ---------- format painter ----------
    def paint_from(self, m):
        """Pick up the appearance of `m`; the next clicks apply it."""
        m = ms.whole(m)
        self.select(m)
        self._painter = (m.page_no, m.xref)
        self.status.emit("Click each markup to give it this format. Esc ends.")

    def _paint_click(self, pno, pt):
        hit = self.doc.markup_at(pno, pt, tol=4 / self.zoom)
        if hit is None:
            return
        source = self._painter and self._markup(*self._painter)
        if source is None:
            return self.paint_from(hit)
        hit = ms.whole(hit)
        if hit.xref == source.xref and hit.page_no == source.page_no:
            return
        generation = self.doc.generation
        self.selection = ()                              # painting can redraw what the handles show
        try:
            ms.paint_format(source, [hit])
        except ERRORS as e:
            self.status.emit(f"Cannot paint that markup: {e}")
            if self.doc.generation != generation:
                kept = self._painter
                self.reload()
                self._painter = kept
            return self.invalidate([pno])
        self.selection_changed.emit()
        self._done([pno])

    # ---------- preview ----------
    def _add_preview(self, path, pen=None):
        it = self.scene().addPath(path, pen or QtGui.QPen(QtGui.QColor(0, 120, 255), 1.5, Qt.DashLine))
        it.setZValue(10)
        self._overlay.append(it)

    def _cloud_path(self, sp):
        """The scalloped outline through scene points (a plain line until there are three)."""
        path = QtGui.QPainterPath(sp[0])
        if len(sp) < 3:
            for p in sp[1:]:
                path.lineTo(p)
            return path
        start, curves = ms._scallops([(p.x(), p.y()) for p in sp], 14 * self.zoom)
        path = QtGui.QPainterPath(QtCore.QPointF(*start))
        for a, b, c in curves:
            path.cubicTo(*a, *b, *c)
        return path

    def _shape_preview(self, sp):
        """Draw the preview of a shape tool through scene points `sp`. False if the tool has no special look."""
        t = self.tool
        if t in ("PolyCloud", "CloudPlus"):
            self._add_preview(self._cloud_path(sp))
        elif t == "Polygon":
            path = QtGui.QPainterPath()
            path.addPolygon(QtGui.QPolygonF(sp + sp[:1]))
            self._add_preview(path)
        elif t == "Arc" and len(sp) == 3:                # start, end, and the point under the pointer
            a, b, c = ((p.x(), p.y()) for p in sp)
            curves = ms._arc(a, c, b)
            path = QtGui.QPainterPath(sp[0])
            if curves:
                for one, two, end in curves:
                    path.cubicTo(*one, *two, *end)
            else:
                path.lineTo(sp[2])
                path.lineTo(sp[1])
            self._add_preview(path)
        elif t in STROKE_TOOLS:
            path = QtGui.QPainterPath(sp[0])
            for p in sp[1:] or sp:
                path.lineTo(p)
            if t == "Eraser":
                color, width = QtGui.QColor(120, 120, 130, 90), 2 * ERASER_PX
            else:
                rgb = self.color if self.color != (1.0, 0.0, 0.0) else (1, 0.9, 0)
                color, width = QtGui.QColor.fromRgbF(*rgb, 0.45), HIGHLIGHT_WIDTH * self.zoom
            self._add_preview(path, QtGui.QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        else:
            return False
        return True

    # ---------- text in place ----------
    def edit_text(self, m) -> bool:
        """Open the in-place editor on a text box, callout, Cloud+ or dimension. False if `m` is none of these."""
        m = ms.whole(m)
        try:
            fmt = ms.text_format(m)
        except ERRORS as e:
            if m.kind != "FreeText":
                return False
            self.status.emit(str(e))
            return True
        if ms.is_locked(m):
            self.status.emit("This markup is locked. Unlock it first.")
            return True
        box = ms.cloud_part(m, "cloudbox")
        rect, multiline, state = turn.box(box or m), True, None     # a turned text box is typed in upright
        if m.kind != "Line":
            state = markup_rich.state(m)
        else:
            a, b = m.points()[0], m.points()[-1]
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            rect, multiline = fitz.Rect(mx, my, mx, my), False
        self._open_editor({"kind": "edit", "page": m.page_no, "xref": m.xref, "rect": rect},
                          rect, m.comment, fmt["size"], multiline=multiline, state=state)
        return True

    def new_text(self, pno, rect, tool):
        """Type the words of a new text box or callout where it goes. Nothing is written until then."""
        size = 11 if tool == "Callout" else 12
        self._pg = None
        self._open_editor({"kind": "new", "tool": tool, "page": pno}, rect, "", size, multiline=True,
                          state=self._new_state(size))

    def _new_state(self, size):
        return {"text": "", "r": [], "l": [], "sp": markup_rich.SPACING, "va": 0, "m": markup_rich.MARGIN,
                "base": {"f": "helvetica", "b": False, "i": False, "u": False, "s": False, "z": size,
                         "c": list(self.color), "q": 0}}

    def _open_editor(self, job, rect, text, size, *, multiline=False, state=None):
        if state is not None:
            ed = markup_text_ui.editor(self.viewport(), state)
            ed.setToolTip("Ctrl+Enter or click elsewhere to finish. Esc cancels.")
        elif multiline:
            ed = W.QPlainTextEdit(self.viewport())
            ed.setPlainText(text)
            ed.setTabChangesFocus(True)
            ed.value = ed.toPlainText
            ed.setToolTip("Ctrl+Enter or click elsewhere to finish. Esc cancels.")
        else:
            ed = W.QLineEdit(self.viewport())
            ed.setText(text)
            ed.setAlignment(Qt.AlignCenter)
            ed.value = ed.text
            ed.setToolTip("Enter to finish. Esc cancels.")
        ed.setObjectName("markupText")
        if multiline:
            spell_ui.attach(ed)
        if state is None:
            ed.setStyleSheet(_STYLE)
        ed.selectAll()
        job.update(generation=self.doc.generation, rect=rect, size=size, multiline=multiline)
        self.text_editor, self._text_job = ed, job
        bar = markup_text_ui.FormatBar(self.viewport(), ed) if state is not None else None
        self._place_editor()
        ed.signals = EditorSignals(ed, multiline)
        ed.signals.commit.connect(lambda: self._editor_done(ed))
        ed.signals.cancel.connect(self._editor_cancelled)
        if bar:
            ed.signals.holds = bar.holds
            for widget in (bar.size, bar.font_box, bar.align, bar.spacing, bar.valign, bar.margin):
                widget.installEventFilter(ed.signals)
            bar.show()
        ed.show()
        ed.setFocus()

    def _place_editor(self):
        ed, job = self.text_editor, self._text_job
        if ed is None or job["page"] >= len(self._rects):
            return
        scale = self.zoom * self.transform().m11()
        font = ed.font()
        font.setPixelSize(max(int(job["size"] * scale), 9))
        bar = getattr(ed, "bar", None)
        if bar is None:
            ed.setFont(font)
        elif ed.scale != scale or not ed.styleSheet():
            ed.set_scale(scale)
        box = self.mapFromScene(self._srect(job["page"], job["rect"])).boundingRect()
        if job["multiline"]:
            box.setSize(box.size().expandedTo(QtCore.QSize(120, 2 * font.pixelSize() + 12)))
        else:
            w, h = max(int(110 * scale), 90), font.pixelSize() + 10
            box = QtCore.QRect(box.center().x() - w // 2, box.center().y() - h // 2, w, h)
        ed.setGeometry(box)
        if bar is not None:                              # above the text, else below, and always in view
            room, size = self.viewport().size(), bar.sizeHint()
            y = box.top() - size.height() - 4
            if y < 0:
                y = min(box.bottom() + 4, max(room.height() - size.height(), 0))
            bar.setGeometry(max(min(box.left(), room.width() - size.width()), 0), y, size.width(), size.height())

    def _take_editor(self):
        ed, job = self.text_editor, self._text_job
        if ed is None:
            return None, None
        bar = getattr(ed, "bar", None)
        focused = ed.hasFocus() or bool(bar and bar.holds(W.QApplication.focusWidget()))
        if bar:
            bar.size.interpretText()
            bar.margin.interpretText()
        self.text_editor = self._text_job = None
        text = ed.value()
        job["editor"] = ed
        ed.hide()
        ed.deleteLater()
        if bar:
            bar.hide()
            bar.deleteLater()
        if focused:
            self.setFocus()
        return job, text

    def cancel_text(self):
        """Drop the text being typed."""
        self._take_editor()

    def _editor_cancelled(self):
        job, _ = self._take_editor()
        if job:
            self._reset()

    def _editor_done(self, ed):
        if ed is self.text_editor:       # hiding an editor that was already dealt with also moves the focus
            self.commit_text()

    def commit_text(self, *, keep_tool=False) -> bool:
        """Write the text being typed. `keep_tool`: the caller is changing tool or tab itself."""
        job, text = self._take_editor()
        if job is None:
            return True
        self._outline, self._pts, self._pg = None, [], None
        self._clear_overlay()
        pno, d = job["page"], self.doc
        ed = job["editor"]
        rich = ed if getattr(ed, "bar", None) is not None else None
        if job["kind"] != "dimension" and not text.strip():
            self.status.emit("The text cannot be empty." if job["kind"] == "edit" else
                             "No text box was added: it needs some text." if job["kind"] == "new" else
                             "No Cloud+ was added: it needs some text.")
            self._draw_selection()
            return True
        if pno >= d.page_count or (job["kind"] == "edit" and job["generation"] != d.generation):
            return True                  # the document changed under the editor: there is nothing to write to
        if job["kind"] == "edit":
            m = self._markup(pno, job["xref"])
            if m is None or (not rich.changed() if rich else text == m.comment):       # nothing to write: no undo step
                self._draw_selection()
                return True
        generation = d.generation
        try:
            with undo_step(d):
                if job["kind"] == "edit":
                    if rich:
                        markup_text_ui.commit(m, rich)
                    else:
                        ms.set_text(m, text)
                else:
                    with self._making(pno):
                        new = self._make_text(pno, job, text)
                    if rich and rich.changed_format():          # after the look of an armed tool: this wins
                        markup_text_ui.commit(self._markup(pno, new), rich)
        except ERRORS as e:
            self.status.emit(f"Cannot write that text: {e}")
            if d.generation != generation:
                self.reload()
            return True
        self.invalidate([pno])
        self.changed.emit()
        if job["kind"] != "edit" and not keep_tool and self.tool not in ("Select", "Pan"):
            self.tool_done.emit()
        return True

    def _make_text(self, pno, job, text):
        """The markup a finished editor stands for. Returns the xref that holds the words."""
        d = self.doc
        if job["kind"] == "dimension":
            a = d.add_dimension(pno, *job["pts"], text, self.color, self.width)
            self._faded(a)
        elif job["kind"] == "cloudplus":
            a = d.add_cloud_plus(pno, job["pts"], text, job["rect"], self.color, self.width)
            if self.opacity < 1:
                self._markup(pno, a.xref).set_opacity(self.opacity)
        elif job["tool"] == "Callout":
            r = job["rect"]
            a = d.add_callout(pno, r, text, (r.x0 - 30, r.y1 + 40), self.color)
        else:
            a = d.add_text(pno, job["rect"], text, self.color)
        return a.xref
