"""Many panes, detached windows and the arrangement that is put back, driven through the real window."""
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W, sip

from openrevu import arrangement, compare_ui, recovery, workspaces
from openrevu.core import Document
from openrevu.detached import fit_rect
from openrevu.gui import FileOpener, Main, QUIT_EVENT
from openrevu.mcp_bridge import McpBridge
from openrevu.split_view import MAX_PANES, leaves

from .test_mcp import call
from .test_split_view import answer, click, make_pdf, pdfs, point, pump, shot, show, win  # noqa: F401

QT = QtCore.Qt


def four(w):
    """A 2 by 2 grid. The active pane is the top left one."""
    a = w.tabs
    assert w.split_pane(a, QT.Horizontal)
    b = w.panes[1]
    assert w.split_pane(a, QT.Vertical) and w.split_pane(b, QT.Vertical)
    pump()
    return w.panes


def grid(w, across, down):
    """`across` columns of `down` panes each."""
    for _ in range(across - 1):
        widest = max(w.panes, key=lambda p: p.width())
        assert w.split_pane(widest, QT.Horizontal), w.statusBar().currentMessage()
        pump(5)
    for column in list(w.panes):
        stack = [column]
        for _ in range(down - 1):
            tallest = max(stack, key=lambda p: p.height())
            before = w.panes
            assert w.split_pane(tallest, QT.Vertical), w.statusBar().currentMessage()
            stack += [p for p in w.panes if p not in before]
            pump(5)
    return w.panes


def detach(w, cv=None):
    cv = cv or w.cv
    assert w.detach_view(cv)
    pump(60)
    return w.pane_of(cv).window()


def draw(w, cv, a=(100, 150), b=(200, 250)):
    w.set_tool("Rectangle")
    vp = cv.viewport()
    QtTest.QTest.mousePress(vp, QT.LeftButton, pos=point(cv, 0, *a))
    QtTest.QTest.mouseMove(vp, point(cv, 0, *b))
    QtTest.QTest.mouseRelease(vp, QT.LeftButton, pos=point(cv, 0, *b))
    pump()


def drag_tab(bar, index, to):
    """Press tab `index` and let go at the global position `to`."""
    def send(kind, at, buttons):
        ev = QtGui.QMouseEvent(kind, QtCore.QPointF(bar.mapFromGlobal(at)), QtCore.QPointF(at),
                               QT.LeftButton, buttons, QT.NoModifier)
        W.QApplication.sendEvent(bar, ev)

    start = bar.mapToGlobal(bar.tabRect(index).center())
    send(QtCore.QEvent.MouseButtonPress, start, QT.LeftButton)
    send(QtCore.QEvent.MouseMove, to, QT.LeftButton)
    send(QtCore.QEvent.MouseButtonRelease, to, QT.NoButton)
    pump(60)


# ---------- many panes ----------
def test_split_any_pane_and_close_one_or_all(win):
    win.cv.set_zoom(1.0)
    panes = four(win)
    assert len(panes) == 4 and win.split_open and leaves(win.splitter) == panes
    assert win.splitter.orientation() == QT.Horizontal
    assert [win.splitter.widget(i).orientation() for i in range(2)] == [QT.Vertical, QT.Vertical]
    assert len({id(p.canvas().doc) for p in panes}) == 1 and len(win.documents()) == 1
    assert sum(p.accent.isVisible() for p in panes) == 1
    assert sum(p.glass.tools is not None for p in panes) == 1
    assert all(p.sync_box.isVisible() and p.close_button.isVisible() for p in panes)

    win.set_active_pane(panes[3])
    assert win.close_pane() and len(win.panes) == 3 and win.pane in win.panes
    win.panes[1].close_button.click()
    pump()
    assert len(win.panes) == 2
    assert win.close_split() and win.panes == [win.tabs] and not win.split_open and win.tabs.count() == 1
    assert win.splitter.count() == 1 and win.act_split.text() == "Open split"


def test_closing_the_first_pane_keeps_its_object_and_every_file(win, pdfs):
    first = win.tabs
    panes = four(win)
    win.set_active_pane(panes[1])                       # below the first
    win.open(pdfs[1])
    pump()
    docs = {cv.doc.path for cv in win.canvases()}
    assert win.close_pane(first)
    pump()
    assert first in win.panes and len(win.panes) == 3 and {cv.doc.path for cv in win.canvases()} == docs
    assert all(p.count() for p in win.panes) and leaves(win.splitter)[0] is first
    while len(win.panes) > 1:
        assert win.close_pane(win.panes[-1])
        pump()
    assert first.count() == 2 and {cv.doc.path for cv in win.canvases()} == docs


