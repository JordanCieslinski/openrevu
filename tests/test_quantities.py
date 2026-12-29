"""Display units, measurement properties, derived quantities and pricing. Every expected number is worked by hand.

Scale used unless said otherwise: 12 pt on paper is 1 ft, so SQUARE (120 x 120 pt) is 10 ft x 10 ft.
"""
import csv
import math
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import fitz
import pytest

from openrevu import markup_shapes, page_clip, quantities as q, takeoff_model as t
from openrevu.core import Document, Scale
from openrevu.toolchest import ToolChest
from openrevu.visual_match import find_matches

FOOT = Scale("ft", 1 / 12)
SQUARE = [(100, 100), (220, 100), (220, 220), (100, 220)]     # 100 ft², 40 ft around
RUN = [(100, 300), (220, 300)]                                 # 10 ft
FT = 12            # inches in a foot
SF = 144           # square inches in a square foot


def blank(scale=FOOT, rotation=0, crop=None):
    d = Document()
    page = d.doc.new_page(width=612, height=792)
    if crop:
        page.set_cropbox(fitz.Rect(crop))
    page.set_rotation(rotation)
    d.set_scale(scale)
    return d


def get(d, subject):
    return next(m for m in d.markups() if m.subject == subject)


def label(d, subject):
    return next((c.comment for c in get(d, subject)._children_markups() if c.subject == "Label"), None)


def values(d, subject):
    return {name: v for name, (v, _) in q.quantities(get(d, subject)).items()}


def test_nothing_set_reads_as_before():
    d = blank()
    d.add_area(0, SQUARE)
    d.add_length(0, RUN)
    d.add_area(0, SQUARE, depth=2, subject="Footing")
    for m in d.markups():
        assert q.reported(m) == m.measurement()
        assert q.text(m) == d.fmt(*m.measurement())
    assert [label(d, s) for s in ("Area", "Length", "Footing")] == ["100.00 ft²", "10.00 ft", "200.00 ft³"]
    assert d.takeoff() == {("area", "ft"): 100, ("length", "ft"): 10, ("volume", "ft"): 200}
    assert q.extra_columns(d.markups()) == ([], {})


@pytest.mark.parametrize("kind, unit, expected", [
    ("length", "in", 120), ("length", "yd", 10 / 3), ("length", "m", 3.048), ("length", "mm", 3048),
    ("length", "cm", 304.8),
    ("area", "in", 14400), ("area", "yd", 100 / 9), ("area", "m", 9.290304), ("area", "acre", 100 / 43560),
    ("volume", "yd", 800 / 27), ("volume", "m", 800 * 0.028316846592), ("volume", "in", 800 * 1728),
])
def test_conversions(kind, unit, expected):
    dim = q.DIMS[kind]
    value = {1: 10, 2: 100, 3: 800}[dim]
    assert q.convert(value, "ft", unit, dim) == pytest.approx(expected, rel=1e-12)


def test_changing_units_never_changes_the_quantity():
    d = blank()
    d.add_area(0, SQUARE)
    d.add_length(0, RUN)
    d.add_area(0, SQUARE, depth=2, subject="Footing")
    stored = [m.measurement() for m in d.markups()]
    q.set_document_units(d, length="m", area="yd", volume="yd", precision=3, names=True)
    assert [m.measurement() for m in d.markups()] == stored
    assert label(d, "Area") == "11.111 SY" and label(d, "Length") == "3.048 m" and label(d, "Footing") == "7.407 CY"
    assert d.takeoff() == pytest.approx({("area", "yd"): 100 / 9, ("length", "m"): 3.048,
                                         ("volume", "yd"): 200 / 27})
    d.undo()                                                     # one step back: everything as it was
    assert label(d, "Area") == "100.00 ft²" and label(d, "Footing") == "200.00 ft³"
    assert d.takeoff()[("area", "ft")] == 100


