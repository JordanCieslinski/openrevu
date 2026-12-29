"""Radius measurements, area cut-outs and sketch to scale: the core, and the real window."""
import math

import fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtWidgets as W  # noqa: E402

from openrevu import markup_shapes as ms, takeoff_model  # noqa: E402
from openrevu.core import Document, Scale, parse_length  # noqa: E402
from openrevu.gui import TOOL_GROUPS  # noqa: E402
from openrevu.measure_shapes import MEASURE_SHAPES, parse_legs, parse_size  # noqa: E402
from openrevu.toolchest import ToolChest, snapshot  # noqa: E402

from .test_markup_tools_ui import Qt, at, click, double, drag, key, marks, one, pump, win  # noqa: E402,F401

FOOT = Scale("ft", 1 / 12)                    # 12 pt on paper is one foot
SQUARE = fitz.Rect(100, 100, 220, 220)        # 10 ft x 10 ft


def blank(rotation=0, crop=None, scale=FOOT):
    d = Document()
    page = d.doc.new_page(width=612, height=792)
    if crop:
        page.set_cropbox(fitz.Rect(crop))
    page.set_rotation(rotation)
    d.set_scale(scale)
    return d


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def value(d, subject):
    return next(m for m in d.markups() if m.subject == subject).measurement()[1]


def label(d, subject):
    m = next(m for m in d.markups() if m.subject == subject)
    return next(c.comment for c in m._children_markups() if c.subject == "Label")


def get(d, subject):
    return next(m for m in d.markups() if m.subject == subject)


def mid(pts):
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


# ---------- typed sizes ----------
@pytest.mark.parametrize("text, feet", [
    ("12'", 12), ("12'-6\"", 12.5), ("12' 6 1/2\"", 12 + 6.5 / 12), ('6"', .5), ('6 1/2"', 6.5 / 12), ("12′6″", 12.5),
    ("12.5", 12.5), ("12.5 ft", 12.5), ("12ft 6in", 12.5), ("150 in", 12.5), ("2 yd", 6),
    ("3.5m", 3.5 / .3048), ("3500mm", 3.5 / .3048), ("35 cm", .35 / .3048)])
def test_lengths(text, feet):
    assert parse_length(text, "ft") == pytest.approx(feet)


def test_lengths_in_a_metric_scale():
    assert parse_length("2.5", "m") == 2.5
    assert parse_length("250cm", "m") == pytest.approx(2.5)
    assert parse_length("1'", "mm") == pytest.approx(304.8)


@pytest.mark.parametrize("text", ["", "abc", "-3", "0", "0'", "1/0\"", "12''x", "nan", "inf", "1e9", "3 4", "5 km"])
def test_bad_lengths(text):
    with pytest.raises(ValueError):
        parse_length(text, "ft")


def test_sizes_and_legs():
    assert parse_size("12' x 8'6\"", "ft") == (12, 8.5)
    assert parse_size("3.5m by 2000mm", "m") == pytest.approx((3.5, 2))
    assert parse_legs("10' < 0, 8 @ 90; 6\" at 180°", "ft") == [(10, 0), (8, 90), (.5, 180)]
    for text in ("12'", "1x2x3", "x 8'"):
        with pytest.raises(ValueError):
            parse_size(text, "ft")
    for text in ("10'", "10' < north", "10 < 900"):
        with pytest.raises(ValueError):
            parse_legs(text, "ft")


