"""Rectangles, ellipses, text boxes, stamps and pictures at any angle."""
import math

import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W

from openrevu._util import undo_step
from openrevu import arrange, flip, markup_io, markup_shapes as ms, selection, turn
from openrevu.core import Document, Scale
from openrevu.gui import Main
from openrevu.stamp_library import Stamp, StampLibrary

KINDS = ("square", "circle", "hatch", "text", "stamp", "picture")


def make(path, rotation=0, crop=False, pages=1):
    d = fitz.open()
    for _ in range(pages):
        p = d.new_page(width=600, height=800)
        if crop:
            p.set_cropbox((30, 40, 580, 760))
        p.set_rotation(rotation)
    d.save(path)
    return str(path)


def add(d, kind, tmp_path):
    rect = (150, 200, 330, 280)
    if kind == "square":
        d.add_rect(0, rect, width=3, fill=(0, 1, 0), opacity=.5)
    elif kind == "circle":
        d.add_ellipse(0, rect, width=3)
    elif kind == "hatch":
        d.add_rect(0, rect)
        ms.set_hatch(d.markups()[-1], "diagonal")
    elif kind == "text":
        d.add_text(0, rect, "Turned words\nsecond line")
    elif kind == "stamp":
        StampLibrary(str(tmp_path / "lib")).place(d, Stamp("A", lines=("APPROVED",)), 0, rect)
    else:
        pix = fitz.Pixmap(fitz.csRGB, (0, 0, 90, 40), False)
        pix.clear_with(60)
        pix.save(str(tmp_path / "p.png"))
        d.add_image_stamp(0, rect, str(tmp_path / "p.png"))
    return d.markups()[-1]


def bytes_of(path_or_doc, tmp_path):
    """A fresh rendering of page 1 from a freshly saved and reopened copy (MuPDF caches images)."""
    out = str(tmp_path / "shot.pdf")
    path_or_doc.doc.save(out)
    with fitz.open(out) as d:
        return d[0].get_pixmap(dpi=72)


def inked(pix):
    return [(x, y) for y in range(pix.height) for x in range(pix.width) if pix.pixel(x, y) != (255, 255, 255)]