def test_unlike_units_are_never_added():
    d = blank()
    d.add_area(0, SQUARE, subject="Slab")
    d.add_area(0, SQUARE, subject="Slab")
    q.set_properties(d.markups()[1], units={"area": "m"})
    by = d.takeoff_by_subject()
    assert sorted(by) == [("Slab", "area", "ft"), ("Slab", "area", "m")]
    assert by["Slab", "area", "ft"] == (1, 100) and by["Slab", "area", "m"] == (1, pytest.approx(9.290304))


def test_acres_get_four_decimals_and_sf_names():
    d = blank()
    d.add_area(0, SQUARE)
    q.set_properties(get(d, "Area"), units={"area": "acre"})
    assert label(d, "Area") == "0.0023 acres"                    # 100 / 43560 = 0.002296
    q.set_properties(get(d, "Area"), units={"area": None})
    q.set_document_units(d, names=True)
    assert label(d, "Area") == "100.00 SF"


@pytest.mark.parametrize("text, ratio", [("9:12", .75), ("9/12", .75), ("9 in 12", .75), ("75%", .75),
                                         (f"{math.degrees(math.atan(.75))}°", .75), ("6:12", .5), ("45 deg", 1)])
def test_slopes(text, ratio):
    assert q.parse_slope(text)[0] == pytest.approx(ratio)


@pytest.mark.parametrize("text", ["9", "x:12", "90°", "-5%", "6:0", "steep"])
def test_bad_slopes(text):
    with pytest.raises(ValueError):
        q.parse_slope(text)


def test_slope_text_keeps_the_way_it_was_typed():
    for typed, shown in (("9:12", "9:12"), ("75%", "75%"), ("30°", "30°")):
        ratio, how = q.parse_slope(typed)
        assert q.slope_text({"slope": ratio, "slope_as": how}) == shown
    assert q.parse_slope("") is None and q.parse_slope("0%") is None


def test_sloped_area_and_length():
    d = blank()
    d.add_area(0, SQUARE, subject="Roof")
    d.add_length(0, RUN, subject="Rafter")
    q.set_properties(get(d, "Roof"), slope="9:12")                # sqrt(1 + .75²) = 1.25 exactly
    q.set_properties(get(d, "Rafter"), slope="6:12")              # sqrt(1.25) = 1.1180339887
    roof = values(d, "Roof")
    assert roof == pytest.approx({"area": 125, "plan area": 100, "perimeter": 40})
    assert q.reported(get(d, "Roof")) == ("area", pytest.approx(125), "ft")
    assert label(d, "Roof") == "125.00 ft²"
    assert get(d, "Roof").measurement()[1] == 100                 # the plan quantity stays
    assert values(d, "Rafter") == pytest.approx({"length": 10 * math.sqrt(1.25), "plan length": 10})
    assert label(d, "Rafter") == "11.18 ft"


def test_rise_and_drop_are_added_to_a_length():
    d = blank()
    d.add_length(0, RUN)
    q.set_properties(get(d, "Length"), rise_in=2 * FT, drop_in=1 * FT)
    assert values(d, "Length") == pytest.approx({"length": 13, "plan length": 10})
    q.set_properties(get(d, "Length"), slope="9:12")              # 10 * 1.25 + 2 + 1
    assert q.reported(get(d, "Length"))[1] == pytest.approx(15.5)
    q.set_properties(get(d, "Length"), rise_in=None, drop_in=None, slope="")
    assert q.props(get(d, "Length")) == {} and label(d, "Length") == "10.00 ft"