# ---------- radius ----------
def test_radius_from_centre_and_edge_survives_edits_and_files(tmp_path):
    d = blank()
    d.add_radius(0, (200, 200), (260, 200))
    assert get(d, "Radius").measurement() == ("radius", 5.0, "ft")
    assert label(d, "Radius") == "R 5.00 ft"
    d.set_unit_style("feet-inches")
    assert label(d, "Radius") == "R 5'"
    assert d.takeoff() == {("radius", "ft"): 5.0}

    def line():
        return next(c for c in get(d, "Radius")._children_markups() if c.subject == "Radius line").points()

    for _ in range(5):
        get(d, "Radius").move(2, 3)
    assert line()[0] == pytest.approx((210, 215), abs=.1) and line()[1] == pytest.approx((270, 215), abs=.1)
    m = get(d, "Radius")
    m.resize(m.rect + (0, 0, m.rect.width, 5))                # still a circle
    m = get(d, "Radius")
    assert m.rect.width == pytest.approx(m.rect.height, abs=.1)
    grown = value(d, "Radius")
    assert grown == pytest.approx(10, abs=.2)
    assert math.dist(*line()) == pytest.approx(grown * 12, abs=.1)
    d.set_scale(Scale("ft", 1 / 6), recalculate=True)
    assert value(d, "Radius") == pytest.approx(grown * 2)

    m = get(d, "Radius")
    m.set_colors(stroke=(1, 0, 0))
    assert [tuple(c.annot.colors["stroke"]) for c in get(d, "Radius")._children_markups()
            if c.subject == "Radius line"] == [(1, 0, 0)]
    path = str(tmp_path / "r.pdf")
    d.save(path)
    again = Document(path)
    assert value(again, "Radius") == pytest.approx(grown * 2)
    assert [m.subject for m in again.markups()] == ["Radius"]
    csv_path = str(tmp_path / "r.csv")
    takeoff_model.export_csv(again, csv_path)
    assert "radius,ft" in open(csv_path, encoding="utf-8-sig").read()
    takeoff_model.export_xlsx(again, str(tmp_path / "r.xlsx"))
    again.delete(get(again, "Radius"))
    assert not list(again._page(0).annots())


@pytest.mark.parametrize("rotation, crop", [(0, None), (90, None), (270, (20, 30, 600, 780))])
def test_radius_arc_and_copies(tmp_path, rotation, crop):
    d = blank(rotation, crop)
    d.add_radius_arc(0, (100, 200), (160, 140), (220, 200))
    assert value(d, "Radius") == pytest.approx(5)
    d.add_radius(0, (300, 300), (300, 336), subject="Round")
    chest = ToolChest(str(tmp_path / "chest.json"))
    for name in ("Radius", "Round"):
        data = snapshot(get(d, name))
        ms.paste_markup(d, 0, data, (20, 20))
        chest.add(name, get(d, name))
        chest.place(d, name, 0, (300, 400))
    assert sorted(round(m.measurement()[1], 4) for m in d.markups()) == [3, 3, 3, 5, 5, 5]
    assert all(sum(c.subject == "Radius line" for c in m._children_markups()) == 1 for m in d.markups())


def test_radius_takes_the_viewport_scale_and_metric():
    d = blank(scale=Scale("m", 1 / 100))
    d.add_viewport(0, (300, 300, 500, 500), Scale("m", 1 / 10))
    d.add_radius(0, (400, 400), (450, 400), subject="In")
    d.add_radius(0, (100, 100), (150, 100), subject="Out")
    assert (value(d, "In"), value(d, "Out")) == (5, .5)
    assert label(d, "In") == "R 5.00 m"


def test_radius_refusals_change_nothing():
    d = blank()
    before = len(d._undo), d.generation
    for bad in (lambda: d.add_radius(0, (10, 10), (10, 10)),
                lambda: d.add_radius_arc(0, (100, 100), (150, 100), (200, 100))):
        with pytest.raises(ValueError):
            bad()
    assert (len(d._undo), d.generation) == before and not d.markups()


def test_a_shallow_arc_keeps_its_line_on_the_page():
    d = blank()
    d.add_radius_arc(0, (100, 100), (300, 102), (500, 100))
    line = next(c for c in get(d, "Radius")._children_markups() if c.subject == "Radius line").points()
    assert all(-2 <= v <= 795 for p in line for v in p)
    assert value(d, "Radius") > 100


