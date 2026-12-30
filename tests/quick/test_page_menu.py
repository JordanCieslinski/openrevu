"""Cut, copy, paste and delete on pages, from the menu and the keys."""
from PySide6.QtCore import QObject, Qt

from openrevu import page_clip

from conftest import RIGHT, make_pdf, pump
from test_page_select import CTRL, click, names, picked, row, six      # noqa: F401  (a fixture)
from test_pages import assert_screen_shows


def sheet(w, name):
    return w.root.findChild(QObject, name)


def menu_row(w, text):
    menu = sheet(w, "pageMenu")
    return next(w.items(lambda i: i.property("text") == text, menu.property("contentItem")))


def messages(b):
    said = []
    b.message.connect(said.append)
    return said


def test_copy_and_paste_with_the_keys_and_the_menu(six):                # noqa: F811
    w, b = six, six.backend
    click(w, 1)
    click(w, 2, CTRL)
    w.key(Qt.Key_C, CTRL)
    w.key(Qt.Key_V, CTRL)
    assert names(b.document) == ["1", "2", "3", "2", "3", "4", "5", "6"] and picked(w) == [3, 4]
    b.run("undo")
    assert b.document.page_count == 6
    click(w, 5, button=RIGHT)
    w.click(w.centre(menu_row(w, "Paste after this page")))
    assert names(b.document)[-2:] == ["2", "3"] and b.document.page_count == 8
    for page in (6, 7):
        b.view.go_to(page)
        assert_screen_shows(b.view, b.document, page)


def test_paste_works_between_tabs(six):                                 # noqa: F811
    w, b = six, six.backend
    click(w, 4)
    w.key(Qt.Key_C, CTRL)
    b.selectTab(0)
    w.settle()
    b.run("pastePages")
    assert names(b.document) == ["1", "5", "2"]


def test_cut_and_delete_keep_one_page(six):                             # noqa: F811
    w, b = six, six.backend
    said = messages(b)
    click(w, 0)
    w.key(Qt.Key_A, CTRL)
    w.key(Qt.Key_X, CTRL)
    w.key(Qt.Key_Delete)
    assert b.document.page_count == 6 and said == ["A PDF must keep at least one page."] * 2
    click(w, 1)
    w.key(Qt.Key_X, CTRL)
    assert names(b.document) == ["1", "3", "4", "5", "6"] and page_clip.clipboard.count == 1
    w.key(Qt.Key_Backspace)
    assert names(b.document) == ["1", "4", "5", "6"] and not b.page_tools.waiting


def test_deleting_pages_with_markups_asks_first(six):                   # noqa: F811
    w, b = six, six.backend
    b.document.add_rect(2, (50, 50, 200, 120))
    b._after_edit(None)
    click(w, 2)
    w.key(Qt.Key_Delete)
    ask = sheet(w, "deleteSheet")
    assert ask.property("visible") and b.page_tools.waiting and b.document.page_count == 6
    assert "1 markup." in ask.property("message")
    b.run("rotateRight")                                                # nothing else happens meanwhile
    assert b.document.doc[2].rotation == 0
    w.key(Qt.Key_Escape)
    pump(lambda: not ask.property("visible"))
    assert b.document.page_count == 6 and not b.page_tools.waiting
    click(w, 2)
    w.key(Qt.Key_Delete)
    w.click(w.centre(next(w.items(lambda i: i.objectName() == "confirmDelete", ask.property("contentItem").window()
                                  .contentItem()))))
    assert b.document.page_count == 5
    b.run("undo")
    assert b.document.page_count == 6 and len(b.document.markups(page_no=2)) == 1


def test_delete_and_copy_stay_with_markups_on_the_drawing(six):         # noqa: F811
    w, b = six, six.backend
    b.setTool("rectangle")
    w.drag(w.point((100, 100)), w.point((300, 200)))
    assert b._selection
    w.key(Qt.Key_Delete)
    assert b.document.page_count == 6 and not b.document.markups()


def test_the_page_menu_turns_what_is_picked(six):                       # noqa: F811
    w, b = six, six.backend
    click(w, 1)
    click(w, 2, CTRL)
    click(w, 2, button=RIGHT)
    w.click(w.centre(menu_row(w, "Rotate these pages right")))
    assert [b.document.doc[i].rotation for i in range(4)] == [0, 90, 90, 0]
