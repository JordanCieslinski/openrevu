"""Inserting blank pages."""
from PySide6.QtCore import Qt

from conftest import RIGHT, make_pdf, pump
from test_page_menu import menu_row, sheet
from test_page_select import click, picked, six      # noqa: F401  (a fixture)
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


# --- files dropped on the sidebar ----------------------------------------------------------------------------------
def drag_over(w, at, paths, drop=True):
    """What a drag from the Finder or Explorer sends to the window."""
    from PySide6.QtCore import QCoreApplication, QMimeData, QPoint, QPointF, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    where = QPoint(*at)
    how = (Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
    QCoreApplication.sendEvent(w.root, QDragEnterEvent(where, *how))
    QCoreApplication.sendEvent(w.root, QDragMoveEvent(where, *how))
    w.settle(3)
    if drop:
        QCoreApplication.sendEvent(w.root, QDropEvent(QPointF(where), *how))
        w.settle(4)


def insert_sheet(w):
    ask = sheet(w, "insertSheet")
    pump(lambda: ask.property("opened"))
    w.settle(4)
    return ask


def test_dropping_files_on_the_sidebar_asks_and_adds_them(six, tmp_path):     # noqa: F811
    w, b = six, six.backend
    two = make_pdf(tmp_path / "two.pdf", pages=2, text="Drop")
    one = make_pdf(tmp_path / "one.pdf", text="More")
    b.view.go_to(1)
    w.settle()
    drag_over(w, (100, 300), [two, one], drop=False)
    highlight = next(w.items(lambda i: i.objectName() == "dropHighlight"), None)
    assert highlight is not None
    drag_over(w, (100, 300), [two, one])
    ask = insert_sheet(w)
    assert ask.property("title") == "Add 3 pages from 2 files" and b.tabs.count == 2
    assert item(w, "insertSheet", "insertAfter").property("text") == "2"
    w.key(Qt.Key_Return)
    closed(w, "insertSheet")
    texts = [b.document.doc[i].get_text().split()[0] for i in range(b.document.page_count)]
    assert texts == ["Alpha", "Alpha", "Drop", "Drop", "More", "Alpha", "Alpha", "Alpha", "Alpha"]
    assert picked(w) == [2, 3, 4] and b.view.currentPage == 2
    assert_screen_shows(b.view, b.document, 2)
    b.run("undo")
    assert b.document.page_count == 6                                       # all of them at once


def test_a_drop_elsewhere_still_opens_a_tab(six, tmp_path):                   # noqa: F811
    w, b = six, six.backend
    drag_over(w, (700, 400), [make_pdf(tmp_path / "new.pdf")])
    assert b.tabs.count == 3 and not b.page_tools.waiting


def test_the_start_can_be_chosen_and_a_picture_added(six, tmp_path):          # noqa: F811
    from PySide6.QtGui import QColor, QImage
    w, b = six, six.backend
    picture = tmp_path / "photo.png"
    image = QImage(200, 100, QImage.Format_RGB32)
    image.fill(QColor("red"))
    image.save(str(picture))
    b.page_tools.prepare([str(picture)], -1)
    ask = insert_sheet(w)
    assert ask.property("title") == "Add 1 page from photo.png"
    w.click(w.centre(item(w, "insertSheet", "insertAfterStart")))
    w.click(w.centre(item(w, "insertSheet", "addPages")))
    closed(w, "insertSheet")
    assert b.document.page_count == 7 and b.document.doc[0].get_images()


def test_damaged_files_are_named_and_protected_ones_ask(six, tmp_path):       # noqa: F811
    import pymupdf as fitz
    w, b = six, six.backend
    said = []
    b.message.connect(said.append)
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"this is no drawing")
    b.page_tools.prepare([str(bad)], -1)
    assert said and said[0].startswith("Could not add broken.pdf") and not b.page_tools.waiting
    locked = tmp_path / "locked.pdf"
    with fitz.open(make_pdf(tmp_path / "open.pdf", pages=2)) as doc:
        doc.save(str(locked), encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    b.page_tools.prepare([str(locked), str(bad)], -1)
    ask = sheet(w, "sourcePasswordSheet")
    pump(lambda: ask.property("opened"))
    for word, wrong in (("nope", True), ("secret", False)):
        w.settle(4)
        item(w, "sourcePasswordSheet", "sourcePassword").setProperty("text", word)
        w.key(Qt.Key_Return)
        if wrong:
            pump(lambda: ask.property("opened") and "did not work" in ask.property("message"))
    assert insert_sheet(w).property("title") == "Add 2 pages from locked.pdf"
    w.key(Qt.Key_Escape)
    closed(w, "insertSheet")
    assert b.document.page_count == 6 and not b.page_tools.waiting