# ---------- cut-outs ----------
def parent(d, kind):
    if kind == "ellipse":
        d.add_ellipse_area(0, SQUARE)
        return math.pi / 4 * 100, 1
    d.add_area(0, box(*SQUARE), depth=2 if kind == "volume" else None, subject="Area")
    return (200, 2) if kind == "volume" else (100, 1)


@pytest.mark.parametrize("kind", ["polygon", "ellipse", "volume"])
@pytest.mark.parametrize("rotation", [0, 90])
def test_cutouts_through_every_edit(tmp_path, kind, rotation):
    d = blank(rotation)
    gross, depth = parent(d, kind)
    d.add_cutout(get(d, "Area"), box(136, 136, 160, 160))     # 2 ft x 2 ft
    net = gross - 4 * depth
    unit = "ft³" if kind == "volume" else "ft²"

    def check(want, hole=None):
        assert value(d, "Area") == pytest.approx(want, rel=1e-3)
        assert label(d, "Area") == f"{value(d, 'Area'):.2f} {unit}"
        (cut,) = get(d, "Area").cutouts()
        if hole:
            xs, ys = zip(*cut.points())
            assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx(hole, abs=.1)

    check(net, (136, 136, 160, 160))
    for _ in range(5):
        get(d, "Area").move(4, 2)
    check(net, (156, 146, 180, 170))
    m = get(d, "Area")
    r = m.rect
    m.resize(fitz.Rect(r.x0, r.y0, r.x0 + 2 * r.width, r.y0 + 2 * r.height))
    scaled = value(d, "Area")
    assert scaled == pytest.approx(net * 4, rel=.03)
    d.recalculate_measurements()
    assert value(d, "Area") == pytest.approx(scaled, rel=1e-6)
    d.set_scale(Scale("ft", 1 / 24), recalculate=True)
    check(scaled / 4)                     # area a quarter; a volume keeps its real depth
    chest = ToolChest(str(tmp_path / "chest.json"))
    ms.paste_markup(d, 0, snapshot(get(d, "Area")), (10, 10))
    chest.add("a", get(d, "Area"))
    chest.place(d, "a", 0, (20, 20))
    assert [len(m.cutouts()) for m in d.markups()] == [1, 1, 1]
    assert [m.measurement()[1] for m in d.markups()] == pytest.approx([scaled / 4] * 3, rel=1e-3)
    path = str(tmp_path / "c.pdf")
    d.save(path)
    d = Document(path)
    m = d.markups()[0]
    steps = len(d._undo)
    d.delete(m.cutouts()[0])
    assert len(d._undo) == steps + 1
    m = d.markups()[0]
    assert not m.cutouts()
    assert m.measurement()[1] == pytest.approx(scaled / 4 * gross / net, rel=1e-3)


def test_kept_values_stay_in_their_own_scale():
    d = blank()
    parent(d, "polygon")
    d.set_scale(Scale("ft", 1 / 24), recalculate=False)       # keep the old value
    d.add_cutout(get(d, "Area"), box(136, 136, 160, 160))
    assert value(d, "Area") == pytest.approx(96)


def test_other_viewers_never_see_the_area_without_its_holes():
    d = blank()
    parent(d, "polygon")
    assert d.doc.xref_get_key(get(d, "Area").xref, "IT")[0] == "name"
    d.add_cutout(get(d, "Area"), box(136, 136, 160, 160))
    assert d.doc.xref_get_key(get(d, "Area").xref, "IT")[0] == "null"
    d.delete(get(d, "Area").cutouts()[0])
    assert d.doc.xref_get_key(get(d, "Area").xref, "IT")[0] == "name"


@pytest.mark.parametrize("hole, why", [
    (box(200, 200, 240, 240), "outside"), (box(400, 400, 420, 420), "outside"), (box(130, 130, 150, 150), "overlap"),
    (box(100, 100, 220, 220), "overlap|whole"), ([(110, 110), (130, 130), (130, 110), (110, 130)], "cross|area"),
    ([(110, 110), (130, 110), (150, 110)], "area")])
