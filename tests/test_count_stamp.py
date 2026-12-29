"""A stamp or picture as the count symbol."""
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W

from openrevu import count_art, count_ui, counting, legends, markup_io, markup_shapes as ms, pictures, toolchest
from openrevu.core import Document
from openrevu.gui import Main
from openrevu.stamp_library import Stamp, StampLibrary


def make(path, rotation=0, crop=False, pages=1):
    d = fitz.open()
    for _ in range(pages):
        p = d.new_page(width=600, height=800)
        if crop:
            p.set_cropbox((30, 40, 580, 760))
        p.set_rotation(rotation)
    d.save(path)
    return str(path)


def library(tmp_path):
    lib = StampLibrary(str(tmp_path / "lib"))
    lib.add(Stamp("Lamp", lines=("LAMP",), color=(0, 0, 1), border_color=(0, 0, 1)))
    return lib


def art_forms(path_or_doc):
    pdf = path_or_doc
    return {pdf.xref_get_key(x, "Resources/XObject/Art")[1] for x in range(1, pdf.xref_length())
            if pdf.xref_get_key(x, "Resources/XObject/Art")[0] == "xref"}


def blue(d, tmp_path, at, pno=0):
    """Is there blue ink about a visual point of a freshly saved and reopened copy?"""
    out = str(tmp_path / "shot.pdf")
    d.doc.save(out)
    with fitz.open(out) as f:
        pix = f[pno].get_pixmap(clip=fitz.Rect(at[0] - 14, at[1] - 8, at[0] + 14, at[1] + 8), dpi=144)
    return any(p[2] > 150 and p[0] < 110 for p in (pix.pixel(x, y) for x in range(pix.width)
                                                   for y in range(pix.height)))


@pytest.mark.parametrize("rotation,crop", [(0, False), (90, True), (180, True), (270, False)])
def test_marks_count_reopen_and_share_one_drawing(tmp_path, rotation, crop):
    d = Document(make(tmp_path / "a.pdf", rotation, crop))
    art = count_art.from_library(library(tmp_path), "Lamp", d, 0)
    steps = len(d._undo)
    d.add_count(0, (100, 100), group="Lamps", symbol="stamp", art=art)
    assert len(d._undo) == steps + 1
    d.add_count(0, (200, 300), group="Lamps", symbol="stamp", art=art)
    m = d.markups()[0]
    assert tuple((m.rect.tl + m.rect.br) / 2) == pytest.approx((100, 100), abs=.1)
    assert max(m.rect.width, m.rect.height) == pytest.approx(counting.STAMP_SIZE, abs=.1)
    assert m.rect.width > m.rect.height                                   # upright on a turned page too
    assert blue(d, tmp_path, (100, 100)) and not blue(d, tmp_path, (300, 100))
    out = str(tmp_path / "o.pdf")
    d.save(out)
    d = Document(out)
    assert counting.total(d, "Lamps") == 2 and len(art_forms(d.doc)) == 1
    assert [counting.spec(m)["symbol"] for m in counting.counts(d)] == ["stamp", "stamp"]
    assert not pictures.is_picture(d.markups()[0])
    assert counting.mark_at(d, 0, (200, 300)) is not None
    d.add_count(0, (300, 300), group="Lamps", symbol="stamp", art=count_art.of(d.markups()[0]))
    assert counting.total(d, "Lamps") == 3 and len(art_forms(d.doc)) == 1
    assert d.undo() and counting.total(d, "Lamps") == 2


