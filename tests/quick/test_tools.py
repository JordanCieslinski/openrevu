import math

import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt

from conftest import PAGES, Hand

SHIFT = Qt.ShiftModifier.value
pages = pytest.mark.parametrize("opened", PAGES, indirect=True, ids=lambda o: "-".join(map(str, o.values())) or "plain")


def box(m):
    return tuple(m.rect)


def near(a, b, tol=3.0):
    assert all(abs(x - y) <= tol for x, y in zip(a, b)), (a, b)


def only(hand, pno=0):
    items = hand.markups(pno)
    assert len(items) == 1, [m.kind for m in items]
    return items[0]


@pages
@pytest.mark.parametrize("tool, kind, subject", [("rectangle", "Square", "Rectangle"), ("ellipse", "Circle", "Ellipse"),
                                                 ("cloud", "PolyLine", "Cloud")])
def test_box_tools_draw_where_dragged(opened, tool, kind, subject):
    hand = Hand(opened)
    opened.setTool(tool)
    hand.drag((100, 120), (220, 200))
    m = only(hand)
    assert (m.kind, m.subject) == (kind, subject)
    near(box(m), (100, 120, 220, 200), 8 if tool == "cloud" else 2)


@pages
@pytest.mark.parametrize("tool, subject", [("line", "Line"), ("arrow", "Arrow")])
def test_lines_by_drag_and_by_two_clicks(opened, tool, subject):
    hand = Hand(opened)
    opened.setTool(tool)
    hand.drag((100, 120), (220, 180))
    assert opened.tool == "pan"
    opened.setTool(tool)
    hand.click((100, 220))
    hand.click((240, 260))
    first, second = hand.markups()
    assert first.subject == second.subject == subject
    near(sum(first.points(), ()), (100, 120, 220, 180), 1)
    near(sum(second.points(), ()), (100, 220, 240, 260), 1)


@pages
def test_pen_follows_the_pointer(opened):
    hand = Hand(opened)
    opened.setTool("pen")
    hand.drag((100, 100), (200, 160), via=[(130, 150), (160, 110)])
    stroke = only(hand).points()[0]
    near(stroke[0], (100, 100), 1)
    near(stroke[-1], (200, 160), 1)
    assert len(stroke) == 4


@pages
@pytest.mark.parametrize("tool", ["polygon", "area", "perimeter"])
def test_point_by_point_tools(opened, tool):
    hand = Hand(opened)
    opened.setTool(tool)
    corners = [(100, 100), (220, 100), (220, 190), (100, 190)]
    for p in corners:
        hand.click(p)
    hand.click(corners[0])                              # clicking the first point closes the shape
    m = only(hand)
    assert m.kind == "Polygon"
    for got, want in zip(m.points(), corners):
        near(got, want, 1)
    if tool == "area":
        kind, value, unit = m.measurement()
        assert kind == "area" and value == pytest.approx(120 * 90 * opened.document.scale.unit_per_pt ** 2, rel=.02)
    if tool == "perimeter":
        assert m.measurement()[1] == pytest.approx(420 * opened.document.scale.unit_per_pt, rel=.02)


def test_enter_finishes_and_escape_abandons(opened):
    hand = Hand(opened)
    opened.setTool("area")
    for p in [(100, 100), (200, 100), (200, 180)]:
        hand.click(p)
    opened.finish()
    assert only(hand).measurement()[0] == "area" and opened.tool == "pan"
    opened.setTool("area")
    hand.click((300, 300))
    opened.escape()
    assert opened.tool == "area" and not opened.overlay["preview"]
    opened.escape()
    assert opened.tool == "pan" and len(hand.markups()) == 1


@pages
def test_length_shows_a_running_value_and_calibration_sets_the_scale(opened):
    hand = Hand(opened)
    opened.setTool("calibrate")
    asked = []
    opened.scaleRequested.connect(asked.append)
    hand.drag((100, 100), (244, 100))
    assert asked and "2.00 in" in asked[0]
    assert opened.calibrate("nonsense", "ft")
    assert opened.calibrate("12' 0\"", "ft") == ""
    assert opened.document.scale_for(0).unit_per_pt == pytest.approx(12 / 144, rel=.01)
    opened.setTool("length")
    hand.click((100, 200))
    opened.pointerMoved(*hand.at((172, 200)))
    assert opened.overlay["label"].startswith("6'") and len(opened.overlay["preview"]) == 2
    hand.click((172, 200))
    m = only(hand)
    assert m.measurement() == ("length", pytest.approx(6, rel=.01), "ft")


@pages
def test_count_places_a_mark(opened):
    hand = Hand(opened)
    opened.setTool("count")
    hand.click((150, 140))
    m = only(hand)
    assert m.measurement()[0] == "count"
    r = m.rect
    near(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2), (150, 140), 2)


@pages
def test_highlight_covers_the_text(opened):
    hand = Hand(opened)
    page = opened.document.doc[0]
    word = page.search_for("Alpha")[0] * page.rotation_matrix
    opened.setTool("highlight")
    hand.drag((word.x0 + 1, word.y0 + 1), (word.x1 - 1, word.y1 - 1))
    m = only(hand)
    assert m.kind == "Highlight" and fitz.Rect(m.rect).contains((word.tl + word.br) / 2)