def test_closing_the_last_tab_of_a_pane_closes_the_pane(win):
    panes = four(win)
    assert win.close_view(panes[2].canvas())
    pump()
    assert len(win.panes) == 3 and all(p.count() for p in win.panes) and panes[2] not in win.panes


def test_sixteen_panes_and_no_more(win):
    win.resize(1600, 1000)
    pump()
    win.cv.set_zoom(1.0)
    panes = grid(win, 4, 4)
    assert len(panes) == MAX_PANES
    assert not win.split_pane(win.pane, QT.Vertical) and "at most 16" in win.statusBar().currentMessage()
    assert not win.detach_view(win.cv) and len(win.panes) == 16
    for p in win.panes:
        nav = p.glass.nav
        assert p.rect().contains(nav.geometry()), (p.size(), nav.geometry())    # nothing clipped
    assert win.close_split() and len(win.panes) == 1
    assert len(four(win)) == 4                          # closed panes are used again


def test_a_pane_too_small_to_split_is_refused(win):
    win.resize(1000, 700)
    pump()
    win.split_pane(win.pane, QT.Horizontal)
    pump()
    width = win.width()
    for _ in range(8):
        win.split_pane(win.pane, QT.Horizontal)
        pump()
    assert "too small" in win.statusBar().currentMessage() and len(win.panes) < 8
    assert win.width() == width                         # two panes need what they did; more do not widen it


def test_the_menu_items_work_on_the_active_pane(win):
    actions = {c.id: c.action for c in win.shortcuts.commands.values()}
    actions["View/Split view/Split this pane side by side"].trigger()
    pump()
    actions["View/Split view/Split this pane top and bottom"].trigger()
    pump()
    assert len(win.panes) == 3
    actions["View/Split view/Close this pane"].trigger()
    assert len(win.panes) == 2
    actions["View/Split view/Close this pane"].trigger()
    actions["View/Split view/Close this pane"].trigger()        # the only pane stays
    assert len(win.panes) == 1 and win.cv is not None


def test_ctrl_h_turns_the_divider_of_the_active_pane(win):
    panes = four(win)
    win.set_active_pane(panes[0])
    assert win.split_view(QT.Horizontal) and len(win.panes) == 4
    assert panes[0].parentWidget().orientation() == QT.Horizontal
    assert panes[2].parentWidget().orientation() == QT.Vertical


def test_edits_show_in_every_pane_with_one_history(win, tmp_path):
    win.cv.set_zoom(1.0)
    panes = four(win)
    views = [p.canvas() for p in panes]
    before = [shot(v)[0] for v in views]
    draw(win, views[2])
    assert len(win.doc.markups()) == 1
    assert all(not v.stale() and shot(v)[0] != b for v, b in zip(views, before))
    click(views[1])
    win.undo()
    assert not win.doc.markups() and all(not v.stale() for v in views)
    win.redo()
    pump()
    out = str(tmp_path / "saved.pdf")
    win.doc.save(out)
    for v in views:
        v.reload()
    pump()
    fresh = Document(out)
    for v in views:                                     # what each shows is what the saved file renders to
        item = v._pix[0]
        scale = v.zoom * item.pixmap().devicePixelRatio()
        pix = fresh.render(0, scale)
        image = QtGui.QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
        assert item.pixmap().toImage().convertToFormat(QtGui.QImage.Format_RGB888) == image.convertToFormat(
            QtGui.QImage.Format_RGB888)


def test_views_share_what_they_render(tmp_path, win):
    path = make_pdf(tmp_path / "large.pdf", 1, (2592, 1728))
    win.open(path)
    pump()
    win.cv.set_zoom(1.0)
    win.resize(1600, 1000)
    pump()
    grid(win, 4, 4)
    pump(100)
    views = [p.canvas() for p in win.panes]
    assert len(views) == 16 and len({v.zoom for v in views}) == 1
    pictures = {i.pixmap().cacheKey() for v in views for i in (*v._pix.values(), *v._detail.values())}
    assert len(pictures) <= 6, len(pictures)
    calls = []
    doc, real = views[0].doc, views[0].doc.render
    doc.render = lambda *a, **k: calls.append(a) or real(*a, **k)
    try:
        doc.add_rect(0, (10, 10, 200, 200))
        views[0].invalidate([0])
        pump()
        assert len(calls) <= 6, len(calls)
        assert all(not v.stale() for v in views)
    finally:
        doc.render = real


