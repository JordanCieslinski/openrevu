"""Going back to Pan after placing, and the zoom box that a double-click with Pan opens."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest

from conftest import LEFT, NONE, Hand, pump
from test_point import SHIFT, double, double_in_window, mouse

ONCE = ["rectangle", "ellipse", "line", "arrow", "cloud", "highlight", "polygon", "note", "text", "callout"]


def place(b, tool):
    """One markup drawn the way the tool is used."""
    hand = Hand(b)
    if tool == "polygon":
        for p in [(100, 100), (220, 100), (220, 190), (100, 100)]:
            hand.click(p)
    elif tool == "note":
        hand.click((100, 100))
        b.commitText("words")
    elif tool == "callout":
        hand.click((60, 60))
        hand.drag((150, 120), (300, 170))
        b.commitText("words")
    else:
        hand.drag((100, 100), (260, 180))
        if tool == "text":
            b.commitText("words")


@pytest.mark.parametrize("tool", ONCE)
def test_after_placing_the_tool_is_pan_and_the_markup_selected(opened, tool):
    opened.setTool(tool)
    place(opened, tool)
    assert opened.tool == "pan" and opened.selection["one"] and opened.selectionPlaced
    made = {(m.page_no, m.xref) for m in opened.document.markups()}
    assert set(opened._selection) == made


@pytest.mark.parametrize("tool", ["pen", "length", "area", "perimeter", "count"])
def test_measuring_counting_and_the_pen_stay(opened, tool):
    hand = Hand(opened)
    opened.setTool(tool)
    if tool in ("area", "perimeter"):
        for p in [(100, 100), (220, 100), (220, 190), (100, 100)]:
            hand.click(p)
    elif tool == "count":
        hand.click((100, 100))
    else:
        hand.drag((100, 100), (260, 180))
    assert opened.document.markups() and opened.tool == tool and not opened.selection


def test_a_locked_tool_stays_until_another_is_chosen_or_escape(opened):
    hand = Hand(opened)
    opened.lockTool("rectangle")
    hand.drag((100, 100), (160, 140))
    hand.drag((200, 100), (260, 140))
    assert opened.tool == "rectangle" and opened.toolLocked and len(hand.markups()) == 2 and not opened.selection
    opened.setTool("rectangle")                        # choosing it again changes nothing
    assert opened.toolLocked
    opened.escape()
    assert opened.tool == "pan" and not opened.toolLocked
    opened.lockTool("rectangle")
    opened.setTool("ellipse")
    assert not opened.toolLocked
    hand.drag((100, 200), (160, 240))
    assert opened.tool == "pan"
    opened.lockTool("pan")
    assert not opened.toolLocked


def test_the_tool_stays_when_creating_fails_or_nothing_is_typed(opened, monkeypatch):
    hand = Hand(opened)
    opened.setTool("text")
    hand.drag((100, 100), (260, 180))
    opened.commitText("  ")
    assert opened.tool == "text"
    opened.setTool("rectangle")
    said = []
    opened.message.connect(said.append)
    monkeypatch.setattr("openrevu.quick.editor.create", lambda *a: (_ for _ in ()).throw(ValueError("no")))
    hand.drag((100, 100), (260, 180))
    assert said == ["no"] and opened.tool == "rectangle" and not opened.selection


def test_handles_work_in_pan_and_the_body_still_pans(opened):
    hand = Hand(opened)
    opened.setTool("rectangle")
    hand.drag((100, 100), (180, 160))
    r = hand.markups()[0].rect
    hand.drag((r.x1, r.y1), (r.x1 + 40, r.y1 + 20))
    grown = hand.markups()[0].rect
    assert opened.tool == "pan" and tuple(grown) == pytest.approx((r.x0, r.y0, r.x1 + 40, r.y1 + 20), abs=1.5)
    opened.view.set_zoom(3.0)
    before = opened.view.sx, opened.view.sy
    hand.drag((140, 100), (120, 90))                    # its outline, away from the handles
    assert (opened.view.sx, opened.view.sy) != before and tuple(hand.markups()[0].rect) == tuple(grown)


def test_the_click_that_commits_text_does_nothing_else(opened):
    hand = Hand(opened)
    opened.lockTool("text")
    hand.drag((100, 100), (260, 180))
    opened.setDraftText("words")
    hand.drag((300, 250), (420, 300))                   # would draw another box
    assert [m.comment for m in hand.markups()] == ["words"] and not opened.textEdit["active"]
    opened.setTool("text")
    opened.escape()
    opened.setTool("text")
    hand.drag((300, 250), (420, 320))
    opened.setDraftText("more")
    view = opened.view
    view.set_zoom(3.0)
    place_ = view.sx, view.sy
    opened.press(500, 500, 0)                           # text placed with an unlocked tool: now Pan
    opened.pointerMoved(400, 400)
    opened.release(400, 400)
    assert len(hand.markups()) == 2 and opened.tool == "pan" and (view.sx, view.sy) == place_
    assert opened.selection["comment"] == "more"        # not deselected by that click either


def test_calibrate_ends_in_pan(opened):
    hand = Hand(opened)
    opened.setTool("calibrate")
    hand.click((100, 100))
    hand.click((200, 100))
    assert opened.calibrate("10", "ft") == "" and opened.tool == "pan"


def test_the_zoom_box_closes(opened):
    view = opened.view
    view.set_zoom(3.0)

    def opened_box():
        opened.setTool("pan")
        double(opened, 430, 390)
        assert opened.zoomBox["active"]

    opened_box()
    zoom, place_ = view.zoom, (view.sx, view.sy)
    opened.press(100, 100, 0)                           # outside: nothing but closing
    opened.pointerMoved(200, 200)
    opened.release(200, 200)
    assert not opened.zoomBox["active"] and (view.zoom, view.sx, view.sy) == (zoom, *place_)
    opened.doubleClick(100, 100)                        # and a fast second click there opens nothing
    assert not opened.zoomBox["active"]
    for close in (opened.escape, lambda: opened.setTool("select"), lambda: view.scroll_by(0, 5000)):
        view.fit_page()
        view.set_zoom(8.0)
        opened_box()
        close()
        assert not opened.zoomBox["active"]
    view.fit_page()
    view.set_zoom(3.0)
    opened_box()
    view.scroll_by(5, 5)                                # still in sight: it stays
    assert opened.zoomBox["active"]


def test_dragging_in_the_zoom_box_zooms_about_its_point(opened):
    view = opened.view
    view.set_zoom(3.0)
    at = (430, 390)
    world = view.to_world(*at)
    double(opened, *at)
    opened.zoomBoxDrag(100)                             # up
    assert view.zoom == pytest.approx(6.0) and view.to_world(*at) == pytest.approx(world, abs=1)
    opened.zoomBoxDrag(-100)
    assert view.zoom == pytest.approx(3.0) and opened.zoomBox["active"]


def test_fast_steps_add_up(opened):
    view = opened.view
    view.set_zoom(2.0)
    double(opened, 430, 390)
    for _ in range(3):
        opened.zoomBoxStep(1)
    pump(lambda: not view._zoomer.isActive())
    assert view.zoom == pytest.approx(2.0 * 1.25 ** 3)


def test_a_double_click_that_finishes_something_opens_no_box(opened):
    hand = Hand(opened)
    opened.setTool("polygon")
    for p in [(100, 100), (220, 100)]:
        hand.click(p)
    double(opened, *hand.at((220, 190)))
    assert len(hand.markups()) == 1 and opened.tool == "pan" and not opened.zoomBox["active"]
    opened.clearSelection()
    at = hand.at((300, 250))
    opened.setTool("area")
    for p in [(100, 250), (200, 250), (200, 300)]:
        hand.click(p)
    opened.press(*at, 0)                                # first press still with Area
    opened.release(*at)
    opened.setTool("pan")
    opened.press(*at, 0)
    opened.doubleClick(*at, 0)
    opened.release(*at)
    assert not opened.zoomBox["active"]


def test_a_double_click_from_a_handle_opens_no_box_and_resizes_nothing(opened):
    hand = Hand(opened)
    opened.setTool("rectangle")
    hand.drag((100, 100), (180, 160))
    rect = tuple(hand.markups()[0].rect)
    double(opened, *hand.at((rect[2], rect[3])))
    assert not opened.zoomBox["active"] and tuple(hand.markups()[0].rect) == rect


def test_shift_no_longer_zooms(opened):
    zoom = opened.view.zoom
    double(opened, 430, 390, SHIFT)
    assert opened.zoomBox["active"] and opened.view.zoom == zoom


def test_the_zoom_box_in_the_window(window):
    w, b, view = window, window.backend, window.backend.view
    view.set_zoom(2.0)
    w.settle()
    world = view.to_world(700, 420)
    double_in_window(w, 700, 420)
    item = w.root.findChild(QObject, "zoomBox")
    assert item.property("visible") and (item.width(), item.height()) == (130, 256)
    assert w.centre(item) == QPoint(700, 420)
    plus = next(w.items(lambda i: i.objectName() == "zoomIn"))
    minus = next(w.items(lambda i: i.objectName() == "zoomOut"))
    at = w.centre(plus)
    double_in_window(w, at.x(), at.y())                 # two fast clicks are two steps, about the same point
    pump(lambda: not view._zoomer.isActive())
    assert view.zoom == pytest.approx(2.0 * 1.25 ** 2)
    assert (b.zoomBox["x"], b.zoomBox["y"]) == pytest.approx(world, abs=1)
    w.click(w.centre(minus))
    pump(lambda: not view._zoomer.isActive())
    assert view.zoom == pytest.approx(2.0 * 1.25)
    x, y = w.centre(item).x() + 40, w.centre(item).y()
    before = view.zoom
    mouse(w, QEvent.MouseButtonPress, x, y)             # drag up inside the box
    for step in range(10, 101, 10):
        mouse(w, QEvent.MouseMove, x, y - step, Qt.NoButton)
    mouse(w, QEvent.MouseButtonRelease, x, y - 100, held=Qt.NoButton)
    pump()
    assert view.zoom == pytest.approx(before * 2, rel=.02) and b.zoomBox["active"]
    w.click(QPoint(1000, 700))                          # outside
    assert not b.zoomBox["active"] and not item.property("visible")
    double_in_window(w, 300, 90)                        # near the top: kept in view, zooming where clicked
    assert item.property("visible") and item.property("y") >= 50
    assert (b.zoomBox["x"], b.zoomBox["y"]) == pytest.approx(view.to_world(300, 90), abs=1)
    w.key(Qt.Key_Escape)
    assert not b.zoomBox["active"]


def test_placing_text_in_the_window(window):
    w, b, view = window, window.backend, window.backend.view
    view.set_zoom(1.6)
    w.settle()
    w.key(Qt.Key_T)
    place_ = view.sx, view.sy
    # near the right, where the inspector will appear
    start = QPoint(900, 220)
    w.drag(start, start + QPoint(180, 80))
    assert b.textEdit["active"]
    for letter in "door":
        QTest.keyClick(w.root, letter)
    w.click(QPoint(500, 600))
    w.settle(30)
    assert b.tool == "pan" and b.selectionPlaced and b.overlay["handles"]
    assert (view.sx, view.sy) == place_                 # the page did not jump
    assert w.root.findChild(QObject, "inspector").property("visible")


def test_saving_keeps_what_was_just_placed(opened, tmp_path):
    opened.setTool("cloud")
    Hand(opened).drag((100, 100), (400, 200))
    opened.saveAs(str(tmp_path / "saved.pdf"))
    assert opened.selection["one"] and opened.selectionPlaced
    double(opened, 900, 700)                            # the first click deselects, the box puts it back
    assert opened.zoomBox["active"] and opened.selectionPlaced
