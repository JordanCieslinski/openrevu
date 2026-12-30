"""Claude's tools for the newer features, against the Qt Quick window: measurement looks, extended lengths,
moving, detail windows and stamps."""
import pytest

from openrevu import measure_extend, measure_label
from openrevu.mcp_tools import Refused

from conftest import make_pdf, pump
from test_claude import PLAN, app, call, folder, on, plan, refused  # noqa: F401 - fixtures
from test_pages import assert_screen_shows, drawn
from test_stamp import make_png

WALL = [[72, 162], [360, 162]]                      # 16 feet on A-101


def wall(**extra):
    return call("measure_length", page=1, items=[{"subject": "Wall", "points": WALL, **extra}])["results"][0]


def rows(**filters):
    return call("list_markups", **filters)["markups"]


def one(ident):
    return next(m for m in rows() if m["id"] == ident)


# ---------- measurements ----------
def test_a_measurement_looks_like_one_the_user_draws(plan, on):
    wall()
    on.setTool("length")
    hand_x, hand_y = on.view.page_to_screen(0, (72, 396))
    on.press(hand_x, hand_y, 0)
    end = on.view.page_to_screen(0, (360, 396))
    on.pointerMoved(*end)
    on.release(*end)
    pump(lambda: len(rows()) == 2)
    mine, theirs = rows()
    assert mine["format"] == theirs["format"] == "ftin:16" and mine["text"] == theirs["text"] == "16'"
    assert mine["label"] == theirs["label"] and mine["label"]["box"] == "none"


def test_the_choices_the_user_made_apply_to_claudes_too(plan, on):
    on.settings.set("format/1", "ft:2")
    on.settings.set("default/length", {"label": {"bold": True, "size": 14.0}})
    made = wall()
    assert made["text"] == "16.00'"
    row = one(made["id"])
    assert row["format"] == "ft:2" and row["label"]["bold"] and row["label"]["size"] == 14


def test_options_when_measuring(plan, on):
    made = wall(format="m:2", label={"font": "courier", "color": "#ff0000", "box": "#ffff00"}, line_width=4,
                extension=30)
    row = one(made["id"])
    assert row["format"] == "m:2" and row["text"] == "4.88 m" and row["value"] == 16
    assert row["label"] == {"font": "courier", "bold": False, "size": 10, "color": "#ff0000", "box": "#ffff00"}
    assert row["extension"] == 30
    m = on.document.markups()[0]
    assert m.annot.border["width"] == 4 and measure_extend.extension(m) == 30
    area = call("measure_area", page=1, items=[{"subject": "A", "points": WALL + [[360, 396], [72, 396]],
                                                "fill": "none"}])["results"][0]
    assert "fill" not in one(area["id"])
    drawn(on.view)
    assert_screen_shows(on.view, on.document, 0)
    call("undo")
    call("undo")
    assert not on.document.markups() and not on.canUndo
    refused("measure_length", "not a way to write", page=1, items=[{"subject": "x", "points": WALL,
                                                                    "format": "acre:4"}])
    refused("measure_length", "label takes", page=1, items=[{"subject": "x", "points": WALL, "label": {"a": 1}}])
    refused("measure_length", "two points", page=1,
            items=[{"subject": "x", "points": WALL + [[360, 300]], "extension": 10}])
    assert not on.document.markups() and not on.canUndo


def test_update_several_in_one_step(plan, on):
    a, b = wall(), wall(subject="Other")
    area = call("measure_area", page=1, items=[{"subject": "A", "points": WALL + [[360, 396], [72, 396]]}]
                )["results"][0]
    note = call("add_markup", page=1, items=[{"type": "rectangle", "rect": [400, 200, 500, 300]}])["results"][0]
    out = call("update_markup", markup_ids=[a["id"], b["id"]], format="ft:2", label={"size": 16},
               color="#008000", line_width=3, extension=-24)["markups"]
    assert [r["text"] for r in out] == ["16.00'", "16.00'"] and [r["extension"] for r in out] == [-24, -24]
    assert all(r["label"]["size"] == 16 and r["value"] == 16 and r["label"]["color"] == "line" for r in out)
    changed = call("update_markup", markup_ids=[area["id"], note["id"]], fill="#0000ff")["markups"]
    assert [r["fill"] for r in changed] == ["#0000ff", "#0000ff"]
    assert "fill" not in call("update_markup", markup_id=note["id"], fill="none")
    drawn(on.view)
    assert_screen_shows(on.view, on.document, 0)
    for _ in range(3):
        call("undo")
    assert one(a["id"])["text"] == "16'" and "extension" not in one(a["id"])
    # all or nothing
    before = rows()
    refused("update_markup", "Nothing was changed", markup_ids=[a["id"], note["id"]], format="ft:2")
    refused("update_markup", "no line width|fill", markup_ids=[a["id"]], fill="#000000")
    refused("update_markup", "markup_id or markup_ids", markup_id=a["id"], markup_ids=[a["id"]], color="#000000")
    refused("update_markup", "something to change", markup_id=a["id"])
    assert rows() == before


