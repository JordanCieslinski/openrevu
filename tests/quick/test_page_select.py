"""Picking several pages in the sidebar."""
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from openrevu import page_clip

from conftest import NONE, RIGHT, make_pdf, pump

CTRL, SHIFT = Qt.ControlModifier, Qt.ShiftModifier


@pytest.fixture
def six(window, tmp_path):
    window.backend.openFile(make_pdf(tmp_path / "six.pdf", pages=6))
    window.settle(8)
    return window


def row(w, index):
    return next(w.items(lambda i: i.property("number") == str(index + 1)
                        and "Button" in i.metaObject().className()))


def click(w, index, modifiers=NONE, button=Qt.LeftButton):
    QTest.mouseClick(w.root, button, modifiers, w.centre(row(w, index)))
    w.settle(3)


def picked(w):
    return w.backend.page_tools.selected


def test_shift_and_ctrl_clicks_pick_pages_and_a_plain_click_goes_there(six):
    w = six
    click(w, 1)
    assert w.backend.view.currentPage == 1 and picked(w) == []
    click(w, 3, SHIFT)
    assert picked(w) == [1, 2, 3] and w.backend.view.currentPage == 1
    click(w, 2, CTRL)
    assert picked(w) == [1, 3]
    click(w, 4, CTRL)
    assert picked(w) == [1, 3, 4] and row(w, 4).property("picked") and not row(w, 2).property("picked")
    click(w, 2)
    assert picked(w) == [] and w.backend.view.currentPage == 2
    click(w, 3, CTRL)
    assert picked(w) == [2, 3]


def test_select_all_only_from_the_sidebar(six):
    w = six
    click(w, 0)
    w.key(Qt.Key_A, CTRL)
    assert picked(w) == list(range(6))
    w.backend.press(*w.hand.at((300, 200)))                 # back on the drawing
    w.backend.release(*w.hand.at((300, 200)))
    assert picked(w) == []


def test_ctrl_a_on_the_drawing_leaves_the_pages_alone(six):
    w = six
    click(w, 0)
    w.click(w.point((500, 350)))
    w.key(Qt.Key_A, CTRL)
    assert picked(w) == []


def test_a_right_click_outside_the_selection_picks_that_page(six):
    w = six
    click(w, 1)
    click(w, 2, SHIFT)
    click(w, 2, button=RIGHT)
    assert picked(w) == [1, 2]
    w.key(Qt.Key_Escape)
    click(w, 4, button=RIGHT)
    assert picked(w) == [4]
    w.key(Qt.Key_Escape)


def test_rotate_buttons_turn_what_is_picked(six):
    w = six
    click(w, 1)
    click(w, 3, CTRL)
    w.click(w.centre(w.button("Rotate page right")))
    turns = [w.backend.document.doc[i].rotation for i in range(6)]
    assert turns == [0, 90, 0, 90, 0, 0] and picked(w) == [1, 3]
    w.backend.run("undo")
    assert [w.backend.document.doc[i].rotation for i in range(6)] == [0] * 6 and picked(w) == [1, 3]


def names(document):
    return [document.doc[i].get_text().split()[-1] for i in range(document.page_count)]


def test_the_same_pages_stay_picked_through_pages_coming_and_going(six):
    w = six
    b = w.backend
    click(w, 2)
    click(w, 3, CTRL)
    b.edit_pages(lambda d: page_clip.insert_blank(d, 0))
    assert picked(w) == [3, 4]
    b.run("undo")
    assert picked(w) == [2, 3]
    b.edit_pages(lambda d: page_clip.delete(d, [0, 2]))
    assert picked(w) == [1] and names(b.document)[1] == "4"
    b.run("undo")
    assert picked(w) == [1 + 2]
    b.edit_pages(lambda d: page_clip.move(d, [3], 0))
    assert picked(w) == [0] and names(b.document)[0] == "4"


def test_saving_and_undoing_keeps_the_places(six, tmp_path):
    w = six
    b = w.backend
    click(w, 1)
    click(w, 3, CTRL)
    b.run("rotateRight")
    b.saveAs(str(tmp_path / "saved.pdf"))
    w.settle()
    b.run("undo")
    assert picked(w) == [1, 3]


def test_each_tab_keeps_its_own(six):
    w = six
    click(w, 1)
    click(w, 3, CTRL)
    w.backend.selectTab(0)
    w.settle()
    assert picked(w) == []
    w.backend.selectTab(1)
    w.settle()
    assert picked(w) == [1, 3]


def test_shift_click_never_picks_pages_of_another_tab(six, tmp_path):
    w = six
    b = w.backend
    click(w, 5)                                             # the anchor, on the sixth page
    b.selectTab(0)
    w.settle(6)
    b.page_tools.pick({0})
    b.page_tools.click(1, SHIFT.value)
    assert b.page_tools.selected == [0, 1]
    b.run("rotateRight")
    assert [b.document.doc[i].rotation for i in range(2)] == [90, 90]


def test_the_anchor_moves_with_its_page(six):
    w = six
    b = w.backend
    click(w, 3)
    b.edit_pages(lambda d: page_clip.insert_blank(d, 0))
    b.view.go_to(4)
    w.settle(3)
    click(w, 4, CTRL)                                       # picks nothing new: it was the current page
    b.page_tools.click(4, 0)
    b.page_tools.click(6, SHIFT.value)
    assert picked(w) == [4, 5, 6]
