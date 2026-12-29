import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W

from openrevu import arrange, arrange_ui, markup_shapes
from openrevu.core import Document, Scale
from openrevu.gui import Main


def make(path, rotation=0, crop=False):
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    if crop:
        p.set_cropbox((30, 40, 580, 760))
    p.set_rotation(rotation)
    d.save(path)
    return str(path)


def points(m):
    return [tuple(round(v, 1) for v in p) for p in m.points()]


def box(r):
    return tuple(round(v, 1) for v in r)


def drawn(path, x, y):
    """The colour of a fresh rendering at a point: is there ink within a point of it?"""
    with fitz.open(path) as d:
        pix = d[0].get_pixmap(clip=fitz.Rect(x - 2, y - 2, x + 2, y + 2))
        return any(pix.pixel(i, j) != (255, 255, 255) for i in range(pix.width) for j in range(pix.height))


def test_offset_geometry():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert arrange.offset_points(square, True, 2, 1) == [(-2, -2), (12, -2), (12, 12), (-2, 12)]
    assert arrange.offset_points(square[::-1], True, 2, 1) == [(-2, 12), (12, 12), (12, -2), (-2, -2)]
    assert arrange.offset_points(square, True, 2, -1) == [(2, 2), (8, 2), (8, 8), (2, 8)]
    assert arrange.offset_points([(0, 0), (10, 0)], False, 3, 1) == [(0, -3), (10, -3)]
    assert arrange.offset_points([(10, 0), (0, 0)], False, 3, 1) == [(10, -3), (0, -3)]
    assert arrange.offset_points([(0, 0), (0, 10)], False, 3, -1) == [(3, 0), (3, 10)]
    for bad in ((square, True, 6, -1), ([(0, 0), (10, 0), (0, .1)], False, 2, 1)):
        with pytest.raises(ValueError):
            arrange.offset_points(*bad)


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_offset_rotate_and_multiply_recompute_and_undo(tmp_path, rotation):
    d = Document(make(tmp_path / "a.pdf", rotation, crop=True))
    d.set_scale(Scale("ft", 0.5))
    d.add_area(0, [(100, 100), (200, 100), (200, 200), (100, 200)])
    m = d.markups()[0]
    arrange.offset(d, [m], 10, 1)
    old, new = d.markups()
    assert points(new) == [(90, 90), (210, 90), (210, 210), (90, 210)]
    assert new.measurement()[1] == pytest.approx(60 ** 2) and old.measurement()[1] == pytest.approx(50 ** 2)
    assert new._children_markups()[0].comment == d.fmt(*new.measurement())
    assert d.undo() and len(d.markups()) == 1

    d.add_line(0, (100, 300), (200, 300))
    line = d.markups()[1]
    arrange.rotate(d, [line], 90)
    assert points(d.markups()[1]) == [(150, 250), (150, 350)]
    out = str(tmp_path / "o.pdf"); d.save(out)
    d = Document(out)
    assert drawn(out, 150, 260) and not drawn(out, 120, 300)
    d.add_length(0, [(100, 400), (200, 400)])
    arrange.rotate(d, [d.markups()[2]], 30)
    assert d.markups()[2].measurement()[1] == pytest.approx(50, abs=.01)
    assert d.undo() and points(d.markups()[2]) == [(100, 400), (200, 400)]

    before = len(d.markups())
    made, failed = arrange.multiply(d, [d.markups()[2]], 2, 3, 10, 40)
    assert (made, failed) == (5, 0) and len(d.markups()) == before + 5
    assert sorted({points(x)[0] for x in d.markups()[before - 1:]}) == [
        (x, y) for x in (100, 210, 320) for y in (400, 440)]
    assert all(x.measurement()[1] == pytest.approx(50) for x in d.markups()[before - 1:])
    assert d.undo() and len(d.markups()) == before


