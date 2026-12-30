"""Page work on turned pages."""
import numpy as np
import pymupdf as fitz
import pytest
from PySide6.QtPrintSupport import QPrinter

from openrevu.quick import page_ops

from conftest import make_pdf, pump
from test_pages import assert_screen_shows, drawn, screen


@pytest.fixture(params=[90, 180, 270])
def turned(request, backend, tmp_path):
    backend.openFile(make_pdf(tmp_path / "plan.pdf", rotation=request.param, pages=2))
    backend.view.fit_page()
    backend.document.add_rect(0, (50, 50, 200, 120), color=(1, 0, 0), fill=(1, 0, 0))
    backend._after_edit(None)
    drawn(backend.view)
    return backend, request.param


def shows(b, pno):
    b.view.go_to(pno)
    assert_screen_shows(b.view, b.document, pno)


def test_paste_flatten_and_grayscale(turned):
    b, rotation = turned
    size = b.view.pages[0][2:]
    b.edit_pages(lambda d: page_ops.copy_pages(d, [0]))
    b.edit_pages(lambda d: page_ops.paste_pages(d, 1))
    assert b.view.pages[2][2:] == size and b.document.doc[2].rotation == rotation
    shows(b, 2)
    b.edit_pages(lambda d: page_ops.flatten(d, [2]))
    assert not b.document.markups(page_no=2) and b.view.pages[2][2:] == size
    shows(b, 2)
    b.edit_pages(lambda d: page_ops.grayscale(d, [2]))
    assert b.view.pages[2][2:] == size
    shows(b, 2)
    assert (np.ptp(screen(b.view, 2), axis=2) < 4).all()
    for _ in range(3):
        b.run("undo")
    assert b.document.page_count == 2
    shows(b, 0)


def test_print(turned, tmp_path):
    b, rotation = turned
    printer = QPrinter()
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(tmp_path / "out.pdf"))
    printer.setResolution(72)
    said = []
    b.message.connect(said.append)
    b.page_tools.start_print(printer, pages=[0], scale="actual")
    pump(lambda: not b.page_tools.printing, 60)
    assert said == ["PDF saved."]
    with fitz.open(tmp_path / "out.pdf") as out:
        rect = out[0].rect
        assert (rect.width > rect.height) == (b.view.pages[0][2] > b.view.pages[0][3])
        got = out[0].get_pixmap()
    want = b.document.doc[0].get_pixmap()
    # the page lies centred on the paper: the red markup keeps its place on the page
    def red(pix):
        s = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n).astype(int)
        ys, xs = np.nonzero((s[:, :, 0] > 180) & (s[:, :, 1] < 90) & (s[:, :, 2] < 90))
        return np.array([xs.min(), ys.min(), xs.max(), ys.max()])
    offset = np.array([got.width - want.width, got.height - want.height] * 2) / 2
    assert np.abs(red(got) - red(want) - offset).max() <= 3
