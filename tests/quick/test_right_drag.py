"""The right button with Pan: dragging it picks several markups."""
import pytest
from PySide6.QtCore import Qt

from conftest import LEFT, NONE, RIGHT, Hand

SHIFT = Qt.ShiftModifier


@pytest.fixture
def three(window):
    b = window.backend
    b.lockTool("rectangle")
    for x, y in ((100, 100), (200, 100), (100, 220)):
        window.hand.drag((x, y), (x + 40, y + 40))
    b.setTool("pan")
    b.clearSelection()
    window.settle()
    return window


def test_right_drag_picks_what_the_box_touches(three):
    w, b = three, three.backend
    before = b.view.sx, b.view.sy
    w.drag(w.point((80, 80)), w.point((260, 160)), RIGHT)
    assert b.selection["count"] == 2 and b.tool == "pan"
    assert (b.view.sx, b.view.sy) == pytest.approx(before) and not b.overlay["marquee"]
    was = [tuple(m.rect) for m in w.hand.markups()]
    w.drag(w.point((100, 120)), w.point((130, 140)))                  # and they move together
    moved = [tuple(m.rect) for m in w.hand.markups()]
    assert [a != c for a, c in zip(was, moved)] == [True, True, False]
    b.run("delete")
    assert len(w.hand.markups()) == 1


def test_it_starts_on_a_markup_and_shift_adds(three):
    w, b = three, three.backend
    w.drag(w.point((120, 120)), w.point((220, 130)), RIGHT)
    assert b.selection["count"] == 2
    assert b.pressRight(*w.hand.at((90, 210)), SHIFT.value)
    b.pointerMoved(*w.hand.at((120, 240)))
    assert len(b.overlay["marquee"]) == 4
    b.release(*w.hand.at((120, 240)))
    assert b.selection["count"] == 3
    w.drag(w.point((300, 250)), w.point((350, 280)), RIGHT)           # round nothing
    assert not b.selection


def test_a_right_click_alone_and_other_tools_do_nothing(three):
    w, b = three, three.backend
    w.drag(w.point((80, 80)), w.point((260, 160)), RIGHT)
    for _ in range(2):                                                # nor does a double one open the zoom box
        w.click(w.point((300, 250)), RIGHT)
    assert b.selection["count"] == 2 and not b.zoomBox["active"]
    b.setTool("rectangle")
    w.drag(w.point((80, 200)), w.point((260, 280)), RIGHT)
    assert len(w.hand.markups()) == 3 and b.tool == "rectangle"


def test_the_left_button_meanwhile_changes_nothing(three):
    from PySide6.QtTest import QTest
    w, b = three, three.backend
    QTest.mousePress(w.root, RIGHT, NONE, w.point((80, 80)))
    QTest.mouseMove(w.root, w.point((150, 120)))
    QTest.mousePress(w.root, LEFT, NONE, w.point((150, 120)))
    QTest.mouseRelease(w.root, LEFT, NONE, w.point((150, 120)))
    QTest.mouseMove(w.root, w.point((260, 160)))
    QTest.mouseRelease(w.root, RIGHT, NONE, w.point((260, 160)))
    w.settle()
    assert b.selection["count"] == 2
    before = b.view.sy
    b.view.zoom_at(2, 300, 300)
    w.drag(w.point((300, 250)), w.point((300, 200)))                  # Pan still pans
    assert b.view.sy != before
