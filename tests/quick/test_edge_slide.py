"""The page sliding when the pointer rests near an edge of it."""
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from conftest import Hand, pump
from openrevu.quick import edgeslide


def wait(seconds):
    import time
    end = time.monotonic() + seconds
    pump(lambda: time.monotonic() > end)


def zoomed(b, tool="length"):
    b.view.set_zoom(5.0)                   # the 600 x 400 page is far larger than the 1000 x 800 view
    b.setTool(tool)
    return b.view


@pytest.mark.parametrize("opened", [{}, {"rotation": 90}], indirect=True, ids=["plain", "turned"])
def test_resting_near_an_edge_slides_after_a_moment_and_the_preview_follows(opened):
    view = zoomed(opened)
    opened.press(500, 400, 0)
    opened.release(500, 400)
    start = view.sx
    opened.pointerMoved(990, 400)
    wait(0.15)
    assert view.sx == start                             # still dwelling
    preview = opened.overlay["preview"][-1]
    wait(0.6)
    assert view.sx > start and view.sy == pytest.approx(view.sy)
    assert opened.overlay["preview"][-1][0] > preview[0] + 1
    opened.pointerMoved(500, 400)                       # back to the middle
    here = view.sx
    wait(0.3)
    assert view.sx == here


def test_nearer_the_edge_is_faster_and_it_stops_at_the_end_of_the_page(opened):
    view = zoomed(opened)
    far = {}
    for x in (960, 999):
        view.scroll_by(-10000, 0)
        opened.slide.stop()
        start = view.sx
        opened.pointerMoved(x, 400)
        wait(1.0)
        far[x] = view.sx - start
    assert 0 < far[960] < far[999]
    opened.pointerMoved(999, 400)
    wait(5)
    right = view.page_to_screen(0, (600, 0))[0]
    assert 1000 - edgeslide.MARGIN - 14 <= right <= 1000
    end = view.sx
    wait(0.3)
    assert view.sx == end


def test_no_slide_over_a_panel_outside_the_window_or_with_nothing_to_draw(opened):
    view = zoomed(opened)
    view.scroll_by(300, 300)
    start = view.sx, view.sy

    def still(x, y):
        opened.pointerMoved(x, y)
        wait(0.6)
        assert (view.sx, view.sy) == start, (x, y)

    opened.slide.panels = [[960, 300, 40, 200]]
    still(990, 400)                                     # over a panel
    opened.slide.panels = []
    opened.slide.covered = [200, 90, 0]
    still(150, 400)                                     # over the sidebar
    still(500, 40)                                      # over the toolbar
    still(1040, 400)                                    # out of the window
    still(500, -5)
    opened.pointerMoved(990, 400)
    opened.pointerLeft()                                # crossing out
    wait(0.6)
    assert (view.sx, view.sy) == start
    for tool in ("pan", "select", "textSelect"):
        opened.setTool(tool)
        still(990, 400)
    opened.setTool("rectangle")
    opened.slide.blocked = True
    still(990, 400)


def test_dragging_a_markup_slides_too(opened):
    hand = Hand(opened)
    opened.setTool("rectangle")
    hand.drag((100, 100), (180, 160))
    view = zoomed(opened, "select")
    view.scroll_by(-10000, -10000)
    r = hand.markups()[0].rect
    x, y = hand.at(((r.x0 + r.x1) / 2, r.y0 + 20))
    opened.press(x, y, 0)
    start = view.sx
    opened.pointerMoved(990, 400)
    wait(0.8)
    assert view.sx > start
    opened.release(990, 400)
    assert hand.markups()[0].rect.x0 > r.x0 + (990 - x) / view.zoom    # it went on with the page


def test_the_window_tells_it_what_floats_over_the_page(window):
    w, b, view = window, window.backend, window.backend.view
    view.set_zoom(5.0)
    w.key(Qt.Key_R)
    w.settle()
    slide = b.slide
    assert slide.panels and slide.covered[0] > 200 and slide.covered[1] > 60
    view.scroll_by(400, 400)

    def hover(x, y):
        at = QPointF(x, y)
        QApplication.sendEvent(w.root, QMouseEvent(QEvent.MouseMove, at, w.root.mapToGlobal(at), Qt.NoButton,
                                                   Qt.NoButton, Qt.NoModifier))
        pump()
    for x, y in ((100, 400), (600, 70)):                # the sidebar, the toolbar
        start = view.sx, view.sy
        hover(x, y)
        wait(0.6)
        assert (view.sx, view.sy) == start, (x, y)
    start = view.sx
    hover(1190, 500)
    pump(lambda: view.sx > start, seconds=3)
    hover(700, 500)