def test_two_hundred_marks_store_one_drawing(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    art = count_art.from_library(library(tmp_path), "Lamp", d, 0)
    for i in range(200):
        d.add_count(0, (30 + 27 * (i % 20), 30 + 20 * (i // 20)), group="Lamps", symbol="stamp", art=art)
    out = str(tmp_path / "o.pdf")
    d.save(out)
    d = Document(out)
    assert counting.total(d, "Lamps") == 200 and len(art_forms(d.doc)) == 1


def test_copy_paste_tool_chest_export_and_legend(tmp_path):
    d = Document(make(tmp_path / "a.pdf", pages=2))
    d.doc[1].set_rotation(90)
    art = count_art.from_library(library(tmp_path), "Lamp", d, 0)
    d.add_count(0, (100, 100), group="Lamps", symbol="stamp", art=art, size=30)
    data = ms.copy_markup(d.markups()[0])
    ms.paste_markup(d, 1, data, (50, 0))
    assert counting.total(d, "Lamps") == 2 and len(art_forms(d.doc)) == 1
    assert blue(d, tmp_path, (150, 100), pno=1)
    toolchest.place_tool(d, 0, (300, 300), toolchest.tool_snapshot(d.markups()[0]))
    assert counting.total(d, "Lamps") == 3 and len(art_forms(d.doc)) == 1

    out = str(tmp_path / "m.json")
    markup_io.export(d, d.markups(), out)
    other = Document(make(tmp_path / "b.pdf", pages=2))
    markup_io.import_file(other, out)
    assert counting.total(other, "Lamps") == 3 and len(art_forms(other.doc)) == 1
    assert blue(other, tmp_path, (100, 100))

    legend = legends.add_legend(d, 0, (50, 500))
    assert [r["count"] for r in legends.rows(d, legends.read(legend), 0)] == ["2"]
    r = legend.rect
    shot = str(tmp_path / "legend.pdf")
    d.doc.save(shot)
    with fitz.open(shot) as f:
        pix = f[0].get_pixmap(clip=r, dpi=144)
    assert any(p[2] > 150 and p[0] < 110 for p in (pix.pixel(x, y) for x in range(pix.width) for y in range(pix.height)))
    out = str(tmp_path / "o.pdf")
    d.save(out)
    assert not legends.render(Document(out))                              # reopening finds it up to date


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENREVU_STAMPS_DIR", str(tmp_path / "lib"))
    library(tmp_path)
    w = Main(make(tmp_path / "a.pdf"))
    w.show(); w.resize(1300, 900)
    W.QApplication.processEvents()
    w.cv.set_zoom(1.0)
    W.QApplication.processEvents()
    yield w
    for cv in w.canvases():
        cv.doc.modified = False
    w.close()


def click(w, x, y):
    p = w.cv.mapFromScene(w.cv._to_scene(0, (x, y)))
    QtTest.QTest.mouseClick(w.cv.viewport(), QtCore.Qt.LeftButton, pos=p)


def test_window_choose_click_remove_and_resume(win, tmp_path):
    w = win
    w.set_tool("Count")
    w.w_symbol.setCurrentIndex(w.w_symbol.findData("stamp:Lamp"))
    w.w_group.setText("Lamps")
    click(w, 100, 100)
    click(w, 200, 200)
    assert counting.total(w.doc, "Lamps") == 2 and len(art_forms(w.doc.doc)) == 1
    click(w, 200, 200)                                       # clicking a mark takes it away
    assert counting.total(w.doc, "Lamps") == 1
    w.undo()
    assert counting.total(w.doc, "Lamps") == 2

    w.stamp_library.remove("Lamp")
    w.library_changed()
    assert w.w_symbol.currentData() == "circle" and w.cv.count_symbol == "circle"
    w.set_tool("Select")
    count_ui.resume(w, w.doc.markups()[0])
    assert w.w_symbol.currentData() == "drawn" and w.w_symbol.currentText() == "Stamp of Lamps"
    assert (w.cv.tool, w.cv.count_symbol, w.cv.count_group) == ("Count", "stamp", "Lamps")
    click(w, 300, 300)
    assert counting.total(w.doc, "Lamps") == 3 and len(art_forms(w.doc.doc)) == 1
    w.w_symbol.setCurrentIndex(w.w_symbol.findData("star"))
    assert (w.cv.count_symbol, w.cv.count_art) == ("star", None)


def test_a_legend_still_draws_pages_brought_in_from_another_file(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_count(0, (100, 100), group="Lamps", symbol="stamp", art=count_art.from_library(library(tmp_path), "Lamp", d, 0))
    src = str(tmp_path / "src.pdf")
    d.save(src)
    other = Document(make(tmp_path / "b.pdf"))
    other.insert_pdf(src)
    ident = count_art.ident_of(next(iter(counting.counts(other))))
    assert ident and count_art.of_id(other.doc, ident) is not None
