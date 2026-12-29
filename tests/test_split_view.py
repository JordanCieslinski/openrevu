"""The split view, driven through the real window."""
import sys
import pathlib

import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W, sip

from openrevu import forms, recovery
from openrevu.core import Document
from openrevu.gui import Main
from openrevu.mcp_bridge import McpBridge

from .test_mcp import call, refused

QT = QtCore.Qt


def pump(ms=30):
    QtTest.QTest.qWait(ms)


def make_pdf(path, pages=3, size=(600, 800)):
    d = fitz.open()
    for i in range(pages):
        d.new_page(width=size[0], height=size[1]).insert_text((72, 100), f"Sheet {i + 1} of {path.stem}")
    d.save(path)
    d.close()
    return str(path)


@pytest.fixture
def pdfs(tmp_path):
    return make_pdf(tmp_path / "a.pdf"), make_pdf(tmp_path / "b.pdf", 2)


@pytest.fixture
def win(pdfs, monkeypatch):
    w = Main(pdfs[0])
    w.resize(1400, 900)
    w.show()
    pump()
    yield w
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a: W.QMessageBox.Discard)
    w.close()
    w.deleteLater()
    pump()


def split(w, way=QT.Horizontal):
    assert w.split_view(way)
    pump()
    return w.tabs, w._second


def answer(monkeypatch, button):
    """Answer the save question with `button`; returns the list of times it was asked."""
    asked = []
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a: asked.append(a[2]) or button)
    return asked


def point(cv, pno, x, y):
    return cv.mapFromScene(cv._to_scene(pno, (x, y)))


def show(cv, pno=0):
    cv.goto_page(pno)
    pump()


def click(cv, pno=0, x=40, y=40, double=False):
    if double:
        QtTest.QTest.mouseDClick(cv.viewport(), QT.LeftButton, pos=point(cv, pno, x, y))
        QtTest.QTest.mouseRelease(cv.viewport(), QT.LeftButton, pos=point(cv, pno, x, y))
    else:
        QtTest.QTest.mouseClick(cv.viewport(), QT.LeftButton, pos=point(cv, pno, x, y))
    pump()


def draw(w, cv, a=(100, 150), b=(180, 220), pno=0):
    w.set_tool("Rectangle")
    vp = cv.viewport()
    QtTest.QTest.mousePress(vp, QT.LeftButton, pos=point(cv, pno, *a))
    QtTest.QTest.mouseMove(vp, point(cv, pno, *b))
    QtTest.QTest.mouseRelease(vp, QT.LeftButton, pos=point(cv, pno, *b))
    w.set_tool("Select")
    pump()


def shot(cv):
    """What the canvas has rendered of each page it holds."""
    return {i: item.pixmap().cacheKey() for i, item in cv._pix.items()}


# ---------- which pane is active ----------
def test_opening_and_activating(win):
    before = win.cv
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    assert a is before and win.cv is a and b.doc is a.doc and b is not a
    assert b.current_page() == a.current_page() == 0 and b.zoom == pytest.approx(a.zoom, rel=.02)
    assert left.accent.isVisible() and not right.accent.isVisible()
    assert left.glass.tools.isVisible() and right.glass.tools is None
    assert left.glass.nav.isVisible() and right.glass.nav.isVisible()
    assert right.sync_box.isChecked()

    click(b)
    assert win.pane is right and win.cv is b and b.hasFocus()
    assert right.accent.isVisible() and not left.accent.isVisible()
    assert right.glass.tools.isVisible() and left.glass.tools is None

    # the tab bar, the empty canvas margin and the bar of zoom controls activate too
    QtTest.QTest.mouseClick(left.tabBar(), QT.LeftButton, pos=left.tabBar().tabRect(0).center())
    assert win.pane is left
    QtTest.QTest.mouseClick(right.page_lbl, QT.LeftButton)
    assert win.pane is right
    QtTest.QTest.mouseClick(left.glass.nav, QT.LeftButton, pos=QtCore.QPoint(2, 2))
    assert win.pane is left


