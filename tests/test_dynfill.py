"""Dynamic Fill against rooms of known size."""
import time

import pymupdf as fitz
import pytest

pytest.importorskip("scipy")

from openrevu import dynfill, legends, quantities, spaces
from openrevu.core import Document, Scale
from openrevu.takeoff_model import add_space, render_legends, space_for

INNER = 298 * 198          # the room below, inside its 2 pt walls
COLUMN = 42 * 42


def make(tmp_path, draw, width=600, height=800, rotation=0, crop=None, name="a.pdf"):
    d = fitz.open()
    p = d.new_page(width=width, height=height)
    draw(p)
    if crop:
        p.set_cropbox(fitz.Rect(*crop))
    if rotation:
        p.set_rotation(rotation)
    d.save(tmp_path / name)
    return Document(str(tmp_path / name))


def room(p):
    p.draw_rect(fitz.Rect(100, 100, 400, 300), width=2)
    p.draw_rect(fitz.Rect(200, 150, 240, 190), width=2, fill=(0, 0, 0))


def rooms(p):
    """A sheet border, two rooms with a 36 pt door between them and one with a door to outside."""
    p.draw_rect(fitz.Rect(20, 20, 592, 772), width=2)
    p.draw_rect(fitz.Rect(100, 100, 300, 300), width=2)
    p.draw_rect(fitz.Rect(300, 100, 500, 300), width=2)
    p.draw_line((300, 180), (300, 216), color=(1, 1, 1), width=4)
    p.draw_rect(fitz.Rect(100, 400, 300, 600), width=2)
    p.draw_line((180, 600), (216, 600), color=(1, 1, 1), width=4)


def area(region):
    return abs(dynfill.signed_area(region[0])) - sum(abs(dynfill.signed_area(h)) for h in region[1])


def filled(doc, point, **kw):
    return dynfill.fill(dynfill.Sheet(doc, 0, kw.pop("walls", ())), point, **kw)


@pytest.mark.parametrize("offset,expected", [(0, INNER - COLUMN), (6, 310 * 210 - 30 * 30),
                                             (-6, 286 * 186 - 54 * 54)])
def test_area_and_offset_are_exact_on_square_rooms(tmp_path, offset, expected):
    region = filled(make(tmp_path, room), (120, 120), offset=offset)
    assert len(region[1]) == 1
    assert area(region) == pytest.approx(expected, rel=.001)


@pytest.mark.parametrize("rotation,crop", [(90, None), (180, None), (270, None), (0, (50, 50, 550, 750))])
def test_rotated_and_cropped_pages(tmp_path, rotation, crop):
    doc = make(tmp_path, room, rotation=rotation, crop=crop)
    point = (70, 70) if crop else tuple(doc._tv(0, (120, 120)))
    assert area(filled(doc, point)) == pytest.approx(INNER - COLUMN, rel=.001)


def test_small_islands_are_skipped(tmp_path):
    assert area(filled(make(tmp_path, room), (120, 120), min_island=2000)) == pytest.approx(INNER, rel=.001)


def test_leaks_are_refused_and_located(tmp_path):
    doc = make(tmp_path, rooms, 612, 792)
    for point, door in (((200, 200), (300, 198)), ((200, 500), (198, 600))):
        with pytest.raises(dynfill.Leak) as e:
            filled(doc, point)
        assert e.value.at == pytest.approx(door, abs=3)
        assert e.value.width == pytest.approx(36, abs=3)
    with pytest.raises(dynfill.Leak) as e:
        filled(doc, (560, 50))
    assert e.value.sure and "edge of the page" in str(e.value)
    assert area(filled(doc, (200, 200), force=True)) == pytest.approx(2 * 198 * 198, rel=.01)


@pytest.mark.parametrize("point", [(200, 200), (400, 200), (200, 500)])
def test_gap_closing_keeps_the_room_size(tmp_path, point):
    region = filled(make(tmp_path, rooms, 612, 792), point, gap=40)
    assert area(region) == pytest.approx(198 * 198, rel=.001)
    assert len(region[0]) == 4


def test_temporary_line_closes_a_door(tmp_path):
    region = filled(make(tmp_path, rooms, 612, 792), (200, 200), walls=[[(300, 170), (300, 230)]])
    assert area(region) == pytest.approx(198.5 * 198, rel=.01)