def test_bad_cutouts_are_refused_without_a_step(hole, why):
    d = blank()
    parent(d, "polygon")
    d.add_cutout(get(d, "Area"), box(136, 136, 160, 160))
    before = len(d._undo), d.generation, value(d, "Area")
    with pytest.raises(ValueError, match=why):
        d.add_cutout(get(d, "Area"), hole)
    assert (len(d._undo), d.generation, value(d, "Area")) == before


def test_a_box_around_an_ellipse_is_not_inside_it():
    d = blank()
    parent(d, "ellipse")
    with pytest.raises(ValueError, match="outside"):
        d.add_cutout(get(d, "Area"), box(102, 102, 130, 130))


def test_locks_and_cutouts_alone():
    d = blank()
    parent(d, "polygon")
    d.add_cutout(get(d, "Area"), box(136, 136, 160, 160))
    cut = get(d, "Area").cutouts()[0]
    for edit in (lambda: cut.move(1, 1), lambda: cut.reshape(box(1, 1, 9, 9)), lambda: cut.set_subject("x"),
                 lambda: snapshot(cut)):
        with pytest.raises(ValueError):
            edit()
    ms.set_locked(get(d, "Area"))
    for edit in (lambda: d.delete(get(d, "Area").cutouts()[0]),
                 lambda: d.add_cutout(get(d, "Area"), box(110, 110, 120, 120))):
        with pytest.raises(ValueError, match="locked"):
            edit()
    assert value(d, "Area") == pytest.approx(96)


def test_vertex_edits_may_not_leave_a_cutout_outside():
    d = blank()
    parent(d, "polygon")
    d.add_cutout(get(d, "Area"), box(190, 110, 214, 134))
    with pytest.raises(ValueError, match="outside"):
        get(d, "Area").reshape(box(100, 100, 180, 220))
    assert value(d, "Area") == pytest.approx(96)
    get(d, "Area").reshape(box(100, 100, 244, 220))
    assert value(d, "Area") == pytest.approx(116)


# ---------- the real window ----------
def use(w, tool, scale=FOOT):
    if scale:
        w.doc.set_scale(scale)
    w.set_tool(tool)
    pump()


def undo_redo(w):
    """One Undo takes the last action away, one Redo brings it back."""
    def state():
        return sorted((m.subject, m.measurement(), len(m._children_markups())) for m in marks(w))
    now = state()
    w.undo()
    pump()
    before = state()
    assert before != now
    w.redo()
    pump()
    assert state() == now
    return before


def test_every_tool_is_in_the_measure_group_and_menu(win):
    assert MEASURE_SHAPES <= set(TOOL_GROUPS["Measure"])
    menu = next(a.menu() for a in win.menuBar().actions() if a.text() == "&Measure")
    subs = [a.text() for a in menu.actions() if a.menu()]
    assert subs == ["Radius", "Cut out of an area", "Sketch to scale"]
    for tool in sorted(MEASURE_SHAPES):
        win.set_tool(tool)
        assert win.cv.tool == tool and not win.tool_actions[tool].icon().isNull()


def test_radius_with_the_mouse(win):
    use(win, "Radius")
    click(win, 300, 300)
    click(win, 360, 300)
    assert value(win.doc, "Radius") == pytest.approx(5, abs=.1)
    assert win.cv.tool == "Select"
    assert undo_redo(win) == []
    assert "Radius" in win.totals.text()
    use(win, "Radius", None)
    drag(win, (150, 500), (150, 524))                    # or press at the centre and drag out
    assert len(marks(win)) == 2
    use(win, "Radius3", None)
    for p in ((100, 200), (160, 140), (220, 200)):
        click(win, *p)
    assert len(marks(win)) == 3
    assert marks(win)[-1].measurement()[1] == pytest.approx(5, abs=.1)