def test_using_a_tool_activates_the_pane_and_draws_there(win):
    left, right = split(win)
    win.set_tool("Rectangle")
    b = right.canvas()
    vp = b.viewport()
    QtTest.QTest.mousePress(vp, QT.LeftButton, pos=point(b, 0, 100, 150))
    assert win.cv is b                      # the press that starts the shape makes the pane active
    QtTest.QTest.mouseMove(vp, point(b, 0, 200, 250))
    QtTest.QTest.mouseRelease(vp, QT.LeftButton, pos=point(b, 0, 200, 250))
    pump()
    assert len(win.doc.markups()) == 1 and win.mk_table.rowCount() == 1
    assert left.canvas().tool == b.tool


def test_each_pane_bar_controls_its_own_pane(win):
    left, right = split(win)
    right.sync_box.setChecked(False)
    a, b = left.canvas(), right.canvas()
    zoom = a.zoom
    right.zoom_box.setCurrentText("200%")
    right.zoom_box.lineEdit().editingFinished.emit()
    assert b.zoom == pytest.approx(200 / 100 * 96 / 72) and a.zoom == zoom
    right.page_spin.setValue(3)
    right.page_spin.editingFinished.emit()
    assert b.current_page() == 2 and a.current_page() == 0
    assert left.page_spin.value() == 1 and right.page_spin.value() == 3


# ---------- one PDF in both panes ----------
def test_edit_undo_redo_from_either_side(win):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    before = shot(b)
    draw(win, a)
    assert len(win.doc.markups()) == 1 and not b.stale() and shot(b)[0] != before[0]
    assert left.tabText(0).startswith("*") and right.tabText(0).startswith("*")

    click(b)
    assert win.cv is b
    drawn = shot(a)[0]
    win.undo()                                          # one history, from the other side
    assert not win.doc.markups() and not a.stale() and shot(a)[0] != drawn
    win.redo()
    assert len(win.doc.markups()) == 1 and not a.stale() and left.tabText(0).startswith("*")


def test_no_stale_selection_on_the_other_side(win, monkeypatch):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    draw(win, a)
    a.select(win.doc.markups()[0])
    b.selection = (win.doc.markups()[0],)               # as if it had been selected there
    b.invalidate()                                      # redrawn: the other view takes its handles again
    assert a.selection[0].xref == b.selection[0].xref
    click(b, 0, 140, 185)
    assert win.cv.selected is not None
    b.delete_selection()
    pump()
    assert not a.selection and not win.doc.markups()
    win.undo()
    click(a, 0, 140, 185)
    assert a.selected is not None
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *x: ("", ""))
    win.save()                                          # a save renumbers the objects
    pump()
    assert not a.selection and not b.selection and not a.stale() and not b.stale()


def test_properties_field_is_written_before_the_pane_changes(win):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    draw(win, a, (100, 150), (160, 200))
    draw(win, a, (300, 150), (360, 200))
    click(a, 0, 130, 175)
    first = a.selected.xref
    win.p_subject.setFocus()
    win.p_subject.setText("Wall A")
    win.p_subject.setModified(True)
    click(b, 0, 330, 175)                               # selects the other rectangle in the other pane
    subjects = {m.xref: m.subject for m in win.doc.markups()}
    assert subjects.pop(first) == "Wall A" and "Wall A" not in subjects.values()


@pytest.mark.parametrize("change", ["delete", "move", "delete_earlier", "insert_earlier"])
def test_page_changes_while_the_other_pane_shows_that_page(win, change):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    right.sync_box.setChecked(False)
    show(b, 1)
    b.verticalScrollBar().setValue(b.verticalScrollBar().value() + 120)
    shown = b._page_ids[b.current_page()]
    assert b.current_page() == 1
    click(a)
    if change == "delete":
        win._run(lambda: win.doc.delete_pages([1]), structural=True)
        assert win.doc.page_count == 2 and b.current_page() == 1 and b._page_ids[1] != shown
    elif change == "move":
        win._run(lambda: win.doc.move_page(1, 0), structural=True)
        assert b.current_page() == 0 and b._page_ids[0] == shown
    elif change == "delete_earlier":
        win._run(lambda: win.doc.delete_pages([0]), structural=True)
        assert b.current_page() == 0 and b._page_ids[0] == shown
    else:
        win._run(lambda: win.doc.insert_blank(0), structural=True)
        assert b.current_page() == 2 and b._page_ids[2] == shown
    pump()
    assert not b.stale() and len(b._rects) == win.doc.page_count and right.page_spin.maximum() == win.doc.page_count
    win.undo()
    pump()
    assert len(b._rects) == 3 and not b.stale() and not a.stale()


