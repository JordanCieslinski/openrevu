"""Claude's tools for the newer features, against the Qt Quick window: measurement looks, extended lengths,
moving, detail windows and stamps."""
import pytest

from openrevu import measure_extend
from openrevu.quick import claude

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


# ---------- pages and printing ----------
def labels(on):
    return [r["number"] for r in on.view.sheets.rows]


@pytest.fixture
def two(on, tmp_path):
    """Two documents of three pages, the second in front. Their ids."""
    for name in ("Alpha", "Beta"):
        on.openFile(make_pdf(tmp_path / f"{name}.pdf", pages=3, text=name))
        on.view.fit_page()
        drawn(on.view)
    return [d["document"] for d in call("list_documents")["documents"]]


def texts(document):
    return [document.doc[i].get_text().split("\n")[0] for i in range(document.page_count)]


def test_pages(on, two, tmp_path):
    back, front = two
    a, b = (tab.document for tab in on._tabs)
    edit = lambda action, **kw: call("edit_pages", action=action, **kw)
    assert edit("label", document=back, labels={"2": "A-2"})["labelled"] == 1
    edit("number", document=back, pages=[1, 3], prefix="S-", start=5, digits=2)
    assert on.tabIndex == 1 and b.doc.get_page_labels() == []
    edit("copy", document=back, pages=[1])
    assert edit("paste", after=0)["new_pages"] == [1] and texts(b)[0] == "Alpha page 1"
    assert edit("move", pages=[1], after=4)["now_pages"] == [4] and texts(b)[3] == "Alpha page 1"
    edit("cut", pages=[4])
    edit("delete", document=back, pages=[2])
    assert texts(a) == ["Alpha page 1", "Alpha page 3"] and texts(b) == [f"Beta page {n}" for n in (1, 2, 3)]
    drawn(on.view)
    assert_screen_shows(on.view, b, 0)
    on.selectTab(0)
    drawn(on.view)
    assert len(on.view.pages) == 2 and labels(on) == ["S-05", "S-06"]
    assert_screen_shows(on.view, a, 1)
    for _ in range(3):                                   # delete, number, label
        call("undo", document=back)
    assert a.page_count == 3 and len(on.view.pages) == 3 and not on.canUndo


def test_turn_insert_flatten_grayscale(on, two, tmp_path):
    back, front = two
    a, b = (tab.document for tab in on._tabs)
    edit = lambda action, **kw: call("edit_pages", action=action, **kw)
    edit("rotate", document=back, pages=[1], degrees=90)
    assert a.doc[0].rotation == 90 and on.tabIndex == 1
    assert edit("insert_blank", after=1, size="arch d", orientation="landscape")["new_pages"] == [2]
    assert tuple(b.doc[1].rect)[2:] == (2592, 1728)
    edit("insert_blank", document=back, after=0, width=10, height=5)
    assert tuple(a.doc[0].rect)[2:] == (720, 360)
    other = make_pdf(tmp_path / "extra.pdf", pages=2, text="Extra")
    assert edit("insert_pdf", after=4, path=other)["new_pages"] == [5, 6] and texts(b)[4] == "Extra page 1"
    call("add_markup", page=1, items=[{"type": "rectangle", "rect": [80, 200, 200, 280]}])
    assert edit("flatten", pages=[1])["flattened"] == 1 and not b.markups()
    drawn(on.view)
    assert_screen_shows(on.view, b, 0)
    edit("grayscale", all_pages=True)
    drawn(on.view)
    assert_screen_shows(on.view, b, 0)
    pix = b.doc[0].get_pixmap()
    assert len(set(pix.pixel(200, 200))) == 1
    for _ in range(5):                                   # gray, flatten, rectangle, insert, blank
        call("undo")
    assert b.page_count == 3 and not on.canUndo
    on.selectTab(0)
    drawn(on.view)
    assert on.view.pages[1][2:] != on.view.pages[0][2:]
    assert_screen_shows(on.view, a, 1)


def test_page_arguments_are_checked(on, two, tmp_path):
    a, b = (tab.document for tab in on._tabs)
    for match, kw in (("action must be", {"action": "shred"}),
                      ("does not take", {"action": "delete", "pages": [1], "degrees": 90}),
                      ("give pages", {"action": "delete"}),
                      ("does not take all_pages", {"action": "delete", "all_pages": True}),
                      ("either pages or all_pages", {"action": "flatten"}),
                      ("page must be between", {"action": "delete", "pages": [9]}),
                      ("at least one page", {"action": "delete", "pages": [1, 2, 3]}),
                      ("needs `after`", {"action": "paste"}),
                      ("after must be between", {"action": "move", "pages": [1], "after": 7}),
                      ("degrees", {"action": "rotate", "pages": [1], "degrees": 45}),
                      ("page numbers", {"action": "label", "labels": {"one": "x"}}),
                      ("absolute path", {"action": "insert_pdf", "after": 1, "path": "x.pdf"}),
                      ("no such file", {"action": "insert_pdf", "after": 1, "path": str(tmp_path / "no.pdf")}),
                      ("size must be", {"action": "insert_blank", "after": 1, "size": "huge"})):
        refused("edit_pages", match, **kw)
    assert not a.modified and not b.modified and not on.canUndo


