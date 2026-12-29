"""Overlay Pages: colours, layers, alignment, rotation and page sizes."""
import time

import pymupdf as fitz
import pytest

from openrevu import overlay
from openrevu.core import Document, Scale

RED, BLUE = (1, 0, 0), (0, 0, 1)
BLACK_PX, RED_PX, BLUE_PX, WHITE_PX = (0, 0, 0), (255, 0, 0), (0, 0, 255), (255, 255, 255)


def drawing(own=150, *, rotation=0, crop=None, size=(400, 300), markup=False):
    """A line every version has at y=100, one of its own at y=own, and a yellow patch."""
    d = fitz.open()
    p = d.new_page(width=size[0], height=size[1])
    p.draw_line((50, 100), (350, 100), width=4)
    p.draw_line((50, own), (350, own), width=4)
    p.draw_rect((60, 210, 100, 250), color=None, fill=(1, 1, 0))
    if markup:
        p.add_rect_annot(fitz.Rect(300, 210, 340, 250))
    if crop:
        p.set_cropbox(fitz.Rect(crop))
    p.set_rotation(rotation)
    return d


def two(a=None, b=None, **kw):
    pdf = fitz.open()
    overlay.add_page(pdf, [{"source": a or drawing(150), "page": 0, "color": RED, "name": "Old"},
                           {"source": b or drawing(180), "page": 0, "color": BLUE, "name": "New"}], **kw)
    return pdf


def reopened(pdf):
    """Pixels from a fresh copy: the live document caches what it has drawn."""
    return fitz.open("pdf", pdf.tobytes(garbage=3, deflate=True))[0].get_pixmap()


def looks(pdf, x=200):
    pix = reopened(pdf)
    return [pix.pixel(x, y) for y in (100, 150, 180)]


def test_each_sheet_has_its_colour_and_shared_lines_are_dark():
    pdf = two()
    assert looks(pdf) == [BLACK_PX, RED_PX, BLUE_PX]
    pix = reopened(pdf)
    assert pix.pixel(10, 10) == WHITE_PX and pix.pixel(80, 230)[2] > 180          # yellow becomes a light tint
    assert pdf[0].get_images() == [] and len(pdf[0].get_drawings()) >= 6             # still vectors
    assert [x["name"] for x in overlay.read(pdf, 0)] == ["Old", "New"]
    fresh = fitz.open("pdf", pdf.tobytes())
    assert [c["text"] for c in fresh.layer_ui_configs()] == ["Old", "New"]
    fresh.set_layer_ui_config(fresh.layer_ui_configs()[0]["number"], action=2)      # what the Layers panel does
    pix = fresh[0].get_pixmap()
    assert [pix.pixel(200, y) for y in (100, 150, 180)] == [BLUE_PX, WHITE_PX, BLUE_PX]


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_rotated_and_cropped_pages_come_out_as_they_look(rotation):
    source = drawing(150, rotation=rotation, crop=(10, 20, 390, 290))
    pdf = two(source, source)
    want, got = source[0].get_pixmap(), reopened(pdf)
    assert (got.width, got.height) == (want.width, want.height)
    wrong = sum((sum(want.pixel(x, y)) < 200) != (sum(got.pixel(x, y)) < 200)
                for y in range(0, got.height, 3) for x in range(0, got.width, 3))
    assert wrong < 10


def test_different_page_sizes_keep_everything_and_a_matrix_moves_a_layer():
    wide = drawing(180, size=(600, 200))
    pdf = two(b=wide)
    assert tuple(pdf[0].rect) == (0, 0, 600, 300)
    moved = fitz.open()
    overlay.add_page(moved, [{"source": drawing(150), "page": 0, "color": RED},
                             {"source": drawing(180), "page": 0, "color": BLUE,
                              "matrix": (1, 0, 0, 1, 0, -30)}])
    # the second sheet's line at 180 now lies on the first's at 150; the page grew upwards by 30 to hold it
    pix = reopened(moved)
    assert pix.height == 330 and [pix.pixel(200, y) for y in (100, 130, 180)] == [BLUE_PX, RED_PX, BLACK_PX]


def test_markups_of_the_sources_are_optional():
    a = drawing(150, markup=True)
    assert reopened(two(a)).pixel(300, 230) == WHITE_PX
    assert reopened(two(a, markups=True)).pixel(300, 230) != WHITE_PX
    assert len(list(a[0].annots())) == 1                                              # the source is untouched


