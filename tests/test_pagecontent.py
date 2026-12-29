"""Editing page text and page pictures."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")

from openrevu import contentstream as cs, pagecontent as pc  # noqa: E402
from openrevu.core import Document  # noqa: E402


def png(color, w=40, h=20):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, w, h), 0)
    pix.set_rect(pix.irect, color)
    return pix.tobytes("png")


def build(tmp_path, rotation=0, crop=False, form=False, font=None):
    pdf = fitz.open()
    page = pdf.new_page(width=400, height=500)

    def fill(p):
        p.insert_image(fitz.Rect(40, 40, 140, 90), stream=png((0, 0, 255)))
        if font:
            p.insert_font(fontname="F9", fontbuffer=fitz.Font(font).buffer)
        p.insert_text((50, 200), "Door schedule 12", fontname="F9" if font else "tiro", fontsize=16, color=(1, 0, 0))
        p.insert_text((50, 240), "Neighbour line", fontsize=12)
        p.draw_line((30, 205), (300, 205))

    if form:
        source = fitz.open()
        fill(source.new_page(width=400, height=500))
        page.show_pdf_page(page.rect, source, 0)
    else:
        fill(page)
    pdf.fullcopy_page(0)
    page = pdf[0]
    if crop:
        page.set_cropbox(fitz.Rect(10, 20, 390, 490))
    page.set_rotation(rotation)
    path = str(tmp_path / "c.pdf")
    pdf.save(path)
    return Document(path)


def render(d, tmp_path, pno=0):
    path = str(tmp_path / "now.pdf")
    d.doc.save(path)
    with fitz.open(path) as fresh:
        return fresh[pno].get_pixmap()


def outside(a, b, rect, grow=2):
    """Pixels that differ outside a rectangle."""
    r = fitz.Rect(rect) + (-grow, -grow, grow, grow)
    return sum(a.pixel(x, y) != b.pixel(x, y) for y in range(a.height) for x in range(a.width)
               if not r.contains(fitz.Point(x, y)))


def the_line(d, start="Door"):
    return next(x for x in pc.lines(d, 0) if x.text.startswith(start))


@pytest.mark.parametrize("rotation,crop,form", [(0, False, False), (90, True, False), (180, False, True),
                                                 (270, True, True)])
def test_a_line_is_rewritten_in_place(tmp_path, rotation, crop, form):
    d = build(tmp_path, rotation, crop, form)
    before, other = render(d, tmp_path), render(d, tmp_path, 1).samples
    line = the_line(d)
    steps = len(d._undo)
    name, own = pc.replace_text(d, 0, line, "Door schedule 34")
    assert own and len(d._undo) == steps + 1 and render(d, tmp_path, 1).samples == other
    new = the_line(d)
    assert new.text == "Door schedule 34" and new.font == line.font and new.color == line.color
    assert abs(new.size - line.size) < 0.05 and max(abs(a - b) for a, b in zip(new.origin, line.origin)) < 0.1
    assert new.direction == pytest.approx(line.direction, abs=1e-3)
    changed = fitz.Rect(line.rect) | fitz.Rect(new.rect)
    assert outside(before, render(d, tmp_path), changed) == 0
    pc.replace_text(d, 0, new, "")
    assert not any(x.text.startswith("Door") for x in pc.lines(d, 0)) and the_line(d, "Neighbour")
    d.undo()
    d.undo()
    assert render(d, tmp_path).samples == before.samples


def test_an_embedded_font_without_the_letters_is_said(tmp_path):
    d = build(tmp_path, font="cour")
    d.doc.subset_fonts()
    d._invalidate_pages()
    line = the_line(d)
    assert pc.font_for(d, 0, line, "Door")[2]
    name, own = pc.replace_text(d, 0, line, "Window Q")
    assert not own and the_line(d, "Window").text == "Window Q"


def test_markup_text_is_not_page_text_and_hidden_text_is_refused(tmp_path):
    d = build(tmp_path)
    d.add_text(0, (200, 300, 390, 340), "in a text box")
    assert not any("box" in x.text for x in pc.lines(d, 0))
    d.doc[0].insert_text((50, 400), "ocr words", render_mode=3)
    d._invalidate_pages()
    with pytest.raises(ValueError, match="hidden"):
        pc.replace_text(d, 0, the_line(d, "ocr"), "x")
    old = the_line(d)
    pc.replace_text(d, 0, old, "Changed")
    assert len(d.markups()) == 1
    with pytest.raises(ValueError, match="changed"):
        pc.replace_text(d, 0, old, "again")


@pytest.mark.parametrize("rotation,crop,form", [(0, False, False), (90, True, False), (270, False, True)])
def test_pictures_move_resize_replace_and_delete(tmp_path, rotation, crop, form):
    d = build(tmp_path, rotation, crop, form)
    before, other = render(d, tmp_path), render(d, tmp_path, 1).samples
    (picture,) = pc.pictures(d, 0)
    old = fitz.Rect(picture.rect)
    centre = (int((old.x0 + old.x1) / 2), int((old.y0 + old.y1) / 2))
    assert before.pixel(*centre) == (0, 0, 255)
    target = fitz.Rect(200, 260, 260, 320)
    steps = len(d._undo)
    pc.change_picture(d, 0, 0, rect=target)
    assert len(d._undo) == steps + 1 and fitz.Rect(pc.pictures(d, 0)[0].rect).contains(target + (1, 1, -1, -1))
    after = render(d, tmp_path)
    assert after.pixel(230, 290) == (0, 0, 255) and after.pixel(*centre) != (0, 0, 255)
    d.undo()
    pc.change_picture(d, 0, 0, image=png((0, 255, 0), 100, 100))
    after = render(d, tmp_path)
    assert after.pixel(*centre) == (0, 255, 0) and outside(before, after, old) == 0
    pc.change_picture(d, 0, 0, delete=True)
    assert pc.pictures(d, 0) == [] and render(d, tmp_path).pixel(*centre) == (255, 255, 255)
    assert render(d, tmp_path, 1).samples == other


def test_bad_pictures_and_signed_files(tmp_path):
    d = build(tmp_path)
    steps = len(d._undo)
    for data in (b"not a picture", b"%PDF-1.7\n", b""):
        with pytest.raises(ValueError):
            pc.change_picture(d, 0, 0, image=data)
    with pytest.raises(ValueError):
        pc.change_picture(d, 0, 7, delete=True)
    with pytest.raises(ValueError):
        pc.change_picture(d, 0, 0, rect=(10, 10, 10, 50))
    d.signed = True
    with pytest.raises(cs.SignedError):
        pc.change_picture(d, 0, 0, delete=True)
    with pytest.raises(cs.SignedError):
        pc.replace_text(d, 0, the_line(d), "x")
    assert len(d._undo) == steps and len(d.doc) == 2


def test_the_tool_in_the_window(tmp_path, monkeypatch):
    from PyQt5 import QtCore, QtWidgets as W
    from PyQt5.QtTest import QTest
    from openrevu import editcontent_ui
    from openrevu.gui import Main
    d = build(tmp_path)
    w = Main(d.path)
    try:
        w.show()
        W.QApplication.processEvents()
        w.cv.set_zoom(1.0)
        at = lambda x, y: w.cv.mapFromScene(w.cv._to_scene(0, fitz.Point(x, y)))
        click = lambda x, y: QTest.mouseClick(w.cv.viewport(), QtCore.Qt.LeftButton, pos=at(x, y))

        def accept(dialog):
            dialog.text.setText("Door schedule 99")
            dialog.check()
            assert "keeps its font" in dialog.note.text()
            return W.QDialog.Accepted
        monkeypatch.setattr(editcontent_ui.LineDialog, "exec_", accept)
        w.set_tool("EditContent")
        click(80, 195)
        assert any(x.text == "Door schedule 99" for x in pc.lines(w.doc, 0)) and len(w.doc._undo) == 1
        QTest.mousePress(w.cv.viewport(), QtCore.Qt.LeftButton, pos=at(90, 60))
        QTest.mouseMove(w.cv.viewport(), at(190, 110))
        QTest.mouseRelease(w.cv.viewport(), QtCore.Qt.LeftButton, pos=at(190, 110))
        assert pc.pictures(w.doc, 0)[0].rect == pytest.approx((140, 90, 240, 140), abs=1.5) and len(w.doc._undo) == 2
        click(190, 110)
        QTest.keyClick(w.cv, QtCore.Qt.Key_Delete)
        assert pc.pictures(w.doc, 0) == [] and len(w.doc._undo) == 3
    finally:
        for i in range(w.tabs.count()):
            w.tabs.widget(i).doc.modified = False
        w.close()
        w.deleteLater()
