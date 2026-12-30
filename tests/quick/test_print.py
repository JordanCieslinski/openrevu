"""Printing, always to a PDF file: the system's dialog is replaced."""
import numpy as np
import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt
from PySide6.QtPrintSupport import QPrinter

from conftest import RIGHT, make_pdf, pump
from test_page_insert import closed, item
from test_page_menu import menu_row, sheet
from test_page_select import CTRL, SHIFT, click, six      # noqa: F401  (a fixture)


@pytest.fixture
def pdf_printer(six, tmp_path, monkeypatch):               # noqa: F811
    output = tmp_path / "printed.pdf"
    chosen = []

    def choose(printer):
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(output))
        printer.setResolution(72)
        chosen.append(printer)
        return True
    monkeypatch.setattr(six.backend.page_tools, "choose_printer", choose)
    said = []
    six.backend.message.connect(said.append)
    return six, output, chosen, said


def ask(w):
    w.key(Qt.Key_P, CTRL)
    s = sheet(w, "printSheet")
    pump(lambda: s.property("opened"))
    w.settle(4)
    return s


def done(w):
    pump(lambda: not w.backend.page_tools.waiting, 60)
    closed(w, "printSheet")
    closed(w, "printingSheet")


def printed(path):
    with fitz.open(path) as pdf:
        return [(page.get_pixmap(dpi=72), page.rect) for page in pdf]


def rgb(pix):
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n).astype(int)


def dark(pix):
    return int((rgb(pix)[:, :, 0] < 100).sum())


def red(pix):
    s = rgb(pix)
    return bool(((s[:, :, 0] > 180) & (s[:, :, 1] < 90) & (s[:, :, 2] < 90)).any())


def test_ctrl_p_and_enter_print_the_whole_document(pdf_printer):
    w, output, chosen, said = pdf_printer
    ask(w)
    w.key(Qt.Key_Return)
    done(w)
    pages = printed(output)
    assert len(pages) == 6 and all(dark(pix) > 100 for pix, _ in pages)
    assert all(rect.width > rect.height for _, rect in pages)             # wide pages on turned paper
    assert said[-1] == "PDF saved."


def test_the_picked_pages_without_markups(pdf_printer):
    w, output, chosen, said = pdf_printer
    b = w.backend
    b.document.add_rect(1, (100, 200, 250, 280), color=(1, 0, 0), fill=(1, 0, 0))
    b._after_edit(None)
    click(w, 1)
    click(w, 2, SHIFT)
    ask(w)
    assert item(w, "printSheet", "printWhat").property("currentIndex") == 2
    w.click(w.centre(item(w, "printSheet", "printNext")))
    done(w)
    pages = printed(output)
    assert len(pages) == 2 and red(pages[0][0]) and not red(pages[1][0])
    ask(w)
    w.click(w.centre(item(w, "printSheet", "printMarkups")))
    w.click(w.centre(item(w, "printSheet", "printNext")))
    done(w)
    pages = printed(output)
    assert len(pages) == 2 and not red(pages[0][0]) and dark(pages[0][0]) > 100


