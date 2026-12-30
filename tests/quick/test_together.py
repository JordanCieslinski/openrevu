"""Snapping, turning pages, placing and the toolbar, used together."""
import pytest
from PySide6.QtTest import QTest

from openrevu.quick import editor, textbox

from conftest import LEFT, NONE, Hand, pump
from test_snap import at_cue, hover, ready, seen, snapper, snappy  # noqa: F401  (fixtures)


@pytest.mark.parametrize("tip, side", [((40, 130), "x0"), ((400, 130), "x1"), ((180, 30), "y0"), ((180, 380), "y1")])
def test_callout_leader_leaves_from_the_side_facing_its_tip(opened, tip, side):
    d = opened.document
    xref, _ = editor.create(d, "callout", 0, [tip, (120, 100), (240, 160)], "note")
    box = editor.find(d, 0, xref)
    line = next(m for m in d.markups(page_no=0) if textbox.is_leader(m, box))
    x, y = line.points()[0]
    assert (x if side[0] == "x" else y) == pytest.approx(getattr(box.rect, side), abs=.1)
    assert line.points()[-1] == pytest.approx(tip, abs=.1)
    assert editor.type_of(box) == "callout"


def test_snaps_to_the_page_as_it_is_turned_now(snappy):
    b = snappy
    b.setTool("length")
    ready(b)
    for command in ("rotateRight", "rotateRight", "undo", "redo", "rotateAllLeft"):
        b.run(command)
        b.setTool("length")
        b._want_lines(0)
        ready(b)
        corner = seen(b, 100, 100)
        hover(b, corner, (4, 3))
        assert at_cue(b, corner), command


def test_turning_the_page_after_placing(snappy):
    b = snappy
    b.setTool("rectangle")
    Hand(b).drag(seen(b, 120, 240), seen(b, 200, 280))
    assert b.tool == "pan" and b.selection["count"] == 1
    b.doubleClick(300, 300)
    b.run("rotateLeft")
    assert not b.selection and b.document.doc[0].rotation == 270
    b.run("undo")
    assert b.document.doc[0].rotation == 0 and len(b.document.markups(page_no=0)) == 1


def test_a_kept_tool_and_the_snap_button_in_the_window(window):
    w, b = window, window.backend
    w.root.setWidth(1500)
    w.settle()
    at = w.centre(w.button("Rectangle"))
    QTest.mouseClick(w.root, LEFT, NONE, at)
    QTest.mouseDClick(w.root, LEFT, NONE, at)
    w.settle()
    assert b.tool == "rectangle" and b.toolLocked
    for y in (100, 160):
        w.drag(w.point((60, y)), w.point((120, y + 40)))
        assert b.tool == "rectangle"
    w.click(w.centre(w.button("Ellipse")))
    assert not b.toolLocked
    w.drag(w.point((200, 100)), w.point((260, 140)))
    assert b.tool == "pan" and len(b.document.markups(page_no=0)) == 3
    was = b.snapping
    w.click(w.centre(w.button("Snap to drawing")))
    assert b.snapping is not was


def test_drawing_on_a_new_blank_page_in_the_window(window):
    w, b = window, window.backend
    b.newDocument(0, True, 1)
    w.settle()
    pump(lambda: not b.view.busy)
    b.setTool("rectangle")
    w.drag(w.point((100, 100)), w.point((200, 180)))
    assert b.tool == "pan" and b.modified and len(b.document.markups()) == 1