def test_radius_collinear_points_give_a_message(win):
    use(win, "Radius3")
    steps = len(win.doc._undo)
    for x in (100, 200, 300):
        click(win, x, 200)
    assert not marks(win) and len(win.doc._undo) == steps
    assert "in a line" in win.statusBar().currentMessage()


def test_cutout_tools_with_the_mouse(win, tmp_path):
    win.cv.set_zoom(1.0)                 # a click is on a whole pixel: here that is a whole point
    win.doc.set_scale(FOOT)
    win.doc.add_rect_area(0, fitz.Rect(100, 100, 340, 340), subject="Area")      # 400 ft²
    win.cv.invalidate()
    use(win, "CutRect", None)
    drag(win, (112, 112), (136, 136))
    assert value(win.doc, "Area") == pytest.approx(396, abs=.5)
    undo_redo(win)
    use(win, "CutEllipse", None)
    drag(win, (148, 112), (196, 160))
    assert value(win.doc, "Area") == pytest.approx(396 - math.pi * 4, abs=.5)
    use(win, "CutPolygon", None)
    for p in ((220, 220), (268, 220), (268, 268)):
        click(win, *p)
    double(win, 220, 268)
    left = 396 - math.pi * 4 - 16
    assert value(win.doc, "Area") == pytest.approx(left, abs=.5)
    use(win, "CutPolygon", None)
    for p in ((290, 290), (320, 290), (320, 320)):
        click(win, *p)
    key(win.cv, Qt.Key_Return)
    assert len(get(win.doc, "Area").cutouts()) == 4

    # click the area, then a hole in it: Delete restores the quantity
    win.set_tool("Select")
    click(win, 120, 300)
    assert win.cv.selected.subject == "Area"
    click(win, 124, 124)
    assert win.cv.selected.is_cutout
    before = value(win.doc, "Area")
    key(win.cv, Qt.Key_Delete)
    assert value(win.doc, "Area") == pytest.approx(before + 4, abs=.5)
    assert len(get(win.doc, "Area").cutouts()) == 3
    undo_redo(win)

    path = str(tmp_path / "saved.pdf")
    win.doc.save(path)
    assert len(get(Document(path), "Area").cutouts()) == 3


def test_cutout_menu_refusals_and_selected_area(win):
    win.doc.set_scale(FOOT)
    win.doc.add_rect_area(0, fitz.Rect(100, 100, 340, 340), subject="Under")
    win.doc.add_rect_area(0, fitz.Rect(200, 200, 440, 440), subject="Over")
    win.cv.invalidate()
    use(win, "CutRect", None)
    drag(win, (224, 224), (248, 248))                    # nothing selected: the topmost area
    assert (value(win.doc, "Over"), value(win.doc, "Under")) == pytest.approx((396, 400), abs=.5)
    win.set_tool("Select")
    click(win, 120, 120)
    use(win, "CutRect", None)
    drag(win, (284, 284), (308, 308))                    # the selected one
    assert value(win.doc, "Under") == pytest.approx(396, abs=.5)
    steps = len(win.doc._undo)
    use(win, "CutRect", None)
    drag(win, (320, 120), (380, 150))
    assert "outside" in win.statusBar().currentMessage() and len(win.doc._undo) == steps
    win.cv.select(None)
    use(win, "CutRect", None)
    drag(win, (500, 500), (540, 540))
    assert "inside an area" in win.statusBar().currentMessage() and len(win.doc._undo) == steps
    under = get(win.doc, "Under")
    menu = win.build_context_menu(under, 0, (290, 290))
    next(a for a in menu.actions() if a.text() == "Delete cutout").trigger()
    assert value(win.doc, "Under") == pytest.approx(400, abs=.5)


def enter(w, *texts):
    entry = w.cv.sketch_entry
    assert entry is not None and entry.isVisible()
    for text in texts:
        entry.line.setText(text)
        key(entry.line, Qt.Key_Return)


