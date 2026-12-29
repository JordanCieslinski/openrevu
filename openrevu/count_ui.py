"""The Count tool in the window: symbol, size and colour, removing a mark by clicking it, and resuming a count."""
from __future__ import annotations

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import count_art, counting, stamp_ui
from .icons import tool_icon

Qt = QtCore.Qt


class CountTool:
    """Mixed into Canvas."""
    count_symbol, count_size, count_color = "circle", None, counting.COLOR
    count_stamp, count_art = None, None       # a library stamp's name, and the drawing made of it

    def _count_click(self, pno, raw, point):
        """A click on a count mark removes it; anywhere else adds one at the (snapped) point."""
        d = self.doc
        mark = counting.mark_at(d, pno, raw)
        look = self.look if (self.look or {}).get("measurement") == "count" else {}
        group = mark.subject if mark else look.get("subject") or self.count_group or "Count"
        try:
            if mark:
                d.delete(mark)
                if self.selection:
                    self.selection = ()
                    self.selection_changed.emit()
            else:
                if look:
                    style = dict(color=self.count_color, symbol=look.get("symbol", "circle"), size=look.get("size"),
                                 art=look.get("art"))
                else:
                    style = mark_style(self, pno)
                with self._making(pno):
                    d.add_count(pno, point, group=group, **style)
        except (ValueError, RuntimeError) as e:
            return self.status.emit(str(e))
        self._done([pno])
        self.status.emit(f"{group}: {counting.total(d, group)}" + (" (one removed)" if mark else ""))


def mark_style(cv, pno=0) -> dict:
    """What add_count takes. The library stamp is drawn once, when first needed, so its date stays the same."""
    style = dict(color=cv.count_color, symbol=cv.count_symbol, size=cv.count_size)
    if cv.count_symbol == counting.STAMP:
        if cv.count_art is None:
            if cv.count_stamp not in cv.stamp_library.names():
                raise ValueError("that stamp is no longer in the library; choose another count symbol")
            cv.count_art = count_art.from_library(cv.stamp_library, cv.count_stamp, cv.doc, pno)
        style["art"] = cv.count_art
    return style


def symbol_icon(symbol, color=counting.COLOR, px=16) -> QtGui.QIcon:
    pm = QtGui.QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    c = QtGui.QColor.fromRgbF(*color)
    p.setPen(QtGui.QPen(c, 1.5))
    p.setBrush(c)
    h = px / 2 - 2
    centre = QtCore.QPointF(px / 2, px / 2)
    if symbol in counting.SHAPES:
        p.drawPolygon(QtGui.QPolygonF([centre + QtCore.QPointF(x * h, y * h) for x, y in counting.SHAPES[symbol]]))
    else:
        if symbol == "number":
            p.setBrush(Qt.white)
        p.drawEllipse(centre, h, h)
        if symbol == "number":
            font = p.font()
            font.setPixelSize(px - 7)
            p.setFont(font)
            p.drawText(QtCore.QRectF(0, 0, px, px), Qt.AlignCenter, "1")
    p.end()
    return QtGui.QIcon(pm)


def build_toolbar(window, bar) -> list:
    """The symbol, size and colour controls of the Count tool; returns the toolbar actions that show them."""
    window.w_symbol = W.QComboBox()
    window.w_symbol.setIconSize(QtCore.QSize(32, 16))
    window.w_symbol.setMaxVisibleItems(24)
    window.w_symbol.setSizeAdjustPolicy(W.QComboBox.AdjustToContents)
    fill_symbols(window)
    window.w_symbol.setToolTip("Count symbol")
    window.w_symbol.setAccessibleName("Count symbol")
    window.w_count_size = W.QSpinBox(minimum=0, maximum=counting.MAX_SIZE, value=0, suffix=" pt")
    window.w_count_size.setSpecialValueText("Size: auto")
    window.w_count_size.setToolTip("Size of a count mark")
    window.w_count_colour = W.QToolButton()
    window.w_count_colour.setToolTip("Count colour")
    window.w_count_colour.setAccessibleName("Count colour")
    window._count_color = counting.COLOR
    _swatch(window)
    window.w_symbol.currentIndexChanged.connect(lambda _i: _chosen(window))
    window.w_count_size.valueChanged.connect(
        lambda v: window._each_canvas("count_size", max(v, counting.MIN_SIZE) if v else None))
    window.w_count_colour.clicked.connect(lambda: _pick(window))
    return [bar.addWidget(w) for w in (window.w_symbol, window.w_count_size, window.w_count_colour)]