def test_hiding_markups_redraws_every_view(win):
    win.doc.add_rect(0, (100, 150, 300, 350))
    win.cv.invalidate()
    win.cv.set_zoom(1.0)
    panes = four(win)
    before = [shot(p.canvas())[0] for p in panes]
    win.mk.set_hide("all")
    pump()
    for p, key in zip(panes, before):
        assert shot(p.canvas())[0] != key and not p.canvas().stale()
    win.mk.set_hide("show")


def test_sync_three_panes_and_the_chosen_ones(win):
    win.cv.set_zoom(1.0)
    a = win.cv
    assert win.split_pane(win.tabs, QT.Horizontal) and win.split_pane(win.pane, QT.Vertical)
    pump()
    b, c = win.panes[1].canvas(), win.panes[2].canvas()
    show(b, 1)
    show(c, 2)
    assert win.view_link.offsets == [0, 1, 2]
    a.verticalScrollBar().setValue(a.verticalScrollBar().value() + 100)
    pump()
    assert [v.current_page() for v in (a, b, c)] == [0, 1, 2]
    a.set_zoom(1.5)
    assert b.zoom == c.zoom == 1.5
    win.panes[2].sync_box.setChecked(False)
    a.set_zoom(1.0)
    assert b.zoom == 1.0 and c.zoom == 1.5
    win.panes[2].sync_box.setChecked(True)
    assert c.zoom == 1.0
    win.sync_all(False)
    a.set_zoom(2.0)
    assert (b.zoom, c.zoom) == (1.0, 1.0) and not any(p.sync_box.isChecked() for p in win.panes)
    win.sync_all(True)
    assert (b.zoom, c.zoom) == (2.0, 2.0)


def test_sync_that_was_off_stays_off_with_more_panes(win):
    win.split_view()
    pump()
    win._second.sync_box.setChecked(False)
    assert win.split_pane(win.pane, QT.Vertical)
    pump()
    assert not any(p.sync_box.isChecked() for p in win.panes)
    win.close_pane(win.panes[-1])
    assert not win._second.sync_box.isChecked() and not win.view_link.enabled


def test_a_half_drawn_shape_ends_when_the_pane_changes_or_closes(win):
    win.cv.set_zoom(1.0)
    panes = four(win)
    a, b = panes[0].canvas(), panes[1].canvas()
    win.set_tool("Polyline")
    click(a, 0, 100, 100)
    assert a._pts
    click(b, 0, 150, 150)
    assert not a._pts and win.cv is b
    assert win.close_pane(panes[1])
    pump()
    assert not win.doc.markups()


def test_closing_panes_with_work_still_queued_does_not_crash(win):
    for _ in range(5):
        win.split_pane(win.pane, QT.Horizontal if len(win.panes) % 2 else QT.Vertical)
        cv = win.cv
        cv._zoom_by(1.3, cv.viewport().rect().center())        # a wheel zoom not yet settled
        win.close_pane()                                        # before any queued call has run
    win.split_pane(win.pane, QT.Horizontal)
    win.detach_view(win.cv)
    win.move_back()
    pump(400)
    assert len(win.canvases()) >= 1


def test_drag_a_tab_to_another_pane_and_move_to_next(win, pdfs):
    win.open(pdfs[1])
    pump()
    assert win.split_pane(win.tabs, QT.Horizontal)
    pump()
    left, right = win.panes
    cv = left.widget(0)
    drag_tab(left.tabBar(), 0, right.mapToGlobal(right.rect().center()))
    assert right.indexOf(cv) >= 0 and win.pane is right and win.cv is cv and left.count() == 1
    assert [a.text() for a in win.build_tab_menu(cv).actions() if a.text()][0] == "Move to other pane"
    assert win.split_pane(right, QT.Vertical)
    pump()
    assert "Move tab to next pane" in [a.text() for a in win.build_tab_menu(win.cv).actions()]
    moved, source = win.cv, win.pane
    win.show_in_other_pane(moved, move=True)
    pump()
    assert win.pane is not source and win.cv.doc is moved.doc
    # a short drag along the strip only reorders
    bar = win.pane.tabBar()
    count = len(win.panes)
    drag_tab(bar, 0, bar.mapToGlobal(bar.tabRect(0).center() + QtCore.QPoint(40, 0)))
    assert len(win.panes) == count and not win._windows


