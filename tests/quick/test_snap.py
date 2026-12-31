"""Snapping points to the drawing and to markups."""
import math

import pymupdf as fitz
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest

from openrevu.core import Document
from openrevu.geometry import SnapIndex
from openrevu.quick import snapping

from conftest import PAGES, Hand, make_pdf, pump

ALT = Qt.AltModifier.value
pages = pytest.mark.parametrize("snappy", PAGES, indirect=True, ids=lambda o: "-".join(map(str, o.values())) or "plain")


def drawing(path, rotation=0, crop=False, mark=None):
    """A square, a cross and a lone line, in unrotated page coordinates."""
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    page.draw_rect((100, 100, 300, 220))
    page.draw_line((380, 120), (460, 200))
    page.draw_line((380, 200), (470, 110))
    page.draw_line((100, 300), (400, 300))
    if mark:
        page.add_rect_annot(mark).update()
    if crop:
        page.set_cropbox(fitz.Rect(30, 20, 580, 390))
    if rotation:
        page.set_rotation(rotation)
    doc.save(str(path))
    doc.close()
    return str(path)


def seen(b, x, y):
    """A point of the drawing above, in the visual coordinates the interface works in."""
    page = b.document.doc[0]
    crop = page.cropbox
    return tuple(fitz.Point(x - crop.x0, y - crop.y0) * page.rotation_matrix)


def ready(b, pno=0):
    pump(lambda: b._lines.get(b._line_key(pno)) is not None, 30)


@pytest.fixture
def snapper():
    from openrevu.quick.backend import Backend
    b = Backend()
    assert b.snapping                   # on unless turned off
    b.view.set_viewport(1000, 800, 1.0)
    yield b
    b.shutdown()


@pytest.fixture
def snappy(snapper, tmp_path, request):
    snapper.openFile(drawing(tmp_path / "lines.pdf", **getattr(request, "param", {})))
    snapper.view.fit_page()
    return snapper


def hover(b, point, off=(0, 0), modifiers=0):
    """Put the pointer `off` screen pixels from a page point."""
    x, y = Hand(b).at(point)
    b.pointerMoved(x + off[0], y + off[1], modifiers)
    return b.snapCue


def at_cue(b, point):
    x, y = b.view.page_to_world(0, point)
    return (b.snapCue["x"], b.snapCue["y"]) == pytest.approx((x, y), abs=1e-3)


# --- the lookup ----------------------------------------------------------------------------------------------------
def test_what_is_found_and_in_which_order():
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    page.draw_line((100, 100), (200, 100))
    page.draw_line((130, 80), (130, 120))
    page.draw_bezier((300, 100), (300, 200), (400, 200), (400, 100))
    index = snapping.PageSnap(snapping.pack(page))
    assert index.nearest((101, 101), 9, 6) == ((100.0, 100.0), "end")
    assert index.nearest((131, 101), 9, 6) == ((130.0, 100.0), "cross")
    assert index.nearest((151, 103), 9, 6) == ((150.0, 100.0), "mid")
    assert index.nearest((180, 104), 9, 6) == ((180.0, 100.0), "line")
    assert index.nearest((180, 108), 9, 6) is None
    assert index.nearest((302, 101), 9, 6) == ((300.0, 100.0), "end")        # a curve: its ends only
    assert index.nearest((350, 175), 9, 6) is None
    # the classic application's own index is as it was: ends and crossings
    assert SnapIndex(page).nearest((151, 103), 9) == ((151, 103), None)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_a_slanted_box_is_followed_side_by_side(rotation):
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    page.draw_quad(fitz.Quad((100, 60), (180, 90), (80, 120), (160, 150)))
    page.set_rotation(rotation)
    assert page.get_drawings()[0]["items"][0][0] == "qu"
    index = snapping.PageSnap(snapping.pack(page))

    def found(x, y):
        hit = index.nearest(tuple(fitz.Point(x, y) * page.rotation_matrix), 5, 5)
        return hit and (pytest.approx(tuple(fitz.Point(hit[0]) * page.derotation_matrix), abs=.01), hit[1])

    for corner in ((100, 60), (180, 90), (160, 150), (80, 120)):
        assert found(*corner) == (corner, "end")
    for middle in ((140, 75), (170, 120), (120, 135), (90, 90)):
        assert found(*middle) == (middle, "mid")
    assert found(130, 105) is None                                          # no line across the box


