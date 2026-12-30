"""How a measurement is written: per markup, remembered for new ones, and never changed by opening a file."""
import pymupdf as fitz
import pytest

from conftest import Hand, make_pdf
from openrevu import measure_style, quantities
from openrevu.core import Document, Scale
from openrevu.quick import editor


def measure(b, tool="length", points=((100, 100), (246, 100))):
    """With 4 pt to a foot, 146 pt are 36.5 feet."""
    hand = Hand(b)
    b.setTool(tool)
    if tool == "length":
        hand.drag(*points)
    else:
        for p in (*points, points[0]):
            hand.click(p)
    return hand.markups()[-1]


@pytest.fixture
def scaled(opened):
    opened.document.set_scale(Scale("ft", 0.25))
    return opened


def labels(m):
    return [c.comment for c in m._children_markups() if c.subject == "Label"]


def test_new_lengths_read_in_feet_and_inches(scaled):
    scaled.setTool("length")
    hand = Hand(scaled)
    hand.click((100, 100))
    scaled.pointerMoved(*hand.at((246, 100)))
    assert scaled.overlay["label"] == "36' 6\""                     # before the second click too
    hand.click((246, 100))
    m = hand.markups()[0]
    assert labels(m) == ["36' 6\""] and scaled.selection["value"] == "36' 6\""
    assert m.measurement() == ("length", pytest.approx(36.5), "ft")
    assert scaled.document.unit_style == "decimal"                  # the document's own setting is left alone


def test_the_list_shows_the_real_value_and_the_choice_is_remembered(scaled):
    measure(scaled)
    shown = [f["text"] for f in scaled.selection["formats"]]
    assert {"36.50'", "36' 6\"", '438.0"', "12.17 yd", "11.13 m", "11125 mm"} <= set(shown)
    steps = len(scaled.document._undo)
    scaled.setSelectionProperty("format", "ft:2")
    m = scaled.document.markups()[0]
    assert labels(m) == ["36.50'"] and scaled.selection["value"] == "36.50'" and len(scaled.document._undo) == steps + 1
    assert m.measurement() == ("length", pytest.approx(36.5), "ft")
    second = measure(scaled, points=((100, 200), (200, 200)))
    assert labels(second) == ["25.00'"]
    scaled.run("undo")
    scaled.run("undo")
    assert labels(scaled.document.markups()[0]) == ["36' 6\""]


def test_fractions_and_square_units(scaled):
    measure(scaled, points=((100, 100), (246.3, 100)))
    scaled.setSelectionProperty("format", "ftin:2")
    assert scaled.selection["value"] == "36' 7\""
    scaled.setSelectionProperty("format", "ftin:4")
    assert scaled.selection["value"] == "36' 7\""
    scaled.setSelectionProperty("format", "ftin:8")
    assert scaled.selection["value"] == "36' 6 7/8\""
    area = measure(scaled, "area", ((100, 200), (140, 200), (140, 240), (100, 240)))
    assert labels(area) == ["100.00 ft²"]
    assert "11.11 yd²" in [f["text"] for f in scaled.selection["formats"]]
    scaled.setSelectionProperty("format", "yd:2")
    assert labels(scaled.document.markups()[-1]) == ["11.11 yd²"]
    # an area format does not touch lengths, and lengths keep theirs
    assert scaled.document.markups()[0].measurement()[0] == "length"
    assert quantities.text(scaled.document.markups()[0]) == "36' 6 7/8\""


def test_metric_scales_keep_their_unit_until_one_is_chosen(opened):
    opened.document.set_scale(Scale("m", 0.1))
    m = measure(opened)
    assert labels(m) == ["14.60 m"]


def test_totals_duplicate_and_save(scaled, tmp_path):
    measure(scaled)
    scaled.run("duplicate")
    a, b = scaled.document.markups()
    assert labels(a) == labels(b) == ["36' 6\""]
    assert [t["value"] for t in editor.totals(scaled.document)] == ["73'"]
    scaled.saveAs(str(tmp_path / "out.pdf"))
    again = Document(str(tmp_path / "out.pdf"))
    assert [quantities.text(m) for m in again.markups()] == ["36' 6\""] * 2


@pytest.mark.parametrize("style", ["decimal", "feet-inches"])
def test_an_old_file_shows_what_it_showed(backend, tmp_path, style):
    d = Document(make_pdf(tmp_path / "old.pdf"))
    d.set_scale(Scale("ft", 0.25))
    d.set_unit_style(style, 4)
    d.add_length(0, [(100, 100), (246, 100)])
    d.save(str(tmp_path / "old2.pdf"))
    want = "36.50 ft" if style == "decimal" else "36' 6\""
    backend.openFile(str(tmp_path / "old2.pdf"))
    m = backend.document.markups()[0]
    assert labels(m) == [want] and editor.value_text(m) == want and not backend.modified
    assert [t["value"] for t in editor.totals(backend.document)] == [want]
    backend.goToMarkup(0, m.xref)
    assert backend.selection["value"] == want and not measure_style.stored(m)


def test_the_engine_refuses_what_does_not_fit(scaled):
    m = measure(scaled)
    with pytest.raises(ValueError):
        measure_style.set_style(m, "acre:2")