# ---------- detached windows ----------
def test_move_a_tab_to_a_new_window_and_back(win, pdfs):
    win.open(pdfs[1])
    pump()
    cv = win.cv
    host = detach(win, cv)
    assert host is not win and host.isVisible() and cv.window() is host and win.cv is cv
    assert host.windowTitle().startswith("b.pdf") and host.windowTitle().endswith("OpenRevu")
    pane = win.pane_of(cv)
    assert pane.glass.tools is host.tool_bar and host.tool_bar.isVisible() and pane.glass.nav.isVisible()
    assert win.tabs.glass.tools.isVisible()             # the main window keeps its own tools
    assert pane.back_button.isVisible() and not pane.close_button.isVisible()
    assert win.thumbs.count() == 2
    assert "Move back to the main window" in [a.text() for a in win.build_tab_menu(cv).actions()]
    pane.back_button.click()
    pump()
    assert not win._windows and cv.window() is win and win.tabs.count() == 2 and win.cv is cv
    pump()
    assert sip.isdeleted(host) or not host.isVisible()


def test_tools_shortcuts_and_panels_follow_a_detached_window(win, pdfs):
    win.cv.set_zoom(1.0)
    win.open(pdfs[1])
    pump()
    main_cv = win.tabs.widget(0)
    win.tabs.setCurrentWidget(main_cv)
    win.tabs.setCurrentIndex(1)
    cv = win.cv
    host = detach(win, cv)
    cv.set_zoom(1.0)
    cv.fit_page()
    pump()
    draw(win, cv)
    assert len(cv.doc.markups()) == 1 and not main_cv.doc.markups() and win.mk_table.rowCount() == 1
    host.activateWindow()
    cv.setFocus()
    pump()
    QtTest.QTest.keyClick(cv, QT.Key_Z, QT.ControlModifier)
    pump()
    assert not cv.doc.markups()
    QtTest.QTest.keyClick(cv, QT.Key_Y, QT.ControlModifier)
    pump()
    assert len(cv.doc.markups()) == 1
    QtTest.QTest.keyClick(cv, QT.Key_R)
    assert cv.tool == main_cv.tool == win.cv.tool
    assert host.tool_bar.isVisible()

    win.activateWindow()                                # as the press would
    click(main_cv)
    assert win.cv is main_cv and win.thumbs.count() == 3 and win.mk_table.rowCount() == 0
    host.activateWindow()
    pump(60)
    assert win.cv is cv and win.thumbs.count() == 2 and win.mk_table.rowCount() == 1


def test_coming_back_to_the_main_window(win, pdfs, monkeypatch):
    win.open(pdfs[1])
    pump()
    cv = win.cv
    host = detach(win, cv)
    host.activateWindow()
    pump()
    assert win.cv is cv
    # over a panel: what the panel shows stays
    monkeypatch.setattr(W.QApplication, "widgetAt", staticmethod(lambda *a: win.mk_table.viewport()))
    win.activateWindow()
    pump(60)
    assert win.cv is cv
    # a key that reaches the main window's drawing belongs to it
    main_cv = win.tabs.canvas()
    QtTest.QTest.keyClick(main_cv, QT.Key_Escape)
    pump()
    assert win.cv is main_cv
    host.activateWindow()
    pump(60)
    assert win.cv is cv
    monkeypatch.setattr(W.QApplication, "widgetAt", staticmethod(lambda *a: None))
    win.activateWindow()
    pump(60)
    assert win.cv is main_cv


def test_the_only_tab_in_a_window_leaves_the_panels_usable(win):
    cv = win.cv
    host = detach(win, cv)
    assert win.stack.currentWidget() is win.start and win.canvases() == [cv]
    assert win.right_dock.isVisible() and win.props_bar.isEnabled() and win.thumbs.count() == 3
    host.move(win.frameGeometry().right() + 50, 0)      # clear of the main window
    pump()
    drag_tab(win.pane_of(cv).tabBar(), 0, win.mapToGlobal(win.rect().center()))
    pump()
    assert not win._windows and win.tabs.canvas() is cv and win.stack.currentWidget() is not win.start
    assert sip.isdeleted(host) or not host.isVisible()


def test_drag_a_tab_out_of_the_window(win, pdfs):
    win.open(pdfs[1])
    pump()
    cv = win.cv
    away = QtCore.QPoint(win.frameGeometry().right() + 300, win.frameGeometry().bottom() + 300)
    drag_tab(win.tabs.tabBar(), 1, away)
    assert len(win._windows) == 1 and cv.window() is win._windows[0] and win.tabs.count() == 1
    host = win._windows[0]
    areas = W.QApplication.primaryScreen().availableGeometry()
    assert areas.contains(host.geometry().topLeft()) and areas.contains(host.geometry().center())


