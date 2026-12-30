"""The label of a measurement: its colour, font, size and box, chosen in the inspector."""
import pytest

from conftest import PAGES, Hand, make_pdf
from openrevu import markup_shapes, measure_label
from openrevu.core import Document, Scale
from openrevu.quick import editor
from test_measure_format import labels, measure, scaled  # noqa: F401


def label(m):
    (c,) = [c for c in m._children_markups() if c.subject == "Label"]
    return c


def look_of(m):
    c = label(m)
    doc = m.d.doc
    size, colour = markup_shapes._da(doc, c.xref)
    spec = markup_shapes.read(doc, c.xref)
    return spec["font"]["f"], spec["font"]["b"], size, colour, markup_shapes._colour(doc, c.xref, "C")


def test_a_new_label_has_no_box_and_stands_clear_of_its_line(scaled):
    m = measure(scaled)
    assert look_of(m) == ("helvetica", False, 10, pytest.approx((0, .4, 1)), None)
    assert label(m).rect.y1 <= 100                          # above the line, not struck through by it
    width = label(m).rect.width                             # measured, not guessed
    assert width == pytest.approx(markup_shapes._measure("36' 6\"", {"f": "helvetica"}, 10) + 5, abs=1)


def test_look_changes_on_several_at_once_and_stays(scaled, tmp_path):
    hand = Hand(scaled)
    measure(scaled)
    measure(scaled, "area", ((100, 200), (200, 200), (200, 260), (100, 260)))
    scaled.run("selectAll")
    before = [m.measurement() for m in hand.markups()]
    steps = len(scaled.document._undo)
    for name, value in (("labelFont", "times"), ("labelBold", True), ("labelSize", 16), ("labelColor", [1, 0, 0]),
                        ("labelFill", [1, 1, 0])):
        scaled.setSelectionProperty(name, value)
    want = ("times", True, 16, (1, 0, 0), (1, 1, 0))
    assert [look_of(m) for m in hand.markups()] == [want] * 2 and len(scaled.document._undo) == steps + 5
    assert [m.measurement() for m in hand.markups()] == before
    scaled.setSelectionProperty("color", [0, 1, 0])          # the line; the label keeps its own colour
    scaled.setSelectionProperty("format", "ft:2")
    assert [look_of(m) for m in hand.markups()][0] == want
    scaled.saveAs(str(tmp_path / "out.pdf"))
    again = Document(str(tmp_path / "out.pdf"))
    assert [look_of(m) for m in again.markups()] == [want] * 2
    again.set_scale(Scale("ft", 0.5), recalculate=True)      # as the classic application would
    assert [look_of(m) for m in again.markups()] == [want] * 2
    scaled.setSelectionProperty("labelColor", [])            # as the line again
    scaled.setSelectionProperty("labelFill", [])
    m = hand.markups()[0]
    assert look_of(m)[3:] == (pytest.approx((0, 1, 0)), None)


def test_set_as_default_gives_new_measurements_the_same_look(scaled):
    measure(scaled)
    scaled.setSelectionProperty("labelFont", "courier")
    scaled.setSelectionProperty("labelFill", [1, 1, 1])
    scaled.setAsDefault()
    m = measure(scaled, points=((100, 200), (246, 200)))
    assert look_of(m)[0] == "courier" and look_of(m)[4] == (1, 1, 1)


@pytest.mark.parametrize("opened", PAGES, indirect=True, ids=lambda o: "-".join(map(str, o.values())) or "plain")
def test_the_label_is_upright_where_the_line_is(opened):
    opened.document.set_scale(Scale("ft", 0.25))
    m = measure(opened)
    r = label(m).rect
    assert r.width > r.height * 1.5 and abs((r.x0 + r.x1) / 2 - 173) < 2 and r.y1 <= 100.5 and r.y0 > 80


def test_an_old_label_stays_as_it_was_until_changed(backend, tmp_path):
    d = Document(make_pdf(tmp_path / "old.pdf"))
    d.set_scale(Scale("ft", 0.25))
    d.add_length(0, [(100, 100), (246, 100)])
    d.save(str(tmp_path / "old2.pdf"))
    backend.openFile(str(tmp_path / "old2.pdf"))
    m = backend.document.markups()[0]
    assert measure_label.look_at(backend.document.doc, m.xref) is None and not backend.modified
    backend.goToMarkup(0, m.xref)
    assert backend.selection["label"]["fill"] == [1, 1, 1] and backend.selection["label"]["size"] == 10
    backend.setSelectionProperty("labelSize", 14)
    assert look_of(backend.document.markups()[0])[2:] == (14, pytest.approx((0, .4, 1)), (1, 1, 1))
    assert editor.value_text(backend.document.markups()[0]) == "36.50 ft"
