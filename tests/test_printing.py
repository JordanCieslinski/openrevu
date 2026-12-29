import pymupdf as fitz
import pytest
from PyQt5 import QtCore, QtGui, QtPrintSupport as P, QtWidgets as W
from openrevu import forms, print_ui, printing
from openrevu.core import Document, Scale
from .test_gui import win, app


@pytest.mark.parametrize('choice, expected', [('all', 3), ('this', 1), ('ranged', 2)])
def test_print_dialog_pages(win, tmp_path, monkeypatch, choice, expected):
    output = str(tmp_path / 'print.pdf')
    win.cv.goto_page(1)
    monkeypatch.setattr(W.QFileDialog, 'getSaveFileName', staticmethod(lambda *a, **k: (output, '')))

    def drive(dialog):
        dialog.printer_box.setCurrentIndex(dialog.printer_box.findData(None))    # Save as PDF, never a printer
        dialog.device.setResolution(72)
        if choice == 'ranged':
            dialog.range_text.setText('2-3')
        getattr(dialog, choice).setChecked(True)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(print_ui.PrintDialog, 'exec_', drive)
    win.print_doc()
    with fitz.open(output) as printed:
        assert len(printed) == expected
        for page in printed:
            assert min(page.get_pixmap().samples) < 180


def test_a_page_printed_in_many_bands_has_no_seams(tmp_path, monkeypatch):
    def printed(name, budget):
        monkeypatch.setattr(printing, 'BAND_BYTES', budget)
        drawn, bands = [], printing._bands
        monkeypatch.setattr(printing, '_bands', lambda *a: drawn.append(bands(*a)) or drawn[-1])
        printer = P.QPrinter()
        printer.setOutputFormat(P.QPrinter.PdfFormat)
        printer.setOutputFileName(str(tmp_path / name))
        printer.setResolution(72)
        assert printing.print_document(printer, drawing())
        monkeypatch.setattr(printing, '_bands', bands)
        with fitz.open(str(tmp_path / name)) as pdf:
            return len(drawn[0]), pdf[0].get_pixmap(colorspace=fitz.csGRAY).samples

    (one, whole), (many, banded) = printed('one.pdf', 32 * 2 ** 20), printed('many.pdf', 64 * 1024)
    assert one == 1 and many > 10
    assert sum(abs(a - b) > 40 for a, b in zip(whole, banded)) < len(whole) // 1000


def test_print_cancel_after_first_band(win, tmp_path):
    printer = P.QPrinter()
    printer.setOutputFileName(str(tmp_path / 'cancel.pdf'))
    seen = []
    assert not printing.print_document(printer, win.doc, lambda n, total: seen.append(n) or n == 0)
    assert seen == [0, 1]


# ---- sizes, content and the dialog. Everything goes to PDF files; nothing reaches a printer. ----
def drawing(*sizes) -> Document:
    """Pages with a black 1 inch line, a red markup and a filled form field."""
    d = Document()
    for w, h in sizes or [(612, 792)]:
        page = d.doc.new_page(width=w, height=h)
        page.draw_line((w / 2 - 36, h / 2), (w / 2 + 36, h / 2), color=(0, 0, 0), width=2)
    d.add_form_field(0, (100, 100, 220, 130), 'f', 'text', 'filled')
    a = d._page(0).add_rect_annot((100, 200, 200, 260))
    a.set_colors(stroke=(1, 0, 0), fill=(1, 0, 0))
    a.update()
    return d


def printed(tmp_path, doc, paper=QtGui.QPageSize.Letter, gray=False, copies=1, **kw):
    path = str(tmp_path / 'out.pdf')
    pr = P.QPrinter(P.QPrinter.HighResolution)
    pr.setOutputFormat(P.QPrinter.PdfFormat)
    pr.setOutputFileName(path)
    pr.setResolution(300)
    pr.setPageSize(QtGui.QPageSize(paper))
    pr.setPageMargins(36, 18, 18, 18, P.QPrinter.Point)         # lopsided, to catch margin offsets
    pr.setColorMode(P.QPrinter.GrayScale if gray else P.QPrinter.Color)
    pr.setCopyCount(copies)
    assert printing.print_document(pr, doc, **kw)
    assert pr.fullPage() is False and pr.pageLayout().orientation() == QtGui.QPageLayout.Portrait
    return fitz.open(path)