@pytest.mark.parametrize("gone", [1, 0])
def test_sync_offset_follows_the_sheets_after_pages_change(win, gone):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    a.set_zoom(1.5)
    show(b, 2)                                          # pages 1 and 3
    sheet = b._page_ids[2]
    show(a, 0 if gone == 1 else 1)
    b.goto_page(2)
    pump()
    win._run(lambda: win.doc.delete_pages([gone]), structural=True)
    pump()
    assert b._page_ids[b.current_page()] == sheet
    assert win.view_link.offset == b.current_page() - a.current_page()
    bar = a.verticalScrollBar()
    bar.setValue(bar.value() + 40)
    assert b._page_ids[b.current_page()] == sheet


def test_ticking_sync_keeps_the_pages_scrolled_to_meanwhile(win):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    a.set_zoom(1.5)
    right.sync_box.setChecked(False)
    bar = b.verticalScrollBar()
    bar.setValue(int(b._rects[2].top()) + 200)          # scrolled there, not jumped
    pump()
    assert b.current_page() == 2 and a.current_page() == 0
    right.sync_box.setChecked(True)
    assert (a.current_page(), b.current_page()) == (0, 2) and win.view_link.offset == 2
    a.verticalScrollBar().setValue(a.verticalScrollBar().value() + 30)
    assert b.current_page() == 2


@pytest.fixture
def long_pdf(tmp_path):
    return make_pdf(tmp_path / "long.pdf", 10, (1080, 690))


def middle(cv):
    return cv._doc_point(cv.viewport().rect().center())[0]


def test_sync_after_a_jump_in_one_pane_and_a_scroll_in_the_other(win, long_pdf):
    win.open(long_pdf)                                  # fit width: the page in the middle is not the top one
    pump()
    left, right = split(win)
    a, b = left.canvas(), right.canvas()

    def scroll(cv, by=40):
        cv.verticalScrollBar().setValue(cv.verticalScrollBar().value() + by)
        pump()

    scroll(a)
    b.goto_page(3)
    pump()
    apart = middle(b) - middle(a)
    for _ in range(3):
        scroll(a)
        assert middle(b) - middle(a) == apart

    right.sync_box.setChecked(False)
    scroll(b, 500)
    pages = middle(a), middle(b)
    right.sync_box.setChecked(True)
    assert (middle(a), middle(b)) == pages
    scroll(a)
    assert middle(b) - middle(a) == pages[1] - pages[0]


def test_peer_review_stays_with_its_document_when_its_view_closes(win):
    from openrevu.peer_ui import open_review
    left, right = split(win)
    review = open_review(win)
    try:
        review.address.setCurrentText("127.0.0.1")
        review.start.click()
        bound = review.cv
        assert bound is left.canvas()
        click(right.canvas())
        review.tick()
        assert "paused" not in review.badge.text().lower()      # the same document, on the other side
        assert win.close_view(bound)
        assert review.cv is win.cv and review.cv is not bound and review.review is not None
        review.tick()
        assert "paused" not in review.badge.text().lower()
    finally:
        review.stop("end")
        review.close()


@pytest.mark.parametrize("button", ["Cancel", "Save"])
def test_closing_the_window_while_typing_on_the_page(win, pdfs, monkeypatch, button):
    win.doc.add_text(0, (100, 300, 300, 340), "before")
    win.cv.invalidate()
    win._after_change()
    win.save()
    pump()
    left, right = split(win)
    a = left.canvas()
    click(a, 0, 150, 320)
    click(a, 0, 150, 320, double=True)
    a.text_editor.setPlainText("after")
    assert not win.doc.modified
    asked = answer(monkeypatch, getattr(W.QMessageBox, button))
    assert win.close() == (button == "Save") and len(asked) == 1
    if button == "Cancel":
        assert win.split_open and win.doc.markups()[0].comment == "after" and win.doc.modified
    else:
        assert Document(pdfs[0]).markups()[0].comment == "after"