def _square(icon_pixmap) -> QtGui.QIcon:
    """An icon in the box the list draws stamps in."""
    pm = QtGui.QPixmap(32, 16)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
    scaled = icon_pixmap.scaled(32, 16, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    p.drawPixmap((32 - scaled.width()) // 2, (16 - scaled.height()) // 2, scaled)
    p.end()
    icon = QtGui.QIcon(pm)
    icon.addPixmap(pm, QtGui.QIcon.Selected)
    return icon


def fill_symbols(window):
    """The built-in symbols, the library's stamps, and the drawing of a resumed count. Keeps the choice."""
    box = window.w_symbol
    chosen = box.currentData()
    box.blockSignals(True)
    box.clear()
    for name in counting.SYMBOLS:
        box.addItem(_square(symbol_icon(name).pixmap(16, 16)), name.capitalize(), name)
    names = window.stamp_library.names()
    if names:
        box.insertSeparator(box.count())
        for name in names:
            box.addItem(_square(window._stamp_icon(name).pixmap(104, 40)), name, f"stamp:{name}")
    drawn = getattr(window, "_count_drawn", None)
    if drawn:
        label, data = drawn
        with count_art._open(data) as art, fitz.open() as sheet:
            page = sheet.new_page(width=art[0].rect.width, height=art[0].rect.height)
            page.show_pdf_page(page.rect, art, 0)
            zoom = 40 / max(page.rect.width, page.rect.height)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True)
        box.insertSeparator(box.count())
        box.addItem(_square(stamp_ui._pixmap(pix, 48, 48)), label, "drawn")
    i = box.findData(chosen) if chosen else 0
    box.setCurrentIndex(max(i, 0))
    box.blockSignals(False)
    if chosen and i < 0:
        _chosen(window)


def _chosen(window):
    data = window.w_symbol.currentData() or "circle"
    stamp = art = None
    if data.startswith("stamp:"):
        data, stamp = counting.STAMP, data[6:]
    elif data == "drawn":
        data, art = counting.STAMP, window._count_drawn[1]
    for name, value in (("count_symbol", data), ("count_stamp", stamp), ("count_art", art)):
        window._each_canvas(name, value)


def _swatch(window):
    pm = QtGui.QPixmap(16, 16)
    pm.fill(QtGui.QColor.fromRgbF(*window._count_color))
    window.w_count_colour.setIcon(QtGui.QIcon(pm))


def set_colour(window, color):
    window._count_color = tuple(color)
    _swatch(window)
    window._each_canvas("count_color", window._count_color)


def _pick(window):
    c = W.QColorDialog.getColor(QtGui.QColor.fromRgbF(*window._count_color), window, "Count colour")
    if c.isValid():
        set_colour(window, c.getRgbF()[:3])


def apply_to(window, cv):
    """A new view takes the toolbar's count settings."""
    size = window.w_count_size.value()
    data = window.w_symbol.currentData()
    cv.count_symbol, cv.count_color = data, window._count_color
    cv.count_stamp = cv.count_art = None
    if data.startswith("stamp:"):
        cv.count_symbol, cv.count_stamp = counting.STAMP, data[6:]
    elif data == "drawn":
        cv.count_symbol, cv.count_art = counting.STAMP, window._count_drawn[1]
    cv.count_size = max(size, counting.MIN_SIZE) if size else None


def resume(window, markup):
    """Carry on the count that `markup` belongs to: its group, symbol, size and colour."""
    spec = counting.spec(markup)
    group = markup.subject
    window.w_group.setText(group)
    if spec["symbol"] == counting.STAMP:
        try:                                     # the drawing comes from the mark: the library may not have it
            window._count_drawn = (f"Stamp of {group}", count_art.of(markup))
        except ValueError as e:
            return window.statusBar().showMessage(str(e))
        window.w_symbol.setCurrentIndex(0)
        fill_symbols(window)
        window.w_symbol.setCurrentIndex(window.w_symbol.findData("drawn"))
        _chosen(window)
    else:
        window.w_symbol.setCurrentIndex(window.w_symbol.findData(spec["symbol"]))
    size = round(spec["size"])
    window.w_count_size.setValue(size)
    colors = markup.annot.colors
    if colors.get("stroke"):
        set_colour(window, colors["stroke"])
    window.set_tool("Count")
    window.statusBar().showMessage(f"Count resumed. {group}: {counting.total(markup.d, group)} so far.")


def context_actions(window, menu, markup):
    r = markup.measurement()
    if r and r[0] == "count":
        menu.addAction(tool_icon("Count"), "Resume count").triggered.connect(lambda: resume(window, markup))
