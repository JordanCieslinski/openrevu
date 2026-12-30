"""Several documents at once."""
import os

import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt

from openrevu.core import Document
from openrevu.quick.render import KEEP

from conftest import Hand, make_pdf, pump


def draw(b, at=(100, 100)):
    b.view.fit_page()
    b.setTool("rectangle")
    Hand(b).drag(at, (at[0] + 100, at[1] + 80))
    b.setTool("select")


@pytest.fixture
def two(backend, tmp_path):
    paths = [make_pdf(tmp_path / "one.pdf", pages=4), make_pdf(tmp_path / "two.pdf", size=(400, 600))]
    backend.openFiles(paths)
    return backend, paths


def names(b):
    return [row["name"] for row in b.tabRows.rows]


def test_each_file_gets_a_tab_and_an_open_one_is_shown_again(two, tmp_path, monkeypatch):
    b, paths = two
    assert names(b) == ["one", "two"] and b.tabIndex == 1 and b.title == "two"
    asked = []
    b.unsavedQuestion.connect(asked.append)
    draw(b)
    monkeypatch.chdir(tmp_path)
    b.openFile("one.pdf")                                # the same file by another spelling
    assert names(b) == ["one", "two"] and b.tabIndex == 0 and not asked
    assert [r["modified"] for r in b.tabRows.rows] == [False, True]
    assert b.tabRows.rows[0]["path"] == paths[0]


def test_each_tab_is_exactly_where_it_was_left(two):
    b, _ = two
    b.selectTab(0)
    view = b.view
    view.set_zoom(2.3)
    view.go_to(2)
    view.scroll_by(17, 31)
    draw_at = view.zoom, view.sx, view.sy, view.currentPage
    b.selectTab(1)
    assert b.pageCount == 1 and view.currentPage == 0 and view.zoom != draw_at[0]
    view.zoom_at(1.7, 200, 150)
    other = view.zoom, view.sx, view.sy
    b.selectTab(0)
    assert (view.zoom, view.sx, view.sy, view.currentPage) == draw_at and b.pageCount == 4
    assert b.subtitle.startswith("Page 3 of 4")
    b.selectTab(1)
    assert (view.zoom, view.sx, view.sy) == other
    view.set_viewport(1300, 800, 1.0)                    # the window grew while the other tab was away
    centre = view.to_world(650, 400)
    b.selectTab(0)
    b.selectTab(1)
    assert view.to_world(650, 400) == pytest.approx(centre, abs=1)


def test_selection_history_and_open_text_stay_with_their_tab(two):
    b, _ = two
    draw(b)
    hand = Hand(b)
    hand.click((150, 140))
    assert b.selection["count"] == 1
    b.selectTab(0)
    assert not b.selection and not b.overlay["handles"] and not b.canUndo
    b.view.fit_page()
    b.setTool("text")
    hand.drag((100, 200), (260, 250))
    b.setDraftText("half typed")
    b.selectTab(1)                                       # switching keeps what was typed, in its own document
    assert not b.textEdit["active"] and [m.kind for m in hand.markups()] == ["Square"]
    assert b.selection["count"] == 1 and b.canUndo
    b.selectTab(0)
    assert [m.comment for m in hand.markups()] == ["half typed"]


def test_a_drag_and_a_search_do_not_follow_to_the_next_tab(two):
    b, _ = two
    draw(b)
    hand = Hand(b)
    b.press(*hand.at((140, 130)), 0)
    b.pointerMoved(*hand.at((200, 180)))
    assert b.view.floating["source"]
    b.search("Alpha")
    old = b._search_id
    b.selectTab(0)
    assert not b.view.floating["source"] and not b.results.rows and b._search_id > old
    b.release(300, 300)
    b.view.service.found.emit(old, [(0, (1, 1, 2, 2), "Alpha")])      # a late answer about the other file
    assert not b.results.rows
    b.selectTab(1)
    assert tuple(hand.markups()[0].rect)[:2] == pytest.approx((100, 100), abs=3)