def test_saving_one_file_then_cancelling_drops_its_selection(win, pdfs, monkeypatch):
    left, right = split(win)
    a = left.canvas()
    draw(win, a)
    click(right.canvas())
    win.open(pdfs[1])
    pump()
    draw(win, win.cv)
    a.select(a.doc.markups()[0])
    replies = iter([W.QMessageBox.Save, W.QMessageBox.Cancel])
    monkeypatch.setattr(W.QMessageBox, "question", lambda *x: next(replies))
    assert not win.close() and win.split_open and not a.selection and not a.stale()


def add_field(w, name="Name"):
    forms.add_field(w.doc, 0, (100, 300, 300, 330), name)
    w.cv.reload()
    w._after_change()
    pump()


def test_form_value_typed_in_one_pane_then_the_other_is_clicked(win):
    add_field(win)
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    click(a, 0, 150, 315)
    assert a.forms.editing
    QtTest.QTest.keyClicks(a.forms.editor, "Smith")
    click(b, 0, 400, 500)
    assert win.cv is b and not a.forms.editing
    assert forms.fields(win.doc)[0].value == "Smith" and not b.stale()


def test_text_typed_in_one_pane_then_the_other_is_clicked(win):
    win.doc.add_text(0, (100, 300, 300, 340), "before")
    win.cv.invalidate()
    win._after_change()
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    click(a, 0, 150, 320)
    click(a, 0, 150, 320, double=True)
    assert a.text_editor is not None
    a.text_editor.setPlainText("after")
    click(b, 0, 400, 600)
    assert win.cv is b and a.text_editor is None
    assert win.doc.markups()[0].comment == "after" and not b.stale()
    assert left.tabText(0).startswith("*")


# ---------- two PDFs ----------
def test_two_documents_and_the_panels_follow(win, pdfs):
    left, right = split(win)
    click(right.canvas())
    win.open(pdfs[1])
    pump()
    assert right.count() == 2 and left.count() == 1 and win.doc.path == pdfs[1]
    assert win.thumbs.count() == 2 and win.lbl_page.text() == "Page 1 of 2"
    draw(win, win.cv)
    assert win.mk_table.rowCount() == 1
    click(left.canvas())
    assert win.doc.path == pdfs[0] and win.thumbs.count() == 3 and win.mk_table.rowCount() == 0
    assert not win.doc.modified and not win.doc._undo
    click(right.canvas())
    assert win.mk_table.rowCount() == 1 and win.doc._undo


def test_open_a_file_that_is_in_the_other_pane(win, pdfs):
    left, right = split(win)
    click(right.canvas())
    win.open(pdfs[1])
    click(left.canvas())
    win.open(pdfs[1])                               # shares the document, not a second copy
    pump()
    assert left.count() == 2 and win.pane is left
    views = [cv for cv in win.canvases() if cv.doc.path == pdfs[1]]
    assert len(views) == 2 and views[0].doc is views[1].doc and len(win.documents()) == 2
    win.open(pdfs[1])
    assert left.count() == 2


def test_tab_titles_name_the_sheet(win, tmp_path):
    assert win.tabs.tabText(0) == "a.pdf"
    left, right = split(win)
    assert left.tabText(0) == right.tabText(0) == "a.pdf · p. 1"
    show(right.canvas(), 2)
    assert right.tabText(0) == "a.pdf · p. 3"
    bar = right.canvas().verticalScrollBar()
    bar.setValue(bar.minimum())                                     # scrolled, not jumped
    assert right.tabText(0) == "a.pdf · p. 1"
    path = str(tmp_path / "plan.pdf")
    pathlib.Path(path).write_bytes((pathlib.Path(__file__).parent.parent / "docs" / "riverbend.pdf").read_bytes())
    win.open(path)
    pump()
    show(win.cv, 0)
    assert left.tabText(1) == "plan.pdf · A-101"
    win.close_split()
    assert [left.tabText(i) for i in range(left.count())] == ["a.pdf", "plan.pdf"]


