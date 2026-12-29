"""The Count tool in the window: symbol, size and colour, removing a mark by clicking it, and resuming a count."""
from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import counting
from .icons import tool_icon

Qt = QtCore.Qt


class CountTool:
    """Mixed into Canvas."""
    count_symbol, count_size, count_color = "circle", None, counting.COLOR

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
                style = mark_style(self)
                if look:
                    style.update(symbol=look.get("symbol", "circle"), size=look.get("size"))
                with self._making(pno):
                    d.add_count(pno, point, group=group, **style)
        except (ValueError, RuntimeError) as e:
            return self.status.emit(str(e))
        self._done([pno])
        self.status.emit(f"{group}: {counting.total(d, group)}" + (" (one removed)" if mark else ""))


def mark_style(cv) -> dict:
    return dict(color=cv.count_color, symbol=cv.count_symbol, size=cv.count_size)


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
    for name in counting.SYMBOLS:
        window.w_symbol.addItem(symbol_icon(name), name.capitalize(), name)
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
    window.w_symbol.currentIndexChanged.connect(
        lambda i: window._each_canvas("count_symbol", window.w_symbol.itemData(i)))
    window.w_count_size.valueChanged.connect(
        lambda v: window._each_canvas("count_size", max(v, counting.MIN_SIZE) if v else None))
    window.w_count_colour.clicked.connect(lambda: _pick(window))
    return [bar.addWidget(w) for w in (window.w_symbol, window.w_count_size, window.w_count_colour)]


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
    cv.count_symbol, cv.count_color = window.w_symbol.currentData(), window._count_color
    cv.count_size = max(size, counting.MIN_SIZE) if size else None


def resume(window, markup):
    """Carry on the count that `markup` belongs to: its group, symbol, size and colour."""
    spec = counting.spec(markup)
    group = markup.subject
    window.w_group.setText(group)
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