def drawn(m):
    return tuple(m._inner()) if m.kind in ("Square", "Circle") else None


@pytest.mark.parametrize("rotation", [0, 90])
def test_sketch_rectangle_and_ellipse(win, rotation):
    if rotation:
        win.doc.rotate_pages([0], rotation)
        win.cv.reload()
    use(win, "SketchRect")
    click(win, 100, 100)
    enter(win, "12' x 8'6\"")
    assert drawn(one(win, "Rectangle")) == pytest.approx((100, 100, 244, 202), abs=1)
    assert win.cv.sketch_entry is None and win.cv.tool == "Select"
    assert undo_redo(win) == []
    use(win, "SketchEllipse", None)
    click(win, 300, 300)
    enter(win, "4 x 2")
    assert drawn(one(win, "Ellipse")) == pytest.approx((300, 300, 348, 324), abs=1)


def test_sketch_lines_and_polygons(win):
    use(win, "SketchLine")
    click(win, 100, 400)
    enter(win, "10' < 0")
    assert not marks(win)                                 # nothing until it is finished
    enter(win, "5' < 90", "")
    pts = one(win, "Polyline").points()
    assert pts[1] == pytest.approx((pts[0][0] + 120, pts[0][1]), abs=1)
    assert pts[2] == pytest.approx((pts[0][0] + 120, pts[0][1] - 60), abs=1)
    assert undo_redo(win) == []
    use(win, "SketchPolygon", None)
    click(win, 300, 500)
    enter(win, "10<0, 10<90, 10<180", "")
    assert len(one(win, "Polygon").points()) == 4
    use(win, "SketchPolygon", None)
    click(win, 300, 700)
    win.cv.sketch_entry.measure.setChecked(True)
    enter(win, "10<0; 10<90; 10<180; 10<270", "")        # back to the start: no doubled corner
    assert value(win.doc, "Area") == pytest.approx(100, abs=.1)
    assert len(get(win.doc, "Area").points()) == 4


def test_sketch_metric_viewport_and_measurement(win):
    win.doc.set_scale(Scale("m", 1 / 100))
    win.doc.add_viewport(0, (300, 300, 600, 600), Scale("m", 1 / 20))
    use(win, "SketchRect", None)
    click(win, 350, 350)
    enter(win, "3m x 2000mm")
    assert drawn(one(win, "Rectangle")) == pytest.approx((350, 350, 410, 390), abs=1)
    use(win, "SketchRect", None)
    click(win, 50, 50)
    win.cv.sketch_entry.measure.setChecked(True)
    enter(win, "2 x 1.5")
    assert value(win.doc, "Area") == pytest.approx(3, abs=.01)


def test_sketch_bad_input_and_escape(win):
    use(win, "SketchRect")
    steps = len(win.doc._undo)
    click(win, 100, 100)
    for bad in ("", "12'", "a x b", "0 x 5", "99999 x 5"):
        enter(win, bad)
        assert win.cv.sketch_entry is not None and win.cv.drawing()
    assert not marks(win) and len(win.doc._undo) == steps
    key(win.cv.sketch_entry.line, Qt.Key_Escape)
    assert win.cv.sketch_entry is None and not win.cv.drawing()
    use(win, "SketchPolygon", None)
    click(win, 100, 100)
    enter(win, "10 < 0", "")                              # one side is not a polygon
    assert win.cv.sketch_entry is not None and not marks(win)
    win.set_tool("Select")
    assert win.cv.sketch_entry is None


def test_sketch_asks_for_a_scale(win, monkeypatch):
    answers = iter(["Engineering · 1″ = 10′", "This page"])
    monkeypatch.setattr(W.QInputDialog, "getItem", lambda *a, **k: (next(answers), True))
    use(win, "SketchRect", None)
    click(win, 100, 100)
    assert win.doc.scale_for(0).unit_per_pt == pytest.approx(10 / 72)
    enter(win, "20 x 10")
    assert drawn(one(win, "Rectangle")) == pytest.approx((100, 100, 244, 172), abs=1)