def test_a_dense_and_a_blank_page():
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    assert snapping.PageSnap(snapping.pack(page)).nearest((10, 10), 9, 6) is None
    assert snapping.PageSnap((b"",) * 5).nearest((10, 10), 9, 6) is None
    for n in range(400):
        page.draw_line((100 + n / 10, 100), (140 + n / 10, 160))
    assert snapping.PageSnap(snapping.pack(page)).nearest((120, 130), 20, 6)[1] in ("end", "cross", "mid", "line")


# --- in the interface ----------------------------------------------------------------------------------------------
def test_the_helper_starts_only_when_a_snapping_tool_is_chosen(snappy):
    b = snappy
    for tool in ("select", "pen", "text", "highlight", "note"):
        b.setTool(tool)
        hover(b, (101, 101))
        assert b._snapper is None and not b.snapCue["kind"]
    b.setTool("length")
    assert b._snapper is not None and b._snapper.alive()
    ready(b)


@pages
def test_the_cue_shows_before_the_first_click_and_the_point_lands_there(snappy):
    b = snappy
    b.setTool("length")
    ready(b)
    corner, other = seen(b, 100, 100), seen(b, 300, 100)
    assert hover(b, corner, (5, -4))["kind"] == "end" and at_cue(b, corner)
    assert hover(b, seen(b, 200, 100), (3, 3))["kind"] == "mid"
    assert hover(b, seen(b, 420, 160), (2, 1))["kind"] == "cross"
    assert hover(b, seen(b, 180, 300), (0, 4))["kind"] == "line"
    assert hover(b, seen(b, 180, 260))["kind"] == ""
    x, y = Hand(b).at(corner)
    b.press(x + 5, y - 4, 0)
    b.release(x + 5, y - 4)
    x, y = Hand(b).at(other)
    b.pointerMoved(x - 4, y + 5)
    b.press(x - 4, y + 5, 0)
    b.release(x - 4, y + 5)
    (m,) = b.document.markups()
    assert [c for p in m.points() for c in p] == pytest.approx([*corner, *other], abs=1e-3)
    kind, value, unit = m.measurement()
    assert value == pytest.approx(200 * b.document.scale_for(0).unit_per_pt, rel=1e-6)


def test_alt_and_the_command_turn_it_off(snappy):
    b = snappy
    b.setTool("rectangle")
    ready(b)
    corner = seen(b, 100, 100)
    assert hover(b, corner, (4, 4))["kind"] == "end"
    assert hover(b, corner, (4, 4), ALT)["kind"] == ""
    changes = []
    b.snappingChanged.connect(lambda: changes.append(b.snapping))
    b.run("snap")
    assert hover(b, corner, (4, 4))["kind"] == "" and b.settings.get("snap") is False
    b.run("snap")
    assert changes == [False, True] and hover(b, corner, (4, 4))["kind"] == "end"
    b.pointerLeft()
    assert not b.snapCue["kind"]
    x, y = Hand(b).at(corner)
    b.press(x + 6, y + 6, ALT)                          # held on the click, it places freely
    b.pointerMoved(x + 60, y + 60, ALT)
    b.release(x + 60, y + 60)
    assert b.document.markups()[0].rect.x0 > corner[0] + 1


@pytest.mark.parametrize("tool", ["rectangle", "ellipse", "line", "arrow", "cloud"])
def test_dragged_shapes_snap_at_both_ends(snappy, tool):
    b = snappy
    b.setTool(tool)
    ready(b)
    a, z = seen(b, 100, 100), seen(b, 300, 220)
    (ax, ay), (zx, zy) = Hand(b).at(a), Hand(b).at(z)
    b.press(ax - 5, ay - 5, 0)
    b.pointerMoved(zx + 5, zy + 4)
    b.release(zx + 5, zy + 4)
    (m,) = b.document.markups()
    got = [c for p in m.points() for c in p] if tool in ("line", "arrow") else snapping.base_rect(m)
    assert list(got) == pytest.approx([*a, *z], abs=1e-3)


