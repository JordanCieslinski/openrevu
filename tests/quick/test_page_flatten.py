"""Flatten and grayscale from the window."""
import numpy as np
from PySide6.QtCore import Qt

from conftest import pump
from test_page_insert import closed, item
from test_page_menu import sheet
from test_page_select import CTRL, SHIFT, click, six      # noqa: F401  (a fixture)
from test_pages import assert_screen_shows, drawn, screen


def opened(w, name):
    s = sheet(w, name)
    pump(lambda: s.property("opened"))
    w.settle(4)
    return s


def marked(b):
    for pno in (1, 2):
        b.document.add_rect(pno, (50, 50, 200, 120), fill=(1, 0, 0))
    b._after_edit(None)


def count(b):
    return [len(b.document.markups(page_no=p)) for p in range(b.document.page_count)]


def test_ctrl_shift_m_flattens_the_picked_pages_and_undo_brings_them_back(six):    # noqa: F811
    w, b = six, six.backend
    marked(b)
    click(w, 1)
    w.key(Qt.Key_M, CTRL | SHIFT)
    ask = opened(w, "flattenSheet")
    assert "measurements leave the markups list" in ask.property("message")
    w.key(Qt.Key_Return)
    closed(w, "flattenSheet")
    assert count(b)[1:3] == [0, 1] and b.modified
    assert_screen_shows(b.view, b.document, 1)
    b.run("undo")
    assert count(b)[1:3] == [1, 1]
    assert_screen_shows(b.view, b.document, 1)


def test_the_whole_document_and_escape(six):                              # noqa: F811
    w, b = six, six.backend
    marked(b)
    b.run("flatten")
    opened(w, "flattenSheet")
    w.key(Qt.Key_Escape)
    closed(w, "flattenSheet")
    assert count(b)[1:3] == [1, 1] and not b.page_tools.waiting
    b.run("flatten")
    opened(w, "flattenSheet")
    item(w, "flattenSheet", "flattenScope").setProperty("currentIndex", 1)
    w.click(w.centre(item(w, "flattenSheet", "flattenNow")))
    closed(w, "flattenSheet")
    assert count(b) == [0] * 6
    said = []
    b.message.connect(said.append)
    b.run("flatten")
    opened(w, "flattenSheet")
    w.key(Qt.Key_Return)
    closed(w, "flattenSheet")
    assert said and said[-1].startswith("There is nothing to flatten")


def coloured(b, pno):
    drawn(b.view)
    p = screen(b.view, pno)
    return int((np.ptp(p, axis=2) > 10).sum())


def test_grayscale_of_one_page_and_of_all(six):                           # noqa: F811
    w, b = six, six.backend
    assert coloured(b, 0)
    b.run("grayscale")
    opened(w, "graySheet")
    w.key(Qt.Key_Return)
    pump(lambda: not b.page_tools.waiting)
    closed(w, "graySheet")
    closed(w, "workingSheet")
    assert not coloured(b, 0)
    b.view.go_to(1)
    assert coloured(b, 1)
    b.run("undo")
    b.view.go_to(0)
    assert coloured(b, 0)
    b.run("grayscale")
    opened(w, "graySheet")
    item(w, "graySheet", "grayScope").setProperty("currentIndex", 1)
    w.click(w.centre(item(w, "graySheet", "convertNow")))
    pump(lambda: not b.page_tools.waiting)
    closed(w, "workingSheet")
    for pno in (0, 3):
        b.view.go_to(pno)
        assert not coloured(b, pno)
        assert_screen_shows(b.view, b.document, pno)


def test_a_hatched_markup_is_explained(six, monkeypatch):                  # noqa: F811
    w, b = six, six.backend

    def refuse(self, pages=None, include_markups=True):
        raise ValueError("page 1 has a markup with a hatch pattern, which cannot be converted to gray; "
                         "keep markups in colour, or leave that page out.")
    monkeypatch.setattr(type(b.document), "grayscale", refuse)
    b.run("grayscale")
    opened(w, "graySheet")
    w.key(Qt.Key_Return)
    ask = opened(w, "noticeSheet")
    assert ask.property("message").startswith("Page 1 has a markup with a hatch pattern")
    w.key(Qt.Key_Return)
    closed(w, "noticeSheet")
    assert not b.page_tools.waiting and not b.modified