# ---------- moving tabs, turning and closing ----------
def test_move_a_tab_to_the_other_pane(win, pdfs):
    win.open(pdfs[1])
    pump()
    cv = win.cv
    win.show_in_other_pane(cv, move=True)                           # opens the split
    pump()
    left, right = win.tabs, win._second
    assert win.split_open and right.canvas() is cv and win.cv is cv and left.count() == 1
    assert [a.text() for a in win.build_tab_menu(cv).actions() if a.text()] == [
        "Move to other pane", "Show in both panes", "Move tab to a new window", "Close tab"]
    win.show_in_other_pane(cv)                                      # both panes
    pump()
    assert len(win.canvases_for(cv.doc)) == 2 and win.pane is left
    win.show_in_other_pane(win.cv, move=True)                       # moving onto its twin leaves one view
    pump()
    assert len(win.canvases_for(cv.doc)) == 1 and win.split_open
    only = win.tabs.canvas()
    win.show_in_other_pane(only, move=True)                         # nothing left on the first side
    pump()
    assert not win.split_open and win.tabs.count() == 2
    assert {c.doc.path for c in win.canvases()} == set(pdfs)


def test_turning_the_direction(win):
    left, right = split(win)
    assert win.splitter.orientation() == QT.Horizontal and right.x() > left.x()
    views = win.canvases()
    split(win, QT.Vertical)
    assert win.splitter.orientation() == QT.Vertical and right.y() > left.y() and right.x() == left.x()
    assert abs(left.height() - right.height()) < 10 and win.canvases() == views
    assert win.act_split.text() == "Close split"
    win.toggle_split()
    assert not win.split_open and win.act_split.text() == "Open split"


def test_the_keys(win):
    actions = {a.shortcut().toString(): a for a in win.findChildren(W.QAction) if not a.shortcut().isEmpty()}
    actions["Ctrl+2"].trigger()
    assert win.split_open and win.splitter.orientation() == QT.Horizontal
    actions["Ctrl+Shift+H" if sys.platform == "darwin" else "Ctrl+H"].trigger()
    assert win.splitter.orientation() == QT.Vertical
    actions["F6"].trigger()
    assert not win.split_open


def test_closing_the_split_keeps_an_unsaved_second_file(win, pdfs):
    left, right = split(win)
    click(right.canvas())
    win.open(pdfs[1])
    pump()
    draw(win, win.cv)
    cv, doc = win.cv, win.doc
    win.close_view(right.widget(0))                                 # the copy of a.pdf on the right
    assert win.split_open and right.count() == 1
    win._second.cornerWidget().findChild(W.QPushButton).click()     # no question asked
    pump()
    assert not win.split_open and win.cv is cv and win.doc is doc and doc.modified
    assert [left.tabText(i) for i in range(left.count())] == ["a.pdf", "*b.pdf"]
    assert left.canvas() is cv and cv.isVisible()
    doc.modified = False


def test_closing_tabs_asks_only_for_the_last_view(win, monkeypatch):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    draw(win, a)
    doc, rid = a.doc, a.doc.recovery_id
    win.autosave_now()
    asked = answer(monkeypatch, W.QMessageBox.Cancel)
    assert win.close_view(b) and not asked and not win.split_open and win.canvases() == [a]
    assert [r["id"] for r in recovery.entries()] == [] or doc.modified     # still ours, still unsaved
    assert doc._undo
    left, right = split(win)
    assert win.close_view(left.canvas()) and not asked and not win.split_open
    assert not win.close_view(win.cv) and len(asked) == 1 and win.tabs.count() == 1
    answer(monkeypatch, W.QMessageBox.Discard)
    assert win.close_view(win.cv) and win.tabs.count() == 0 and win.cv is None
    assert win.stack.currentWidget() is win.start and not (pathlib.Path(recovery.recovery_dir()) / f"{rid}.pdf").exists()