def test_one_document_in_two_windows(win, monkeypatch):
    win.cv.set_zoom(1.0)
    win.split_view()
    pump()
    a, b = win.tabs.canvas(), win._second.canvas()
    host = detach(win, b)
    assert a.doc is b.doc and not win.split_open and win.many_panes
    b.set_zoom(1.0)
    before = shot(a)[0]
    draw(win, b)
    assert shot(a)[0] != before and not a.stale() and win.tabs.tabText(0).startswith("*")
    assert host.windowTitle().startswith("*a.pdf")
    asked = answer(monkeypatch, W.QMessageBox.Cancel)
    assert host.close() and not asked and not win._windows and win.canvases() == [a]
    assert a.doc.modified
    a.doc.modified = False


@pytest.mark.parametrize("button", ["Cancel", "Save", "Discard"])
def test_closing_a_detached_window_asks_like_closing_a_tab(win, pdfs, monkeypatch, button):
    win.open(pdfs[1])
    pump()
    cv = win.cv
    cv.doc.add_rect(0, (10, 10, 50, 50))
    cv.invalidate()
    host = detach(win, cv)
    asked = answer(monkeypatch, getattr(W.QMessageBox, button))
    closed = host.close()
    pump()
    assert len(asked) == 1
    if button == "Cancel":
        assert not closed and win._windows == [host] and host.isVisible() and cv.doc.modified
    else:
        assert closed and not win._windows and len(win.canvases()) == 1
        assert len(Document(pdfs[1]).markups()) == (button == "Save")


def test_quitting_asks_about_every_window_and_cancel_changes_nothing(win, pdfs, monkeypatch):
    win.cv.doc.add_rect(0, (10, 10, 50, 50))
    win.cv.invalidate()
    win.open(pdfs[1])
    pump()
    cv = win.cv
    cv.doc.add_rect(0, (10, 10, 50, 50))
    cv.invalidate()
    host = detach(win, cv)
    replies = iter([W.QMessageBox.Discard, W.QMessageBox.Cancel])
    monkeypatch.setattr(W.QMessageBox, "question", lambda *x: next(replies))
    assert not win.close()
    pump()
    assert win._windows == [host] and host.isVisible() and len(win.canvases()) == 2
    assert all(c.doc.modified for c in win.canvases())

    # quitting from the Dock or at logout goes the same way
    opener = FileOpener(win)
    app = W.QApplication.instance()
    replies = iter([W.QMessageBox.Cancel])
    event = QtCore.QEvent(QtCore.QEvent.Type(QUIT_EVENT))
    assert opener.eventFilter(app, event) and not event.isAccepted() and win._windows

    asked = answer(monkeypatch, W.QMessageBox.Save)
    assert win.close() and len(asked) == 2 and not win.canvases() and not win._windows
    for path in pdfs:
        assert len(Document(path).markups()) == 1


def test_quitting_with_one_pane_and_two_tabs_keeps_both_on_cancel(win, pdfs, monkeypatch):
    win.open(pdfs[1])
    pump()
    win.cv.doc.add_rect(0, (10, 10, 50, 50))
    answer(monkeypatch, W.QMessageBox.Cancel)
    assert not win.close() and win.tabs.count() == 2


def test_autosave_and_recovery_cover_detached_windows(win, pdfs):
    win.open(pdfs[1])
    pump()
    cv = win.cv
    detach(win, cv)
    cv.doc.add_rect(0, (10, 10, 50, 50))
    win.tabs.canvas().doc.add_rect(0, (10, 10, 50, 50))
    assert win.autosave_now() == 2
    own = {c.doc.recovery_id for c in win.canvases()}
    assert len(own) == 2 and recovery.entries(own) == []
    for c in win.canvases():
        c.doc.modified = False


