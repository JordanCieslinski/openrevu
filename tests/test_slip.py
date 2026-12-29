import os

import pymupdf as fitz
import pytest

from openrevu import links, slip
from openrevu.core import Document, Scale
from openrevu.markup_shapes import set_locked
from tests.test_sheets import SET_V1, make_set
from tests.test_sheets import V2, annotated_old

fitz.TOOLS.mupdf_display_errors(False)


def numbers(d):
    return [d.sheet_info(i)["number"] for i in range(d.page_count)]


def reopen(d, tmp_path, name="out.pdf"):
    out = str(tmp_path / name)
    d.save(out)
    return Document(out)


def go(d, new, **kw):
    source = Document(new)
    pairs = list(zip(slip.match(d, source, kw.pop("by", "number")), range(source.page_count)))
    return slip.slip(d, source, pairs, **kw)


def test_match_by_number_label_and_order(tmp_path):
    d = Document(make_set(tmp_path / "a.pdf", SET_V1))
    s = Document(make_set(tmp_path / "b.pdf", V2))
    assert slip.match(d, s) == [2, 0, None]
    assert slip.match(d, s, "order") == [0, 1, 2]
    assert slip.match(d, s, "label") == [None, None, None]
    with pytest.raises(ValueError):
        slip.match(d, s, "luck")


def test_replace_keeps_everything_and_is_one_undo_step(tmp_path):
    d = Document(annotated_old(tmp_path))
    before = len(d._undo)
    rep = go(d, make_set(tmp_path / "new.pdf", V2), revision="B")
    assert sorted(rep.replaced) == ["A-101", "S-201"] and rep.added == ["A-103"] and rep.kept == 1
    assert len(d._undo) == before + 1
    r = reopen(d, tmp_path)
    assert numbers(r) == ["A-101", "A-102", "S-201", "A-103"]
    assert "TWO wall layout" in r.page_text(0) and "TWO beams" in r.page_text(2)
    ms = [m for m in r.markups() if m.page_no == 0]
    assert sorted(m.kind for m in ms) == ["Line", "Square", "Text"]
    assert [t for _, t in next(m for m in ms if m.kind == "Text").replies()] == ["done"]
    assert r.scale_for(0).unit_per_pt == 0.25 and r.current_revision(0) == "B"
    assert [l["page"] for l in r.links(0)] == [1] and [l["page"] for l in r.links(1)] == [0]
    assert [(t[1], t[2]) for t in r.toc()] == [("Plans", 1), ("Upper", 2), ("Roof", 3)]
    d.undo()
    assert d.page_count == 3 and "Rev one wall" in d.page_text(0) and len(d.markups()) == 4


@pytest.mark.parametrize("choice", ["end", "file"])
def test_old_pages_kept(tmp_path, choice):
    d = Document(annotated_old(tmp_path))
    old_file = str(tmp_path / "old pages.pdf")
    go(d, make_set(tmp_path / "new.pdf", V2[:2]), old=choice, old_path=old_file, supersede=True)
    r = reopen(d, tmp_path)
    if choice == "end":
        assert r.page_count == 5 and "Rev one wall" in r.page_text(3) and "Rev one beams" in r.page_text(4)
        assert numbers(r)[3:] == ["", ""]
        stamps = [m for m in r.markups() if m.kind == "Stamp"]
        assert sorted(m.page_no for m in stamps) == [3, 4]
        assert not [m for m in r.markups() if m.page_no in (3, 4) and m.kind != "Stamp"]      # not counted twice
        assert [l["page"] for l in r.links(1)] == [0]              # links go to the current sheet
        go(r, make_set(tmp_path / "third.pdf", V2[:2]))             # and a later slip still works
    else:
        assert r.page_count == 3
        o = Document(old_file)
        assert o.page_count == 2 and "Rev one wall" in o.page_text(0) and "SUPERSEDED" in o.page_text(0)
        assert len([m for m in o.markups() if m.page_no == 0]) == 3


def test_choices_to_leave_things_behind(tmp_path):
    d = Document(annotated_old(tmp_path))
    rep = go(d, make_set(tmp_path / "new.pdf", V2), markups=False, keep_links=False, bookmarks=False, scales=False,
             add_new=False)
    r = reopen(d, tmp_path)
    assert r.page_count == 3 and rep.added == []
    assert not [m for m in r.markups() if m.page_no == 0]
    assert r.links(0) == [] and [l["page"] for l in r.links(1)] == [0]
    assert [t[1] for t in r.toc()] == ["Upper"]
    assert r.scale_for(0).unit_per_pt != 0.25