def test_move(plan, on):
    made = wall()
    note = call("add_markup", page=1, items=[{"type": "rectangle", "rect": [400, 200, 500, 300]}])["results"][0]
    was = one(note["id"])["rect"]
    out = call("update_markup", markup_ids=[made["id"], note["id"]], move=[10, 40])["markups"]
    assert out[1]["rect"] == pytest.approx([was[0] + 10, was[1] + 40, was[2] + 10, was[3] + 40], abs=.1)
    assert out[0]["value"] == 16
    line = next(m for m in on.document.markups() if m.kind == "Line")
    assert line.points()[0] == pytest.approx((82, 202), abs=.1)
    drawn(on.view)
    assert_screen_shows(on.view, on.document, 0)
    on.run("undo")
    assert one(note["id"])["rect"] == was
    refused("update_markup", "off its page", markup_id=note["id"], move=[5000, 0])
    refused("update_markup", r"\[dx, dy\]", markup_id=note["id"], move=[1])


def test_detail_windows(plan, on):
    inside = wall()
    box = [60, 150, 380, 410]
    preview = call("set_scale", preset='1/2" = 1\'', page=1, window=box, preview=True)
    assert preview["measurements_affected"] == 1 and not preview["changed"] and not on.document.viewports
    out = call("set_scale", preset='1/2" = 1\'', page=1, window=box)
    assert out["measurements_affected"] == 1 and not out["recalculated"] and one(inside["id"])["value"] == 16
    assert [w["window"] for w in call("get_scale")["windows"]] == [0]
    assert call("set_scale", preset='1/2" = 1\'', change_window=0, recalculate=True)["measurements_affected"] == 0
    out = call("set_scale", preset='1/8" = 1\'', change_window=0, recalculate=True)
    assert out["recalculated"] and one(inside["id"])["value"] == 32
    out = call("set_scale", delete_window=0, recalculate=True)
    assert not out["windows"] and one(inside["id"])["value"] == 16
    call("undo")
    assert len(on.document.viewports) == 1 and one(inside["id"])["value"] == 32
    for _ in range(3):                                  # 1/8, 1/2 again, the window itself
        call("undo")
    assert call("get_scale")["windows"] == []
    refused("set_scale", "no detail windows", delete_window=0)
    refused("set_scale", "needs the page", preset='1/8" = 1\'', window=box)
    refused("set_scale", "takes no scale|no detail", delete_window=0, preset="x")
    refused("set_scale", "no page", preset='1/8" = 1\'', change_window=0, page=1)


# ---------- stamps ----------
@pytest.fixture
def stamps(on, tmp_path):
    root = tmp_path / "stamps"
    (root / "Trades").mkdir(parents=True)
    make_png(root / "Mine.png")
    make_png(root / "Trades" / "Painted.png")
    make_png(tmp_path / "outside.png")
    on.settings.set("stampFolder", str(root))
    return root


def test_stamps(plan, on, stamps):
    found = {s["name"]: s for s in call("list_stamps")["stamps"]}
    assert found["Mine"]["group"] == "" and found["Painted"]["group"] == "Trades" and "Void" in found
    made = call("place_stamp", page=1, stamp=found["Mine"]["stamp"], point=[500, 300])
    assert made["rect"] == pytest.approx([425, 262.5, 575, 337.5], abs=1)
    call("place_stamp", page=1, stamp=found["Void"]["stamp"], rect=[100, 100, 300, 200])
    assert [m["kind"] for m in rows()] == ["Stamp", "Stamp"] and rows()[0]["author"] == "Claude"
    drawn(on.view)
    assert_screen_shows(on.view, on.document, 0)
    moved = call("update_markup", markup_id=made["id"], move=[10, 10])
    assert moved["rect"] == pytest.approx([435, 272.5, 585, 347.5], abs=1)
    for _ in range(3):
        call("undo")
    assert not on.document.markups() and not on.canUndo
    for bad in (f"file:{stamps.parent / 'outside.png'}", f"file:{stamps / '..' / 'outside.png'}", "builtin:Nope",
                str(stamps / "Mine.png")):
        refused("place_stamp", "no such stamp", page=1, stamp=bad, point=[100, 100])
    refused("place_stamp", "point .*or rect", page=1, stamp="builtin:Void")
    (stamps / "Broken.pdf").write_bytes(b"junk")
    refused("place_stamp", "cannot place", page=1, stamp=f"file:{stamps / 'Broken.pdf'}", point=[100, 100])
    assert not on.document.markups()


@pytest.mark.parametrize("rotation", [90, 270])
def test_a_tab_behind_and_a_turned_page(on, stamps, tmp_path, rotation):
    on.openFile(make_pdf(tmp_path / "turned.pdf", rotation=rotation))
    on.view.fit_page()
    drawn(on.view)
    first = call("list_documents")["documents"][0]["document"]
    on.openFile(make_pdf(tmp_path / "front.pdf"))
    drawn(on.view)
    call("set_scale", paper_inches=1, real_length=1, unit="ft", all_pages=True, document=first)
    made = call("measure_length", page=1, document=first,
                items=[{"subject": "L", "points": [[50, 100], [194, 100]]}])["results"][0]
    call("update_markup", markup_id=made["id"], move=[0, 50], extension=20, label={"size": 12})
    call("place_stamp", page=1, document=first, stamp="builtin:Approved", point=[200, 300])
    assert on.tabIndex == 1 and not on.modified
    on.selectTab(0)
    drawn(on.view)
    assert_screen_shows(on.view, on.document, 0)
    line = next(m for m in on.document.markups() if m.kind == "Line")
    assert line.points()[0] == pytest.approx((50, 150), abs=.1)
    stamp = next(m for m in on.document.markups() if m.kind == "Stamp")
    assert stamp.rect.width > stamp.rect.height
    for _ in range(4):
        on.run("undo")
    assert not on.document.markups()
