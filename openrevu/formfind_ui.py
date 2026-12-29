"""Forms > Find fields automatically: the proposals on a picture of the page, each with a tick."""
from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import formfind
from .page_tools_ui import _Dialog

Qt = QtCore.Qt
KINDS = {"text": "Text", "checkbox": "Checkbox", "signature": "Signature"}


class FindFieldsDialog(_Dialog):
    def __init__(self, parent, doc, pno, found):
        super().__init__(parent)
        self.setWindowTitle("Find form fields")
        self.doc, self.pno, self.found = doc, pno, found
        layout = W.QVBoxLayout(self)
        layout.addWidget(W.QLabel(f"{len(found)} possible field(s) on page {pno + 1}. Untick those you do not want."))
        row = W.QHBoxLayout()
        self.list = W.QListWidget()
        for i, p in enumerate(found):
            item = W.QListWidgetItem(f"{i + 1}.  {KINDS[p.kind]}: {p.label or p.name}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self.list.addItem(item)
        self.list.setMinimumWidth(min(self.list.sizeHintForColumn(0) + 40, 380))
        rect = doc.doc[pno].rect
        self.scale = min(560 / rect.width, 640 / rect.height)
        pix = doc.render(pno, self.scale)
        image = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
        self.page = QtGui.QPixmap.fromImage(image.copy())
        self.preview = W.QLabel()
        row.addWidget(self.list, 1)
        row.addWidget(self.preview)
        layout.addLayout(row)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        buttons.button(W.QDialogButtonBox.Ok).setText("Create fields")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.list.itemChanged.connect(lambda _: self.draw())
        self.list.currentRowChanged.connect(lambda _: self.draw())
        self.draw()

    def chosen(self):
        return [p for i, p in enumerate(self.found) if self.list.item(i).checkState() == Qt.Checked]

    def draw(self):
        pix = QtGui.QPixmap(self.page)
        painter = QtGui.QPainter(pix)
        for i, p in enumerate(self.found):
            on = self.list.item(i).checkState() == Qt.Checked
            here = i == self.list.currentRow()
            colour = QtGui.QColor("#e8710a" if here else "#1a73e8" if on else "#8a8a8a")
            painter.setPen(QtGui.QPen(colour, 2 if here else 1, Qt.SolidLine if on else Qt.DashLine))
            box = QtCore.QRectF(p.rect[0] * self.scale, p.rect[1] * self.scale,
                                (p.rect[2] - p.rect[0]) * self.scale, (p.rect[3] - p.rect[1]) * self.scale)
            colour.setAlpha(45 if on else 0)
            painter.fillRect(box, colour)
            painter.drawRect(box)
            colour.setAlpha(255)
            painter.setPen(colour)
            painter.drawText(box.adjusted(1, 0, 60, 6), Qt.AlignLeft | Qt.AlignTop, str(i + 1))
        painter.end()
        self.preview.setPixmap(pix)


def find_fields(win):
    if not win._need_doc():
        return
    pno = win.cv.current_page()
    try:
        found = formfind.find(win.doc, pno)
    except (ValueError, RuntimeError) as e:
        return win.statusBar().showMessage(str(e))
    if not found:
        return win.statusBar().showMessage("No places for fields were found on this page.")
    dialog = FindFieldsDialog(win, win.doc, pno, found)
    if dialog.exec_() != W.QDialog.Accepted or not dialog.chosen():
        return
    chosen = dialog.chosen()
    if win._run(formfind.create, win.doc, pno, chosen, structural=True):
        win.statusBar().showMessage(f"Created {len(chosen)} form field(s). Undo removes them.")
