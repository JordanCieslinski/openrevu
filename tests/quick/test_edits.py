import pytest

from conftest import Hand, pump


@pytest.fixture
def area(opened):
    hand = Hand(opened)
    opened.setTool("area")
    for p in [(100, 100), (220, 100), (220, 200), (100, 200)]:
        hand.click(p)
    opened.finish()
    opened.setTool("select")
    hand.click((160, 180))
    return opened


def markup(b):
    return b.document.markups()[0]


def test_inspector_shows_the_measurement(area):
    info = area.selection
    assert info["kind"] == "Area" and info["value"].endswith("ft²") and info["detail"].startswith("Perimeter")


@pytest.mark.parametrize("name, value, read", [
    ("subject", "Open office", lambda m: m.subject),
    ("color", [0.0, 0.0, 1.0], lambda m: list(m.annot.colors["stroke"])),
    ("fill", [1.0, 0.0, 0.0], lambda m: list(m.annot.colors["fill"])),
    ("width", 4.0, lambda m: m.annot.border["width"]),
    ("opacity", 0.6, lambda m: round(m.annot.opacity, 2)),
    ("status", "Accepted", lambda m: m.status),
    ("comment", "check this", lambda m: m.comment),
    ("author", "reviewer", lambda m: m.author),
])
def test_each_change_is_one_undo_step(area, name, value, read):
    before = read(markup(area))
    steps = len(area.document._undo)
    area.setSelectionProperty(name, value)
    assert read(markup(area)) == value and len(area.document._undo) == steps + 1
    area.setSelectionProperty(name, value)              # the same value again is no change
    assert len(area.document._undo) == steps + 1
    area.run("undo")
    assert read(markup(area)) == before


def test_a_change_to_several_markups_is_one_step(area):
    hand = Hand(area)
    area.setTool("rectangle")
    hand.drag((300, 100), (360, 160))
    area.setTool("select")
    area.run("selectAll")
    steps = len(area.document._undo)
    area.setSelectionProperty("color", [0.0, 0.0, 0.0])
    assert len(area.document._undo) == steps + 1
    assert all(list(m.annot.colors["stroke"]) == [0, 0, 0] for m in area.document.markups())


def test_edit_text_in_place(opened):
    hand = Hand(opened)
    opened.setTool("text")
    hand.drag((100, 120), (260, 170))
    opened.commitText("first")
    opened.setTool("select")
    opened.doubleClick(*hand.at((110, 128)))
    assert opened.textEdit["text"] == "first"
    opened.commitText("second")
    assert markup(opened).comment == "second"
    opened.run("undo")
    assert markup(opened).comment == "first"


def test_markups_list_totals_and_go_to(area):
    area.setMarkupsOpen(True)
    assert [r["kind"] for r in area.marks.rows] == ["Area"]
    assert area.totals.rows[0]["name"] == "Area" and area.totals.rows[0]["value"] == area.marks.rows[0]["value"]
    area.clearSelection()
    row = area.marks.rows[0]
    area.goToMarkup(row["page"], row["xref"])
    assert area.selection["kind"] == "Area"


def test_search_finds_commands_markups_and_page_text(area):
    area.setSelectionProperty("subject", "Break room")
    area.search("fit")
    assert {"c:fitWidth", "c:fitPage"} <= {r["key"] for r in area.results.rows}
    area.search("break")
    assert [r["section"] for r in area.results.rows] == ["Markups"]
    area.activateResult(area.results.rows[0]["key"])
    assert area.selection["subject"] == "Break room"
    area.search("Alpha")
    pump(lambda: any(r["section"] == "Text on pages" for r in area.results.rows))
    hit = [r for r in area.results.rows if r["section"] == "Text on pages"][0]
    area.activateResult(hit["key"])
    assert area.overlay["marquee"]


@pytest.mark.parametrize("opened", [{"pages": 6, "text": "Needle"}], indirect=True)
def test_search_is_not_cut_short_by_drawing(opened):
    opened.search("Needle")
    opened.view.set_zoom(3.0)                           # asks for pictures while the search runs
    opened.view.update_tiles()
    pump(lambda: sum(r["section"] == "Text on pages" for r in opened.results.rows) == 6)
    opened.search("page 6")
    pump(lambda: [r["page"] for r in opened.results.rows if r["section"] == "Text on pages"] == [5])


def test_family_matches_the_engine(opened):
    from openrevu.quick import editor
    hand = Hand(opened)
    opened.setTool("area")
    for p in [(100, 100), (220, 100), (220, 200)]:
        hand.click(p)
    opened.finish()
    parent = opened.document.markups()[0]
    assert [m.xref for m in editor.family(parent)] == [parent.xref] + [m.xref for m in parent._children_markups()]
    assert len(editor.family(parent)) > 1