def test_wall_area_from_a_length():
    d = blank()
    d.add_length(0, RUN)
    m = get(d, "Length")
    q.set_properties(m, depth_in=8 * FT)
    assert values(d, "Length") == pytest.approx({"length": 10, "wall area": 80})
    q.set_properties(get(d, "Length"), openings_sq_in=20 * SF, sides=2)      # (10 x 8 - 20) x 2
    assert values(d, "Length")["wall area"] == pytest.approx(120)
    q.set_properties(get(d, "Length"), main="wall area")
    assert q.reported(get(d, "Length")) == ("wall area", pytest.approx(120), "ft")
    assert d.takeoff() == pytest.approx({("wall area", "ft"): 120})
    assert label(d, "Length") == "Wall area: 120.00 ft²"
    steps = len(d._undo)
    with pytest.raises(ValueError, match="larger than the wall"):
        q.set_properties(get(d, "Length"), openings_sq_in=81 * SF)
    with pytest.raises(ValueError, match="larger than the wall"):
        q.set_properties(get(d, "Length"), depth_in=1 * FT)
    assert len(d._undo) == steps


def test_area_reports_perimeter_wall_and_volume():
    d = blank()
    d.add_area(0, SQUARE)
    q.set_properties(get(d, "Area"), depth_in=8 * FT)
    assert values(d, "Area") == pytest.approx({"area": 100, "perimeter": 40, "wall area": 320, "volume": 800})
    assert q.reported(get(d, "Area")) == ("area", 100, "ft")
    q.set_properties(get(d, "Area"), depth_in=6)                  # 6 in slab: 100 x 0.5 = 50 ft³ = 1.85185 CY
    q.set_properties(get(d, "Area"), main="volume", units={"volume": "yd"})
    assert q.reported(get(d, "Area")) == ("volume", pytest.approx(50 / 27), "yd")
    assert label(d, "Area") == "Volume: 1.85 yd³"


def test_perimeter_reports_area_and_wall():
    d = blank()
    d.add_perimeter(0, SQUARE)
    q.set_properties(get(d, "Perimeter"), depth_in=10 * FT)
    assert values(d, "Perimeter") == pytest.approx({"perimeter": 40, "area": 100, "wall area": 400, "volume": 1000})


def test_label_can_show_several_quantities_or_none():
    d = blank()
    d.add_area(0, SQUARE, label=False)
    assert label(d, "Area") is None
    q.set_properties(get(d, "Area"), label=True)
    assert label(d, "Area") == "100.00 ft²"
    q.set_properties(get(d, "Area"), show=["area", "perimeter"])
    assert label(d, "Area").split() == "Area: 100.00 ft² Perimeter: 40.00 ft".split()
    q.set_properties(get(d, "Area"), label=False)
    assert label(d, "Area") is None
    with pytest.raises(ValueError, match="no wall area"):
        q.set_properties(get(d, "Area"), show=["wall area"])


def test_volume_depth_can_be_changed():
    d = blank()
    d.add_area(0, SQUARE, depth=2, subject="Footing")
    q.set_properties(get(d, "Footing"), depth_in=3 * FT)
    assert get(d, "Footing").measurement() == ("volume", pytest.approx(300), "ft")
    assert label(d, "Footing") == "300.00 ft³"
    assert values(d, "Footing") == pytest.approx({"volume": 300, "area": 100, "perimeter": 40, "wall area": 120})
    d.set_scale(Scale("ft", 1 / 6), recalculate=True)             # 20 ft square, depth stays 3 ft
    assert get(d, "Footing").measurement()[1] == pytest.approx(1200)
    d.undo()
    d.undo()
    assert get(d, "Footing").measurement()[1] == 200
    with pytest.raises(ValueError, match="slope does not apply"):
        q.set_properties(get(d, "Footing"), slope="6:12")


