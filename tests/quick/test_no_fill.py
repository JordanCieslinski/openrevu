"""No fill, on anything that has one, also as the default for new markups."""
import pytest

from conftest import Hand
from openrevu.quick import editor
from test_measure_format import measure, scaled  # noqa: F401


def draw(b, tool):
    hand = Hand(b)
    b.setTool(tool)
    if tool in ("polygon", "area"):
        for p in [(100, 250), (200, 250), (200, 300), (100, 250)]:
            hand.click(p)
    elif tool == "callout":
        hand.click((60, 60))
        hand.drag((150, 120), (300, 170))
        b.commitText("words")
    else:
        hand.drag((100, 100), (260, 180))
        if tool == "text":
            b.commitText("words")
    main = [m for m in hand.markups() if m.kind != "Line"]
    return main[-1]


@pytest.mark.parametrize("tool", ["rectangle", "ellipse", "polygon", "area", "text", "callout"])
def test_none_removes_the_fill_and_stays_the_default(opened, tool):
    draw(opened, tool)
    opened.setSelectionProperty("fill", [1, 1, 0])
    assert editor.info(opened.document, opened._selection)["fill"] == [1, 1, 0]
    opened.setSelectionProperty("fill", [])
    assert opened.selection["fill"] == []
    opened.setAsDefault()
    assert draw(opened, tool).xref and opened.selection["fill"] == []


def test_the_text_being_typed_has_no_white_behind_it(opened):
    m = draw(opened, "text")
    opened.setSelectionProperty("fill", [])
    opened.setTool("select")
    at = Hand(opened).at(((m.rect.x0 + m.rect.x1) / 2, (m.rect.y0 + m.rect.y1) / 2))
    opened.doubleClick(*at)
    assert opened.textEdit["fill"] == "transparent" and opened.view.layer.excluded    # the old text is not behind it
    opened.cancelText()
    assert not opened.view.layer.excluded
    opened.setSelectionProperty("fill", [1, 1, 1])
    opened.doubleClick(*at)
    assert opened.textEdit["fill"] == "#ffffff" and not opened.view.layer.excluded
    opened.commitText("other")
    opened.setAsDefault()
    opened.setSelectionProperty("fill", [])
    opened.setAsDefault()
    opened.setTool("text")
    Hand(opened).drag((300, 100), (450, 160))
    assert opened.textEdit["fill"] == "transparent"


def test_an_unfilled_area_label_and_measurement(scaled):
    m = measure(scaled, "area", ((100, 200), (200, 200), (200, 260), (100, 260)))
    value = m.measurement()
    scaled.setSelectionProperty("fill", [])
    m = scaled.document.markups()[0]
    assert not m.annot.colors.get("fill") and m.measurement() == value
    scaled.run("undo")
    assert scaled.document.markups()[0].annot.colors.get("fill")
