"""The color dropper: reading a color from the page, giving it to the selection, and getting out of it."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, QPoint, Qt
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
    w.click(w.centre(swatch) + QPoint(6, 0))            # its right half too: the scroll bar lay over it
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


def test_text_and_labels_take_a_color_too(ready):
    w, b = ready, ready.backend
    b.document.add_text(0, (60, 300, 200, 340), "Note", color=(1, 0, 0))
    b.document.add_length(0, [(60, 360), (200, 360)])
    b._after_edit(None)
    drawn(w)
    text, length = ((0, m.xref) for m in b.document.markups()[-2:])
    for which, name, shown in ((text, "color", lambda i: i["color"]), (length, "color", lambda i: i["color"]),
                               (length, "labelColor", lambda i: i["label"]["color"]),
                               (length, "labelFill", lambda i: i["label"]["fill"])):
        b._selection = [which]
        b._update_selection()
        b.dropper.start(name)
        b.press(*b.view.page_to_screen(0, (400, 100)))
        assert levels(shown(b.selection)) == list(TEAL), name
        drawn(w)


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
    def meant(row):                                 # upright and lying, and from both sides
        found = {dropper.ink(rows) for r in (row, row[::-1]) for rows in ([r] * 5, [[p] * 5 for p in r])}
        assert len(found) == 1, found
        return found.pop()
    black, grey = (0, 0, 0), (128, 128, 128)
    pale = tuple(round(w + (n - w) * .4) for w, n in zip(WHITE, NAVY))
    assert meant([WHITE, pale, NAVY, pale, WHITE]) == NAVY              # a thin line, and its blended edge
    assert meant([WHITE, WHITE, pale, NAVY, pale]) == NAVY
    assert meant([WHITE, WHITE, pale, NAVY, NAVY]) == NAVY              # the edge of a thick one
    assert meant([pale, WHITE, WHITE, WHITE, WHITE]) == WHITE           # the paper, when that is pointed at
    assert meant([NAVY, pale, WHITE, WHITE, WHITE]) == WHITE
    assert meant([WHITE, TEAL, TEAL, TEAL, black]) == TEAL              # not the black line beside it
    assert meant([WHITE, black, grey, grey, grey]) == grey
    assert meant([NAVY, NAVY, WHITE, NAVY, NAVY]) == WHITE              # white on a dark ground
    corner = [[black] * 5] * 2 + [[black] * 2 + [grey] * 3] * 3
    assert dropper.ink(corner) == grey
    past = [[WHITE, pale, NAVY, None, None]] * 5                        # the end of the picture
    assert dropper.ink(past) == NAVY


def test_the_colors_around_a_point_go_on_in_the_next_tile(ready):
    w, v = ready, ready.backend.view
    v.set_zoom(4.0)
    v.go_to(0, (280, 40, 320, 60))
    drawn(w)
    tiles = [key for key in v._shown if key[0] == "t" and key[2] == v._level]
    key = next(k for k in tiles if (*k[:3], k[3] + 1, k[4]) in tiles)
    x, y, width, height = v._geometry(key)
    screen = [v.to_world(0, 0), v.to_world(1, 1)]
    per = screen[1][0] - screen[0][0]
    at = (x + width - .5 / key[2] - screen[0][0]) / per, (y + height / 2 - screen[0][1]) / per
    rows = v.pixels(*at, 2)
    assert len(rows) == 5 and all(len(row) == 5 and None not in row for row in rows)
