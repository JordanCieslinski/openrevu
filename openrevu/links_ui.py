"""Following, showing and editing hyperlinks: the canvas part and the target dialog.

With the Link tool the links of the page are outlined. Click one to pick it, drag it to move it, drag its corner to
resize it, press Delete to remove it, double-click to change where it goes."""
from __future__ import annotations

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import links

BLUE = QtGui.QColor(0, 120, 255)


class ConfirmOpen(W.QDialog):
    """Shows the whole address before anything outside this document is opened."""

    def __init__(self, parent, title, question, what):
        super().__init__(parent)
        self.setWindowTitle(title)
        box = W.QVBoxLayout(self)
        label = W.QLabel(question, wordWrap=True)
        label.setTextFormat(QtCore.Qt.PlainText)
        box.addWidget(label)
        text = W.QPlainTextEdit(what, readOnly=True)
        text.setWordWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        text.setFixedHeight(90)
        box.addWidget(text)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Open | W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(W.QDialogButtonBox.Cancel).setDefault(True)
        box.addWidget(buttons)
        self.setMinimumWidth(460)


def confirm_open(parent, title, question, what) -> bool:
    return ConfirmOpen(parent, title, question, what).exec_() == W.QDialog.Accepted


def view_target(cv) -> dict:
    """The page, place and zoom on screen now, as a target."""
    cv._settle_wheel_zoom()
    pno = cv.current_page()
    pt = cv._to_pdf(pno, cv.mapToScene(QtCore.QPoint(0, 0)))
    page = cv.doc.doc[pno].rect
    return {"kind": "page", "page": pno, "x": max(0.0, min(page.width, pt[0])),
            "y": max(0.0, min(page.height, pt[1])), "zoom": round(cv.zoom * 72 / 96, 4)}


def show_target(cv, target):
    """Go to a page target in this view."""
    pno = target["page"]
    cv.goto_page(pno)
    if target.get("x") is None:
        return
    if target.get("zoom"):
        cv.set_zoom(target["zoom"] * 96 / 72)
    cv._put_under(QtCore.QPoint(0, 0), (pno, (target["x"], target["y"])))
    cv._cur_page = pno
    cv.render_visible()
    cv.page_changed.emit(pno)


def follow(cv, target):
    """Go where a link or bookmark points. Nothing but a page of this document opens without a question,
    and a file or a program is never run."""
    kind = target["kind"]
    if kind == "page" and 0 <= target["page"] < cv.doc.page_count:
        show_target(cv, target)
        cv.status.emit(f"Went to page {target['page'] + 1}.")
    elif kind == "uri":
        try:
            address = links.safe_address(target["uri"])
        except ValueError:
            return cv.status.emit(f"Did not open the link {target['uri']!r}: only page, web, e-mail and PDF links "
                                  "are followed.")
        if confirm_open(cv.window(), "Open address", "Open this address in another program?", address):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(address))
            cv.status.emit(f"Opened {address}")
    elif kind == "file":
        try:
            path = links.resolve_file(target["path"], cv.doc.path)
        except ValueError as e:
            return cv.status.emit(f"Did not open the link: {e}.")
        if confirm_open(cv.window(), "Open PDF", "Open this PDF file?", path):
            cv.file_requested.emit(path, target.get("page", 0))
    else:
        what = target.get("what", "that target")
        cv.status.emit(f"Did not open the link ({what}): only page, web, e-mail and PDF links are followed.")