def test_closing_a_tab_asks_about_that_tab_only(two):
    b, paths = two
    asked = []
    b.unsavedQuestion.connect(asked.append)
    b.selectTab(0)
    draw(b)
    b.selectTab(1)
    b.closeTab(1)                                        # unchanged: closes at once
    assert names(b) == ["one"] and not asked
    b.openFile(paths[1])
    b.closeTab(0)
    assert asked == ["one"] and b.title == "one"
    b.selectTab(1)                                       # the question is about the tab that is shown
    b.closeTab(1)
    assert b.title == "one" and names(b) == ["one", "two"]
    b.answerUnsaved("cancel")
    assert names(b) == ["one", "two"] and b.modified
    b.closeTab(0)
    b.answerUnsaved("discard")
    assert names(b) == ["two"] and not Document(paths[0]).markups()
    b.run("closeTab")
    assert not b.hasDocument and names(b) == [] and b.title == "" and b.tabIndex == -1 and b.tool == "pan"
    assert not b.view.pages


def test_closing_the_window_asks_about_every_changed_tab(two, tmp_path):
    b, paths = two
    third = make_pdf(tmp_path / "three.pdf")
    b.openFile(third)
    for tab in (0, 2):
        b.selectTab(tab)
        draw(b)
    asked, ui = [], []
    b.unsavedQuestion.connect(asked.append)
    b.uiRequest.connect(ui.append)
    assert not b.requestClose()
    assert asked == ["one"] and b.title == "one"
    b.answerUnsaved("discard")
    assert asked == ["one", "three"] and b.title == "three"
    b.answerUnsaved("cancel")                            # stops everything: nothing has been thrown away
    assert not ui and [r["modified"] for r in b.tabRows.rows] == [True, False, True]
    assert not b.requestClose()
    b.answerUnsaved("save")
    b.answerUnsaved("discard")
    assert ui == ["close"] and Document(paths[0]).markups() and not Document(third).markups()


def test_a_password_is_asked_for_each_locked_file_in_turn(backend, tmp_path):
    plain = make_pdf(tmp_path / "plain.pdf")
    locked = []
    for name in ("first", "second"):
        path = str(tmp_path / f"{name}.pdf")
        with fitz.open(plain) as doc:
            doc.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=name, owner_pw="own")
        locked.append(path)
    asked = []
    backend.passwordNeeded.connect(lambda name, wrong: asked.append((name, wrong)))
    backend.openFiles([locked[0], plain, locked[1]])
    assert asked == [("first.pdf", False)] and not backend.hasDocument
    backend.openWithPassword("wrong")
    backend.openWithPassword("first")
    assert asked == [("first.pdf", False), ("first.pdf", True), ("second.pdf", False)]
    assert names(backend) == ["first", "plain"] and backend.title == "plain"
    backend.cancelPassword()
    assert names(backend) == ["first", "plain"]
    backend.openFile(locked[1])
    backend.openWithPassword("second")
    assert names(backend) == ["first", "plain", "second"]
    for tab in (0, 2, 1, 0):
        backend.selectTab(tab)
        pump(lambda: not backend.view.busy)
        assert not backend.view._broken


def test_a_question_holds_the_tab_while_more_files_arrive(two, tmp_path):
    b, _ = two
    draw(b)
    b.closeTab(1)
    b.openFile(make_pdf(tmp_path / "late.pdf"))
    assert b.title == "two" and names(b) == ["one", "two"]
    b.answerUnsaved("cancel")
    assert names(b) == ["one", "two", "late"] and b.title == "late"


def test_save_as_refuses_a_file_open_in_another_tab(two):
    b, paths = two
    said = []
    b.message.connect(said.append)
    b.saveAs(paths[0])
    b.saveCopy(paths[0], False)
    assert len(said) == 2 and b.title == "two" and Document(paths[0]).page_count == 4


def test_the_render_process_keeps_a_few_documents_and_survives_a_restart(backend, tmp_path):
    service = backend.view.service
    paths = [make_pdf(tmp_path / f"f{i}.pdf", text=f"file {i}") for i in range(KEEP + 2)]
    backend.openFiles(paths)
    for index in (*range(len(paths)), 0, len(paths) - 1, 1):
        backend.selectTab(index)
        pump(lambda: not backend.view.busy)
        assert not backend.view._broken and len(service._held) <= KEEP
    service._process.kill()
    pump(lambda: service._restarts == 1)
    for index in (0, 1, 3):
        backend.selectTab(index)
        backend.view.zoom_at(2.0, 300, 300)
        pump(lambda: not backend.view.busy)
        assert not backend.view._broken


