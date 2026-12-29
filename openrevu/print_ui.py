"""The print dialog, with a live preview. `run_print` is all the window needs."""
from __future__ import annotations

import pymupdf as fitz
from PyQt5 import QtCore, QtGui, QtPrintSupport as P, QtWidgets as W

from . import printing
from .filesafety import same_file

_Qt = QtCore.Qt
PDF = "Save as PDF"
_PDF_PAPER = ("Letter", "Legal", "Tabloid", "A4", "A3", "A2", "A1", "A0", "AnsiC", "AnsiD", "AnsiE",
              "ArchC", "ArchD", "ArchE")
_ERRORS = (ValueError, IndexError, RuntimeError, OSError, KeyError)


class Preview(W.QWidget):
    """One sheet of paper: the page where it will print, and what is cut off faded."""

    def __init__(self):
        super().__init__(minimumSize=QtCore.QSize(360, 380))
        self.sheet, self.image, self.page_size = None, None, None

    def show_sheet(self, sheet, image=None, page_size=None):
        self.sheet, self.image, self.page_size = sheet, image, page_size
        self.update()

    def paintEvent(self, _ev):
        s = self.sheet
        if s is None:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        k = min((self.width() - 16) / s.paper[0], (self.height() - 16) / s.paper[1])
        left, top = (self.width() - s.paper[0] * k) / 2, (self.height() - s.paper[1] * k) / 2

        def box(x0, y0, x1, y1):
            return QtCore.QRectF(left + x0 * k, top + y0 * k, (x1 - x0) * k, (y1 - y0) * k)

        paper = box(0, 0, *s.paper)
        p.fillRect(paper, _Qt.white)                          # paper is white in every theme
        target = box(s.x, s.y, s.x + self.page_size.width * s.zoom, s.y + self.page_size.height * s.zoom)
        source = QtCore.QRectF(self.image.rect())
        p.setClipRect(paper)
        p.setOpacity(0.2)
        p.drawImage(target, self.image, source)
        p.setOpacity(1)
        area = box(*s.area)
        p.setClipRect(area)
        p.drawImage(target, self.image, source)
        p.setClipping(False)
        p.setPen(QtGui.QPen(self.palette().color(QtGui.QPalette.Mid), 1, _Qt.DashLine))
        p.drawRect(area)
        p.setPen(self.palette().color(QtGui.QPalette.Mid))
        p.drawRect(paper)


