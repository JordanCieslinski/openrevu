"""Erasing page content: what is inside the area is gone from the file, nothing outside changes."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")

from openrevu import contentstream as cs, erase  # noqa: E402
from openrevu.core import Document  # noqa: E402

AREA = fitz.Rect(100, 100, 220, 200)                       # as seen on the unrotated page


def drawing(page):
    page.draw_line((20, 150), (380, 150), width=2)
    page.draw_line((20, 110), (380, 190), width=1, dashes="[6 3] 0")
    page.draw_circle((220, 200), 40, width=1.5)
    page.draw_rect((60, 80, 160, 130), color=(0, 0, 1), fill=(1, 0.8, 0.2), width=1)
    page.draw_rect((90, 90, 300, 260), color=None, fill=(0.7, 0.9, 0.7), fill_opacity=0.5)
    page.draw_bezier((40, 40), (100, 320), (250, -20), (360, 260), width=1)
    page.insert_text((30, 176), "LEFT MIDDLE-SECRET RIGHT", fontsize=12)
    page.insert_text((30, 300), "UNTOUCHED", fontsize=12)


def build(tmp_path, rotation=0, crop=False, form=False, picture=False, shared=False):
    pdf = fitz.open()
    page = pdf.new_page(width=400, height=400)
    if picture:
        pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 400, 400), 0)
        pix.set_rect(pix.irect, (90,))
        page.insert_image(page.rect, pixmap=pix)
    if form:
        source = fitz.open()
        drawing(source.new_page(width=400, height=400))
        page.show_pdf_page(page.rect, source, 0)
    else:
        drawing(page)
    if shared:
        pdf.fullcopy_page(0)
        page = pdf[0]
    if crop:
        page.set_cropbox(fitz.Rect(10, 20, 390, 390))
    page.set_rotation(rotation)
    path = str(tmp_path / "e.pdf")
    pdf.save(path)
    return Document(path)


def pixels(d, tmp_path, pno=0, zoom=2):
    path = str(tmp_path / "now.pdf")
    d.doc.save(path)
    with fitz.open(path) as fresh:
        return fresh[pno].get_pixmap(matrix=fitz.Matrix(zoom, zoom))


def check(before, after, area_seen, zoom=2, margin=1.5):
    """Nothing outside the area changed; inside is blank."""
    inner = (area_seen + (margin, margin, -margin, -margin)) * zoom
    outer = (area_seen + (-margin, -margin, margin, margin)) * zoom
    changed, left = 0, 0
    for y in range(before.height):
        for x in range(before.width):
            if not outer.contains(fitz.Point(x, y)):
                a, b = before.pixel(x, y), after.pixel(x, y)
                changed += max(abs(i - j) for i, j in zip(a, b)) > 12
            elif inner.contains(fitz.Point(x, y)):
                left += after.pixel(x, y) != (255, 255, 255)
    return changed, left


@pytest.mark.parametrize("rotation,crop,form", [(0, False, False), (90, False, False), (270, True, False),
                                                 (0, False, True), (180, True, True)])
def test_lines_shapes_and_letters_are_removed_and_nothing_else(tmp_path, rotation, crop, form):
    d = build(tmp_path, rotation, crop, form)
    before = pixels(d, tmp_path)
    unrotated = fitz.Rect(AREA) - ((10, 20, 10, 20) if crop else (0, 0, 0, 0))
    seen = (unrotated * d.doc[0].rotation_matrix).normalize()
    steps = len(d._undo)
    done = erase.erase(d, 0, [seen.tl, seen.br])
    assert done["letters"] > 4 and done["lines"] >= 5 and len(d._undo) == steps + 1
    after = pixels(d, tmp_path)
    changed, left = check(before, after, seen)
    # whole letters go when their middle is inside: a few pixels of the two letters on the edge may change
    assert changed <= 90 and left <= 60, (changed, left)
    text = d.doc[0].get_text()
    assert "SECRET" not in text and "UNTOUCHED" in text and "LEFT" in text
    d.undo()
    assert pixels(d, tmp_path).samples == before.samples


def test_without_text_the_match_is_exact(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=400, height=400)
    page.draw_line((20, 150), (380, 150), width=4)
    page.draw_line((150, 20), (150, 380), width=3, dashes="[7 4] 2")
    page.draw_rect((50, 50, 350, 350), color=(1, 0, 0), fill=(0.8, 0.8, 1), width=2)
    path = str(tmp_path / "x.pdf")
    pdf.save(path)
    d = Document(path)
    before = pixels(d, tmp_path)
    erase.erase(d, 0, [AREA.tl, AREA.br])
    assert check(before, pixels(d, tmp_path), AREA) == (0, 0)
    drawings = d.doc[0].get_drawings()
    assert all(not (AREA + (3, 3, -3, -3)).contains(item[1]) for p in drawings for item in p["items"] if item[0] == "l")


def test_polygon_not_its_bounding_box(tmp_path):
    d = build(tmp_path, picture=True)
    before = pixels(d, tmp_path)
    corners = [(100, 100), (260, 100), (100, 260)]
    done = erase.erase(d, 0, corners)
    after = pixels(d, tmp_path)
    assert done["pictures"] == 1
    assert after.pixel(2 * 130, 2 * 130) == (255, 255, 255)
    for x, y in ((230, 230), (250, 180), (80, 180), (300, 80)):          # in the box of the triangle, outside it
        assert after.pixel(2 * x, 2 * y) == before.pixel(2 * x, 2 * y)


def test_a_scan_is_blanked_and_the_other_page_keeps_it(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=200, height=200)
    bilevel = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 200, 200), 0)
    bilevel.set_rect(bilevel.irect, (0,))
    page.insert_image(page.rect, pixmap=bilevel)
    pdf.fullcopy_page(0)
    path = str(tmp_path / "scan.pdf")
    pdf.save(path)
    d = Document(path)
    erase.erase(d, 0, [(50, 50), (150, 150)])
    assert pixels(d, tmp_path, 0, 1).pixel(100, 100) == (255, 255, 255) and pixels(d, tmp_path, 0, 1).pixel(20, 20) == (0, 0, 0)
    assert pixels(d, tmp_path, 1, 1).pixel(100, 100) == (0, 0, 0)


@pytest.mark.parametrize("form", [False, True])
def test_shared_content_does_not_change_on_other_pages(tmp_path, form):
    d = build(tmp_path, form=form, shared=True)
    before = pixels(d, tmp_path, 1).samples
    erase.erase(d, 0, [AREA.tl, AREA.br])
    assert pixels(d, tmp_path, 1).samples == before and "SECRET" in d.doc[1].get_text()


def test_markups_links_and_pending_redactions_stay(tmp_path):
    d = build(tmp_path)
    d.add_rect(0, (120, 120, 180, 180))
    d.mark_redaction(0, fitz.Rect(20, 290, 200, 310))
    d.doc[0].insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(130, 130, 140, 140), "uri": "https://example.org"})
    d._invalidate_pages()
    kinds = [m.kind for m in d.markups()]
    erase.erase(d, 0, [AREA.tl, AREA.br])
    assert [m.kind for m in d.markups()] == kinds and len(d.doc[0].get_links()) == 1
    assert "UNTOUCHED" in d.doc[0].get_text()


def test_refusals(tmp_path):
    d = build(tmp_path)
    steps = len(d._undo)
    with pytest.raises(ValueError, match="no page content"):
        erase.erase(d, 0, [(385, 385), (399, 399)])
    with pytest.raises(ValueError):
        erase.erase(d, 0, [(10, 10), (10, 10)])
    d.signed = True
    with pytest.raises(cs.SignedError):
        erase.erase(d, 0, [AREA.tl, AREA.br])
    assert len(d._undo) == steps
    erase.erase(d, 0, [AREA.tl, AREA.br], force=True)


def test_damaged_content_changes_nothing(tmp_path):
    d = build(tmp_path)
    x = cs.contents_of(d.doc, d.doc.page_xref(0))[0]
    d.doc.update_stream(x, b"0 0 m (open")
    stream = cs.read_contents(d.doc, d.doc.page_xref(0))
    with pytest.raises((ValueError, RuntimeError)):
        erase.erase(d, 0, [AREA.tl, AREA.br])
    assert cs.read_contents(d.doc, d.doc.page_xref(0)) == stream


def test_the_tools_in_the_window(tmp_path, monkeypatch):
    from PyQt5 import QtCore, QtWidgets as W
    from PyQt5.QtTest import QTest
    from openrevu.gui import Main
    d = build(tmp_path)
    w = Main(d.path)
    try:
        w.show()
        W.QApplication.processEvents()
        w.cv.set_zoom(1.0)
        at = lambda x, y: w.cv.mapFromScene(w.cv._to_scene(0, fitz.Point(x, y)))
        w.set_tool("Erase")
        QTest.mousePress(w.cv.viewport(), QtCore.Qt.LeftButton, pos=at(100, 100))
        QTest.mouseMove(w.cv.viewport(), at(220, 200))
        QTest.mouseRelease(w.cv.viewport(), QtCore.Qt.LeftButton, pos=at(220, 200))
        assert "SECRET" not in w.doc.doc[0].get_text() and len(w.doc._undo) == 1
        assert w.cv.tool == "Select" and "Erased" in w.statusBar().currentMessage()
        w.doc.undo(); w.cv.reload()
        w.doc.signed = True
        monkeypatch.setattr(W.QMessageBox, "question", staticmethod(lambda *a, **k: W.QMessageBox.No))
        w.set_tool("ErasePolygon")
        for p in ((100, 100), (220, 100), (220, 200), (100, 200)):
            QTest.mouseClick(w.cv.viewport(), QtCore.Qt.LeftButton, pos=at(*p))
        QTest.keyClick(w.cv, QtCore.Qt.Key_Return)
        assert "SECRET" in w.doc.doc[0].get_text() and not w.doc._undo
        monkeypatch.setattr(W.QMessageBox, "question", staticmethod(lambda *a, **k: W.QMessageBox.Yes))
        w.set_tool("ErasePolygon")
        for p in ((100, 100), (220, 100), (220, 200), (100, 200)):
            QTest.mouseClick(w.cv.viewport(), QtCore.Qt.LeftButton, pos=at(*p))
        QTest.keyClick(w.cv, QtCore.Qt.Key_Return)
        assert "SECRET" not in w.doc.doc[0].get_text() and len(w.doc._undo) == 1
    finally:
        for i in range(w.tabs.count()):
            w.tabs.widget(i).doc.modified = False
        w.close()
        w.deleteLater()