def test_sketch_without_a_scale_is_cancelled(win, monkeypatch):
    monkeypatch.setattr(W.QInputDialog, "getItem", lambda *a, **k: ("", False))
    use(win, "SketchRect", None)
    click(win, 100, 100)
    assert win.cv.sketch_entry is None and not marks(win)


def test_split_view_pane(win):
    win.doc.set_scale(FOOT)
    win.split_view(Qt.Horizontal)
    pump()
    other = next(c for c in win.canvases() if c is not win.cv) if len(win.canvases()) > 1 else win.cv
    win.set_tool("Radius")
    from PyQt5 import QtTest
    for p in ((150, 150), (174, 150)):
        QtTest.QTest.mouseClick(other.viewport(), Qt.LeftButton,
                                pos=other.mapFromScene(other._to_scene(0, p)))
        pump()
    assert value(win.doc, "Radius") == pytest.approx(2, abs=.2)


def test_recorded_sketch_must_agree_with_the_scale_at_the_click(win):
    win.doc.set_scale(FOOT)
    win.doc.add_viewport(0, (100, 100, 200, 200), Scale("ft", 1 / 6))
    use(win, "SketchRect", None)
    click(win, 180, 180)                                  # in the viewport, its middle outside it
    win.cv.sketch_entry.measure.setChecked(True)
    enter(win, "20 x 20")
    assert win.cv.sketch_entry is not None and not marks(win)
    assert "different scale" in win.cv.sketch_entry.label.text()
    win.cv.sketch_entry.measure.setChecked(False)
    enter(win, "20 x 20")                                 # a plain shape keeps the size at the click
    assert drawn(one(win, "Rectangle")) == pytest.approx((180, 180, 300, 300), abs=1)


def test_sketch_scale_changed_while_the_box_is_open(win):
    use(win, "SketchLine")
    click(win, 100, 400)
    enter(win, "10 < 0")
    win.doc.set_scale(Scale("ft", 1 / 6))
    enter(win, "")
    pts = one(win, "Line").points()
    assert pts[1][0] - pts[0][0] == pytest.approx(60, abs=1)


def test_sketch_checkbox_click_keeps_the_keyboard_in_the_box(win):
    from PyQt5 import QtCore, QtTest
    win.doc.set_scale(Scale("m", 1 / 100))
    use(win, "SketchRect", None)
    click(win, 100, 100)
    entry = win.cv.sketch_entry
    QtTest.QTest.mouseClick(entry.measure, Qt.LeftButton, pos=QtCore.QPoint(8, entry.measure.height() // 2))
    assert entry.measure.isChecked() and W.QApplication.focusWidget() is entry.line
    QtTest.QTest.keyClicks(W.QApplication.focusWidget(), "3m x 2m")
    key(W.QApplication.focusWidget(), Qt.Key_Return)
    assert value(win.doc, "Area") == pytest.approx(6, abs=.02)


def test_feet_and_metres_convert_for_volume_depth(tmp_path):
    d = blank()
    d.add_area(0, box(*SQUARE), depth=10, subject="Vol")                  # 10 ft x 10 ft x 10 ft
    chest = ToolChest(str(tmp_path / "chest.json"))
    chest.add("v", get(d, "Vol"))
    cubic_metres = 1000 * .3048 ** 3
    other = blank(scale=Scale("m", .3048 / 12))                           # the same drawing, in metres
    chest.place(other, "v", 0, (100, 100))
    assert value(other, "Vol") == pytest.approx(cubic_metres, rel=1e-3)
    d.set_scale(Scale("m", .3048 / 12), recalculate=True)
    assert value(d, "Vol") == pytest.approx(cubic_metres)