def test_claude_works_on_the_document_of_a_detached_window(win, pdfs, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENREVU_MCP_DIR", str(tmp_path / "mcp"))
    bridge = McpBridge(win)
    assert bridge.start()
    try:
        win.open(pdfs[1])
        pump()
        cv = win.cv
        detach(win, cv)
        listed = call("list_documents")["documents"]
        active = [d for d in listed if d["active"]]
        assert len(listed) == 2 and [d["name"] for d in active] == ["b.pdf"]
        call("place_counts", page=1, points=[[100, 100]], group="x")
        assert len(cv.doc.markups()) == 1
        other = next(d["document"] for d in listed if not d["active"])
        call("activate_document", document=other)
        assert win.doc.path == pdfs[0]
        cv.doc.modified = False
    finally:
        bridge.stop()


def test_compare_side_by_side_with_a_detached_view(win, pdfs):
    win.open(pdfs[1])
    pump()
    cv = win.cv
    detach(win, cv)
    old = win.tabs.canvas().doc
    compare_ui.side_by_side(win, old, 2, cv.doc, 1)
    pump(60)
    views = {c.doc: c for c in win.canvases()}
    assert win.pane_of(views[old]) is not win.pane_of(views[cv.doc])
    assert views[old].current_page() == 2 and views[cv.doc].current_page() == 1
    assert set(win.view_link.views) == {views[old], views[cv.doc]}


def test_full_screen_and_escape_go_to_the_window_in_use(win):
    win.split_view()
    pump()
    cv = win.cv
    host = detach(win, cv)
    win.views.full.trigger()
    pump()
    assert host.isFullScreen() and not win.isFullScreen()
    QtTest.QTest.keyClick(cv, QT.Key_Escape)
    pump()
    assert not host.isFullScreen()
    win.views.present()
    pump()
    assert win.views.presentation is not None
    win.views.presentation.close()
    pump()


def test_no_window_opens_off_screen():
    screen, second = QtCore.QRect(0, 0, 1920, 1040), QtCore.QRect(1920, 0, 1280, 1000)
    there = QtCore.QRect(2000, 100, 900, 700)
    assert fit_rect(there, [screen, second]) == there
    moved = fit_rect(there, [screen])                       # that monitor is gone
    assert screen.contains(moved) and moved.size() == there.size()
    huge = fit_rect(QtCore.QRect(-5000, -5000, 9000, 9000), [screen])
    assert screen.contains(huge) and huge.top() >= 32
    assert screen.contains(fit_rect(QtCore.QRect(100, -10, 800, 600), [screen]).topLeft())


# ---------- the arrangement ----------
def arranged(win, pdfs):
    """Two panes side by side, the right one split again, and a window with b.pdf."""
    win.cv.set_zoom(1.0)
    win.split_view()
    pump()
    assert win.split_pane(win._second, QT.Vertical)
    pump()
    win.set_active_pane(win.tabs)
    win.open(pdfs[1])
    pump()
    host = detach(win, win.cv)
    host.setGeometry(120, 90, 640, 480)
    win.set_active_pane(win.tabs)
    show(win.cv, 2)
    return host


def quit_and_start(win, monkeypatch):
    answer(monkeypatch, W.QMessageBox.Discard)
    assert win.close()
    again = Main(prefs=win.prefs)
    again.resize(1400, 900)
    again.show()
    pump()
    return again


def finish(w):
    w.close()
    w.deleteLater()
    pump()


def test_the_session_comes_back(win, pdfs, monkeypatch):
    arranged(win, pdfs)
    win.tabs.canvas().set_zoom(1.25)
    win.splitter.setSizes([3, 1])
    pump()
    before = arrangement.describe(win, files=True)
    again = quit_and_start(win, monkeypatch)
    try:
        assert arrangement.restore_session(again) == 0
        pump(100)
        assert len(again.panes) == 4 and len(again._main_panes) == 3 and len(again._windows) == 1
        assert [again.splitter.orientation(), again.panes[1].parentWidget().orientation()] == [QT.Horizontal,
                                                                                            QT.Vertical]
        names = [[os.path.basename(c.doc.path) for c in p.canvases()] for p in again.panes]
        assert names == [["a.pdf"], ["a.pdf"], ["a.pdf"], ["b.pdf"]]
        assert again.panes[0].canvas().current_page() == 2
        assert len({c.doc for c in again.canvases() if c.doc.path.endswith("a.pdf")}) == 1
        host = again._windows[0]
        assert (host.width(), host.height()) == (640, 480)
        after = arrangement.describe(again, files=True)
        assert after["panes"]["sizes"] == pytest.approx(before["panes"]["sizes"], abs=.02)
        assert after["sync"] == before["sync"]
        assert [p.synced for p in again.panes] == [True, True, True, False]
        assert again.panes[0].canvas().zoom == pytest.approx(1.25)
    finally:
        finish(again)


def test_a_session_with_missing_files_and_monitors(win, pdfs, monkeypatch):
    arranged(win, pdfs)
    data = arrangement.describe(win, files=True)
    data["windows"][0]["geometry"] = [6000, 4000, 640, 480]         # on a monitor that is gone
    again = quit_and_start(win, monkeypatch)
    try:
        os.remove(pdfs[1])
        again.prefs.set(arrangement.PREF, json.dumps(data))
        assert arrangement.restore_session(again) == 1
        pump(100)
        assert not again._windows and len(again.panes) == 3 and "b.pdf" in again.statusBar().currentMessage()
        data["panes"] = data["windows"][0]["panes"]                 # everything is gone
        data["windows"] = []
        again.close_split()
        again.close_view(again.cv, ask=False)
        again.prefs.set(arrangement.PREF, json.dumps(data))
        assert arrangement.restore_session(again) == 1 and not again.canvases()
        assert again.stack.currentWidget() is again.start
        for junk in ("", "{", "[]", json.dumps({"panes": {"split": "x"}})):
            again.prefs.set(arrangement.PREF, junk)
            assert arrangement.restore_session(again) == 0 and len(again.panes) == 1
    finally:
        finish(again)


def test_a_window_from_a_monitor_that_is_gone_opens_on_screen(win, pdfs, monkeypatch):
    arranged(win, pdfs)
    data = arrangement.describe(win, files=True)
    data["windows"][0]["geometry"] = [6000, 4000, 640, 480]
    again = quit_and_start(win, monkeypatch)
    try:
        again.prefs.set(arrangement.PREF, json.dumps(data))
        arrangement.restore_session(again)
        pump(100)
        screen = W.QApplication.primaryScreen().availableGeometry()
        assert len(again._windows) == 1 and screen.contains(again._windows[0].geometry().center())
    finally:
        finish(again)


def test_one_pane_leaves_no_session(win, monkeypatch):
    assert win.close()
    assert not win.prefs.get(arrangement.PREF)


def test_profiles_keep_the_shape_and_no_files(win, pdfs, tmp_path):
    arranged(win, pdfs)
    profile = workspaces.capture(win)
    win.prefs.set("workspaces", {"Three": profile})
    out = str(tmp_path / "three.orprofile")
    workspaces.export(win, "Three", out)
    text = pathlib.Path(out).read_text(encoding="utf-8")
    assert "a.pdf" not in text and '"split"' in text
    name, read = workspaces.read(win, out)
    assert name == "Three" and "panes" in read

    for host in list(win._windows):
        win.move_back(host.current)
    win.close_split()
    pump()
    documents = len(win.documents())
    assert len(win.panes) == 1 and documents == 2
    workspaces.apply(win, "Three")
    pump(100)
    assert len(win.panes) == 4 and len(win._windows) == 1 and len(win.documents()) == documents
    assert all(p.count() for p in win.panes)
    workspaces.apply(win, "Three")                      # again, over itself
    pump(100)
    assert len(win.panes) == 4 and len(win.documents()) == documents

    raw = json.loads(text)
    raw["panes"]["panes"] = {"sync": True, "tabs": [{"path": "C:/secret.pdf", "page": 0, "zoom": 1,
                                                    "layout": "single"}]}
    pathlib.Path(out).write_text(json.dumps(raw), encoding="utf-8")
    assert "secret" not in workspaces.read(win, out)[1]["panes"]
    raw["panes"]["panes"] = {"split": "h", "sizes": [.5] * 17, "panes": [{"sync": True}] * 17}
    pathlib.Path(out).write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError):
        workspaces.read(win, out)


