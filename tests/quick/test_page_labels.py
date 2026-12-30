"""Page labels: numbering, naming, and naming in place."""
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from openrevu.core import Document
from openrevu.quick import page_ops

from conftest import NONE, make_pdf, pump
from test_page_insert import closed, item
from test_page_menu import sheet
from test_page_select import CTRL, SHIFT, click, row, six      # noqa: F401  (a fixture)
from test_bottombar import named


def labels(b):
    return [b.pageLabel(i) for i in range(b.document.page_count)]


def ask(w):
    w.backend.run("pageLabels")
    s = sheet(w, "labelSheet")
    pump(lambda: s.property("opened"))
    w.settle(4)
    return s


def test_numbering_the_picked_pages_shows_everywhere_and_undoes(six, tmp_path):    # noqa: F811
    w, b = six, six.backend
    click(w, 1)
    click(w, 4, SHIFT)
    ask(w)
    item(w, "labelSheet", "labelPrefix").setProperty("text", "A-")
    item(w, "labelSheet", "labelStart").setProperty("text", "101")
    assert item(w, "labelSheet", "labelExample").property("text") == "A-101, A-102, A-103…"
    w.click(w.centre(item(w, "labelSheet", "applyLabels")))
    closed(w, "labelSheet")
    want = ["1", "A-101", "A-102", "A-103", "A-104", "6"]
    assert labels(b) == want
    assert row(w, 0) and [r["number"] for r in b.view.sheets.rows] == want
    b.view.go_to(2)
    w.settle(4)
    assert named(w, "pageNumber").property("text") == "A-102" and b.subtitle.startswith("A-102")
    path = tmp_path / "labelled.pdf"
    b.saveAs(str(path))
    saved = Document(str(path))
    assert [saved.doc[i].get_label() for i in range(6)] == want
    b.run("undo")
    w.settle()
    assert labels(b) == ["1", "2", "3", "4", "5", "6"] and named(w, "pageNumber").property("text") == "3"


def test_leading_zeros_past_nine_and_a_prefix_ending_in_a_digit(backend, tmp_path):
    backend.openFile(make_pdf(tmp_path / "many.pdf", pages=12))
    backend.edit_pages(lambda d: page_ops.number_pages(d, range(12), "A1", 1, 2))
    assert labels(backend) == [f"A1{n:02d}" for n in range(1, 13)]
    backend.edit_pages(lambda d: page_ops.clear_labels(d, range(12)))
    assert labels(backend) == [str(n) for n in range(1, 13)]


def test_a_stored_sheet_number_does_not_hide_the_new_name(backend, tmp_path):
    backend.openFile(make_pdf(tmp_path / "plan.pdf", pages=2))
    backend.document.set_sheet(0, number="S-1", title="Site")
    backend._renew_pages()
    assert backend.pageLabel(0) == "S-1"
    backend.page_tools.rename(0, "Cover (front)")
    assert backend.pageLabel(0) == "Cover [front]"              # a label cannot hold round brackets
    backend.run("undo")
    assert backend.pageLabel(0) == "S-1"


def test_double_click_renames_in_place(six):                    # noqa: F811
    w, b = six, six.backend
    at = w.centre(row(w, 2))
    at.setX(at.x() + 40)
    QTest.mouseDClick(w.root, Qt.LeftButton, NONE, at)
    w.settle(4)
    field = w.root.activeFocusItem()
    assert field.objectName() == "rename" and field.property("text") == "3"
    for ch in "Roof":
        QTest.keyClick(w.root, ch)
    w.key(Qt.Key_Delete)                                        # at the end of the text: not the page
    assert b.document.page_count == 6
    w.key(Qt.Key_Return)
    assert b.pageLabel(2) == "Roof" and b.document.page_count == 6
    w.key(Qt.Key_C, CTRL)                                       # and the list has the keys again
    QTest.mouseDClick(w.root, Qt.LeftButton, NONE, at)
    w.settle(4)
    QTest.keyClick(w.root, "x")
    w.key(Qt.Key_Escape)
    assert b.pageLabel(2) == "Roof"