def test_cutouts_recalibration_and_metric_keep_new_values_right():
    d = blank()
    d.add_area(0, SQUARE)
    q.set_properties(get(d, "Area"), depth_in=8 * FT)
    d.add_cutout(get(d, "Area"), [(112, 112), (136, 112), (136, 136), (112, 136)])      # 2 x 2 = 4 ft²
    assert values(d, "Area") == pytest.approx({"area": 96, "perimeter": 40, "wall area": 320, "volume": 768})
    d.set_scale(Scale("ft", 1 / 6))                                # keep values: still the old scale
    assert values(d, "Area")["perimeter"] == pytest.approx(40)
    d.recalculate_measurements()                                   # 6 pt per foot: everything 2x, 4x
    assert values(d, "Area") == pytest.approx({"area": 384, "perimeter": 80, "wall area": 640, "volume": 3072})
    metric = Scale("m", .3048 / 6)                                  # the same size in metres
    d.set_scale(metric, recalculate=True)
    assert values(d, "Area") == pytest.approx({"area": 384 * .3048 ** 2, "perimeter": 80 * .3048,
                                               "wall area": 640 * .3048 ** 2, "volume": 3072 * .3048 ** 3})
    assert q.props(get(d, "Area"))["depth_in"] == 96


def test_viewports_rotation_resize_and_ellipse():
    d = blank(rotation=90, crop=(10, 20, 600, 780))
    d.add_viewport(0, (300, 300, 500, 500), Scale("ft", 1 / 24))   # 24 pt per foot
    d.add_area(0, [(320, 320), (440, 320), (440, 440), (320, 440)])            # 5 x 5
    q.set_properties(get(d, "Area"), depth_in=10 * FT)
    assert values(d, "Area") == pytest.approx({"area": 25, "perimeter": 20, "wall area": 200, "volume": 250},
                                              rel=1e-4)
    d.add_ellipse_area(0, fitz.Rect(100, 100, 220, 220), subject="Tank")        # 10 ft across
    q.set_properties(get(d, "Tank"), depth_in=1 * FT)
    tank = values(d, "Tank")
    assert tank["area"] == pytest.approx(math.pi * 25, rel=1e-4)
    assert tank["perimeter"] == pytest.approx(math.pi * 10, rel=1e-4)
    assert tank["wall area"] == pytest.approx(math.pi * 10, rel=1e-4)
    m = get(d, "Tank")
    r = m.rect
    m.resize(fitz.Rect(r.x0, r.y0, r.x0 + 2 * r.width, r.y0 + 2 * r.height))
    assert values(d, "Tank")["volume"] == pytest.approx(tank["volume"] * 4, rel=.05)
    assert q.props(get(d, "Tank"))["depth_in"] == 12


def test_saved_copied_undone_and_locked(tmp_path):
    d = blank()
    d.add_area(0, SQUARE, subject="Slab")
    steps = len(d._undo)
    q.set_properties(get(d, "Slab"), depth_in=4, slope="3:12", units={"volume": "yd"}, precision=3)
    assert len(d._undo) == steps + 1
    q.set_document_units(d, area="yd")
    path = str(tmp_path / "q.pdf")
    d.save(path)
    again = Document(path)
    assert q.props(get(again, "Slab")) == q.props(get(d, "Slab"))
    assert q.document_units(again) == {"area": "yd"}
    assert values(again, "Slab") == pytest.approx(values(d, "Slab"))

    chest = ToolChest(str(tmp_path / "chest.json"))
    chest.items = {}
    chest.add("Slab", get(again, "Slab"))
    other = blank(Scale("m", .3048 / 12))                           # the same size, in metres
    ToolChest(chest.path).place(other, "Slab", 0, (300, 300))
    copy = other.markups()[0]
    assert q.props(copy) == q.props(get(d, "Slab"))
    assert q.quantities(copy)["volume"][0] == pytest.approx(values(d, "Slab")["volume"], rel=1e-6)

    markup_shapes.set_locked(get(again, "Slab"), True)
    steps = len(again._undo)
    with pytest.raises(ValueError, match="locked"):
        q.set_properties(get(again, "Slab"), depth_in=10)
    assert len(again._undo) == steps


def priced():
    d = blank()
    d.add_area(0, SQUARE, subject="Slab")
    d.add_area(0, SQUARE, subject="Slab")
    t.set_assembly(d, t.Assembly("Finish", "Slab", "area", "ft", 2, 1, waste_pct=10))
    return d


