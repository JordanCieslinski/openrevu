"""Pan and Select Text: things that went wrong."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, Qt

from openrevu.quick.textselect import PageText
from openrevu.quick.worker import text_lines

from conftest import Hand, pump

SHIFT = Qt.ShiftModifier.value


def double(b, x, y, modifiers=0):
    b.press(x, y, modifiers)
    b.release(x, y)
    b.press(x, y, modifiers)
    b.doubleClick(x, y, modifiers)
    b.release(x, y)


def make(path, *lines, size=(600, 400)):
    """A page with a box on it and lines of text: (x, y, text)."""
    doc = fitz.open()
    page = doc.new_page(width=size[0], height=size[1])
    page.draw_rect((60, 60, 420, 300))
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=14)
    doc.save(str(path))
    doc.close()
    return str(path)


def open_text(backend, path):
    backend.openFile(path)
    backend.view.fit_page()
    backend.setTool("textSelect")
    pump(lambda: backend._page_text(0) is not None)
    return Hand(backend)


SENTENCE = (80, 100, "The quick brown fox")


@pytest.mark.parametrize("second", [1, 2], ids=["two-clicks-of-plus", "after-a-wheel-notch"])
def test_a_zoom_is_not_lost_to_one_still_moving(opened, second):
    view = opened.view
    view.set_zoom(2.0)
    double(opened, 430, 390)                        # opens the zoom box
    if second == 2:
        view.smooth_scroll(0, 120)
    for _ in range(3 - second):
        opened.zoomBoxStep(1)
    pump(lambda: not view._zoomer.isActive() and not view._glider.isActive())
    assert view.zoom == pytest.approx(2.0 * 1.25 ** (3 - second))


def test_dragging_on_while_a_page_turns_out_to_have_no_text(backend, tmp_path):
    backend.openFile(make(tmp_path / "blank.pdf"))
    backend.view.fit_page()
    backend.setTool("textSelect")
    backend._page_texts.clear()
    hand = Hand(backend)
    backend.press(*hand.at((100, 100)), 0)
    backend.pointerMoved(*hand.at((150, 100)))
    pump(lambda: backend._page_text(0) is not None)
    backend.pointerMoved(*hand.at((200, 100)))                  # raised TypeError
    backend.release(*hand.at((200, 100)))
    assert not backend.selectedText


def test_escape_is_not_taken_by_a_selection_of_nothing(backend, tmp_path):
    hand = open_text(backend, make(tmp_path / "words.pdf", SENTENCE))
    double(backend, *hand.at((500, 350)))
    assert not backend.selectedText                             # it took the nearest word, however far
    backend.escape()
    assert backend.tool == "pan"


def test_shift_click_extends_a_word(backend, tmp_path):
    hand = open_text(backend, make(tmp_path / "words.pdf", SENTENCE))
    (quick,), (fox,) = (backend.document.doc[0].search_for(w) for w in ("quick", "fox"))
    double(backend, *hand.at(((quick.x0 + quick.x1) / 2, (quick.y0 + quick.y1) / 2)))
    backend._double = None                                      # not a third click
    hand.click((fox.x1 - .5, (fox.y0 + fox.y1) / 2), modifiers=SHIFT)
    assert backend.selectedText == "quick brown fox"
    hand.click((81, 96), modifiers=SHIFT)
    assert backend.selectedText == "The quick"


def test_the_selected_page_keeps_its_text(backend, tmp_path):
    hand = open_text(backend, make(tmp_path / "words.pdf", SENTENCE))
    hand.drag((80.5, 96), (400, 96))
    for page in range(1, 40):                                   # the pointer passes over many other pages
        backend._text_arrived(page, [])
    assert backend.selectedText == SENTENCE[2]


def test_coming_back_to_a_tab_under_select_text_picks_no_markup(backend, tmp_path):
    backend.openFile(make(tmp_path / "a.pdf"))
    backend.view.fit_page()
    backend.setTool("rectangle")
    hand = Hand(backend)
    hand.drag((100, 120), (200, 200))
    backend.setTool("select")
    hand.click((100, 160))
    assert backend.selection["count"] == 1
    backend.openFile(make(tmp_path / "b.pdf"))
    backend.setTool("textSelect")
    backend.selectTab(0)
    assert not backend.selection                                # Delete would have removed it


def page_text(*inserts):
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    for point, text, options in inserts:
        page.insert_text(point, text, fontsize=12, **options)
    return PageText(text_lines(page))


def test_dragging_past_the_end_of_a_line_stays_on_it():
    text = page_text(((50, 100), "Hi", {}), ((50, 116), "A much longer line under it", {}))
    assert text.text(text.position((51, 96)), text.position((200, 96))) == "Hi"
    upright = page_text(((100, 300), "Vertical one", {"rotate": 90}), ((118, 200), "Up", {"rotate": 90}))
    assert upright.text(upright.position((96, 298)), upright.position((96, 120))) == "Vertical one"


def test_slanted_text_is_marked_no_taller_than_it_is():
    start = fitz.Point(100, 300)
    text = page_text((start, "Diagonal words", {"morph": (start, fitz.Matrix(45))}))
    (ul, ur, ll, _), = text.quads(0, text.count)
    assert fitz.Point(ul).distance_to(ll) < 18                  # 12 pt type; the upright boxes gave 25
    assert (ur[0] - ul[0]) == pytest.approx(ul[1] - ur[1], abs=.5)


def test_the_text_bar_goes_with_its_selection(window, tmp_path):
    w, b = window, window.backend
    b.openFile(make(tmp_path / "words.pdf", SENTENCE))
    w.settle()
    b.setTool("textSelect")
    pump(lambda: b._page_text(0) is not None)
    w.drag(w.point((81, 96)), w.point((200, 96)))
    w.settle()
    bar = w.root.findChild(QObject, "textBar")
    assert bar.property("visible")
    b.view.set_zoom(4.0)
    b.view.scroll_by(0, 3000)
    w.settle()
    assert b.selectedText and not bar.property("visible")       # it stayed stuck under the tabs


@pytest.mark.parametrize("turned", [0, 90])
def test_lines_written_out_of_order_read_top_to_bottom(turned):
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    for y, word in ((132, "three"), (100, "one"), (148, "four"), (116, "two")):
        page.insert_text((50, y), word, fontsize=12)
    page.set_rotation(turned)
    text = PageText(text_lines(page))
    assert text.text(0, text.count) == "one\ntwo\nthree\nfour"


def test_columns_keep_the_order_they_were_written_in():
    column = [((x, 100 + 16 * row), f"{side} {row}", {}) for x, side in ((50, "left"), (320, "right")) for row in (0, 1)]
    footer = ((50, 300), "a footer that runs right across both of the columns above " * 2, {})
    text = page_text(*column[:2], footer, *column[2:])
    assert text.text(0, text.count).split("\n")[:2] == ["left 0", "left 1"]
    assert text.text(0, text.count).split("\n")[-2:] == ["right 0", "right 1"]
