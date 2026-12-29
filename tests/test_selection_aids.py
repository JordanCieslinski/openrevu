import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W

from openrevu import aids
from openrevu.core import Document, Scale
from openrevu.gui import Main


def make(path, rotation=0, crop=False):
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    p.draw_line((300, 500), (500, 500), width=.1)
    p.draw_rect((50, 600, 150, 700), color=None, fill=(0, 0, 0))
    if crop:
        p.set_cropbox((10, 20, 590, 780))
    p.set_rotation(rotation)
    d.save(path)
    return str(path)


@pytest.fixture
def win(tmp_path):
    w = Main(make(tmp_path / "a.pdf"))
    w.show(); w.resize(1300, 900)
    W.QApplication.processEvents()
    yield w
    for cv in w.canvases():
        cv.doc.modified = False
    w.close()


def vp(w, x, y, cv=None):
    cv = cv or w.cv
    return cv.mapFromScene(cv._to_scene(0, (x, y)))


def drag(w, a, b, modifiers=QtCore.Qt.ShiftModifier):
    v = w.cv.viewport()
    QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, modifiers, vp(w, *a))
    QtTest.QTest.mouseMove(v, vp(w, *b))
    QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, modifiers, vp(w, *b))


def chosen(w):
    return sorted(m.kind for m in w.cv.selection)


def snap(w, pt, modifiers=QtCore.Qt.NoModifier):
    return w.cv._precision(0, pt, modifiers)


def test_drag_direction_and_lasso(win):
    w = win
    w.doc.add_rect(0, (100, 100, 160, 160))
    w.doc.add_line(0, (200, 100), (300, 200))
    w.cv.invalidate(); w.set_tool("Select")
    drag(w, (80, 80), (250, 250))                      # to the right: only what is inside
    assert chosen(w) == ["Square"]
    w.cv.select(None)
    drag(w, (250, 250), (80, 80))                      # to the left: what it touches
    assert chosen(w) == ["Line", "Square"]
    w.cv.select(None)
    drag(w, (330, 110), (270, 130))                    # crosses the line's box but not on the line
    assert chosen(w) == []
    w.set_tool("Lasso")
    v = w.cv.viewport()
    ring = [(180, 80), (330, 80), (330, 230), (180, 230), (180, 90)]
    QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, pos=vp(w, *ring[0]))
    for p in ring[1:]:
        W.QApplication.sendEvent(v, QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(vp(w, *p)),
                                 QtCore.Qt.NoButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
    QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, pos=vp(w, *ring[-1]))
    assert chosen(w) == ["Line"] and w.cv.tool == "Select"


def test_grid_and_markup_snap(win):
    w = win
    assert not (w.aids.snap_grid or w.aids.snap_markups or w.aids.grid or w.aids.rulers)
    w.doc.set_scale(Scale("in", 1 / 72))
    w.doc.add_line(0, (103, 107), (203, 107))
    w.cv.invalidate(); w.set_tool("Line")
    assert snap(w, (101, 109)) == (101, 109)
    w.set_aid("snap_grid", True)
    assert snap(w, (101, 209)) == pytest.approx((72, 216))
    w.set_aid("snap_markups", True)
    assert snap(w, (101, 109)) == pytest.approx((103, 107), abs=.01)
    assert snap(w, (101, 109), QtCore.Qt.AltModifier) == (101, 109)
    drag(w, (101, 109), (101, 209), QtCore.Qt.NoModifier)
    line = w.doc.markups()[-1]
    assert [tuple(map(round, p)) for p in line.points()] == [(103, 107), (72, 216)]
    for key in ("grid", "rulers"):
        w.set_aid(key, True)
    W.QApplication.processEvents()
    assert w.cv._rulers[0].isVisible() and w.cv._rulers[2].text() == "in"
    assert not w.cv.viewport().grab().isNull() and not w.cv._rulers[0].grab().isNull()
    w.act_split.trigger()
    W.QApplication.processEvents()
    assert all(cv.aids is w.aids and cv._rulers for cv in w.canvases())
    w.set_aid("rulers", False)
    assert not any(cv._rulers[0].isVisible() for cv in w.canvases())


def shades(pix, x, y, zoom=2):
    return min(sum(pix.pixel(int(x * zoom) + i, int(y * zoom) + j)) for i in range(-3, 4) for j in range(-3, 4))


@pytest.mark.parametrize("rotation,crop", [(0, False), (90, True)])
def test_dim_and_thicken_change_the_screen_only(tmp_path, rotation, crop):
    d = Document(make(tmp_path / "a.pdf", rotation, crop))
    d.add_rect(0, (200, 200, 300, 300), color=(1, 0, 0), width=4)
    before = d.doc.tobytes(no_new_id=True)
    plain, dim = d.render(0, 2), aids.render(d, 0, 2, dim=True)
    assert (plain.width, plain.height) == (dim.width, dim.height)
    black = next((x, y) for x in range(0, plain.width, 7) for y in range(0, plain.height, 7)
                 if plain.pixel(x, y) == (0, 0, 0))
    assert sum(dim.pixel(*black)) > 3 * 150
    red = next((x, y) for x in range(plain.width) for y in range(0, plain.height, 3)
               if plain.pixel(x, y)[0] > 200 and plain.pixel(x, y)[1] < 60)
    assert dim.pixel(*red) == plain.pixel(*red)
    thick = aids.render(d, 0, 2, thick=True)
    ink = lambda p: sum(1 for v in p.samples[::3] if v < 200)
    assert ink(thick) > ink(plain)
    assert fitz.mupdf.fz_graphics_min_line_width() == 0
    part = aids.render(d, 0, 2, fitz.Rect(0, 0, 100, 100), dim=True)
    assert (part.x, part.y, part.width, part.height) == (0, 0, 200, 200)
    assert d.doc.tobytes(no_new_id=True) == before and d.render(0, 2).samples == plain.samples
