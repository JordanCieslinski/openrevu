"""Set Scale: this page, all pages or a detail window, and what happens to measurements already there."""
import pytest
from PySide6.QtCore import QObject, Qt

from conftest import Hand, pump
from openrevu import scale_ops
from openrevu.core import Scale
from openrevu.scale_setup import PRESETS
from test_measure_format import labels, measure

PRESET = next(n for n in PRESETS if "1/4" in n)         # 18 pt to a foot


@pytest.fixture
def asked(opened):
    counts = []
    opened.scales.updateQuestion.connect(counts.append)
    return counts


def window_of(b, apply="window", preset=PRESET, rect=((60, 60), (300, 200))):
    b.scales.choose(preset, apply)
    assert b.tool == "scaleWindow"
    Hand(b).drag(*rect)


def test_a_preset_for_this_page_or_all_pages(opened, asked):
    opened.scales.choose(PRESET, "page")
    assert opened.document.page_scales[0] == PRESETS[PRESET] and opened.tool == "pan"
    opened.scales.choose(PRESET, "all")
    assert opened.document.default_scale == PRESETS[PRESET] and not opened.document.page_scales and not asked


def test_a_detail_window_scales_only_what_is_inside(opened, asked):
    opened.document.set_scale(Scale("ft", 0.25))
    window_of(opened)
    assert opened.tool == "pan" and len(opened.document.viewports) == 1
    inside = measure(opened, points=((80, 100), (260, 100)))
    outside = measure(opened, points=((80, 300), (260, 300)))
    assert labels(inside) == ["10'"] and labels(outside) == ["45'"]
    opened.setTool("length")                                    # the live readout uses the window too
    hand = Hand(opened)
    hand.click((80, 150))
    opened.pointerMoved(*hand.at((260, 150)))
    assert opened.overlay["label"] == "10'"


def test_a_window_on_an_uncalibrated_page_reads_as_set(opened, asked):
    window_of(opened)
    opened.setTool("length")
    hand = Hand(opened)
    hand.click((80, 100))
    opened.pointerMoved(*hand.at((260, 100)))
    assert opened.overlay["label"] == "10'"
    opened.pointerMoved(*hand.at((560, 100)))
    assert opened.overlay["label"].endswith("(scale not set)")


def test_measuring_a_known_distance_for_a_window_and_for_all_pages(opened, asked):
    scales = []
    opened.scaleRequested.connect(scales.append)
    window_of(opened, preset="")
    assert opened.tool == "calibrate" and opened.scales.windows == []
    hand = Hand(opened)
    hand.click((80, 100))
    hand.click((180, 100))
    assert scales and opened.calibrate("10", "ft") == ""
    ((_, _, scale),) = opened.document.viewports
    assert scale.unit_per_pt == pytest.approx(0.1, rel=.01) and not opened.document.page_scales
    opened.scales.choose("", "all")
    hand.click((80, 100))
    hand.click((180, 100))
    assert opened.calibrate("20", "ft") == ""
    assert opened.document.default_scale.unit_per_pt == pytest.approx(0.2, rel=.01)


@pytest.mark.parametrize("how, value", [("keep", 45.0), ("update", 10.0), ("cancel", 45.0)])
def test_it_asks_before_working_measurements_out_again(opened, asked, how, value):
    opened.document.set_scale(Scale("ft", 0.25))
    m = measure(opened, points=((80, 100), (260, 100)))
    measure(opened, points=((80, 300), (260, 300)))             # outside the window
    steps = len(opened.document._undo)
    window_of(opened)
    assert asked == [1] and not opened.document.viewports        # nothing happens until answered
    opened.scales.answer(how)
    m = opened.document.markups()[0]
    assert m.measurement()[1] == pytest.approx(value)
    assert len(opened.document.viewports) == (0 if how == "cancel" else 1)
    assert len(opened.document._undo) == steps + (how != "cancel")
    assert opened.document.markups()[1].measurement()[1] == pytest.approx(45)
    if how == "update":
        assert labels(m) == ["10'"]
        opened.run("undo")
        assert opened.document.markups()[0].measurement()[1] == pytest.approx(45) and not opened.document.viewports


def test_windows_are_shown_changed_and_deleted(opened, asked):
    opened.document.set_scale(Scale("ft", 0.25))
    window_of(opened)
    assert opened.scales.windows == []                          # only while a scale is being set
    opened.scales.sheetOpen = True
    (shown,) = opened.scales.windows
    assert shown["w"] == pytest.approx(240) and "1/4" in shown["text"]
    measure(opened, points=((80, 100), (260, 100)))
    opened.scales.change(shown["index"])
    assert opened.scales.changing
    opened.scales.choose("", "page")
    hand = Hand(opened)
    hand.click((80, 100))
    hand.click((260, 100))
    assert opened.calibrate("90", "ft") == "" and asked == [1]
    opened.scales.answer("update")
    assert opened.document.markups()[0].measurement()[1] == pytest.approx(90)
    opened.scales.delete(0)
    assert asked == [1, 1]
    opened.scales.answer("update")
    assert not opened.document.viewports and opened.document.markups()[0].measurement()[1] == pytest.approx(45)
    assert scale_ops.windows(opened.document) == []


def test_escape_while_picking_forgets_what_it_was_for(opened, asked):
    opened.scales.choose(PRESET, "window")
    opened.escape()
    opened.setTool("calibrate")
    hand = Hand(opened)
    hand.click((80, 100))
    hand.click((180, 100))
    assert opened.calibrate("10", "ft") == "" and not opened.document.viewports and 0 in opened.document.page_scales


def test_the_button_the_sheet_and_the_window_chips(window):
    w, b = window, window.backend
    w.click(w.centre(w.button("Set scale")))
    w.settle(20)
    sheet = w.root.findChild(QObject, "scaleSheet")
    assert sheet.property("opened")
    w.click(w.centre(next(w.items(lambda i: i.objectName() == "apply_window"))))
    sheet.findChild(QObject, "scalePreset").setProperty("currentIndex", 1)
    w.click(w.centre(next(w.items(lambda i: i.objectName() == "setScale"))))
    pump(lambda: not sheet.property("visible"))
    assert b.tool == "scaleWindow"
    w.drag(w.point((60, 60)), w.point((300, 200)))
    assert len(b.document.viewports) == 1 and b.tool == "pan"
    w.click(w.centre(w.button("Set scale")))
    w.settle(20)
    chips = list(w.items(lambda i: i.objectName() == "scaleWindow"))
    assert len(chips) == 1
    delete = next(w.items(lambda i: i.objectName() == "deleteWindow"))
    w.click(w.centre(delete))
    w.settle(10)
    assert not b.document.viewports