def test_points_polygons_counts_calibration_and_the_callout_tip(snappy):
    b, hand = snappy, Hand(snappy)
    corners = [seen(b, *p) for p in ((100, 100), (300, 100), (300, 220), (100, 220))]

    def near(p):
        x, y = hand.at(p)
        b.press(x + 4, y + 4, 0)
        b.release(x + 4, y + 4)

    b.setTool("area")
    ready(b)
    for p in corners:
        near(p)
    near(corners[0])                                    # closes, though the snap is on the same point
    (m,) = [m for m in b.document.markups() if m.kind == "Polygon"]
    assert [c for p in m.points() for c in p] == pytest.approx([c for p in corners for c in p], abs=1e-3)

    b.setTool("count")
    near(seen(b, 380, 120))
    count = [m for m in b.document.markups() if (m.measurement() or ("",))[0] == "count"][0]
    r = count.rect
    assert ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) == pytest.approx(seen(b, 380, 120), abs=.01)

    b.setTool("calibrate")
    near(corners[0])
    near(corners[1])
    assert b._calibration[1:] == (pytest.approx(corners[0]), pytest.approx(corners[1]))

    b.setTool("callout")
    near(seen(b, 100, 300))
    assert b._draft[1][0] == pytest.approx(seen(b, 100, 300))
    assert hover(b, corners[2], (4, 4))["kind"] == ""                # the box is not snapped
    b.escape()


def test_markups_attract_but_not_deleted_ones_or_the_one_dragged(snapper, tmp_path):
    b = snapper
    # an annotation saved in the file must not be read as part of the drawing
    b.openFile(drawing(tmp_path / "marked.pdf", mark=(430, 250, 520, 330)))
    b.view.fit_page()
    b.setTool("length")
    ready(b)
    assert hover(b, (430, 250), (3, 3))["kind"] == "end"             # the markup's corner
    b.setTool("select")
    b.run("selectAll")
    b.deleteSelection()
    b.setTool("length")
    assert hover(b, (430, 250), (3, 3))["kind"] == ""


@pytest.mark.parametrize("tool", ["rectangle", "cloud"])
def test_a_box_handle_taken_off_centre_lands_what_is_drawn_on_the_corner(snappy, tool):
    b, hand = snappy, Hand(snappy)
    b.setTool(tool)
    ready(b)
    hand.drag((120, 120), (200, 180))                   # nowhere near anything
    m = b.document.markups()[0]
    r = m.rect
    hx, hy = hand.at((r.x1, r.y1))
    target = seen(b, 300, 220)
    tx, ty = hand.at(target)
    inner = snapping.base_rect(m)
    gap = (r.x1 - inner[2]) * b.view.zoom, (r.y1 - inner[3]) * b.view.zoom
    b.press(hx + 6, hy - 5, 0)
    b.pointerMoved(tx + gap[0] + 9, ty + gap[1] - 2)
    assert b.snapCue["kind"] == "end" and at_cue(b, target)
    b.release(tx + gap[0] + 9, ty + gap[1] - 2)
    assert list(snapping.base_rect(b.document.markups()[0])[2:]) == pytest.approx(target, abs=.01)
    assert not b.snapCue["kind"]


def test_a_vertex_dragged_snaps_to_others_but_not_to_itself(snappy):
    b, hand = snappy, Hand(snappy)
    b.setTool("line")
    ready(b)
    hand.drag((150, 250), (200, 260))
    hand_at = hand.at((200, 260))
    b.press(hand_at[0] + 4, hand_at[1] + 3, 0)
    b.pointerMoved(hand_at[0] + 9, hand_at[1] + 3)
    assert not b.snapCue["kind"]                        # where it started is not something to snap to
    x, y = hand.at(seen(b, 100, 220))
    b.pointerMoved(x + 7, y + 1)
    b.release(x + 7, y + 1)
    assert b.document.markups()[0].points()[1] == pytest.approx(seen(b, 100, 220), abs=1e-3)


def test_turning_a_page_does_not_leave_old_lines_behind(snappy):
    b = snappy
    b.setTool("length")
    ready(b)
    old = b._line_key(0)
    b.document.doc[0].set_rotation(90)
    b.document._invalidate_pages()
    assert b._line_key(0) != old and b._lines.get(b._line_key(0)) is None
    b._pages_changed()
    assert not b._lines
    b._want_lines(0)
    ready(b)
    found = b._lines[b._line_key(0)].nearest(seen(b, 100, 100), 3, 1)
    assert found[1] == "end"


