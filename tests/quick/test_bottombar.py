"""The bar under the drawing: pages and zoom."""
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QTest

from conftest import NONE, make_pdf, pump
from test_toolbar import box, named, overlaps, resize


def bar(w, name):
    return named(w, name)


def twelve(w, tmp_path):
    w.backend.openFile(make_pdf(tmp_path / "twelve.pdf", pages=12))
    w.settle(6)


def test_the_buttons_step_through_the_pages(window, tmp_path):
    w = window
    twelve(w, tmp_path)
    view = w.backend.view
    for label, page in (("Next page", 1), ("Last page", 11), ("Previous page", 10), ("First page", 0)):
        w.click(w.centre(w.button(label)))
        assert view.currentPage == page, label
    assert named(w, "pageTotalText").property("text") == "of 12"
    assert named(w, "pageNumber").property("text") == "1"


def test_a_typed_number_goes_to_the_page(window, tmp_path):
    w = window
    twelve(w, tmp_path)
    field = named(w, "pageNumber")
    w.click(w.centre(field))
    for ch in "7":
        QTest.keyClick(w.root, ch)
    w.key(Qt.Key_Return)
    assert w.backend.view.currentPage == 6 and field.property("text") == "7"
    w.click(w.centre(field))
    QTest.keyClick(w.root, "9")
    QTest.keyClick(w.root, "9")
    w.key(Qt.Key_Return)                     # there is no such page: stay, and say the right number again
    assert w.backend.view.currentPage == 6 and field.property("text") == "7"


def test_the_slider_goes_only_when_let_go(window, tmp_path):
    w = window
    twelve(w, tmp_path)
    slider = named(w, "pageSlider")
    assert slider is not None
    start = slider.mapToScene(QPointF(slider.property("leftPadding"), slider.height() / 2)).toPoint()
    end = slider.mapToScene(QPointF(slider.width() - slider.property("rightPadding"), slider.height() / 2)).toPoint()
    QTest.mousePress(w.root, Qt.LeftButton, NONE, start)
    QTest.mouseMove(w.root, (start + end) / 2)
    QTest.mouseMove(w.root, end)
    w.settle(3)
    assert slider.property("aimed") == 12 and w.backend.view.currentPage == 0       # not drawn on the way
    QTest.mouseRelease(w.root, Qt.LeftButton, NONE, end)
    w.settle(5)
    assert w.backend.view.currentPage == 11 and slider.property("value") == 12
    w.backend.view.go_to(3)
    w.settle(3)
    assert slider.property("value") == 4


def test_zoom_buttons(window):
    w = window
    view = w.backend.view
    before = view.zoom
    w.click(w.centre(w.button("Zoom in")))
    assert view.zoom > before
    w.click(w.centre(w.button("Zoom out")))
    assert abs(view.zoom - before) < 1e-6
    w.click(w.centre(named(w, "zoomPercent")))
    assert view.zoom == 1.0 and named(w, "zoomPercent").property("text") == "100%"
    w.click(w.centre(w.button("Fit page")))
    assert view.zoom != 1.0


def test_it_fits_beside_undo_and_redo_at_every_width(window, tmp_path):
    w = window
    twelve(w, tmp_path)
    for listed in (False, True):
        for sidebar in (True, False):
            for width in (800, 1000, 1440, 1920):
                w.root.setProperty("listShown", listed)
                resize(w, width, sidebar)
                pump()
                mine = box(named(w, "bottomBar"))
                others = ["history"] + (["rightGroup"] if listed else [])
                for name in others:
                    assert not overlaps(mine, box(named(w, name))), (width, sidebar, listed, name)
                assert mine[2] <= width, (width, sidebar, listed, mine)
                assert named(w, "pageNumber") is not None


def test_the_ai_badge_keeps_to_the_right_corner(window, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENREVU_MCP_DIR", str(tmp_path / "mcp"))       # never the person's own connection file
    w = window
    w.backend.claude.toggle()
    w.settle(3)
    w.root.findChild(QObject, "claudeSheet").setProperty("visible", False)
    try:
        for opened in (False, True):
            if opened:
                twelve(w, tmp_path)
            for sidebar in (True, False):
                for width in (800, 900, 1000, 1200, 1440, 1920):
                    resize(w, width, sidebar)
                    badge, where = named(w, "claudeBadge"), (opened, sidebar, width)
                    mine = box(badge)
                    assert width - 24 <= mine[2] <= width and w.root.height() - 24 <= mine[3] <= w.root.height(), where
                    assert not (width >= 1200 and badge.property("compact")), where
                    if opened:
                        bar = box(named(w, "bottomBar"))
                        assert not overlaps(mine, bar) and not overlaps(bar, box(named(w, "history"))), where
    finally:
        w.backend.claude.toggle()