class PrintDialog(W.QDialog):
    def __init__(self, doc, current=0, selected=(), parent=None, *, only_selected=False):
        super().__init__(parent)
        self.setWindowTitle("Print")
        self.doc, self.current, self.selected = doc, current, sorted(selected)
        self.pdf_path = None
        self.sheets: list = []
        self._index = 0
        self._images: dict = {}
        self.device = P.QPrinter(P.QPrinter.HighResolution)

        def combo(items):
            box = W.QComboBox()
            for text, data in items:
                box.addItem(text, data)
            return box

        self.printer_box = combo([(n, n) for n in P.QPrinterInfo.availablePrinterNames()] + [(PDF, None)])
        default = self.printer_box.findData(P.QPrinterInfo.defaultPrinterName())
        self.printer_box.setCurrentIndex(max(0, default))
        self.copies = W.QSpinBox(minimum=1, maximum=999)
        self.collate = W.QCheckBox("Collate", checked=True)
        self.colour = combo([("Colour", P.QPrinter.Color), ("Grayscale", P.QPrinter.GrayScale)])
        self.duplex = combo([])
        self.paper = combo([])
        self.orientation = combo([("Auto (turn each sheet)", None), ("Portrait", False), ("Landscape", True)])

        self.all = W.QRadioButton("All", checked=True)
        self.this = W.QRadioButton(f"Current page ({current + 1})")
        self.some = W.QRadioButton(f"Selected thumbnails ({len(self.selected)})")
        self.some.setEnabled(bool(self.selected))
        if only_selected and self.selected:
            self.some.setChecked(True)
        self.ranged = W.QRadioButton("Pages")
        self.range_text = W.QLineEdit(placeholderText="1-3, 7, 10-")

        self.size_box = combo([("Fit to paper", "fit"), ("Shrink oversized pages", "shrink"),
                               ("Actual size (100%)", "actual"), ("Custom scale", None)])
        self.percent = W.QSpinBox(minimum=1, maximum=1000, value=100, suffix=" %")
        self.tile = W.QCheckBox("Tile large pages over several sheets")
        self.content = combo([("Document and markups", "markups"), ("Document without markups", "document"),
                              ("Markups and form fields only", "annotations")])

        def row(*widgets):
            layout = W.QHBoxLayout()
            for w in widgets:
                layout.addWidget(w, 1 if isinstance(w, (W.QLineEdit, W.QComboBox)) else 0)
            return layout

        def group(title, rows):
            box = W.QGroupBox(title)
            form = W.QFormLayout(box)
            for label, field in rows:
                form.addRow(field) if label is None else form.addRow(label, field)
            return box

        settings = W.QVBoxLayout()
        if getattr(doc, "hidden", None):
            note = W.QLabel("Markups are hidden on screen only. Hidden markups are still printed.")
            note.setWordWrap(True)
            settings.addWidget(note)
        settings.addWidget(group("Printer", [("Name", self.printer_box), ("Copies", row(self.copies, self.collate)),
                                             ("Colour", self.colour), ("Two-sided", self.duplex),
                                             ("Paper", self.paper), ("Orientation", self.orientation)]))
        settings.addWidget(group("Pages", [(None, self.all), (None, self.this), (None, self.some),
                                           (None, row(self.ranged, self.range_text))]))
        settings.addWidget(group("Size and content", [("Size", row(self.size_box, self.percent)), (None, self.tile),
                                                      ("Print", self.content)]))
        settings.addStretch()

        self.preview = Preview()
        self.back = W.QToolButton(arrowType=_Qt.LeftArrow)
        self.next = W.QToolButton(arrowType=_Qt.RightArrow)
        self.count = W.QLabel(alignment=_Qt.AlignCenter)
        self.note = W.QLabel(wordWrap=True)
        self.note.setMinimumHeight(self.note.fontMetrics().lineSpacing() * 3)
        side = W.QVBoxLayout()
        side.addWidget(self.preview, 1)
        nav = W.QHBoxLayout()
        nav.addStretch()
        for w in (self.back, self.count, self.next):
            nav.addWidget(w)
        nav.addStretch()
        side.addLayout(nav)
        side.addWidget(self.note)

        self.buttons = W.QDialogButtonBox(W.QDialogButtonBox.Cancel)
        self.ok = self.buttons.addButton("Print", W.QDialogButtonBox.AcceptRole)
        self.ok.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        body = W.QHBoxLayout()
        body.addLayout(settings)
        body.addLayout(side, 1)
        layout = W.QVBoxLayout(self)
        layout.addLayout(body)
        layout.addWidget(self.buttons)

        self._timer = QtCore.QTimer(self, singleShot=True, interval=60)
        self._timer.timeout.connect(self.refresh)
        self.printer_box.currentIndexChanged.connect(self._printer_changed)
        for box in (self.colour, self.duplex, self.paper, self.orientation, self.size_box, self.content):
            box.currentIndexChanged.connect(self._changed)
        for button in (self.all, self.this, self.some, self.ranged, self.tile):
            button.toggled.connect(self._changed)
        self.percent.valueChanged.connect(self._changed)
        self.range_text.textEdited.connect(lambda _t: (self.ranged.setChecked(True), self._changed()))
        self.back.clicked.connect(lambda: self._turn(-1))
        self.next.clicked.connect(lambda: self._turn(1))
        self._printer_changed()
        self.refresh()

    # ---------- choices ----------
    def _printer_changed(self):
        name = self.printer_box.currentData()
        if name is None:
            self.device.setOutputFormat(P.QPrinter.PdfFormat)
            sizes = [QtGui.QPageSize(getattr(QtGui.QPageSize, n)) for n in _PDF_PAPER]
            modes, default = [], QtGui.QPageSize(QtGui.QPageSize.Letter)
        else:
            self.device.setOutputFormat(P.QPrinter.NativeFormat)
            self.device.setPrinterName(name)
            info = P.QPrinterInfo.printerInfo(name)
            sizes, modes, default = info.supportedPageSizes(), info.supportedDuplexModes(), info.defaultPageSize()
        for box in (self.paper, self.duplex):
            box.blockSignals(True)
            box.clear()
        for size in sizes or [default]:
            self.paper.addItem(size.name(), size)
        self.paper.setCurrentIndex(max(0, self.paper.findText(default.name())))
        self.duplex.addItem("Off", P.QPrinter.DuplexNone)
        for mode, text in ((P.QPrinter.DuplexLongSide, "Flip on long edge"),
                           (P.QPrinter.DuplexShortSide, "Flip on short edge")):
            if mode in modes:
                self.duplex.addItem(text, mode)
        self.duplex.setEnabled(self.duplex.count() > 1)
        for box in (self.paper, self.duplex):
            box.blockSignals(False)
        self.ok.setText("Save…" if name is None else "Print")
        self._changed()

    def _changed(self, *_):
        self._timer.start()

    def pages(self) -> list[int]:
        if self.this.isChecked():
            return [self.current]
        if self.some.isChecked():
            return self.selected
        if self.ranged.isChecked():
            return printing.parse_range(self.range_text.text(), self.doc.page_count)
        return list(range(self.doc.page_count))

    def options(self) -> dict:
        """Keyword arguments for printing.print_document."""
        return dict(scale=self.size_box.currentData() or self.percent.value(), content=self.content.currentData(),
                    auto_rotate=self.orientation.currentData() is None, tile=self.tile.isChecked())

    def printer(self) -> P.QPrinter:
        """The printer set up as chosen."""
        d = self.device
        size = self.paper.currentData()
        if size is not None:
            d.setPageSize(size)
        d.setPageOrientation(QtGui.QPageLayout.Landscape if self.orientation.currentData() else
                             QtGui.QPageLayout.Portrait)
        d.setColorMode(self.colour.currentData())
        d.setDuplex(self.duplex.currentData())
        d.setCopyCount(self.copies.value())
        d.setCollateCopies(self.collate.isChecked())
        d.setDocName((self.doc.path or "OpenRevu").replace("\\", "/").rsplit("/", 1)[-1])
        if self.pdf_path:
            d.setOutputFileName(self.pdf_path)
        return d

    # ---------- preview ----------
    def refresh(self):
        self._timer.stop()
        self.percent.setEnabled(self.size_box.currentData() is None)
        try:
            device, options = self.printer(), self.options()
            content = options.pop("content")
            self.sheets = printing.plan(self.doc, self.pages(), printing.paper_geometry(device),
                                        landscape=bool(self.orientation.currentData()), **options)
            self._content = content
            self.note.setText("\n".join(printing.scale_notes(self.doc, self.sheets)))
            self.ok.setEnabled(bool(self.sheets))
        except _ERRORS as exc:
            self.sheets = []
            self.note.setText(str(exc))
            self.ok.setEnabled(False)
        self._turn(0)

    def _image(self, pno):
        """A small picture of the page. Kept, so changing the size or paper does not render again."""
        gray = self.colour.currentData() == P.QPrinter.GrayScale
        key = pno, self._content, gray, self.doc.revision
        if key not in self._images:
            rect = self.doc.doc[pno].rect
            zoom = min(2.0, 900 / max(rect.width, rect.height))
            pix = printing.render(self.doc, pno, zoom, fitz.Rect(rect), self._content)
            img = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
            self._images[key] = img.convertToFormat(QtGui.QImage.Format_Grayscale8) if gray else img.copy()
            while len(self._images) > 8:
                del self._images[next(iter(self._images))]
        return self._images[key]

    def _turn(self, step):
        n = len(self.sheets)
        self._index = max(0, min(n - 1, self._index + step))
        self.count.setText(f"Sheet {self._index + 1} of {n}" if n else "Nothing to print")
        self.back.setEnabled(self._index > 0)
        self.next.setEnabled(self._index < n - 1)
        if not n:
            return self.preview.show_sheet(None)
        sheet = self.sheets[self._index]
        try:
            self.preview.show_sheet(sheet, self._image(sheet.page), self.doc.doc[sheet.page].rect)
        except _ERRORS as exc:
            self.preview.show_sheet(None)
            self.note.setText(str(exc))

    # ---------- go ----------
    def accept(self):
        self.refresh()                       # a change may still be waiting for the timer
        if not self.ok.isEnabled():
            return
        if self.printer_box.currentData() is None:
            stem = (self.doc.path or "document.pdf").rsplit(".", 1)[0]
            path, _ = W.QFileDialog.getSaveFileName(self, "Save as PDF", stem + "_print.pdf", "PDF (*.pdf)")
            if not path:
                return
            if same_file(path, self.doc.path):
                return W.QMessageBox.warning(self, "Print", "Print to a different file to keep the original intact.")
            self.pdf_path = path
        super().accept()


def run_print(parent, doc, current=0, selected=(), status=None, *, only_selected=False) -> bool:
    """Show the print dialog and print. Returns True if a job was sent (or the PDF written).
    only_selected starts with "Selected thumbnails" chosen ("Print selected pages")."""
    dialog = PrintDialog(doc, current, selected, parent, only_selected=only_selected)
    if dialog.exec_() != W.QDialog.Accepted:
        dialog.deleteLater()                    # or every print leaves a child on the window
        return False
    progress = W.QProgressDialog("Printing…", "Cancel", 0, 0, parent)
    progress.setWindowModality(_Qt.WindowModal)
    progress.setAutoReset(False)

    def update(done, total):
        progress.setMaximum(total)
        progress.setValue(done)
        return not progress.wasCanceled()

    try:
        ok = printing.print_document(dialog.printer(), doc, update, dialog.pages(), **dialog.options())
        if status:
            status(("PDF saved" if dialog.pdf_path else "Print job sent") if ok else "Print cancelled")
        return ok
    except _ERRORS as exc:
        W.QMessageBox.warning(parent, "Print failed", str(exc))
        return False
    finally:
        progress.close()
        progress.deleteLater()
        dialog.deleteLater()