def test_two_panes_stay_quick(tmp_path, win):
    path = make_pdf(tmp_path / "large.pdf", 2, (2592, 1728))
    win.open(path)
    win.split_view()
    pump(100)
    a = win.tabs.canvas()
    a.set_zoom(1.0)
    start = time.process_time()
    for i in range(60):
        a.verticalScrollBar().setValue(a.verticalScrollBar().value() + 30)
        win.set_active_pane(win.panes[i % 2])
        W.QApplication.processEvents()
    assert time.process_time() - start < 4             # 0.8 s when measured


def split_window(win, pdfs):
    """A detached window of two panes: b.pdf beside b.pdf. a.pdf stays in the main window."""
    win.open(pdfs[1])
    pump()
    host = detach(win)
    host.resize(900, 600)
    assert win.split_pane(win.pane, QT.Horizontal)
    pump()
    assert len(leaves(host.splitter)) == 2 and len(win._main_panes) == 1
    return host


def test_split_a_detached_window_and_move_back(win, pdfs):
    host = split_window(win, pdfs)
    leaves(host.splitter)[1].back_button.click()
    pump()
    assert not win._windows and len(win.panes) == 1 and win.tabs.count() == 2


def test_close_a_split_window_with_a_change(win, pdfs, monkeypatch):
    host = split_window(win, pdfs)
    win.cv.doc.add_rect(0, (10, 10, 50, 50))
    asked = answer(monkeypatch, W.QMessageBox.Cancel)
    assert not host.close() and len(asked) == 1 and len(leaves(host.splitter)) == 2
    asked = answer(monkeypatch, W.QMessageBox.Discard)
    assert host.close()
    pump()
    assert len(asked) == 1 and not win._windows and len(win.canvases()) == 1


