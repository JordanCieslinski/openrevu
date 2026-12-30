"""The real window, driven with mouse, wheel and keys."""
import pytest
from PySide6.QtCore import QCoreApplication, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest

from conftest import LEFT, MIDDLE, NONE


def test_draw_pan_zoom_and_keys(window):
    w, b, view = window, window.backend, window.backend.view
    w.key(Qt.Key_R)
    assert b.tool == "rectangle"
    w.drag(w.point((100, 120)), w.point((220, 200)))
    rect = w.hand.markups()[0].rect
    assert all(abs(a - e) <= 4 for a, e in zip(rect, (100, 120, 220, 200))), rect
    w.key(Qt.Key_Escape)
    assert b.tool == "pan"

    at = QPointF(600, 450)
    before, zoom = view.to_world(at.x(), at.y()), view.zoom
    wheel = QWheelEvent(at, at, QPoint(), QPoint(0, 240), Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False)
    QCoreApplication.sendEvent(w.root, wheel)
    w.settle(3)
    assert view.zoom > zoom * 1.2 and view.to_world(at.x(), at.y()) == pytest.approx(before, abs=2)

    start = QPoint(600, 500)
    for button, space in ((MIDDLE, False), (LEFT, True)):
        top = view.sy
        if space:
            QTest.keyPress(w.root, Qt.Key_Space)
        w.drag(start, start - QPoint(0, 60), button)
        if space:
            QTest.keyRelease(w.root, Qt.Key_Space)
        assert view.sy == pytest.approx(top + 60, abs=2)
    assert len(w.hand.markups()) == 1                   # panning drew and selected nothing

    view.fit_page()
    w.settle()
    w.click(w.point((100, 160)))
    assert b.selection["count"] == 1
    w.key(Qt.Key_Delete)
    assert not w.hand.markups()
    w.key(Qt.Key_Z, Qt.ControlModifier)
    assert len(w.hand.markups()) == 1


def test_a_name_being_typed_stays_with_its_markup(window):
    w, b = window, window.backend
    b.setTool("rectangle")
    w.hand.drag((100, 100), (160, 140))
    b.setTool("rectangle")
    w.hand.drag((100, 220), (160, 260))
    b.setTool("select")
    b.run("markups")
    w.settle()
    first, second = (m.xref for m in w.hand.markups())
    b.goToMarkup(0, first)
    w.settle()
    field = next(w.items(lambda i: i.property("label") == "Name" and i.property("value") is not None))
    w.click(w.centre(field))
    w.key(Qt.Key_A, Qt.ControlModifier)
    for letter in "door":
        QTest.keyClick(w.root, letter)
    row = next(w.items(lambda i: i.property("xref") == second and i.property("page") is not None))
    w.click(w.centre(row))
    names = {m.xref: m.subject for m in w.hand.markups()}
    assert names == {first: "door", second: "Rectangle"}


def test_letters_typed_in_a_text_box_are_text(window):
    w, b = window, window.backend
    w.key(Qt.Key_T)
    w.drag(w.point((100, 120)), w.point((260, 180)))
    assert b.textEdit["active"]
    for letter in "rear":
        QTest.keyClick(w.root, letter)
    assert b.tool == "text"
    w.key(Qt.Key_Return)
    assert [m.comment for m in w.hand.markups()] == ["rear"]


def test_closing_with_unsaved_changes_asks(window):
    w, b = window, window.backend
    b.setTool("rectangle")
    w.hand.drag((100, 100), (160, 140))
    asked = []
    b.unsavedQuestion.connect(asked.append)
    w.root.close()
    w.settle()
    assert asked == ["plan"] and w.root.isVisible()


def test_a_second_click_on_a_tool_button_closes_its_menu(window):
    w = window
    open_rows = lambda: len(list(w.items(lambda i: i.property("text") == "Ellipse", w.root.contentItem())))
    w.root.setWidth(800)                        # narrow enough for the shapes to fold into a list
    w.settle(10)
    button = w.button("Shapes tools")
    w.click(w.centre(button))
    w.settle(40)
    assert open_rows()
    w.click(w.centre(button))
    w.settle(40)
    assert not open_rows()


def covered(window):
    """Whether the inspector lies over any part of the selection."""
    w, view = window, window.backend.view
    inspector = w.root.findChild(QObject, "inspector")
    x, y, width, height = w.backend.selectionBounds
    sx0, sy0 = x * view.zoom - view.sx, y * view.zoom - view.sy
    sx1, sy1 = sx0 + width * view.zoom, sy0 + height * view.zoom
    ix0, iy0 = inspector.property("x"), inspector.property("y")
    ix1, iy1 = ix0 + inspector.property("width"), iy0 + inspector.property("height")
    assert inspector.property("height") >= 150
    return sx0 < ix1 and sx1 > ix0 and sy0 < iy1 and sy1 > iy0


@pytest.mark.parametrize("list_open", [False, True])
@pytest.mark.parametrize("box", [(480, 40, 590, 120), (40, 40, 130, 200), (10, 60, 590, 120), (10, 30, 590, 380)],
                         ids=["top-right", "left", "full-width", "nearly-the-page"])
def test_the_inspector_does_not_cover_the_selection(window, box, list_open):
    w, b = window, window.backend
    b.setTool("rectangle")
    w.hand.drag(box[:2], box[2:])
    b.setTool("select")
    if list_open:
        b.run("markups")
    b.view.set_zoom(b.view.zoom * 1.3)
    w.settle()
    b.goToMarkup(0, w.hand.markups()[0].xref)
    w.settle(30)
    assert not covered(w)
    w.root.setWidth(1000)
    w.settle(30)
    assert not covered(w)
