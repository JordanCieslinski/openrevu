"""A length pulled away from the points it measures."""
import math

import pymupdf as fitz
import pytest

from conftest import PAGES, Hand
from openrevu import measure_extend
from openrevu.core import Document, Scale
from test_measure_format import labels, measure

pages = pytest.mark.parametrize("opened", PAGES, indirect=True, ids=lambda o: "-".join(map(str, o.values())) or "plain")


def one(b):
    (m,) = b.document.markups()
    return m


def near(a, b, tol=1.0):
    assert math.dist(a, b) <= tol, (a, b)


def red_at(b, point):
    """Whether something coloured is drawn within a point of `point` of the page as shown."""
    pix = b.document.render(0, 2.0)
    x, y = int(point[0] * 2), int(point[1] * 2)
    return any(min(pix.pixel(x + i, y + j)) < 80 and max(pix.pixel(x + i, y + j)) > 180
               for i in range(-2, 3) for j in range(-2, 3))


def extend(b, to=60, x=173):
    """Drag the middle handle of the selected length from the line y=200 to y=200-to."""
    assert len(b.overlay["handles"]) == 3
    Hand(b).drag((x, 200), (x, 200 - to))


@pytest.fixture
def length(opened):
    opened.document.set_scale(Scale("ft", 0.25))
    measure(opened, points=((100, 200), (246, 200)))
    return opened


@pages
@pytest.mark.parametrize("to", [50, -50], ids=["up", "down"])
def test_the_middle_handle_pulls_the_line_out_and_the_value_stays(length, to):
    b = length
    value, points, steps = one(b).measurement(), one(b).points(), len(b.document._undo)
    extend(b, to)
    m = one(b)
    y = 200 - to
    assert m.measurement() == value and m.points() == points and labels(m) == ["36' 6\""]
    line = measure_extend.path(m)
    near(line[1], (100, y))
    near(line[2], (246, y))
    assert len(b.document._undo) == steps + 1
    assert red_at(b, (140, y)) and red_at(b, (100, y + to / 2)) and not red_at(b, (140, 200))
    (label,) = [c for c in m._children_markups() if c.subject == "Label"]
    mid = (label.rect.y0 + label.rect.y1) / 2
    assert abs((label.rect.x0 + label.rect.x1) / 2 - 173) < 1 and 0 < (y - mid) * (1 if to > 0 else -1) < 14
    assert fitz.Rect(m.rect).contains(fitz.Rect(99, min(y, 200) + 1, 247, max(y, 200) - 1))
    assert len(b.overlay["handles"]) == 3 and len(b.overlay["outlines"][0]) == 4
    b.run("undo")
    assert not measure_extend.extension(one(b))
    b.run("redo")
    near(measure_extend.path(one(b))[1], (100, y))


@pages
def test_hit_move_recolour_reshape_duplicate_and_reopen(length, tmp_path):
    b, hand = length, Hand(length)
    extend(b, 60)
    b.clearSelection()
    hand.click((200, 140))                                  # on the line where it is now
    assert b.selection["kind"] == "Length"
    b.clearSelection()
    hand.click((173, 133))                                  # on its label
    assert b.selection["kind"] == "Length"
    value = one(b).measurement()
    hand.drag((130, 140), (160, 170))                       # the body, in Pan
    m = one(b)
    near(m.points()[0], (130, 230))
    near(measure_extend.path(m)[1], (130, 170))
    assert m.measurement() == value
    b.setSelectionProperty("color", [1, 0, 0])
    m = one(b)
    assert measure_extend.extension(m) == pytest.approx(60, abs=1) and red_at(b, (200, 170))
    hand.drag((276, 230), (330, 230))                       # an end point
    m = one(b)
    near(m.points()[1], (330, 230))
    near(measure_extend.path(m)[2], (330, 170))
    assert m.measurement()[1] == pytest.approx(50) and labels(m) == ["50'"]
    b.run("duplicate")
    first, copy = b.document.markups()
    assert measure_extend.extension(copy) == pytest.approx(measure_extend.extension(first), abs=.01)
    assert labels(copy) == ["50'"]
    b.run("delete")
    b.saveAs(str(tmp_path / "out.pdf"))
    again = Document(str(tmp_path / "out.pdf"))
    (m,) = again.markups()
    near(measure_extend.path(m)[2], (330, 170))
    assert m.measurement()[1] == pytest.approx(50)


def test_dragging_it_back_takes_the_extension_away(length):
    extend(length, 40)
    hand = Hand(length)
    hand.drag((173, 160), (173, 200))
    m = one(length)
    assert not measure_extend.extension(m) and m.points() == [pytest.approx((100, 200)), pytest.approx((246, 200))]
    assert length.document.doc.xref_get_key(m.xref, "LL")[0] == "null" and m.rect.height < 4


def test_select_tool_and_marquee_meet_the_extended_line(length):
    b, hand = length, Hand(length)
    extend(b, 80)
    b.setTool("select")
    b.clearSelection()
    hand.drag((150, 100), (200, 130))
    assert b.selection["kind"] == "Length"