def test_close_split_in_a_detached_window(win, pdfs):
    host = split_window(win, pdfs)
    win.act_split.trigger()
    pump()
    assert win._windows == [host] and len(leaves(host.splitter)) == 1


def test_a_split_window_in_the_session_and_in_a_profile(win, pdfs, monkeypatch):
    split_window(win, pdfs)
    win.prefs.set("workspaces", {"Both": workspaces.capture(win)})
    workspaces.apply(win, "Both")                       # over the split window
    pump(100)
    assert len(win._windows) == 1 and len(leaves(win._windows[0].splitter)) == 2 and len(win._main_panes) == 1
    again = quit_and_start(win, monkeypatch)
    try:
        assert arrangement.restore_session(again) == 0
        pump(100)
        assert len(again._windows) == 1 and len(leaves(again._windows[0].splitter)) == 2
    finally:
        finish(again)


def test_no_session_over_a_file_already_open(win, pdfs, monkeypatch):
    arranged(win, pdfs)
    again = quit_and_start(win, monkeypatch)
    try:
        again.open(pdfs[0])                             # as a FileOpen event from the Finder would
        assert arrangement.restore_session(again) == 0 and len(again.panes) == 1
    finally:
        finish(again)


def test_a_recovered_file_stands_for_its_original(win, pdfs, monkeypatch):
    arranged(win, pdfs)
    again = quit_and_start(win, monkeypatch)
    try:
        d = Document(pdfs[1])
        d.path, d.suggested_path = None, pdfs[1]        # as offer_recovery attaches it
        again._attach(d, "b.pdf (recovered)")
        assert arrangement.restore_session(again) == 0
        pump(100)
        assert [c.doc.path for c in again.canvases()].count(pdfs[1]) == 0
        assert d in [c.doc for c in again.canvases()]
        d.modified = False
    finally:
        finish(again)


START = """
import sys
from PyQt5 import QtCore, QtWidgets as W
from openrevu import arrangement, gui

real_run, real_restore = W.QApplication.exec_, arrangement.restore_session

def run(*_):                                       # exec_ is static
    QtCore.QTimer.singleShot(900, W.QApplication.quit)
    return real_run()

def restore(window):
    print("restored", real_restore(window), flush=True)

W.QApplication.exec_ = run
arrangement.restore_session = restore
sys.exit(gui.main(["openrevu", *sys.argv[1:]]))
"""


@pytest.mark.parametrize("named", [False, True])
def test_the_program_starts(tmp_path, named):
    """Through gui.main, past the queued startup step."""
    path = make_pdf(tmp_path / "a.pdf", 1, (300, 400))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", OPENREVU_NO_SETTINGS="1",
               OPENREVU_RECOVERY_DIR=str(tmp_path / "recovery"), OPENREVU_MCP_DIR=str(tmp_path / "mcp"))
    done = subprocess.run([sys.executable, "-c", START, *([path] if named else [])], capture_output=True, text=True,
                          timeout=120, env=env, cwd=pathlib.Path(__file__).parent.parent)
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr, done.stderr
    assert ("restored 0" in done.stdout) != named


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS finds the menu bar through the owner")
def test_a_detached_window_is_not_tied_to_the_main_one(win):
    assert win.detach_view(win.cv)
    assert win._windows[0].windowHandle().transientParent() is None


def test_a_closed_pane_does_not_draw_its_bars_over_a_view_that_moved(win):
    panes = four(win)
    win.set_active_pane(panes[3])
    glass, cv = panes[3].glass, panes[3].canvas()
    assert win.close_pane()
    glass.canvas = cv                                   # as when its timer was still running
    count = glass.refresh_count
    glass.refresh()
    assert glass.refresh_count == count


def test_a_slow_sheet_scrolls_first_and_sharpens_after(win):
    cv = win.cv
    cv.set_zoom(8.0)
    pump()
    cv._detail_ms = 500                                 # as measured on a dense drawing
    page = cv.current_page()
    old = cv._detail[page]
    bar = cv.verticalScrollBar()
    bar.setValue(bar.value() + 3 * cv.viewport().height())
    assert cv._detail.get(page) is old and cv._sharpen.isActive()
    pump(300)
    seen = cv.mapToScene(cv.viewport().rect()).boundingRect() & cv._rects[page]
    assert cv._detail[page].sceneBoundingRect().contains(seen)