def test_closing_the_window_asks_once_per_document(win, pdfs, monkeypatch):
    left, right = split(win)
    draw(win, left.canvas())
    click(right.canvas())
    win.open(pdfs[1])
    pump()
    draw(win, win.cv)
    count = len(win.canvases())
    asked = answer(monkeypatch, W.QMessageBox.Cancel)
    assert not win.close() and len(asked) == 1 and win.split_open and len(win.canvases()) == count

    replies = iter([W.QMessageBox.Discard, W.QMessageBox.Cancel])   # Cancel at the second file
    monkeypatch.setattr(W.QMessageBox, "question", lambda *x: next(replies))
    assert not win.close() and win.split_open and len(win.canvases()) == count

    asked = answer(monkeypatch, W.QMessageBox.Save)
    assert win.close() and len(asked) == 2 and not win.canvases()
    for path in pdfs:
        assert len(Document(path).markups()) == 1


def test_save_from_one_pane_clears_the_star_in_both(win):
    left, right = split(win)
    draw(win, left.canvas())
    click(right.canvas())
    win.save()
    pump()
    assert not win.doc.modified
    assert not left.tabText(0).startswith("*") and not right.tabText(0).startswith("*")
    assert not left.canvas().stale() and not right.canvas().stale()


def test_autosave_writes_each_document_once(win, pdfs, monkeypatch):
    left, right = split(win)
    draw(win, left.canvas())
    written = []
    monkeypatch.setattr(recovery, "write", lambda *a: written.append(a))
    assert win.autosave_now() == 1 and len(written) == 1 and written[0][3] == "a.pdf"
    assert win.autosave_now() == 0


# ---------- sync ----------
def test_sync_keeps_the_page_offset(win):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    a.set_zoom(1.5)
    assert b.zoom == 1.5
    click(b)
    show(b, 2)
    assert a.current_page() == 0 and win.view_link.offset == 2

    def place(cv):
        i, (x, y) = cv._doc_point(cv.viewport().rect().center())
        return i, x, y

    for src, dest in ((a, b), (b, a)):
        show(src, 0 if src is a else 2)
        bar = src.verticalScrollBar()
        bar.setValue(bar.value() + 200)
        src.horizontalScrollBar().setValue(src.horizontalScrollBar().value() + 30)
        (i, x, y), (j, u, v) = place(a), place(b)
        assert j - i == 2 and (u, v) == pytest.approx((x, y), abs=2)
    a.set_zoom(2.0)
    (i, x, y), (j, u, v) = place(a), place(b)
    assert b.zoom == 2.0 and j - i == 2 and (u, v) == pytest.approx((x, y), abs=2)

    right.sync_box.setChecked(False)
    was = place(a)
    b.verticalScrollBar().setValue(b.verticalScrollBar().value() + 100)
    assert place(a) == was
    pages = a.current_page(), b.current_page()
    right.sync_box.setChecked(True)                     # ticking it moves no page
    assert (a.current_page(), b.current_page()) == pages


def test_sync_past_the_last_page_keeps_the_offset(win):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    show(b, 1)                                          # offset 1
    bar = a.verticalScrollBar()
    bar.setValue(bar.maximum())                         # page 3: there is no page 4
    assert b.current_page() == 2 and win.view_link.offset == 1
    bar.setValue(bar.minimum())
    assert a.current_page() == 0 and b.current_page() == 1


def test_an_edit_does_not_move_either_view(win):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    a.set_zoom(2)
    show(b, 1)

    def places():
        return [(c.zoom, c.horizontalScrollBar().value(), c.verticalScrollBar().value()) for c in (a, b)]

    before = places()
    draw(win, a)
    assert places() == before
    win.undo()
    assert places() == before


def test_an_edit_renders_only_what_is_shown(win, monkeypatch):
    left, right = split(win)
    a, b = left.canvas(), right.canvas()
    show(b, 2)
    rendered = []
    real = win.doc.render
    monkeypatch.setattr(win.doc, "render", lambda i, *x, **k: rendered.append(i) or real(i, *x, **k))
    assert 0 in a._pix
    a.doc.add_rect(0, (10, 10, 50, 50))
    a.invalidate([0])
    pump()
    assert rendered == [0]                              # the changed page, once: the views share the picture