@pages
def test_text_note_and_callout_are_typed_in_place(opened):
    hand = Hand(opened)
    opened.setTool("text")
    hand.drag((100, 120), (260, 170))
    assert opened.textEdit["active"] and not hand.markups()
    opened.commitText("Verify")
    m = only(hand)
    assert (m.kind, m.comment) == ("FreeText", "Verify")
    near(box(m)[:2], (100, 120), 3)
    assert m.rect.width < 45 and m.rect.height < 22        # as big as the word, not as what was dragged
    opened.setTool("note")
    hand.click((300, 100))
    opened.commitText("A note")
    assert [x.kind for x in hand.markups()] == ["FreeText", "Text"]
    opened.setTool("callout")
    hand.click((110, 300))                              # the tip
    hand.drag((200, 250), (330, 290))
    opened.commitText("See detail")
    leader = [x for x in hand.markups() if x.kind == "Line"][0]
    near(leader.points()[-1], (110, 300), 1)
    opened.setTool("select")
    text = [x for x in hand.markups() if x.comment == "See detail"][0]
    r = text.rect
    hand.click(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
    assert opened.selection["count"] == 2               # the box and its leader move together


def test_empty_text_adds_nothing(opened):
    hand = Hand(opened)
    opened.setTool("text")
    hand.drag((100, 120), (260, 170))
    opened.commitText("   ")
    assert not hand.markups() and not opened.modified


@pages
def test_select_move_resize_and_undo(opened):
    hand = Hand(opened)
    opened.setTool("rectangle")
    hand.drag((100, 100), (180, 160))
    opened.setTool("select")
    hand.click((140, 130))
    assert opened.selection["kind"] == "Rectangle" and len(opened.overlay["handles"]) == 8
    original = box(only(hand))
    steps = len(opened.document._undo)
    hand.drag((140, 130), (190, 160))
    near(box(only(hand)), [original[0] + 50, original[1] + 30, original[2] + 50, original[3] + 30], 1)
    assert len(opened.document._undo) == steps + 1
    r = only(hand).rect
    hand.drag((r.x1, r.y1), (r.x1 + 40, r.y1 + 20))     # the bottom right handle
    near(box(only(hand)), [r.x0, r.y0, r.x1 + 40, r.y1 + 20], 1.5)
    opened.run("undo")
    opened.run("undo")
    near(box(only(hand)), original, .5)
    opened.run("redo")
    near(box(only(hand)), [original[0] + 50, original[1] + 30, original[2] + 50, original[3] + 30], 1)


@pages
def test_vertex_handle_reshapes_a_measurement(opened):
    hand = Hand(opened)
    opened.setTool("area")
    for p in [(100, 100), (200, 100), (200, 200), (100, 200)]:
        hand.click(p)
    opened.finish()
    opened.setTool("select")
    hand.click((150, 180))
    before = only(hand).measurement()[1]
    hand.drag((200, 200), (260, 200))
    after = only(hand).measurement()[1]
    assert after == pytest.approx(before * 1.3, rel=.02)
    near(only(hand).points()[2], (260, 200), 1)


def test_marquee_shift_click_delete_and_duplicate(opened):
    hand = Hand(opened)
    opened.lockTool("rectangle")                       # three in a row
    hand.drag((100, 100), (140, 140))
    hand.drag((200, 100), (240, 140))
    hand.drag((100, 220), (140, 260))
    opened.setTool("select")
    hand.drag((80, 80), (260, 160))
    assert opened.selection["count"] == 2
    hand.click((120, 240), modifiers=SHIFT)
    assert opened.selection["count"] == 3
    hand.click((120, 240), modifiers=SHIFT)
    assert opened.selection["count"] == 2
    opened.run("duplicate")
    assert len(hand.markups()) == 5 and opened.selection["count"] == 2
    opened.run("delete")
    assert len(hand.markups()) == 3 and not opened.selection
    opened.run("undo")
    assert len(hand.markups()) == 5
    hand.click((550, 350))
    assert not opened.selection


def test_duplicate_of_a_measurement_keeps_its_value(opened):
    hand = Hand(opened)
    opened.setTool("length")
    hand.drag((100, 100), (220, 100))
    opened.setTool("select")
    hand.click((160, 100))
    opened.run("duplicate")
    a, b = hand.markups()
    assert a.measurement() == b.measurement()


def test_dragging_past_the_page_stays_on_it(opened):
    hand = Hand(opened)
    opened.setTool("rectangle")
    hand.drag((500, 300), (900, 700))
    r = only(hand).rect
    assert r.x1 <= opened.document.doc[0].rect.x1 + 2 and r.y1 <= opened.document.doc[0].rect.y1 + 2
    assert math.isfinite(r.x0)


@pytest.mark.parametrize("opened", [{"pages": 3}], indirect=True)
def test_zoom_keeps_the_point_under_the_pointer(opened):
    view = opened.view
    view.set_zoom(2.0)
    view.go_to(1)
    before = view.to_world(400, 300)
    view.zoom_at(1.5, 400, 300)
    assert view.to_world(400, 300) == pytest.approx(before, abs=1.5)
    assert view.currentPage == 1
    view.page_step(1)
    assert view.currentPage == 2