def test_another_tab_and_closing(snapper, tmp_path):
    b = snapper
    b.openFile(drawing(tmp_path / "a.pdf"))
    b.setTool("length")
    ready(b)
    b.openFile(drawing(tmp_path / "b.pdf", rotation=90))
    hover(b, (10, 10))
    ready(b)
    assert len(b._lines) == 2
    b.closeTab(1)
    assert len(b._lines) == 1 and hover(b, seen(b, 100, 100), (3, 3))["kind"] == "end"


def test_a_scan_has_nothing_to_snap_to(snapper, tmp_path):
    b = snapper
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 40), False)
    pix.clear_with(128)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(str(tmp_path / "scan.pdf"))
    b.openFile(str(tmp_path / "scan.pdf"))
    said = []
    b.message.connect(said.append)
    b.setTool("length")
    ready(b)
    assert hover(b, (300, 200))["kind"] == "" and not said


def test_the_cue_in_the_window(window, tmp_path):
    w, b = window, window.backend
    b.run("snap")                                       # the fixture turns it off
    b.openFile(drawing(tmp_path / "lines.pdf"))
    w.settle()
    w.key(Qt.Key_M)
    ready(b)
    at = w.point((100, 100))
    QTest.mouseMove(w.root, at + QPoint(5, 5))
    w.settle()
    cue = w.root.findChild(QObject, "snapCue")
    assert cue.property("visible") and b.snapCue["kind"] == "end"
    assert cue.property("scale") == pytest.approx(1 / b.view.zoom)
    w.key(Qt.Key_F8)
    assert not b.snapping and not cue.property("visible")
    w.key(Qt.Key_F8)
    assert b.snapping


def test_the_cue_goes_when_the_page_moves_under_the_pointer(snappy):
    b = snappy
    b.setTool("length")
    ready(b)
    b.view.set_zoom(3.0)
    corner = seen(b, 100, 100)
    b.view.go_to(0, (*corner, *corner))
    for move in (lambda: b.view.scroll_by(0, 40), lambda: b.view.zoom_at(1.5, 500, 400)):
        assert hover(b, corner, (3, 3))["kind"] == "end"
        move()
        assert not b.snapCue["kind"]


@pytest.mark.parametrize("away", [8.5, 3])
def test_a_click_that_snaps_to_the_first_point_closes_the_shape(snappy, away):
    b, hand = snappy, Hand(snappy)
    b.setTool("area")
    ready(b)
    corners = [seen(b, *p) for p in ((100, 100), (300, 100), (300, 220))]
    for p in corners:
        hand.click(p)
    x, y = hand.at(corners[0])
    b.press(x - away, y, 0)
    b.release(x - away, y)
    (m,) = b.document.markups()
    assert len(m.points()) == 3


def test_real_clicks_in_the_window_land_on_the_corners_and_alt_gets_through(window, tmp_path):
    w, b = window, window.backend
    b.run("snap")                                       # the fixture turns it off
    b.openFile(drawing(tmp_path / "lines.pdf"))
    w.settle()
    w.key(Qt.Key_M)
    ready(b)
    w.settle()
    corners = [(100, 100), (300, 100)]
    for p in corners:
        QTest.mouseMove(w.root, w.point(p) + QPoint(5, 5))
        w.click(w.point(p) + QPoint(5, 5))
    (m,) = b.document.markups()
    assert [c for p in m.points() for c in p] == pytest.approx([100, 100, 300, 100], abs=1e-3)
    w.key(Qt.Key_M)                                     # the line was placed, and the tool went back to Pan
    w.settle()
    at = QPointF(w.point((100, 220)) + QPoint(5, 5))
    for held, kind in ((Qt.NoModifier, "end"), (Qt.AltModifier, ""), (Qt.NoModifier, "end")):
        QCoreApplication.sendEvent(w.root, QMouseEvent(QEvent.MouseMove, at, w.root.mapToGlobal(at), Qt.NoButton,
                                                       Qt.NoButton, held))
        at += QPointF(1, 0)
        w.settle(2)
        assert b.snapCue["kind"] == kind, held