# ---------- the rest of the program ----------
def test_search_results_stay_with_their_pdf(win, pdfs):
    left, right = split(win)
    click(right.canvas())
    win.open(pdfs[1])
    pump()
    win.search_edit.setText("Sheet 2")
    win.do_search()
    click(left.canvas())
    page = win.cv.current_page()
    win.next_hit()
    assert win.cv.current_page() == page and "another PDF" in win.statusBar().currentMessage()


def test_claude_works_on_the_active_pane(win, pdfs, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENREVU_MCP_DIR", str(tmp_path / "mcp"))
    bridge = McpBridge(win)
    assert bridge.start()
    try:
        left, right = split(win)
        listed = call("list_documents")["documents"]
        assert len(listed) == 1 and listed[0]["name"] == "a.pdf" and listed[0]["active"]
        click(right.canvas())
        other = call("open_document", path=pdfs[1])["document"]
        assert right.count() == 2 and left.count() == 1
        first = listed[0]["document"]
        ids = [d["document"] for d in call("list_documents")["documents"]]
        assert len(ids) == 2 and set(ids) == {first, other}

        # writing to a document shown on the other side redraws it there and does not move the user
        click(left.canvas())
        before = shot(left.canvas())[0]
        call("place_counts", page=1, points=[[100, 100]], group="x", document=other)
        assert win.pane is left and left.tabText(0) == "a.pdf · p. 1"
        call("place_counts", page=1, points=[[100, 100]], group="x")
        assert shot(left.canvas())[0] != before and left.tabText(0).startswith("*")
        assert all(not c.stale() for c in (left.canvas(), right.canvas()))

        call("activate_document", document=other)
        assert win.pane is right and win.doc.path == pdfs[1]
        call("goto", page=2)
        assert win.cv.current_page() == 1

        # typing on either side refuses a change
        click(left.canvas())
        monkeypatch.setattr(W.QMessageBox, "question", lambda *x: W.QMessageBox.Discard)
        win.cv.doc.add_text(0, (100, 300, 300, 340), "hello")
        win.cv.invalidate()
        click(left.canvas(), 0, 150, 320)
        click(left.canvas(), 0, 150, 320, double=True)
        assert win.cv.text_editor is not None
        refused("place_counts", "typing|busy|finish", page=1, points=[[10, 10]], group="y")
        win.cv.cancel_text()
        hidden = right.canvas()
        hidden._pts = [(0, 0)]                          # a shape half drawn in the other pane
        refused("place_counts", "drawing|busy|finish|middle", page=1, points=[[10, 10]], group="y")
        hidden._pts = []
    finally:
        bridge.stop()


def test_takeoff_window_follows_the_active_pane(win, pdfs):
    from openrevu import takeoff
    left, right = split(win)
    click(right.canvas())
    win.open(pdfs[1])
    pump()
    workspace = takeoff.open_workspace(win)
    assert workspace.windowTitle().endswith("b.pdf")
    click(left.canvas())
    assert workspace.windowTitle().endswith("a.pdf")
    workspace.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_theme_change_while_split(win, theme):
    left, right = split(win)
    action = next(a for a in win.findChildren(W.QAction) if a.data() == theme)
    action.trigger()
    pump(80)
    for pane in (left, right):
        pane.glass.refresh()
        assert pane.glass.nav.isVisible()
    click(right.canvas())
    assert right.glass.tools.isVisible()
    next(a for a in win.findChildren(W.QAction) if a.data() == "light").trigger()


def test_open_and_close_many_times(win, pdfs):
    count = None
    for i in range(12):
        left, right = split(win, QT.Vertical if i % 2 else QT.Horizontal)
        click(right.canvas())
        if i % 3 == 0:
            win.open(pdfs[1])
            pump()
            draw(win, win.cv)
            win.cv.doc.modified = False
            win.close_view(win.cv)
            if not win.split_open:
                continue
        old = right.canvases()
        assert win.close_split()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        pump()
        assert all(sip.isdeleted(c) or c is win.cv for c in old)
        live = len(win.findChildren(W.QGraphicsView))
        count = live if count is None else count
        assert live == count and len(win.canvases()) == 1
    split(win)
    assert win.tabs.glass.tools is not None