class TargetDialog(W.QDialog):
    """Where a link or a bookmark goes."""

    def __init__(self, parent, cv, target=None, title="Link target"):
        super().__init__(parent)
        self.cv = cv
        self.setWindowTitle(title)
        grid = W.QGridLayout(self)
        count = cv.doc.page_count
        self.r_page = W.QRadioButton("Page")
        self.r_view = W.QRadioButton("The view on screen now")
        self.r_web = W.QRadioButton("Web or e-mail address")
        self.r_file = W.QRadioButton("Another PDF file")
        self.page = W.QSpinBox(minimum=1, maximum=count, value=cv.current_page() + 1)
        self.address = W.QLineEdit(placeholderText="https://…")
        self.path = W.QLineEdit()
        self.file_page = W.QSpinBox(minimum=1, maximum=100000, prefix="page ")
        browse = W.QPushButton("Browse…", autoDefault=False)
        browse.clicked.connect(self._browse)
        grid.addWidget(self.r_page, 0, 0)
        grid.addWidget(self.page, 0, 1)
        grid.addWidget(self.r_view, 1, 0, 1, 3)
        grid.addWidget(self.r_web, 2, 0)
        grid.addWidget(self.address, 2, 1, 1, 2)
        grid.addWidget(self.r_file, 3, 0)
        grid.addWidget(self.path, 3, 1)
        grid.addWidget(browse, 3, 2)
        grid.addWidget(self.file_page, 4, 1)
        self.keep = None
        kind = target and target["kind"]
        if kind == "page" and target["page"] < count:
            self.page.setValue(target["page"] + 1)
            self.keep = target                      # an unchanged page keeps its saved view
        elif kind == "uri":
            self.address.setText(target["uri"])
        elif kind == "file":
            self.path.setText(target["path"])
            self.file_page.setValue(target.get("page", 0) + 1)
        {"uri": self.r_web, "file": self.r_file}.get(kind, self.r_page).setChecked(True)
        for field, radio in ((self.page, self.r_page), (self.address, self.r_web), (self.path, self.r_file)):
            signal = field.valueChanged if isinstance(field, W.QSpinBox) else field.textEdited
            signal.connect(lambda *_, r=radio: r.setChecked(True))
        self.error = W.QLabel(wordWrap=True)
        grid.addWidget(self.error, 5, 0, 1, 3)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        grid.addWidget(buttons, 6, 0, 1, 3)
        self.setMinimumWidth(520)

    def _browse(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Choose a PDF", "", "PDF files (*.pdf)")
        if path:
            self.path.setText(path)
            self.r_file.setChecked(True)

    def target(self) -> dict:
        if self.r_view.isChecked():
            return view_target(self.cv)
        if self.r_web.isChecked():
            return {"kind": "uri", "uri": links.safe_address(self.address.text())}
        if self.r_file.isChecked():
            path = self.path.text().strip()
            full = links.resolve_file(path, self.cv.doc.path)
            import os
            if os.path.isabs(path):
                path = links.file_spec(full, self.cv.doc.path)
            return {"kind": "file", "path": path, "page": self.file_page.value() - 1}
        pno = self.page.value() - 1
        if self.keep and self.keep["page"] == pno:
            return self.keep
        return {"kind": "page", "page": pno, "x": None, "y": None, "zoom": 0.0}

    def accept(self):
        try:
            self.value = self.target()
        except ValueError as e:
            return self.error.setText(str(e)[0].upper() + str(e)[1:] + ".")
        super().accept()


def ask_target(parent, cv, target=None, title="Link target"):
    dialog = TargetDialog(parent, cv, target, title)
    return dialog.value if dialog.exec_() == W.QDialog.Accepted else None


class LinkTool:
    """Mixed into Canvas."""
    _link = None            # (generation, page, xref) of the picked link

    def picked_link(self):
        """(page, xref, visual rect) of the picked link, or None."""
        if self.tool != "Link" or self._link is None or self._link[0] != self.doc.generation:
            return None
        _, pno, xref = self._link
        if pno >= self.doc.page_count:
            return None
        return next(((pno, x, r) for x, r in links.rects(self.doc, pno) if x == xref), None)

    def _press_link(self, pno, pt, sp) -> bool:
        picked = self.picked_link()
        if picked and picked[0] == pno and self._link_corner(picked).contains(sp):
            self._mode, self._start, self._pg = "link-size", pt, pno
            return True
        xref = links.hit(self.doc, pno, pt)
        self._link = None if xref is None else (self.doc.generation, pno, xref)
        self.viewport().update()
        if xref is None:
            return False                      # empty paper: drag out a new link
        self._mode, self._start, self._pg = "link-move", pt, pno
        self.status.emit("Link: " + links.describe(links.read_target(self.doc.doc, xref)))
        return True

    def _link_corner(self, picked):
        c = self._srect(picked[0], picked[2]).bottomRight()
        return QtCore.QRectF(c.x() - 8, c.y() - 8, 16, 16)

    def _link_box(self, sp):
        pno, _, r = self.picked_link()
        x, y = self._to_pdf(pno, sp)
        dx, dy = x - self._start[0], y - self._start[1]
        if self._mode == "link-size":
            return fitz.Rect(r.x0, r.y0, max(r.x1 + dx, r.x0 + 6), max(r.y1 + dy, r.y0 + 6))
        return r + (dx, dy, dx, dy)

    def _preview_link(self, sp):
        if not self.picked_link():
            return
        self._clear_overlay()
        item = self.scene().addRect(self._srect(self._pg, self._link_box(sp)), QtGui.QPen(BLUE, 1.5))
        item.setZValue(10)
        self._overlay.append(item)

    def _release_link(self, sp):
        x, y = self._to_pdf(self._pg, sp)
        moved = (abs(x - self._start[0]) + abs(y - self._start[1])) * self.zoom > 3
        picked = self.picked_link()
        box = self._link_box(sp) if picked and moved else None
        self._reset()
        if box is not None:
            self._link_edit(lambda: links.update(self.doc, picked[0], picked[1], rect=box))

    def _link_edit(self, change):
        try:
            change()
        except (ValueError, RuntimeError) as e:
            self.status.emit(f"Cannot change the link: {e}.")
            return False
        self.invalidate([])
        self.changed.emit()
        return True

    def delete_link(self):
        picked = self.picked_link()
        if picked and self._link_edit(lambda: links.remove(self.doc, picked[0], picked[1])):
            self._link = None
            self.status.emit("Link deleted.")

    def edit_link(self, pno=None, xref=None):
        if xref is None:
            picked = self.picked_link()
            if not picked:
                return
            pno, xref = picked[:2]
        target = ask_target(self.window(), self, links.read_target(self.doc.doc, xref))
        if target and self._link_edit(lambda: links.update(self.doc, pno, xref, target=target)):
            self.status.emit("Link now goes to: " + links.describe(target))

    def _follow_link(self, pno, pt):
        """A click with Select or Pan: go where the link under the point points."""
        try:
            xref = links.hit(self.doc, pno, pt)
            if xref is None:
                return
            target = links.read_target(self.doc.doc, xref)
        except (ValueError, RuntimeError, IndexError):
            return
        follow(self, target)

    def add_link_actions(self, menu, pno, pt):
        xref = links.hit(self.doc, pno, pt)
        if xref is None:
            return

        def delete():
            if self._link_edit(lambda: links.remove(self.doc, pno, xref)):
                self.status.emit("Link deleted.")

        menu.addAction("Edit link…", lambda: self.edit_link(pno, xref))
        menu.addAction("Delete link", delete)
        menu.addSeparator()

    def _paint_links(self, painter, rect):
        if self.tool != "Link":
            return
        picked = self.picked_link()
        painter.save()
        for pno, page in enumerate(self._rects):
            if not page.intersects(rect):
                continue
            try:
                found = links.rects(self.doc, pno)
            except (ValueError, RuntimeError, IndexError):
                continue
            for xref, r in found:
                chosen = picked is not None and picked[:2] == (pno, xref)
                pen = QtGui.QPen(BLUE, 2 if chosen else 1, QtCore.Qt.SolidLine if chosen else QtCore.Qt.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(QtGui.QColor(0, 120, 255, 28))
                box = self._srect(pno, r)
                painter.drawRect(box)
                if chosen:
                    painter.setBrush(QtCore.Qt.white)
                    painter.drawRect(QtCore.QRectF(box.right() - 4, box.bottom() - 4, 8, 8))
        painter.restore()
