"""Inserting blank pages."""
from PySide6.QtCore import Qt

from conftest import RIGHT, pump
from test_page_menu import menu_row, sheet
from test_page_select import click, six      # noqa: F401  (a fixture)
from test_pages import assert_screen_shows


def sizes(document):
    return [tuple(map(round, document.doc[i].rect))[2:] for i in range(document.page_count)]


def item(w, sheet_name, name):
    content = sheet(w, sheet_name).property("contentItem")
    return next(w.items(lambda i: i.objectName() == name, content))


def open_blank(w):
    ask = sheet(w, "blankSheet")
    pump(lambda: ask.property("opened"))
    w.settle(4)
    return ask


def closed(w, name):
    pump(lambda: not sheet(w, name).property("visible"))
    w.settle(4)


def test_enter_inserts_a_page_like_the_current_one_after_it(six):      # noqa: F811
    w, b = six, six.backend
    b.view.go_to(2)
    w.settle()
    b.run("insertBlank")
    ask = open_blank(w)
    assert item(w, "blankSheet", "blankAfter").property("text") == "3" and b.page_tools.waiting
    w.key(Qt.Key_Return)
    closed(w, "blankSheet")
    assert sizes(b.document) == [(600, 400)] * 7 and not b.page_tools.waiting
    assert b.document.doc[3].get_text() == "" and b.view.currentPage == 3
    assert_screen_shows(b.view, b.document, 3)
    b.run("undo")
    assert b.document.page_count == 6


def test_a_size_a_way_round_and_a_place_can_be_chosen(six):           # noqa: F811
    w, b = six, six.backend
    click(w, 4, button=RIGHT)
    w.click(w.centre(menu_row(w, "Insert Blank Page…")))
    open_blank(w)
    assert item(w, "blankSheet", "blankAfter").property("text") == "5"
    picker = item(w, "blankSheet", "blankSize")
    picker.setProperty("currentIndex", 4)                              # Arch D
    w.click(w.centre(item(w, "blankSheet", "blankportrait")))
    item(w, "blankSheet", "blankAfter").setProperty("text", "0")
    w.click(w.centre(item(w, "blankSheet", "insertPage")))
    closed(w, "blankSheet")
    assert sizes(b.document)[0] == (1728, 2592) and b.document.page_count == 7


def test_a_custom_size_in_inches_and_a_bad_one(six):                  # noqa: F811
    w, b = six, six.backend
    b.run("insertBlank")
    ask = open_blank(w)
    picker = item(w, "blankSheet", "blankSize")
    picker.setProperty("currentIndex", picker.property("count") - 1)
    w.settle()
    w.click(w.centre(item(w, "blankSheet", "insertPage")))
    assert ask.property("visible") and "inches" in ask.property("problem") and b.document.page_count == 6
    item(w, "blankSheet", "blankWidth").setProperty("text", "10")
    item(w, "blankSheet", "blankHeight").setProperty("text", "4")
    w.click(w.centre(item(w, "blankSheet", "insertPage")))
    closed(w, "blankSheet")
    assert sizes(b.document)[1] == (720, 288)


def test_a_turned_page_gives_its_size_as_seen(six):                   # noqa: F811
    w, b = six, six.backend
    b.run("rotateRight")
    b.run("insertBlank")
    open_blank(w)
    w.key(Qt.Key_Return)
    closed(w, "blankSheet")
    assert sizes(b.document)[1] == (400, 600)


def test_escape_cancels(six):                                          # noqa: F811
    w, b = six, six.backend
    b.run("insertBlank")
    open_blank(w)
    w.key(Qt.Key_Escape)
    closed(w, "blankSheet")
    assert b.document.page_count == 6 and not b.page_tools.waiting and not b.modified