def test_unit_changes_never_change_the_cost(tmp_path):
    d = priced()
    before = [r[7:10] for r in t.rows(d)]
    assert before == [[220.0, 100.0, 320.0]] * 2                    # 100 ft² x $2 x 1.10, 100 x $1
    q.set_document_units(d, area="yd", names=True)
    after = list(t.rows(d))
    assert [r[7:10] for r in after] == before
    assert [(r[4], round(r[5], 6)) for r in after] == [("SY", round(100 / 9, 6))] * 2
    path = tmp_path / "e.xlsx"
    t.export_xlsx(d, path)
    with ZipFile(path) as z:
        cells = {c.get("r"): c for c in ET.fromstring(z.read("xl/worksheets/sheet2.xml")).iterfind(".//{*}c")}
    formula = cells["H2"].findtext("{*}f")
    factor = float(formula.split("*SUM(")[0].split("*")[-1])
    assert factor == pytest.approx(9)                               # square feet in a square yard
    assert float(cells["F2"].findtext("{*}v")) * factor * 2.2 == pytest.approx(220)
    assert cells["H2"].findtext("{*}v") == "220.0"


def test_a_rate_in_the_new_unit_and_old_mixed_rates():
    d = priced()
    q.set_document_units(d, area="yd")
    t.set_assembly(d, t.Assembly("Finish", "Slab", "area", "yd", 18, 9))     # $18 per yd² = $2 per ft²
    assert [r[7:10] for r in t.rows(d)] == [[200.0, 100.0, 300.0]] * 2
    q.set_document_units(d, area=None)                              # shown in ft² again: converted back
    q.set_properties(d.markups()[0], units={"area": "ft"})
    assert list(t.rows(d))[0][7:10] == [200.0, 100.0, 300.0]

    plain = priced()                                                # nothing chosen: a metric rate is left alone
    t.set_assembly(plain, t.Assembly("Metric", "Slab", "area", "m", 1000, 1000))
    assert [r[7:10] for r in t.rows(plain)] == [[220.0, 100.0, 320.0]] * 2


def test_wall_area_is_priced_as_its_own_kind():
    d = blank()
    d.add_length(0, RUN, subject="Drywall")
    q.set_properties(get(d, "Drywall"), depth_in=8 * FT, sides=2, main="wall area")
    t.set_assembly(d, t.Assembly("Board", "Drywall", "wall area", "ft", 1.5, .5))
    row, = t.rows(d)
    assert row[3:6] == ["wall area", "ft²", pytest.approx(160)]
    assert row[7:10] == [240.0, 80.0, 320.0]


def test_every_output_agrees(tmp_path):
    d = blank()
    d.add_area(0, SQUARE, subject="Slab")
    q.set_properties(get(d, "Slab"), depth_in=12, slope="9:12", main="volume", units={"volume": "yd"})
    q.set_document_units(d, area="yd", names=True)
    volume = 100 / 27                                               # 100 ft² plan x 1 ft, in CY
    assert label(d, "Slab") == "Volume: 3.70 CY"
    assert d.takeoff_by_subject() == {("Slab", "volume", "yd"): (1, pytest.approx(volume))}
    t.set_formula(d, "Twice", "Value * 2")
    assert t.values(get(d, "Slab"))["Twice"] == pytest.approx(2 * volume)

    d.export_csv(str(tmp_path / "m.csv"))
    with open(tmp_path / "m.csv", encoding="utf-8") as f:
        head, row = list(csv.reader(f))
    got = dict(zip(head, row))
    assert (got["measure"], got["value"], got["unit"]) == ("volume", "3.7037", "CY")
    assert got["Area (SY)"] == "13.89"                              # 100 ft² x 1.25 slope = 125 ft² = 13.89 SY
    assert got["Plan area (SY)"] == "11.11" and got["Wall area (SY)"] == "4.44"       # 40 ft x 1 ft
    assert got["Perimeter (ft)"] == "40.00"

    d.export_summary_csv(str(tmp_path / "s.csv"))
    assert "Slab,volume,1,3.7037,CY" in (tmp_path / "s.csv").read_text(encoding="utf-8")
    t.export_csv(d, tmp_path / "t.csv")
    with open(tmp_path / "t.csv", encoding="utf-8-sig") as f:
        head, row = list(csv.reader(f))
    got = dict(zip(head, row))
    assert got["Unit"] == "CY" and float(got["Value"]) == pytest.approx(volume) and got["Area (SY)"]
    path = tmp_path / "e.xlsx"
    t.export_xlsx(d, path)
    with ZipFile(path) as z:
        text = z.read("xl/worksheets/sheet2.xml").decode()
    assert "Area (SY)" in text and "CY" in text and repr(t.rows(d).__next__()[5]) in text
    t.add_legend(d, 0, (20, 500, 400, 560))
    assert "Slab (volume)   3.70 CY" in next(m for m in d.markups() if m.subject == "Takeoff legend").comment