@pytest.mark.parametrize("width", [.1, .25])
def test_big_sheet_with_hairlines_is_quick(tmp_path, width):
    def grid(p):
        for x in range(0, 2400, 200):
            for y in range(0, 3200, 200):
                p.draw_rect(fitz.Rect(100 + x, 100 + y, 300 + x, 300 + y), width=width)
    doc = make(tmp_path, grid, 2592, 3456)
    doc.set_scale(Scale("ft", 1 / 18))
    start = time.process_time()
    region = filled(doc, (200, 200))
    assert time.process_time() - start < 2
    assert area(region) == pytest.approx(200 * 200, rel=.015)


def test_encircle_shrinks_to_the_object(tmp_path):
    found = dynfill.encircle(make(tmp_path, room), 0, [(180, 130), (260, 130), (260, 210), (180, 210)], [])
    assert [area(r) for r in found] == [pytest.approx(COLUMN, rel=.01)]


def test_apply_makes_every_kind_in_one_undo_step(tmp_path):
    def named(p):
        room(p)
        p.insert_text((130, 250), "OFFICE", fontsize=14)
        p.insert_text((140, 270), "101", fontsize=12)
    doc = make(tmp_path, named)
    doc.set_scale(Scale("ft", 1 / 18))
    region = filled(doc, (120, 120), min_island=200)
    before = len(list(doc.markups()))
    dynfill.make_results(doc, [(0, region)], dynfill.KINDS, color=(1, 0, 0), height_in=96)
    made = list(doc.markups())
    values = {m.subject: m.measurement() for m in made if m.measurement()}
    assert values["Fill Area"][1] == pytest.approx((INNER - COLUMN) / 18 ** 2, rel=.001)
    assert values["Fill Volume"][1] == pytest.approx((INNER - COLUMN) / 18 ** 2 * 8, rel=.001)
    assert values["Fill Perimeter"][1] == pytest.approx(992 / 18, rel=.002)
    assert quantities.reported(next(m for m in made if m.subject == "Fill wall area"))[1] == pytest.approx(992 / 18 * 8, rel=.002)
    space = next(m for m in made if m.subject == "Space")
    assert (space.comment, spaces.number_of(space)) == ("OFFICE", "101") and not space.measurement()
    assert space_for(next(m for m in made if m.subject == "Fill Area")) == "101 OFFICE"
    assert doc.undo() and len(list(doc.markups())) == before


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_name_and_number_come_from_the_room_text(tmp_path, rotation):
    def named(p):
        room(p)
        p.insert_text((250, 250), "BREAK ROOM", fontsize=14)
        p.insert_text((270, 270), "B-104", fontsize=12)
        p.insert_text((250, 290), "12'-0\"", fontsize=9)
    doc = make(tmp_path, named, rotation=rotation)
    outline = [tuple(doc._tv(0, p)) for p in [(100, 100), (400, 100), (400, 300), (100, 300)]]
    doc.add_text(0, fitz.Rect(*doc._tv(0, (150, 110)), *doc._tv(0, (230, 130))).normalize(), "NOTE ROOM")
    assert spaces.name_from_text(doc, 0, outline) == ("BREAK ROOM", "B-104")


def test_spaces_nest_and_old_rectangles_still_work(tmp_path):
    doc = make(tmp_path, room)
    floor = spaces.add_space_polygon(doc, 0, [(50, 50), (500, 50), (500, 400), (50, 400)], "Floor 1")
    add_space(doc, 0, (100, 100, 400, 300), "Wing")
    spaces.add_space_polygon(doc, 0, [(110, 110), (300, 110), (300, 140), (160, 140), (160, 290), (110, 290)],
                             "L room", "12")
    doc.add_area(0, [(120, 200), (150, 200), (150, 230), (120, 230)])
    doc.add_area(0, [(250, 200), (270, 200), (270, 230), (250, 230)])
    mark, elsewhere = [m for m in doc.markups() if m.measurement()]
    assert space_for(mark) == "12 L room" and space_for(elsewhere) == "Wing"
    (top,) = spaces.tree(doc)
    assert top[0].xref == floor.xref
    (wing,) = top[1]
    assert wing[0].comment == "Wing" and wing[1][0][0].comment == "L room"
    assert [m.xref for m in wing[1][0][2]] == [mark.xref]
    doc.save(str(tmp_path / "saved.pdf"))
    again = Document(str(tmp_path / "saved.pdf"))
    assert [s[0].comment for s in [spaces.tree(again)[0]]] == ["Floor 1"]


