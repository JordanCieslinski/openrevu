"""The color dropper: reading a color from the page, giving it to the selection, and getting out of it."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, Qt
from PySide6.QtTest import QTest

from openrevu.quick import dropper

from conftest import NONE, RIGHT, pump

WHITE, TEAL, NAVY = (255, 255, 255), (0, 128, 128), (20, 40, 90)


def colored(path):
    pdf = fitz.open()
    page = pdf.new_page(width=600, height=400)
    page.draw_rect((300, 50, 500, 150), color=None, fill=[v / 255 for v in TEAL])
    page.draw_line((300, 250), (500, 250), color=[v / 255 for v in NAVY], width=1.5)
    pdf.save(path)
    return str(path)


@pytest.fixture
def ready(window, tmp_path):
    """A page with a teal area and a thin navy line, and a red rectangle selected on it."""
    w, b = window, window.backend
    b.openFile(colored(tmp_path / "colored.pdf"))
    w.settle()
    b.setTool("rectangle")
    w.drag(w.point((60, 60)), w.point((200, 200)))
    assert b._selection
    drawn(w)
    return w


def drawn(w):
    w.settle()
    pump(lambda: not w.backend.view.busy)
    w.settle()


def markup(b):
    return b.document.markups()[0]


def levels(color):
    return [round(v * 255) for v in color]


def test_the_button_is_in_the_color_menu_and_a_click_takes_the_color(ready):
    w, b = ready, ready.backend
    swatch = next(w.items(lambda i: i.property("label") == "Color" and i.property("property_") == "color"))
    w.click(w.centre(swatch))
    w.settle()
    w.click(w.centre(next(w.items(lambda i: i.objectName() == "dropper"))))
    assert b.dropper.active
    QTest.mouseMove(w.root, w.point((400, 100)))
    w.settle(3)
    shown = w.root.findChild(QObject, "dropperColor")
    assert shown.property("visible") and b.dropper.color == "#008080"
    selection, zoom = list(b._selection), b.view.zoom
    QTest.mouseDClick(w.root, Qt.LeftButton, NONE, w.point((400, 100)))         # the second click does nothing
    w.settle()
    assert not b.dropper.active and not shown.property("visible")
    assert levels(markup(b).annot.colors["stroke"]) == list(TEAL)
    assert b._selection == selection and b.view.zoom == zoom and not b._zoom_box
    b.run("undo")
    assert levels(markup(b).annot.colors["stroke"]) != list(TEAL)


@pytest.mark.parametrize("zoom", [1.0, 1.37, 4.0])
def test_fill_from_a_thin_line_at_any_zoom(ready, zoom):
    w, b = ready, ready.backend
    b.view.set_zoom(zoom)
    b.view.go_to(0, (380, 240, 420, 260))
    drawn(w)
    b.dropper.start("fill")
    x, y = b.view.page_to_screen(0, (400, 250))
    b.press(x, y)
    b.release(x, y)
    got = levels(markup(b).annot.colors["fill"])
    assert all(abs(a - c) <= 12 for a, c in zip(got, NAVY)), got


def test_a_color_of_another_markup_can_be_taken(ready):
    w, b = ready, ready.backend
    b.document.add_rect(0, (300, 300, 400, 380), color=(0, .5, 0), fill=(1, .8, 0))
    b._after_edit(None)
    drawn(w)
    b.dropper.start("color")
    b.press(*b.view.page_to_screen(0, (350, 340)))
    assert levels(markup(b).annot.colors["stroke"]) == [255, 204, 0]


def test_ways_out_change_nothing(ready):
    w, b = ready, ready.backend
    before = markup(b).annot.colors, b.document.revision
    b.dropper.start("color")
    w.key(Qt.Key_Escape)
    assert not b.dropper.active and b._selection                        # only the dropper is put away
    b.dropper.start("color")
    w.click(w.point((400, 100)), button=RIGHT)
    assert not b.dropper.active
    for leave in (lambda: b.setTool("line"), lambda: b.selectTab(0)):
        b.selectTab(1)
        b._selection = [(0, markup(b).xref)]
        b._update_selection()
        b.dropper.start("color")
        assert b.dropper.active
        leave()
        assert not b.dropper.active
    b.selectTab(1)
    assert (markup(b).annot.colors, b.document.revision) == before
    b.clearSelection()
    b.dropper.start("color")
    assert not b.dropper.active                                         # nothing to give it to


def test_beside_the_page_it_goes_on(ready):
    b = ready.backend
    b.view.fit_page()
    drawn(ready)
    b.dropper.start("color")
    b.press(*b.view.page_to_screen(0, (-20, 100)))
    assert b.dropper.active and not b.dropper.shown


def test_which_color_is_meant():
    pale = tuple(round(w + (n - w) * .4) for w, n in zip(WHITE, NAVY))
    row = [WHITE, pale, NAVY, pale, WHITE]
    assert dropper.ink(row * 5, pale) == NAVY == dropper.ink(row * 5, NAVY)
    assert dropper.ink(row * 5, WHITE) == WHITE                         # the paper, when that is pointed at
    edge = [WHITE, TEAL, TEAL, TEAL, (0, 0, 0)]
    assert dropper.ink(edge * 5, TEAL) == TEAL                          # not the black line beside it
    assert dropper.ink([WHITE] * 20 + [TEAL] * 5, TEAL) == TEAL