def test_print_opens_the_sheet_and_prints_nothing(on, two):
    back, front = two
    out = call("print_document", document=back, pages=[2, 3])
    assert out["print_sheet_open"] and not out["printed"] and on.tabIndex == 0
    assert on.page_tools.waiting and on.page_tools.selected == [1, 2] and not on.page_tools.printing
    refused("edit_pages", "busy", action="delete", pages=[1])
    refused("print_document", "busy")


def state(document):
    return (texts(document), [document.doc[i].rotation for i in range(document.page_count)],
            document.doc.get_page_labels())


@pytest.mark.parametrize("given", [
    {"action": "label", "labels": {"1": "A"}}, {"action": "number", "all_pages": True, "prefix": "P"},
    {"action": "clear_labels", "pages": [2]}, {"action": "delete", "pages": [2]},
    {"action": "move", "pages": [3], "after": 0}, {"action": "rotate", "pages": [2], "degrees": 270},
    {"action": "insert_blank", "after": 0}, {"action": "cut", "pages": [1]}, {"action": "paste", "after": 3},
    {"action": "flatten", "all_pages": True}, {"action": "grayscale", "all_pages": True}],
    ids=lambda g: g["action"])
def test_every_page_change_is_one_undo_step(on, two, given):
    b = on._tabs[1].document
    call("edit_pages", action="label", labels={"2": "Two"})
    call("edit_pages", action="copy", pages=[1])
    call("add_markup", page=2, items=[{"type": "rectangle", "rect": [80, 200, 200, 280]}])
    before, markups = state(b), len(b.markups())
    pixels = b.doc[0].get_pixmap().samples
    call("edit_pages", **given)
    call("undo")
    assert state(b) == before and len(b.markups()) == markups and b.doc[0].get_pixmap().samples == pixels
    drawn(on.view)
    assert_screen_shows(on.view, b, 0)


def test_changing_nothing_leaves_no_undo_step(on, two):
    assert call("edit_pages", action="move", pages=[2], after=1)["now_pages"] == [2]
    assert call("edit_pages", action="move", pages=[2], after=2)["now_pages"] == [2]
    assert call("edit_pages", action="flatten", all_pages=True)["flattened"] == 0
    assert not on.canUndo and not on.modified


def test_pasted_markups_get_ids_of_their_own(plan, on):
    made = wall()
    call("edit_pages", action="copy", pages=[1])
    call("edit_pages", action="paste", after=1)
    found = [m["id"] for m in rows()]
    assert len(set(found)) == 2 and made["id"] in found
    call("delete_markups", ids=[made["id"]])
    assert [m["page"] for m in rows()] == [2]


def test_a_tab_behind_that_was_on_a_page_now_gone(on, two):
    back, front = two
    on.selectTab(0)
    on.view.go_to(2)
    drawn(on.view)
    on.selectTab(1)
    call("edit_pages", action="delete", document=back, pages=[2, 3])
    assert call("get_scale", document=back)["page"] == 1
    on.selectTab(0)
    drawn(on.view)
    assert len(on.view.pages) == 1
    assert_screen_shows(on.view, on.document, 0)
    call("edit_pages", action="insert_blank", after=1)
    on.view.go_to(1)
    drawn(on.view)
    on.selectTab(1)
    call("undo", document=back)
    assert call("get_scale", document=back)["page"] == 1
    on.selectTab(0)
    drawn(on.view)
    assert len(on.view.pages) == 1


def test_an_ordinary_undo_keeps_the_selection_of_pages(on, two, monkeypatch):
    """Undo reopens the file: that alone must not look like pages having moved."""
    on.page_tools.pick({1, 2})
    call("add_markup", page=1, items=[{"type": "rectangle", "rect": [80, 200, 200, 280]}])
    moved = []
    monkeypatch.setattr(claude.QuickHost, "pages_moved", lambda host, view: moved.append(view))
    call("undo")
    assert not moved and on.page_tools.selected == [1, 2]


def test_print_the_sheets_own_choice(on, two):
    assert call("print_document")["print_sheet_open"] and on.page_tools.waiting and not on.page_tools.printing


@pytest.mark.parametrize("behind", [False, True])
def test_picked_pages_follow(on, two, behind):
    back, front = two
    on.selectTab(0)
    drawn(on.view)

    def change(*steps):
        if behind:
            on.selectTab(1)
        for method, params in steps:
            call(method, document=back, **params)
        on.selectTab(0)
        drawn(on.view)
        return on.page_tools.selected

    delete = lambda page: ("edit_pages", {"action": "delete", "pages": [page]})
    on.page_tools.pick({1, 2})
    assert change(delete(1)) == [0, 1]
    assert change(("undo", {})) == [1, 2]
    assert change(delete(1), ("undo", {})) == [1, 2]
    assert change(delete(2)) == [1]