def test_pictures_kept_for_hidden_tabs_are_bounded(backend, tmp_path, monkeypatch):
    from openrevu.quick import view as module
    monkeypatch.setattr(module, "STASH_BUDGET", 3 * 1024 * 1024)
    backend.openFiles([make_pdf(tmp_path / f"f{i}.pdf", size=(2000, 1500)) for i in range(6)])
    for index in range(6):
        backend.selectTab(index)
        pump(lambda: not backend.view.busy)
    assert sum(size for _, size in backend.view._stash.values()) <= 3 * 1024 * 1024
    backend.selectTab(0)
    pump(lambda: not backend.view.busy)
    for _ in range(6):
        backend.closeTab(0)
    assert not backend.view._stash and not backend.view._places and not backend.view.service._held


def test_shortcuts_click_and_close_button(window):
    w, b = window, window.backend
    b.openFile(window.second)
    w.settle()
    assert b.tabIndex == 1
    w.key(Qt.Key_Tab, Qt.ControlModifier)
    assert b.tabIndex == 0
    w.key(Qt.Key_Tab, Qt.ControlModifier)
    assert b.tabIndex == 1
    w.key(Qt.Key_Backtab, Qt.ControlModifier | Qt.ShiftModifier)
    assert b.tabIndex == 0
    second = next(w.items(lambda i: i.property("name") == "other" and i.property("path")))
    w.click(w.centre(second))
    assert b.title == "other"
    w.key(Qt.Key_W, Qt.ControlModifier)
    w.settle()
    assert names(b) == ["plan"] and w.root.isVisible()
    w.click(w.centre(w.button("Open in a new tab")))
    w.settle(10)
    assert w.root.isVisible()


def test_a_half_typed_name_is_kept_when_the_keys_change_tab(window):
    w, b = window, window.backend
    b.openFile(window.second)
    b.setTool("rectangle")
    w.hand.drag((100, 100), (160, 140))
    b.setTool("select")
    w.hand.click((130, 120))
    w.settle()
    field = next(w.items(lambda i: i.property("label") == "Name" and i.property("value") is not None))
    w.click(w.centre(field))
    w.key(Qt.Key_A, Qt.ControlModifier)
    from PySide6.QtTest import QTest
    for letter in "door":
        QTest.keyClick(w.root, letter)
    w.key(Qt.Key_Tab, Qt.ControlModifier)
    assert b.title == "plan" and not w.hand.markups()
    w.key(Qt.Key_Tab, Qt.ControlModifier)
    assert [m.subject for m in w.hand.markups()] == ["door"]


@pytest.mark.parametrize("mac", [False, True], ids=["windows", "mac"])
def test_nothing_in_the_top_overlaps_at_the_narrowest_width(window, mac):
    w, b = window, window.backend
    if mac:
        w.root.setProperty("macLayout", True)
        w.root.setProperty("forcedSafeTop", 28)
    b.openFiles([window.second, window.third])
    w.root.setWidth(800)
    w.settle(30)

    def box(item):
        at = item.mapToScene(item.boundingRect().topLeft())
        return at.x(), at.y(), at.x() + item.width(), at.y() + item.height()

    def find(matches):
        return next(w.items(matches))

    strip = find(lambda i: i.objectName() == "tabStrip")
    panels = [find(lambda i: i.property("label") == label and "Button" in i.metaObject().className()).parentItem()
              for label in ("Select", "Search")]
    toolbar, right = (box(p) for p in panels)
    assert toolbar[0] >= 250 and toolbar[2] <= right[0] and right[2] <= 800
    assert min(toolbar[1], right[1]) >= box(strip)[3]
    plus = box(find(lambda i: i.objectName() == "newBlank"))        # the last thing in the strip
    assert plus[2] <= 800 - (8 if mac else 0)
    first = box(find(lambda i: i.property("name") == "plan" and i.property("path")))
    if mac:
        assert first[0] >= 80 and (first[1] + first[3]) / 2 == pytest.approx(14, abs=1)
    sidebar = find(lambda i: i.property("headerHeight") is not None)
    assert box(sidebar)[1] >= box(strip)[3]
    chip = next(w.items(lambda i: i.objectName() == "detailText"), None)
    if chip:
        assert box(chip)[2] <= toolbar[0]