def test_a_range_a_bad_range_and_actual_size(pdf_printer):
    w, output, chosen, said = pdf_printer
    s = ask(w)
    item(w, "printSheet", "printWhat").setProperty("currentIndex", 3)
    item(w, "printSheet", "printRange").setProperty("text", "9")
    w.click(w.centre(item(w, "printSheet", "printNext")))
    assert s.property("opened") and "outside pages 1-6" in s.property("problem") and not chosen
    item(w, "printSheet", "printRange").setProperty("text", "2-3, 5")
    s.setProperty("actual", True)
    w.click(w.centre(item(w, "printSheet", "printNext")))
    done(w)
    pages = printed(output)
    assert len(pages) == 3
    pix = pages[0][0]
    columns = np.nonzero(rgb(pix)[pix.height // 2, :, 0] < 200)[0]
    assert columns.max() - columns.min() == pytest.approx(360, abs=3)    # the 360 pt square edges, at true size


def test_cancel_stops_a_job_under_way(pdf_printer, monkeypatch):
    w, output, chosen, said = pdf_printer
    b = w.backend
    seen = []

    def stop(done, words):                                  # as the first band has been painted
        if done and not seen:
            seen.append(done)
            assert b.requestClose() is False and "Printing is still going" in said[-1]
            b.run("rotateRight")                            # nothing is changed meanwhile
            b.page_tools.cancelPrint()
    b.page_tools.printProgress.connect(stop)

    def choose(printer):
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(output))
        printer.setResolution(600)                          # many bands
        return True
    monkeypatch.setattr(b.page_tools, "choose_printer", choose)
    ask(w)
    w.key(Qt.Key_Return)
    done(w)
    assert seen and seen[0] < 0.2 and said[-1] == "Printing cancelled."
    assert not b.page_tools.waiting and not b.page_tools.printing and b.document.doc[0].rotation == 0


def test_the_page_menu_prints_the_picked_page(pdf_printer):
    w, output, chosen, said = pdf_printer
    click(w, 2, button=RIGHT)
    w.click(w.centre(menu_row(w, "Print…")))
    s = sheet(w, "printSheet")
    pump(lambda: s.property("opened"))
    w.settle(4)
    assert item(w, "printSheet", "printWhat").property("currentIndex") == 2
    w.key(Qt.Key_Return)
    done(w)
    assert len(printed(output)) == 1


def test_cancelling_the_system_dialog_prints_nothing(pdf_printer, monkeypatch):
    w, output, chosen, said = pdf_printer
    monkeypatch.setattr(w.backend.page_tools, "choose_printer", lambda printer: False)
    ask(w)
    w.key(Qt.Key_Return)
    done(w)
    assert not output.exists() and not w.backend.page_tools.waiting


def test_a_printer_that_cannot_start_is_explained(pdf_printer, tmp_path, monkeypatch):
    w, output, chosen, said = pdf_printer

    def choose(printer):
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(tmp_path / "no such folder" / "x.pdf"))
        return True
    monkeypatch.setattr(w.backend.page_tools, "choose_printer", choose)
    ask(w)
    w.key(Qt.Key_Return)
    s = sheet(w, "noticeSheet")
    pump(lambda: s.property("opened"))
    assert "Could not start the printer" in s.property("message")
    w.settle(4)
    w.key(Qt.Key_Return)
    closed(w, "noticeSheet")
    assert not w.backend.page_tools.waiting


def test_the_system_dialog_is_set_up_under_this_binding(six, monkeypatch):     # noqa: F811
    from PySide6.QtPrintSupport import QAbstractPrintDialog, QPrintDialog
    seen = []

    def run(dialog):
        seen.append(dialog.testOption(QAbstractPrintDialog.PrintDialogOption.PrintPageRange))
        return QPrintDialog.DialogCode.Rejected
    monkeypatch.setattr(QPrintDialog, "exec", run)
    assert six.backend.page_tools.choose_printer(QPrinter(QPrinter.PrinterMode.HighResolution)) is False
    assert seen == [False]


def test_the_shared_engine_prints_under_pyside(tmp_path):
    """Gray, copies, tiles and a percentage: every setting printing.py reads from the printer."""
    from openrevu import printing
    from openrevu.core import Document
    document = Document(make_pdf(tmp_path / "big.pdf", pages=2, size=(1200, 800)))
    printer = QPrinter()
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(tmp_path / "out.pdf"))
    printer.setResolution(72)
    printer.setColorMode(QPrinter.ColorMode.GrayScale)
    printer.setCopyCount(2)
    assert printing.print_document(printer, document, scale=50)
    pages = printed(tmp_path / "out.pdf")
    assert len(pages) == 4
    assert all((np.ptp(rgb(pix), axis=2) < 4).all() for pix, _ in pages)
    printer.setOutputFileName(str(tmp_path / "tiles.pdf"))
    printer.setCopyCount(1)
    assert printing.print_document(printer, document, pages=[0], scale="actual", tile=True)
    assert len(printed(tmp_path / "tiles.pdf")) > 1
    printer.setPrintRange(QPrinter.PrintRange.CurrentPage)
    assert printing.chosen_pages(printer, 2, 1) == [1]