def test_rectangles_rotate_by_quarter_turns_and_others_are_refused(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_rect(0, (100, 100, 200, 140))
    d.add_text(0, (300, 300, 400, 340), "text")
    rect, text = d.markups()
    inner = box(arrange.extent(rect))
    for bad in ((rect, 45), (text, 90)):
        with pytest.raises(ValueError):
            arrange.rotate(d, [bad[0]], bad[1])
    steps = len(d._undo)
    with pytest.raises(ValueError):
        arrange.rotate(d, [rect, text], 90)
    assert len(d._undo) == steps
    arrange.rotate(d, [d.markups()[0]], 90)
    r = arrange.extent(d.markups()[0])
    assert (r.width, r.height) == pytest.approx((40, 100), abs=.1)
    assert d.undo() and box(arrange.extent(d.markups()[0])) == inner


def test_same_size(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_rect(0, (100, 100, 200, 140))
    d.add_line(0, (100, 300), (130, 330))
    d.add_rect(0, (300, 100, 350, 180))
    a, line, b = d.markups()
    assert arrange.same_size(d, [a, line, b], "size") == (2, 0)
    for m in d.markups():
        r = arrange.extent(m)
        assert (r.width, r.height) == pytest.approx((50, 80), abs=.1)
    assert d.undo()
    assert arrange.extent(d.markups()[0]).width == pytest.approx(100, abs=.1)


@pytest.fixture
def win(tmp_path):
    w = Main(make(tmp_path / "a.pdf"))
    w.show(); w.resize(1300, 900)
    W.QApplication.processEvents()
    yield w
    for cv in w.canvases():
        cv.doc.modified = False
    w.close()


def vp(w, pno, x, y):
    return w.cv.mapFromScene(w.cv._to_scene(pno, (x, y)))


def test_window_commands_handle_and_locked(win, monkeypatch):
    w = win
    w.doc.add_line(0, (100, 300), (200, 300))
    w.cv.invalidate(); w.set_tool("Select")
    w.cv.select(w.doc.markups()[0])
    spot = w.cv.mapFromScene(w.cv._turn_spot)
    v = w.cv.viewport()
    centre = vp(w, 0, 150, 300)
    end = QtCore.QPoint(centre.x() + 60, centre.y())                  # a quarter turn clockwise
    QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, pos=spot)
    QtTest.QTest.mouseMove(v, end)
    QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, QtCore.Qt.ShiftModifier, end)
    assert points(w.doc.markups()[0]) == [(150, 250), (150, 350)] and len(w.cv.selection) == 1
    w.undo()
    assert points(w.doc.markups()[0]) == [(100, 300), (200, 300)]

    monkeypatch.setattr(arrange_ui, "ask_offset", lambda *a: ("1in", 1))
    w.cv.select(w.doc.markups()[0]); w.offset_markups()
    assert len(w.doc.markups()) == 2
    w.undo()
    monkeypatch.setattr(arrange_ui, "ask_multiply", lambda *a: (3, 1, "0", "1"))
    w.cv.select(w.doc.markups()[0]); w.multiply_markups()
    assert len(w.doc.markups()) == 3 and "2 copies" in w.statusBar().currentMessage()
    w.undo()
    assert len(w.doc.markups()) == 1

    m = w.doc.markups()[0]
    markup_shapes.set_locked(m)
    w.cv.invalidate(); w.cv.select(w.doc.markups()[0])
    assert w.cv._turn_spot is None
    for fn in (w.rotate_markups, lambda: w.same_size_markups("size")):
        fn()
        assert "locked" in w.statusBar().currentMessage()


def test_sequence_labels_number_themselves_and_renumber(win, monkeypatch):
    from openrevu import sequences, sequences_ui
    w = win
    monkeypatch.setattr(sequences_ui, "ask_numbering", lambda *a: sequences.Numbering("A-", 101, 1, 3))
    w.sequence_settings()
    w.set_tool("Sequence")
    for x in (300, 100, 200):
        QtTest.QTest.mouseClick(w.cv.viewport(), QtCore.Qt.LeftButton, pos=vp(w, 0, x, 200))
    assert [m.comment for m in w.doc.markups()] == ["A-101", "A-102", "A-103"] and w.cv.tool == "Sequence"
    w.undo()
    QtTest.QTest.mouseClick(w.cv.viewport(), QtCore.Qt.LeftButton, pos=vp(w, 0, 200, 200))
    assert w.doc.markups()[-1].comment == "A-103"
    w.set_tool("Select")
    w.cv._set_selection(list(w.doc.markups()))
    monkeypatch.setattr(sequences_ui, "ask_numbering", lambda *a: sequences.Numbering("B", 10, 5, 4))
    w.renumber_markups()
    by_x = [m.comment for m in sorted(w.doc.markups(), key=lambda m: m.rect.x0)]
    assert by_x == ["B0010", "B0015", "B0020"], w.statusBar().currentMessage()
    w.undo()
    assert sorted(m.comment for m in w.doc.markups()) == ["A-101", "A-102", "A-103"]
    out = w.doc.path.replace(".pdf", "-s.pdf"); w.doc.save(out)
    assert sequences.next_number(Document(out), sequences.Numbering("A-", 101, 1, 3)) == 104


def test_numbering_is_checked():
    from openrevu.sequences import Numbering
    assert Numbering("A-", 1, 1, 3).text(7) == "A-007"
    for bad in (("", 1, 0, 1), ("x" * 41, 1, 1, 1), ("a\nb", 1, 1, 1), ("", 1, 1, 13)):
        with pytest.raises(ValueError):
            Numbering(*bad)