@pytest.mark.parametrize("rotation", [0, 90])
def test_legend_lists_counts_and_follows_the_markups(tmp_path, rotation):
    doc = make(tmp_path, room, rotation=rotation)
    doc.set_scale(Scale("ft", 1 / 18))
    doc.add_area(0, [(120, 200), (156, 200), (156, 236), (120, 236)], subject="Carpet")
    legend = legends.add_legend(doc, 0, (300, 320), {"title": "Finishes"})
    (row,) = legends.rows(doc, legends.read(legend), 0)
    assert (row["subject"], row["count"], row["quantity"]) == ("Carpet", "1", doc.fmt("area", 4, "ft"))
    first = legend.rect

    def now():
        return next(m for m in doc.markups() if legends.is_legend(m))

    def picture():
        doc.save(str(tmp_path / "l.pdf"))
        return Document(str(tmp_path / "l.pdf"))._page(0).get_pixmap(clip=now().rect).samples

    before = picture()
    assert render_legends(doc) == set()
    doc.add_count(0, (150, 150), group="Outlet")
    assert render_legends(doc) == {0}
    assert now().rect.height > first.height and tuple(now().rect.tl) == pytest.approx(tuple(first.tl), abs=.5)
    assert picture() != before and len(legends.rows(doc, legends.read(now()), 0)) == 2
    # a resize keeps the shape and scales the table
    wide = now().rect
    now().resize(fitz.Rect(wide.x0, wide.y0, wide.x0 + wide.width * 1.5, wide.y1))
    render_legends(doc)
    assert now().rect.width == pytest.approx(wide.width * 1.5, abs=1)
    assert now().rect.height == pytest.approx(wide.height * 1.5, abs=1)
    doc.delete(now())
    assert not [m for m in doc.markups() if legends.is_legend(m)]
    assert doc.undo() and now()


def test_legend_scope_filter_and_units_are_not_mixed(tmp_path):
    doc = make(tmp_path, room)
    doc.add_area(0, [(120, 200), (156, 200), (156, 236), (120, 236)], subject="Mixed")
    doc.add_length(0, [(120, 250), (220, 250)], subject="Mixed")
    doc.add_count(0, (150, 150), group="Outlet")
    spec = legends.check(doc, {"subjects": ["Mixed"]})
    (row,) = legends.rows(doc, spec, 0)
    assert row["count"] == "2" and len(row["quantity"].split(", ")) == 2
    with pytest.raises(ValueError):
        legends.check(doc, {"scope": "pages", "pages": "4"})
    with pytest.raises(ValueError):
        legends.check(doc, {"columns": []})


def test_measurements_of_an_l_shaped_room_belong_to_it(tmp_path):
    def ell(p):
        p.draw_polyline([(100, 100), (200, 100), (200, 300), (400, 300), (400, 400), (100, 400), (100, 100)], width=2)
        p.draw_rect(fitz.Rect(200, 100, 400, 300), width=2)
    doc = make(tmp_path, ell)
    spaces.add_space_polygon(doc, 0, [(200, 100), (400, 100), (400, 300), (200, 300)], "Next door")
    region = filled(doc, (150, 200))
    dynfill.make_results(doc, [(0, region)], ["Area", "Perimeter", "Polylength", "Wall area", "Space"],
                         height_in=96, space_name="Ell")
    for m in doc.markups():
        if m.measurement():
            assert space_for(m) == "Ell", m.subject


def test_an_open_closet_is_pointed_out(tmp_path):
    def closet(p):
        p.draw_rect(fitz.Rect(100, 100, 400, 400), width=2)
        p.draw_rect(fitz.Rect(400, 100, 500, 220), width=2)
        p.draw_line((400, 140), (400, 176), color=(1, 1, 1), width=4)
    sheet = dynfill.Sheet(make(tmp_path, closet), 0)
    dynfill.fill(sheet, (200, 300))
    assert sheet.note and sheet.note[0] == pytest.approx((400, 158), abs=4)
    assert sheet.note[1] == pytest.approx(36, abs=4)
    dynfill.fill(dynfill.Sheet(sheet.doc, 0), (200, 300), gap=40)
    plain = dynfill.Sheet(make(tmp_path, room, name="b.pdf"), 0)
    dynfill.fill(plain, (120, 120))
    assert plain.note is None