def bbox(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


def near(a, b, tol=2.5):
    assert [v for v in a] == pytest.approx([v for v in b], abs=tol)


@pytest.mark.parametrize("rotation,crop", [(0, False), (90, True), (180, False), (270, True)])
@pytest.mark.parametrize("kind", KINDS)
def test_turn_save_reopen_and_back(tmp_path, kind, rotation, crop):
    d = Document(make(tmp_path / "a.pdf", rotation, crop))
    add(d, kind, tmp_path)
    d.set_scale(Scale("ft", .5))
    m = d.markups()[0]
    start = bytes_of(d, tmp_path)
    upright = inked(start)
    was = turn.box(m)
    middle = turn.centre(m)
    steps = len(d._undo)

    arrange.set_rotation(d, m, 30)
    assert len(d._undo) == steps + 1
    out = str(tmp_path / "o.pdf")
    d.save(out)
    d = Document(out)
    m = d.markups()[0]
    assert arrange.rotation(m) == 30 and m.kind in turn.BOXED
    near(turn.box(m), was, .02)
    spun = [turn.turned((x + .5, y + .5), middle, 30) for x, y in upright]
    near(bbox(inked(bytes_of(d, tmp_path))), bbox(spun))

    a = m.annot
    a.update()                                          # anything that redraws it keeps the turn
    assert turn.angle(d.markups()[0]) == 30
    near(bbox(inked(bytes_of(d, tmp_path))), bbox(spun))

    arrange.set_rotation(d, d.markups()[0], 0)
    m = d.markups()[0]
    assert turn.angle(m) == 0 and d.doc.xref_get_key(m.xref, "OR_Turn")[0] == "null"
    near(m.rect, was, .02)


@pytest.mark.parametrize("kind", ("square", "text", "stamp"))
def test_many_small_turns_do_not_drift(tmp_path, kind):
    d = Document(make(tmp_path / "a.pdf", 90, True))
    add(d, kind, tmp_path)
    m = d.markups()[0]
    m.annot.update()
    base = bytes_of(d, tmp_path).samples
    was = d.markups()[0].rect
    for _ in range(360):
        arrange.rotate(d, [d.markups()[0]], 1)
    assert turn.angle(d.markups()[0]) == 0
    near(d.markups()[0].rect, was, 1e-3)
    assert bytes_of(d, tmp_path).samples == base


def test_lines_remember_their_angle_and_return(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_polygon(0, [(100, 100), (220, 110), (130, 190)])
    start = d.markups()[0].points()
    assert arrange.rotation(d.markups()[0]) == 0
    for _ in range(7):
        arrange.rotate(d, [d.markups()[0]], 13)
    assert arrange.rotation(d.markups()[0]) == 91
    arrange.set_rotation(d, d.markups()[0], 0)
    for a, b in zip(d.markups()[0].points(), start):
        near(a, b, .01)


def test_refusals_say_why_and_leave_no_undo_step(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_rect(0, (100, 100, 200, 140))
    d.add_note(0, (300, 300), "note")
    d.add_highlight(0, (100, 400, 200, 420))
    ms.set_locked(d.markups()[0])
    steps = len(d._undo)
    for m, word in zip(d.markups(), ("locked", "Notes", "highlighting")):
        with pytest.raises(ValueError, match=word):
            arrange.set_rotation(d, m, 20)
    assert len(d._undo) == steps


def test_editing_a_turned_markup_keeps_it_turned(tmp_path):
    d = Document(make(tmp_path / "a.pdf", 90, True))
    add(d, "text", tmp_path)
    arrange.set_rotation(d, d.markups()[0], 40)
    ms.set_text(d.markups()[0], "Other words")
    ms.format_text(d.markups()[0], size=20)
    m = d.markups()[0]
    assert m.comment == "Other words" and turn.angle(m) == 40
    near(turn.box(m), (150, 200, 330, 280), .02)

    was, anchor = turn.box(m), turn.corners(m)[0]
    m.resize(was + (0, 0, 40, 30))                      # along its own sides: the far corner stays put
    m = d.markups()[0]
    near((turn.box(m).width, turn.box(m).height), (was.width + 40, was.height + 30), .02)
    near(turn.corners(m)[0], anchor, .02)
    middle = turn.centre(m)
    m.move(25, -10)
    near(turn.centre(d.markups()[0]), (middle[0] + 25, middle[1] - 10), .02)
    assert turn.angle(d.markups()[0]) == 40


def test_measurements_stay_those_of_the_shape(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.set_scale(Scale("ft", .5))
    d.add_ellipse_area(0, (100, 100, 300, 200))
    area = d.markups()[0].measurement()[1]
    arrange.set_rotation(d, d.markups()[0], 33)
    m = d.markups()[0]
    assert d.markups()[0].measurement()[1] == pytest.approx(area, rel=1e-3)
    m = d.markups()[0]
    m.resize(turn.box(m) + (0, 0, 100, 0))              # half as wide again
    m = d.markups()[0]
    assert m.measurement()[1] == pytest.approx(area * 299 / 199, rel=.02) and turn.angle(m) == 33
    outline = m.outline()
    assert max(p[1] for p in outline) - min(p[1] for p in outline) > 150    # the outline leans


def test_hit_testing_and_selection_follow_the_outline(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_rect(0, (100, 200, 300, 220))
    arrange.set_rotation(d, d.markups()[0], 45)
    m = d.markups()[0]
    inside = turn.turned((110, 210), (200, 210), 45)
    corner = (m.rect.x1 - 3, m.rect.y0 + 3)             # in the bounds, far from the shape
    assert d.markup_at(0, inside) is not None and d.markup_at(0, corner) is None
    assert selection.touches(fitz.Rect(*corner, corner[0] + 1, corner[1] + 1), m) is False
    assert selection.encloses(m.rect + (-1, -1, 1, 1), m)


@pytest.mark.parametrize("kind", KINDS)
def test_copies_carry_the_angle(tmp_path, kind):
    d = Document(make(tmp_path / "a.pdf", pages=2))
    add(d, kind, tmp_path)
    arrange.set_rotation(d, d.markups()[0], 25)
    was = turn.box(d.markups()[0])
    data = ms.copy_markup(d.markups()[0])
    assert data["turn"] == 25 and turn.angle(d.markups()[0]) == 25          # copying changes nothing
    ms.paste_markup(d, 1, data)
    other = d.markups(page_no=1)[0]
    assert turn.angle(other) == 25
    near(turn.box(other), was, 1)
    ms.duplicate(d.markups()[0])
    assert [turn.angle(m) for m in d.markups(page_no=0)] == [25, 25]
    arrange.set_rotation(d, d.markups(page_no=0)[1], 50)                    # the copy turns by itself
    assert [turn.angle(m) for m in d.markups(page_no=0)] == [25, 50]


def test_multi_rotate_offset_same_size_flip(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_rect(0, (100, 100, 200, 140))
    d.add_rect(0, (300, 100, 340, 140))
    steps = len(d._undo)
    arrange.rotate(d, d.markups(), 30)
    assert len(d._undo) == steps + 1 and [turn.angle(m) for m in d.markups()] == [30, 30]
    arrange.same_size(d, d.markups(), "size")
    near((turn.box(d.markups()[0], inner=True).width, turn.box(d.markups()[0], inner=True).height), (40, 40), .1)
    assert turn.angle(d.markups()[0]) == 30
    arrange.offset(d, [d.markups()[0]], 10, 1)
    new = d.markups()[-1]
    near((turn.box(new, inner=True).width, turn.box(new, inner=True).height), (60, 60), .1)
    assert turn.angle(new) == 30
    with undo_step(d):
        flip.Flip([d.markups()[0]], True)(d.markups()[0])
    assert turn.angle(d.markups()[0]) == 330


def test_cropping_a_turned_picture(tmp_path):
    from openrevu import pictures
    d = Document(make(tmp_path / "a.pdf"))
    add(d, "picture", tmp_path)
    arrange.set_rotation(d, d.markups()[0], 90)
    m = d.markups()[0]
    was = turn.box(m)
    pictures.crop(m, .5, 0, 0, 0)
    m = d.markups()[0]
    assert turn.angle(m) == 90 and turn.box(m).width == pytest.approx(was.width / 2, abs=.1)
    near(turn.centre(m), (turn.turned(((was.x0 + was.width * .75), (was.y0 + was.y1) / 2),
                                      ((was.x0 + was.x1) / 2, (was.y0 + was.y1) / 2), 90)), .1)
    pictures.restore(d.markups()[0])
    near(turn.box(d.markups()[0]), was, .1)


@pytest.mark.parametrize("name", ["m.xfdf", "m.json"])
def test_export_and_import_keep_the_angle(tmp_path, name):
    d = Document(make(tmp_path / "a.pdf", pages=1))
    d.add_rect(0, (150, 200, 330, 280))
    arrange.set_rotation(d, d.markups()[0], 30)
    out = str(tmp_path / name)
    markup_io.export(d, d.markups(), out)
    other = Document(make(tmp_path / "b.pdf"))
    markup_io.import_file(other, out)
    m = other.markups()[0]
    assert turn.angle(m) == 30
    near(turn.box(m), turn.box(d.markups()[0]), 1)


@pytest.fixture
def win(tmp_path):
    w = Main(make(tmp_path / "a.pdf"))
    w.show(); w.resize(1300, 900)
    W.QApplication.processEvents()
    w.cv.set_zoom(1.0)
    W.QApplication.processEvents()
    yield w
    for cv in w.canvases():
        cv.doc.modified = False
    w.close()


def spot(w, x, y):
    return w.cv.mapFromScene(w.cv._to_scene(0, (x, y)))


def test_window_field_handle_and_refusal(win):
    w = win
    w.doc.add_rect(0, (100, 200, 300, 260))
    w.cv.invalidate(); w.set_tool("Select")
    w.cv.select(w.doc.markups()[0]); w._load_props()
    assert w.p_turn.isVisibleTo(w) and w.p_turn.value() == 0
    steps = len(w.doc._undo)
    w.p_turn.setValue(-90)
    assert turn.angle(w.doc.markups()[0]) == 270 and w.p_turn.value() == 270 and len(w.doc._undo) == steps + 1
    w.undo()
    assert turn.angle(w.doc.markups()[0]) == 0

    w.cv.select(w.doc.markups()[0])
    at = w.cv.mapFromScene(w.cv._turn_spot)
    end = spot(w, 260, 230)                                              # a quarter turn clockwise
    v = w.cv.viewport()
    QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, pos=at)
    QtTest.QTest.mouseMove(v, end)
    QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, QtCore.Qt.ShiftModifier, end)
    assert turn.angle(w.doc.markups()[0]) == 90
    near(turn.box(w.doc.markups()[0], inner=True), (100, 200, 300, 260), .1)

    # the resize handle sits on the turned corner and drags along the markup's own sides
    m = w.doc.markups()[0]
    w.cv.select(m)
    corner = turn.corners(m, grow=3 / w.cv.zoom)[2]
    a = spot(w, *corner)
    b = spot(w, corner[0], corner[1] + 40)                               # down the page is along the width now
    width, height = turn.box(m).width, turn.box(m).height
    QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, pos=a)
    QtTest.QTest.mouseMove(v, b)
    QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, pos=b)
    now = turn.box(w.doc.markups()[0])
    assert now.width == pytest.approx(width + 40, abs=2) and now.height == pytest.approx(height, abs=2)

    m = w.doc.markups()[0]
    ms.set_locked(m)
    w.cv.invalidate(); w.cv.select(w.doc.markups()[0]); w._load_props()
    w.p_turn.setValue(10)
    assert turn.angle(w.doc.markups()[0]) == 90 and "locked" in w.statusBar().currentMessage()
    assert w.p_turn.value() == 90


def test_window_text_box_is_typed_upright(win):
    w = win
    w.doc.add_text(0, (150, 300, 330, 360), "words")
    arrange.set_rotation(w.doc, w.doc.markups()[0], 90)
    w.cv.invalidate(); w.set_tool("Select")
    w.cv.edit_text(w.doc.markups()[0])
    job = w.cv._text_job
    near(job["rect"], (150, 300, 330, 360), .05)
    w.cv.text_editor.selectAll()
    w.cv.text_editor.insertPlainText("new words")
    assert w.cv.commit_text()
    m = w.doc.markups()[0]
    assert m.comment == "new words" and turn.angle(m) == 90


def test_window_several_show_mixed_and_turn_together(win):
    w = win
    w.doc.add_rect(0, (100, 100, 200, 140))
    w.doc.add_rect(0, (100, 300, 200, 340))
    arrange.set_rotation(w.doc, w.doc.markups()[0], 20)
    w.cv.invalidate(); w.set_tool("Select")
    w.cv.select_all(); w._load_props()
    assert "mixed" in w.p_turn.specialValueText()
    steps = len(w.doc._undo)
    w.p_turn.setValue(45)
    assert [turn.angle(m) for m in w.doc.markups()] == [45, 45] and len(w.doc._undo) == steps + 1


def test_tool_chest_keeps_the_angle_of_shapes_and_measurements(tmp_path):
    from openrevu import toolchest
    d = Document(make(tmp_path / "a.pdf", 90, True))
    d.set_scale(Scale("ft", .5))
    d.add_ellipse_area(0, (100, 100, 300, 180))
    d.add_rect(0, (100, 300, 200, 340))
    arrange.rotate(d, d.markups(), 35)
    tool = toolchest.group_snapshot(d.markups())
    assert [p["turn"] for p in tool["parts"]] == [35, 35]
    near((tool["parts"][1]["rect"][2] - tool["parts"][1]["rect"][0], 0), (turn.box(d.markups()[1]).width, 0), .5)
    before = len(d.markups())
    toolchest.place_tool(d, 0, (320, 400), tool)
    new = d.markups()[before:]
    assert [turn.angle(m) for m in new] == [35, 35]
    assert new[0].measurement()[1] == pytest.approx(d.markups()[0].measurement()[1], rel=1e-3)


def test_a_legend_is_not_turned(tmp_path):
    from openrevu import legends
    d = Document(make(tmp_path / "a.pdf"))
    d.add_rect(0, (100, 100, 200, 140))
    legend = legends.add_legend(d, 0, (50, 500))
    with pytest.raises(ValueError, match="legend"):
        arrange.set_rotation(d, legend, 30)


def test_a_polygon_turned_with_others_later_turns_about_its_own_middle(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    d.add_polygon(0, [(100, 100), (220, 110), (130, 190)])
    d.add_polygon(0, [(300, 300), (420, 310), (330, 390)])
    arrange.rotate(d, d.markups(), 40)

    def middle():
        r = arrange.extent(d.markups()[0])
        return (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2

    was = middle()
    assert arrange.centre_of(d.markups()[:1]) == pytest.approx(was, abs=.01)
    arrange.set_rotation(d, d.markups()[0], 70)
    near(middle(), was, 30)          # the bounds of a turned triangle shift; about the group's middle it would fly off
    assert arrange.rotation(d.markups()[0]) == 70
    arrange.set_rotation(d, d.markups()[0], 40)
    near(middle(), was, .01)


def test_tool_chest_file_and_tool_set_keep_turn_and_count_stamp(tmp_path):
    from openrevu import count_art, tool_files, toolchest
    d = Document(make(tmp_path / "a.pdf"))
    lib = StampLibrary(str(tmp_path / "lib"))
    lib.add(Stamp("Lamp", lines=("LAMP",)))
    d.add_count(0, (100, 100), group="Lamps", symbol="stamp", art=count_art.from_library(lib, "Lamp", d, 0))
    d.add_rect(0, (100, 300, 200, 340))
    arrange.set_rotation(d, d.markups()[1], 35)
    path = str(tmp_path / "chest.json")
    chest = toolchest.ToolChest(path)
    for name, m in zip(("lamp", "box"), d.markups()):
        chest.add(name, m)
    chest = toolchest.ToolChest(path)
    tools = dict(chest.tools())
    out = str(tmp_path / "set.json")
    tool_files.export_set(out, "mine", tools)
    _, _, imported, result = tool_files.import_tools(out)
    assert not result.skipped
    other = Document(make(tmp_path / "b.pdf"))
    for source in (tools, imported):
        for name in ("lamp", "box"):
            toolchest.place_tool(other, 0, (50 if source is tools else 300, 50 if name == "lamp" else 500), source[name])
    assert [turn.angle(m) for m in other.markups()] == [0, 35, 0, 35]
    assert sum(m.measurement() is not None for m in other.markups()) == 2