def test_document_units_go_with_extracted_pages(tmp_path):
    d = blank()
    d.add_area(0, SQUARE)
    q.set_document_units(d, area="yd")
    path = str(tmp_path / "part.pdf")
    d.extract_pages([0], path)
    assert q.document_units(Document(path)) == {"area": "yd"}


def test_duplicated_page_keeps_properties():
    d = blank()
    d.add_length(0, RUN)
    q.set_properties(get(d, "Length"), depth_in=96)
    page_clip.duplicate(d, [0])
    assert [q.quantities(m)["wall area"][0] for m in d.markups()] == pytest.approx([80, 80])


@pytest.mark.parametrize("text, dim, unit", [("SF", 2, "ft"), ("sq yd", 2, "yd"), ("CY", 3, "yd"), ("ft³", 3, "ft"),
                                             ("acres", 2, "acre"), ("ft", 2, "ft"), ("ea", None, "ea"),
                                             ("deg", None, "deg"), ("m", 1, "m")])
def test_unit_names(text, dim, unit):
    assert q.normalize_unit(text, dim) == unit


@pytest.mark.parametrize("text, dim", [("CY", 2), ("SY", 3), ("sf", 1), ("m²", 3), ("cu ft", 1), ("acre", 3)])
def test_a_unit_of_another_kind_is_refused(text, dim):
    with pytest.raises(ValueError, match="is not"):
        q.normalize_unit(text, dim)


def test_turned_mirrored_and_region_matching():
    pdf = fitz.open()
    page = pdf.new_page(width=600, height=300)

    def flag(cx, cy, angle=0, mirror=False):
        """An asymmetric mark: a post with a flag to one side and a long foot."""
        pts = [((0, -12), (0, 12)), ((0, -12), (10, -7)), ((10, -7), (0, -2)), ((-4, 12), (8, 12))]
        for a, b in pts:
            ends = []
            for x, y in (a, b):
                x = -x if mirror else x
                for _ in range(angle // 90):
                    x, y = -y, x
                ends.append((cx + x, cy + y))
            page.draw_line(*ends, width=2)

    flag(60, 60)
    flag(160, 60)
    flag(260, 60, angle=90)
    flag(360, 60, angle=180)
    flag(460, 60, mirror=True)
    flag(60, 200)
    box = (44, 44, 76, 76)

    def where(**options):
        return sorted((round(m.x), round(m.y)) for m in find_matches(pdf, 0, box, [0], **options))

    assert where() == [(60, 60), (60, 200), (160, 60)]
    assert where(turns=True) == [(60, 60), (60, 200), (160, 60), (260, 60), (360, 60)]
    assert where(mirror=True) == [(60, 60), (60, 200), (160, 60), (460, 60)]
    assert where(turns=True, mirror=True) == [(60, 60), (60, 200), (160, 60), (260, 60), (360, 60), (460, 60)]
    assert where(turns=True, region=(0, 0, 300, 120)) == [(60, 60), (160, 60), (260, 60)]