def test_colour_opacity_order_and_visibility_change_in_one_undo_step(tmp_path):
    path = str(tmp_path / "o.pdf")
    two().save(path)
    doc = Document(path)
    layers = overlay.read(doc.doc, 0)
    layers[0]["color"], layers[1]["opacity"] = (0, 0.6, 0), 0.5
    layers.reverse()
    overlay.change(doc, 0, layers)
    assert [(x["name"], x["opacity"]) for x in overlay.read(doc.doc, 0)] == [("New", 0.5), ("Old", 1.0)]
    shared, own, faded = looks(doc.doc)
    assert shared == pytest.approx((0, 76, 0), abs=2) and own == (0, 153, 0) and faded == (128, 128, 255)
    layers = overlay.read(doc.doc, 0)
    layers[0]["visible"] = False
    overlay.change(doc, 0, layers)
    doc.save()                                                                        # xrefs are renumbered here
    again = Document(path)
    assert [x["visible"] for x in overlay.read(again.doc, 0)] == [False, True]
    assert looks(again.doc) == [(0, 153, 0), (0, 153, 0), WHITE_PX]
    assert doc.undo() and doc.undo() and not doc.undo()
    assert looks(doc.doc) == [BLACK_PX, RED_PX, BLUE_PX]


def test_at_least_two_sheets():
    with pytest.raises(ValueError, match="at least two"):
        overlay.add_page(fitz.open(), [{"source": drawing(), "page": 0}])


# ---- the windows ----
@pytest.fixture
def app():
    from PyQt5.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def pump(app, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def test_overlay_from_the_window(app, tmp_path):
    pytest.importorskip("numpy")
    from openrevu import overlay_ui
    from openrevu.gui import Main
    from tests.test_compare_marks import sheet
    old, new = str(tmp_path / "old.pdf"), str(tmp_path / "new.pdf")
    sheet().save(old)
    sheet(shift=(21, -13), line=False).save(new)
    before = open(old, "rb").read(), open(new, "rb").read()
    w = Main(old)
    w.resize(1300, 900)
    w.show()
    pump(app)
    w.doc.set_scale(Scale("ft", 0.5), page=0)
    dlg = overlay_ui.OverlayDialog(w)
    dlg.add_pages()
    dlg.source.set_path(new)
    dlg.add_pages()
    assert len(dlg.layers) == 2 and dlg.create_button.isEnabled()
    dlg.create()                                          # lines the second sheet up in the background
    pump(app)
    made = w.doc
    assert made.path is None and made.modified and not made.undo() and made.page_count == 1
    assert made.scale_for(0).unit_per_pt == 0.5
    pix = fitz.open("pdf", made.doc.tobytes())[0].get_pixmap(matrix=fitz.Matrix(3, 3))
    r, g, blue = pix.pixel(1050, 2100)                    # the removed line, in the first sheet's colour only
    assert r > 200 and g < 60 and blue < 60
    number = [pix.pixel(x, y) for x in range(1200, 1400, 2) for y in range(2210, 2250, 2)]
    assert any(max(p) < 60 for p in number)               # the sheet numbers of both lie on each other
    assert w.layer_list.count() == 2

    # a new page in the current document is one undo step
    w.show_canvas(next(c for c in w.canvases() if c.doc.path == old))
    base = w.doc
    base.modified = False
    steps = len(base._undo)
    dlg = overlay_ui.OverlayDialog(w)
    dlg.add_pages()
    dlg.source.set_path(new)
    dlg.add_pages()
    dlg.layers[1]["align"] = "none"
    dlg.output.setCurrentIndex(1)
    dlg.create()
    pump(app)
    assert base.page_count == 2 and len(base._undo) == steps + 1 and w.layer_list.count() == 2
    assert (open(old, "rb").read(), open(new, "rb").read()) == before

    # a layer switched off in the Layers panel stays off when the other window is used
    w.layer_list.item(0).setCheckState(0)
    pump(app)
    edit = overlay_ui.LayersDialog(w, base, 1)
    assert [x["visible"] for x in edit.layers] == [False, True]
    edit.reject()
    w.undo()
    edit = overlay_ui.LayersDialog(w, base, 1)
    edit.layers[0]["color"] = (0, 0.6, 0)
    edit.apply()
    assert overlay.read(base.doc, 1)[0]["color"] == (0, 0.6, 0) and len(base._undo) == steps + 2
    w.undo()
    w.undo()
    assert base.page_count == 1
    for c in w.canvases():
        c.doc.modified = False
    w.close()