def _styled(d, m, **style):
    from openrevu.markup_style import apply_style
    apply_style(d.markups()[-1], **style)


ZIG = [(100, 200), (200, 180), (260, 260)]
KINDS = {
    "arc": lambda d, f: d.add_arc(0, *f(ZIG)),
    "dimension": lambda d, f: d.add_dimension(0, *f(ZIG[:2]), "12 ft"),
    "cloud polygon": lambda d, f: d.add_cloud_polygon(0, f(ZIG)),
    "highlighter": lambda d, f: d.add_highlighter(0, f(ZIG)),
    "pen": lambda d, f: d.add_freehand(0, f(ZIG)),
    "hatched": lambda d, f: (d.add_polygon(0, f(ZIG)), markup_shapes.set_hatch(d.markups()[-1], "diagonal")),
    "arrowed": lambda d, f: (d.add_polyline(0, f(ZIG)), _styled(d, None, start="Open arrow", end="Open arrow",
                                                                  pattern="Dashed")),
}


def _pixels(path):
    with fitz.open(path) as d:
        return d[0].get_pixmap().samples


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("rotation", [0, 90])
def test_rotated_drawings_look_as_if_drawn_there(tmp_path, kind, rotation):
    build = KINDS[kind]
    d = Document(make(tmp_path / "a.pdf", rotation, crop=True))
    build(d, lambda pts: pts)
    centre = arrange.centre_of(d.markups())
    arrange.rotate(d, d.markups(), 30)
    turned = str(tmp_path / "t.pdf"); d.save(turned)
    want = Document(make(tmp_path / "b.pdf", rotation, crop=True))
    build(want, lambda pts: [arrange.turned(p, centre, 30) for p in pts])
    there = str(tmp_path / "w.pdf"); want.save(there)
    a, b = _pixels(turned), _pixels(there)
    different = sum(x != y for x, y in zip(a, b))
    ink = sum(y != 255 for y in b)
    assert different <= ink * .08, (different, ink)
    for doc, out in ((d, turned), (want, there)):
        e = Document(out)
        e.markups()[0].set_width(3)
        e.save(out.replace(".pdf", "2.pdf"))
    a, b = _pixels(turned.replace(".pdf", "2.pdf")), _pixels(there.replace(".pdf", "2.pdf"))
    assert sum(x != y for x, y in zip(a, b)) <= sum(y != 255 for y in b) * .08


@pytest.mark.parametrize("side", [1, -1])
def test_offset_of_an_area_keeps_its_cutouts(tmp_path, side):
    d = Document(make(tmp_path / "a.pdf"))
    d.set_scale(Scale("ft", 1))
    hole = [(140, 140), (160, 140), (160, 160), (140, 160)]
    d.add_area(0, [(100, 100), (200, 100), (200, 200), (100, 200)], cutouts=[hole])
    arrange.offset(d, [d.markups()[0]], 10, side)
    areas = [m for m in d.markups() if m.kind == "Polygon" and not m.is_cutout]
    holes = [c for m in areas for c in m._children_markups() if c.is_cutout]
    assert len(areas) == 2 and len(holes) == 2
    assert [points(h) for h in holes] == [[(140, 140), (160, 140), (160, 160), (140, 160)]] * 2
    edge = 100 + 20 * side
    assert areas[1].measurement()[1] == pytest.approx(edge ** 2 - 400)
    assert areas[0].measurement()[1] == pytest.approx(100 ** 2 - 400)
    steps = len(d._undo)
    with pytest.raises(ValueError):
        arrange.offset(d, [d.markups()[0]], 45, -1)
    assert len(d._undo) == steps and len([m for m in d.markups() if m.kind == "Polygon"]) == 2


@pytest.mark.parametrize("dashes", [None, "Dashed"])
def test_a_moved_line_draws_its_arrows_once(tmp_path, dashes):
    from openrevu import markup_style as style

    def made(dx):
        f = fitz.open()
        f.new_page(width=600, height=400)
        path = str(tmp_path / f"{dx}.pdf")
        f.save(path)
        d = Document(path)
        d.add_polyline(0, [(100 + dx, 100), (200 + dx, 100), (200 + dx, 200)], (1, 0, 0), 2)
        end = [k for k, v in style.ENDPOINTS.items() if v][0]
        style.apply_style(d.markups()[0], start=end, end=end, pattern=dashes and [k for k, v in style.PATTERNS.items() if v][0])
        return d

    def pixels(d):
        return fitz.open("pdf", d._snapshot())[0].get_pixmap(dpi=144).samples

    d = made(0)
    d.markups()[0].move(50, 0)
    assert pixels(d) == pixels(made(50))
    m = d.markups()[0]
    m.set_width(6)
    d.markups()[0].set_width(2)
    assert pixels(d) == pixels(made(50))
