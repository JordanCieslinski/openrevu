"""Measuring, stamps, page tools and Claude's connection, used together."""
import math

import pytest

from openrevu import measure_extend, measure_label, measure_style, scale_ops, stamp_library
from openrevu.core import Scale
from openrevu.quick import page_ops, stamp_art

from conftest import Hand, make_pdf
from test_pages import assert_screen_shows, drawn


@pytest.fixture
def plan(backend, tmp_path):
    backend.openFile(make_pdf(tmp_path / "plan.pdf", pages=3))
    backend.view.fit_page()
    drawn(backend.view)
    scale_ops.apply(backend.document, "page", scale=Scale.from_ratio(1, 10, "ft"), pno=0)
    backend._after_edit(None)
    return backend


def length(b, pno=0):
    return next(m for m in b.document.markups(page_no=pno) if m.subject == "Length")


def extended(b, start=(100, 300), end=(316, 300)):
    b.setTool("length")
    Hand(b).drag(start, end)
    assert b.tool == "pan"
    m = length(b)
    measure_extend.set_extension(m, 60)
    measure_label.set_look(length(b), font="times", size=14, color=(1, 0, 0))
    measure_style.set_style(length(b), "in:1")
    b._after_edit(None)
    drawn(b.view)
    return length(b)


def told(m):
    label = next(c for c in m._children_markups() if c.subject == "Label")
    return label.annot.info["content"], measure_extend.extension(m), measure_label.look(m)


def test_a_dressed_up_length_survives_cut_paste_and_saving(plan, tmp_path):
    b = plan
    was = told(extended(b))
    assert was[0].startswith("360.0") and was[1] == pytest.approx(60, abs=.5)
    b.page_tools.pick([0])
    b.run("cutPages")
    assert b.document.page_count == 2
    b.view.go_to(1)
    b.run("pastePages")
    drawn(b.view)
    pno = b.document.page_count - 1
    now = told(length(b, pno))
    assert now[0] == was[0] and now[1] == pytest.approx(was[1], abs=.5) and now[2] == was[2]
    b.saveAs(str(tmp_path / "saved.pdf"))
    assert told(length(b, pno))[0] == was[0]


def test_an_extended_length_looks_the_same_flattened(plan):
    b = plan
    extended(b)
    b.clearSelection()
    b.edit_pages(lambda d: page_ops.flatten(d, [0]), raise_errors=True)
    drawn(b.view)
    assert not b.document.markups(page_no=0)
    assert_screen_shows(b.view, b.document, 0)
    b.run("undo")
    drawn(b.view)
    assert length(b) and measure_extend.extension(length(b)) == pytest.approx(60, abs=.5)


def test_a_detail_window_goes_with_its_page(plan):
    b = plan
    scale_ops.apply(b.document, "window", scale=Scale.from_ratio(1, 1, "ft"), pno=0, rect=(80, 250, 340, 350))
    b.edit_pages(lambda d: page_ops.insert_blank(d, -1, 612, 792), raise_errors=True)
    assert [w[1] for w in scale_ops.windows(b.document)] == [1]
    b.view.go_to(1)
    b.setTool("length")
    Hand(b).drag((100, 300), (316, 300), pno=1)
    assert length(b, 1).measurement()[1] == pytest.approx(3, abs=.02)


def test_a_stamp_is_moved_in_pan(plan):
    b = plan
    art, text = stamp_art.art("builtin:Approved", b.document, 0)
    a = stamp_library.place_art(b.document, art, 0, (150, 330), content=text)
    b._after_edit([(0, a.xref)])
    drawn(b.view)
    before = b.document.markups(page_no=0)[0].rect
    middle = (before.x0 + before.x1) / 2, (before.y0 + before.y1) / 2
    Hand(b).click(middle)
    assert b.tool == "pan" and b.selection["count"] == 1
    Hand(b).drag(middle, (middle[0] + 80, middle[1] - 40))
    after = b.document.markups(page_no=0)[0].rect
    assert (after.x0 - before.x0, after.y0 - before.y0) == pytest.approx((80, -40), abs=1.5)
    assert math.isclose(after.width, before.width, abs_tol=.5)