def test_pairs_chosen_by_hand_and_bad_pairs(tmp_path):
    d = Document(make_set(tmp_path / "a.pdf", SET_V1))
    s = Document(make_set(tmp_path / "b.pdf", V2))
    slip.slip(d, s, [(1, 2)])
    assert "brand new" in d.page_text(1) and numbers(d) == ["A-101", "A-103", "S-201"]
    for bad in ([(0, 0), (0, 1)], [(None, 0), (1, 0)], []):
        with pytest.raises(ValueError):
            slip.slip(d, s, bad)
    with pytest.raises(IndexError):
        slip.slip(d, s, [(9, 0)])


def plan(path, shift=(0, 0), rotation=0, crop=None):
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    dx, dy = shift
    for rect in ((80, 90, 500, 600), (80, 90, 260, 300), (300, 340, 470, 560), (120, 420, 200, 470)):
        page.draw_rect(fitz.Rect(rect) + (dx, dy, dx, dy), width=2)
    for k in range(9):
        page.draw_line((90 + dx, 620 + 12 * k + dy), (200 + 23 * k + dx, 625 + 12 * k + dy), width=2)
    page.insert_text((470 + dx, 700 + dy), "A-101", fontsize=24)
    if crop:
        page.set_cropbox(fitz.Rect(crop))
    page.set_rotation(rotation)
    doc.save(str(path))
    return str(path)


@pytest.mark.parametrize("rotation", [0, 90])
def test_line_up_moves_markups_on_turned_pages_but_not_locked_ones(tmp_path, rotation):
    d = Document(plan(tmp_path / "a.pdf", rotation=rotation))
    d.add_rect(0, fitz.Rect(100, 120, 160, 170))
    was = fitz.Rect(d.markups()[0].rect)
    d.add_rect(0, fitz.Rect(200, 220, 260, 270))
    set_locked(d.markups()[1], True)
    lock_was = [fitz.Rect(m.rect) for m in d.markups()][1]
    new = plan(tmp_path / "b.pdf", shift=(24, 15), rotation=rotation)
    source = Document(new)
    matrix = fitz.Matrix(source.doc[0].rotation_matrix)
    # the drawing moved by (24, 15) on the sheet; on screen that is turned with the page
    move = fitz.Point(24, 15) * matrix - fitz.Point(0, 0) * matrix
    rep = slip.slip(d, source, [(0, 0)], line_up=True)
    assert rep.shifted == 1 and rep.locked == 1
    r = reopen(d, tmp_path)
    a, b = [m.rect for m in r.markups()]
    assert a.x0 - was.x0 == pytest.approx(move.x, abs=2) and a.y0 - was.y0 == pytest.approx(move.y, abs=2)
    assert tuple(b) == pytest.approx(tuple(lock_was), abs=.1)


def test_markups_keep_their_place_on_a_cropped_new_sheet(tmp_path):
    d = Document(plan(tmp_path / "a.pdf"))
    d.add_rect(0, fitz.Rect(100, 120, 160, 170))
    rep = slip.slip(d, Document(plan(tmp_path / "b.pdf", crop=(20, 30, 600, 780))), [(0, 0)], line_up=True)
    r = reopen(d, tmp_path)
    # the drawing is now at (-20, -30) on screen, and the markup with it
    assert rep.shifted == 1 and tuple(r.markups()[0].rect.tl) == pytest.approx((80, 90), abs=3)


def test_a_failure_changes_nothing(tmp_path, monkeypatch):
    d = Document(annotated_old(tmp_path))
    data = [d.page_text(i) for i in range(3)]
    monkeypatch.setattr(links, "_set_annots", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        go(d, make_set(tmp_path / "new.pdf", V2))
    assert [d.page_text(i) for i in range(d.page_count)] == data and len(d.markups()) == 4


def test_old_file_must_not_be_the_open_or_new_file(tmp_path):
    d = Document(annotated_old(tmp_path))
    new = make_set(tmp_path / "new.pdf", V2)
    for target in (d.path, new):
        with pytest.raises(ValueError):
            go(d, new, old="file", old_path=target)
    assert d.page_count == 3