def pixels(page, dpi=100):
    pix = page.get_pixmap(dpi=dpi)
    return pix, memoryview(pix.samples)


def black_run(page, dpi=200):
    """Length in points of the longest horizontal black run across the middle of the paper (where the line is)."""
    pix, data = pixels(page, dpi)
    best = 0
    for y in range(pix.height // 2 - 8, pix.height // 2 + 8):
        row = bytes(data[y * pix.stride:y * pix.stride + pix.width * 3:3])
        green = bytes(data[y * pix.stride + 1:y * pix.stride + pix.width * 3:3])
        run = 0
        for r, g in zip(row, green):
            run = run + 1 if r < 100 and g < 100 else 0
            best = max(best, run)
    return best * 72 / dpi


def colours(page):
    pix, data = pixels(page)
    red = any(data[i] > 180 and data[i + 1] < 90 for i in range(0, len(data), 3))
    tinted = any(max(data[i:i + 3]) - min(data[i:i + 3]) > 8 for i in range(0, len(data), 3))
    return red, tinted


def test_actual_size_is_physically_true(tmp_path):
    out = printed(tmp_path, drawing(), scale='actual')
    assert len(out) == 1 and tuple(map(round, out[0].rect))[2:] == (612, 792)
    assert black_run(out[0]) == pytest.approx(72, rel=0.01)
    # centred on the paper although the margins are not equal
    pix, data = pixels(out[0], 72)
    xs = [x for x in range(pix.width) if data[396 * pix.stride + x * 3] < 100]
    assert (min(xs) + max(xs) + 1) / 2 == pytest.approx(306, abs=1.5)


def test_percent_and_fit(tmp_path):
    assert black_run(printed(tmp_path, drawing(), scale=50)[0]) == pytest.approx(36, rel=0.03)
    big = drawing((2448, 1584))                                      # 34 x 22 in on letter
    out = printed(tmp_path, big, scale='fit')
    assert out[0].rect.width > out[0].rect.height                     # turned to suit the drawing
    assert black_run(out[0], 600) == pytest.approx(72 * (792 - 54) / 2448, rel=0.03)
    sheet, = printing.plan(big, [0], printing.paper_geometry(P.QPrinter()), scale='shrink')
    assert not sheet.clipped and sheet.zoom < 1


def test_each_sheet_turns_to_its_page(tmp_path):
    d = drawing((612, 792), (1224, 792), (612, 792))
    out = printed(tmp_path, d, paper=QtGui.QPageSize.A4)
    assert [p.rect.width > p.rect.height for p in out] == [False, True, False]
    assert sorted(map(round, (out[1].rect.width, out[1].rect.height))) == [595, 842]
    out = printed(tmp_path, d, auto_rotate=False)
    assert [p.rect.width > p.rect.height for p in out] == [False, False, False]


@pytest.mark.parametrize('content, red, line', [('markups', True, True), ('document', False, True),
                                                ('annotations', True, False)])
def test_content(tmp_path, content, red, line):
    d = drawing()
    page = printed(tmp_path, d, content=content, scale='actual')[0]
    assert colours(page)[0] is red
    assert (black_run(page) > 60) is line
    pix, data = pixels(page, 72)
    field = [data[y * pix.stride + x * 3] for y in range(102, 129) for x in range(102, 160)]
    assert min(field) < 120                                          # the filled-in value prints every time


def test_grayscale_has_no_colour(tmp_path):
    assert colours(printed(tmp_path, drawing())[0]) == (True, True)
    assert colours(printed(tmp_path, drawing(), gray=True)[0]) == (False, False)


def test_copies(tmp_path):
    assert len(printed(tmp_path, drawing((612, 792), (612, 792)), copies=2)) == 4


def test_tiling_covers_the_whole_sheet(tmp_path):
    d = drawing((1224, 1584))                                        # 17 x 22 in
    geometry = printing.paper_geometry(P.QPrinter())
    sheets = printing.plan(d, [0], geometry, scale='actual', tile=True)
    covered = fitz.Rect()
    for s in sheets:
        covered |= s.region(d.doc[0].rect)
    assert len(sheets) in (4, 6, 9) and tuple(covered) == pytest.approx((0, 0, 1224, 1584))
    assert not any(s.clipped for s in sheets)
    assert len(printed(tmp_path, d, scale='actual', tile=True)) >= 4


def test_notes_for_clipping_and_drawing_scale():
    d = drawing((2448, 1584))
    geometry = printing.paper_geometry(P.QPrinter())
    note = printing.scale_notes(d, printing.plan(d, [0], geometry, scale='actual'))
    assert len(note) == 1 and 'cut off' in note[0]                 # no scale set: nothing to say about it
    d.set_scale(Scale('ft', 0.5))
    note, = printing.scale_notes(d, printing.plan(d, [0], geometry, scale=20))
    assert note == 'Printed at 20%: do not scale from this print.'


@pytest.mark.parametrize('text, expected', [('1-3, 7, 10-', [0, 1, 2, 6, 9, 10, 11]), (' -2 ', [0, 1]),
                                            ('5,5,4-5', [4, 3]), ('12', [11])])
def test_parse_range(text, expected):
    assert printing.parse_range(text, 12) == expected


@pytest.mark.parametrize('text', ['', '0', '13', '5-2', 'a', '1-2-3', '-', '2--4'])
def test_parse_range_rejects(text):
    with pytest.raises(ValueError):
        printing.parse_range(text, 12)


def test_print_dialog_to_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(P.QPrinterInfo, 'availablePrinterNames', lambda: [])
    d = drawing((2448, 1584), (612, 792), (612, 792))
    d.set_scale(Scale('ft', 0.5))
    dialog = print_ui.PrintDialog(d, current=1, selected=[0, 2])
    assert dialog.printer_box.currentText() == print_ui.PDF and dialog.ok.text() == 'Save…'
    assert dialog.count.text() == 'Sheet 1 of 3' and 'do not scale' in dialog.note.text()
    dialog.some.setChecked(True)
    dialog.size_box.setCurrentIndex(2)
    dialog.refresh()
    assert dialog.pages() == [0, 2] and 'cut off' in dialog.note.text()
    dialog.range_text.setText('9')
    dialog.ranged.setChecked(True)
    dialog.refresh()
    assert not dialog.ok.isEnabled() and 'outside' in dialog.note.text()
    dialog.range_text.setText('2-')
    dialog.refresh()
    out = str(tmp_path / 'dialog.pdf')
    monkeypatch.setattr(W.QFileDialog, 'getSaveFileName', lambda *a: (out, ''))
    dialog.accept()
    assert dialog.result() == W.QDialog.Accepted
    assert printing.print_document(dialog.printer(), d, None, dialog.pages(), **dialog.options())
    assert len(fitz.open(out)) == 2


def test_run_print(tmp_path, monkeypatch):
    monkeypatch.setattr(P.QPrinterInfo, 'availablePrinterNames', lambda: [])
    out, said = str(tmp_path / 'run.pdf'), []
    monkeypatch.setattr(W.QFileDialog, 'getSaveFileName', lambda *a: (out, ''))
    monkeypatch.setattr(print_ui.PrintDialog, 'exec_', lambda self: self.accept() or self.result())
    assert print_ui.run_print(None, drawing(), status=said.append)
    assert said == ['PDF saved'] and len(fitz.open(out)) == 1


def test_print_selected_starts_on_the_selection(monkeypatch):
    monkeypatch.setattr(P.QPrinterInfo, "availablePrinterNames", lambda: [])
    d = drawing((612, 792), (612, 792), (612, 792))
    assert print_ui.PrintDialog(d, selected=[1, 2], only_selected=True).pages() == [1, 2]
    assert print_ui.PrintDialog(d, selected=[1, 2]).pages() == [0, 1, 2]
