"""Arc, dimension, clouds, highlighter, hatch, text formatting and the markup editing operations."""
import json

import pymupdf as fitz
import pytest

from openrevu import markup_shapes as ms
from openrevu._util import undo_step
from openrevu.core import Document, Scale
from openrevu.markup_style import apply_style
from openrevu.toolchest import ToolChest


def new_doc(rotation=0, crop=False, pages=1):
    d = Document()
    for _ in range(pages):
        d.doc.new_page(width=500, height=600)
        page = d.doc[-1]
        if crop:
            page.set_cropbox((20, 30, 480, 560))
        page.set_rotation(rotation)
    return d


def find(d, xref, pno=0):
    return next(m for m in d.markups(page_no=pno) if m.xref == xref)


def pix(d, pno=0):
    return d.doc[pno].get_pixmap()


def ink(d, pno=0):
    """Bounding box of everything that is not white."""
    p = pix(d, pno)
    xs, ys = [], []
    for y in range(p.height):
        row = p.samples[y * p.stride:y * p.stride + p.width * 3]
        left = len(row) - len(row.lstrip(b"\xff"))
        if left < len(row):
            ys.append(y)
            xs += [left // 3, (len(row.rstrip(b"\xff")) - 1) // 3]
    return fitz.Rect(min(xs), min(ys), max(xs) + 1, max(ys) + 1) if xs else fitz.Rect()


def differing(a, b, tol=8):
    assert (a.width, a.height) == (b.width, b.height)
    x, y = a.samples, b.samples
    if x == y:
        return 0
    n = a.stride
    return sum(abs(u - v) > tol for i in range(0, len(x), n) if x[i:i + n] != y[i:i + n]
               for u, v in zip(x[i:i + n], y[i:i + n]))


def coloured(d, pno=0):
    s = pix(d, pno).samples
    r, g, b = s[0::3], s[1::3], s[2::3]
    if r == g == b:
        return 0
    return sum(max(p) - min(p) > 3 for p in zip(r, g, b))


def ours(m):
    """The appearance on screen is still the one drawn by markup_shapes."""
    n = int(m.d.doc.xref_get_key(m.xref, "AP/N")[1].split()[0])
    return m.d.doc.xref_stream(n).startswith(b"q /H gs\n")


POLY = [(100, 100), (240, 110), (220, 220), (150, 180), (90, 230)]


def xref_of(d, a):
    return find(d, a.xref)


def hatched(d, pattern, kind="rect"):
    a = (d.add_rect if kind == "rect" else d.add_ellipse)(0, (100, 100, 240, 200), fill=(1, 1, 0.8))
    m = find(d, a.xref)
    ms.set_hatch(m, pattern, color=(0, 0, 1))
    return find(d, a.xref)


def formatted(d):
    a = d.add_text(0, (100, 100, 280, 170), "Formatted é° Ø ±½ ⅜ ⌀ text that wraps", color=(0, 0, 1))
    ms.format_text(find(d, a.xref), font="times", bold=True, italic=True, size=13, align="center",
                   border_width=2, fill=(1, 1, 0.8))
    return find(d, a.xref)


MAKE = {
    "arc": (lambda d: find(d, d.add_arc(0, (100, 200), (160, 120), (240, 210)).xref), "PolyLine", "Arc"),
    "dimension": (lambda d: find(d, d.add_dimension(0, (100, 200), (260, 130), "12'-6 ½\"").xref), "Line", "Dimension"),
    "polygon": (lambda d: find(d, d.add_polygon(0, POLY, fill=(0, 1, 0), opacity=0.5).xref), "Polygon", "Polygon"),
    "cloud": (lambda d: find(d, d.add_cloud_polygon(0, POLY, fill=(1, 1, 0.8)).xref), "Polygon", "Cloud"),
    "cloudplus": (lambda d: find(d, d.add_cloud_plus(0, POLY, "Check ⅜ rebar", (260, 260, 380, 300)).xref),
                  "Polygon", "Cloud+"),
    "highlighter": (lambda d: find(d, d.add_highlighter(0, [(100, 150), (160, 160), (250, 150)]).xref), "Ink", "Highlighter"),
    "hatch": (lambda d: hatched(d, "brick"), "Square", "Rectangle"),
    "textbox": (formatted, "FreeText", "Text"),
}
PAGES = [(0, False), (90, True), (180, False), (270, True)]


@pytest.mark.parametrize("rotation,crop", PAGES)
@pytest.mark.parametrize("name", MAKE)
def test_create_move_resize_and_one_undo_step(name, rotation, crop):
    make, kind, subject = MAKE[name]
    d = new_doc(rotation, crop)
    blank = pix(d)
    m = make(d)
    assert (m.kind, m.subject) == (kind, subject)
    assert m.xref in [x.xref for x in d.markups()]
    assert not d.takeoff()
    if name != "cloudplus":
        assert len(d.markups()) == 1
        drawn = ink(d)
        assert not drawn.is_empty and (m.rect + (-3, -3, 3, 3)).contains(drawn)     # bounds cover the drawing
        assert d.markup_at(0, ((m.rect.x0 + m.rect.x1) / 2, (m.rect.y0 + m.rect.y1) / 2)) is not None
    x = m.xref
    before, rect = pix(d), m.rect
    d.clear_history()
    with undo_step(d):
        for part in [find(d, x)] + [p for p in d.markups() if p.xref != x]:
            part.move(30, 40)
    assert len(d._undo) == 1
    moved = find(d, x).rect
    assert max(abs(a - b) for a, b in zip(moved, rect + (30, 40, 30, 40))) < 0.6
    assert ours(find(d, x)) or name == "polygon"
    d.undo()
    assert differing(pix(d), before) == 0
    d.redo()
    assert differing(pix(d), before) > 0
    m = find(d, x)
    r = m.rect
    m.resize(fitz.Rect(r.x0, r.y0, r.x1 + 40, r.y1 + 30))
    m = find(d, x)
    assert m.rect.width > r.width + 20 and (ours(m) or name == "polygon")
    while d.undo():
        pass
    assert differing(pix(d), before) == 0
    assert differing(before, blank) > 0


@pytest.mark.parametrize("name", MAKE)
def test_every_style_change_keeps_the_drawing(name, tmp_path):
    make, *_ = MAKE[name]
    d = new_doc()
    m = make(d)
    x = m.xref
    custom = name != "polygon"
    for change, args in [("set_colors", dict(stroke=(0, 0.6, 0))), ("set_width", dict(w=3)),
                         ("set_opacity", dict(o=0.7)), ("set_comment", dict(c="new ±")),
                         ("set_subject", dict(s="renamed")), ("set_status", dict(s="Accepted"))]:
        n = len(d._undo)
        getattr(find(d, x), change)(**args)
        assert len(d._undo) == n + 1, change
        assert ours(find(d, x)) or not custom, change
    m = find(d, x)
    assert (m.subject, m.status, m.comment) == ("renamed", "Accepted", "new ±")
    before = pix(d)
    path = str(tmp_path / "s.pdf")
    d.save(path)
    again = Document(path)
    assert differing(pix(again), before) == 0
    m = next(a for a in again.markups() if a.subject == "renamed")
    m.set_width(2)
    assert ours(m) or not custom


@pytest.mark.parametrize("rotation,crop", PAGES)
@pytest.mark.parametrize("name", MAKE)
def test_copy_paste_toolchest_flatten_grayscale(name, rotation, crop, tmp_path):
    make, kind, subject = MAKE[name]
    d = new_doc(rotation, crop, pages=2)
    m = make(d)
    x, rect = m.xref, m.rect
    count = len(d.markups(page_no=0))
    source = pix(d)
    # clipboard: across pages, through JSON
    data = json.loads(json.dumps(ms.copy_markup(m)))
    n = len(d._undo)
    pasted = ms.paste_markup(d, 1, data)
    assert len(d._undo) == n + 1
    assert (pasted.kind, pasted.subject) == (kind, subject)
    assert len(d.markups(page_no=1)) == count
    assert differing(pix(d, 1), source) < 80, "pasted copy looks different"
    # tool chest
    d2 = new_doc(rotation, crop)
    chest = ToolChest(str(tmp_path / "chest.json"))
    assert ToolChest.can_add(m)
    chest.add("t", find(d, x))
    chest = ToolChest(chest.path)
    a = chest.place(d2, "t", 0, (rect.x0, rect.y0))
    assert differing(pix(d2), source) < 80
    assert a.info["subject"] == subject
    # duplicate, then edit the copy: the original stays as it was
    d.delete_pages([1])
    dup = ms.duplicate(find(d, x), offset=(5, 120))
    assert dup.xref != x
    dup.set_width(4)
    assert find(d, x).annot.border["width"] != 4 or name == "highlighter"
    d.undo(), d.undo()
    # flatten looks the same
    look = pix(d)
    d.flatten()
    assert not d.markups()
    assert differing(pix(d), look) < 80
    d.undo()
    # grayscale, and it stays gray when edited afterwards
    d.grayscale()
    assert coloured(d) == 0
    find(d, x).move(3, 3)
    assert coloured(d) == 0


def test_insert_pdf_keeps_drawings(tmp_path):
    d = new_doc()
    for n in ("arc", "cloudplus", "hatch", "textbox"):
        MAKE[n][0](d)
    path = str(tmp_path / "a.pdf")
    d.save(path)
    e = new_doc()
    e.insert_pdf(path, at=1)
    assert differing(pix(e, 1), pix(d, 0)) == 0
    m = next(m for m in e.markups(page_no=1) if m.subject == "Arc")
    m.set_width(3)
    assert ours(m)


def test_direct_annot_update_and_vertex_editing_rebuild():
    """geometry.py, mcp_tools and pages call annot.update() themselves."""
    d = new_doc()
    m = formatted(d)
    m.annot.update(text_color=(1, 0, 0))
    assert ours(m) and ms.text_format(m)["color"] == (1, 0, 0)
    a = MAKE["arc"][0](d)
    a.reshape([(100, 300), (160, 260), (260, 320)])
    a = find(d, a.xref)
    assert ours(a) and a.points()[1] == pytest.approx((160, 260), abs=0.01)
    c = MAKE["cloud"][0](d)
    c.reshape(c.points() + [(60, 160)])
    assert ours(find(d, c.xref))
    pdf = new_doc()
    MAKE["cloud"][0](pdf)
    pdf._blend_transparency(pdf.doc)
    assert ours(pdf.markups()[0])


def test_ordinary_markups_are_untouched_and_serialise_as_before():
    d = new_doc()
    a = d.add_rect(0, (10, 10, 50, 50))
    m = find(d, a.xref)
    assert not ours(m) and "shape" not in m.to_dict()
    assert d.doc.xref_get_key(m.xref, ms.DRAW_KEY)[0] == "null"
    t = find(d, d.add_text(0, (10, 100, 90, 130), "plain", color=(1, 0, 0)).xref)
    data = t.to_dict()
    assert data["stroke"] == [1, 0, 0] or data["stroke"] == (1, 0, 0)
    assert "shape" not in data
    t.set_colors(stroke=(0, 0, 1))
    assert ms.text_format(t)["color"] == (0, 0, 1) and ms.text_format(t)["fill"] == (1, 1, 1)


def test_bad_stored_values_fall_back():
    d = new_doc()
    m = MAKE["cloud"][0](d)
    for value in ("(!!!)", "(e30=)", "(" + "A" * 5000 + ")", "12"):
        d.doc.xref_set_key(m.xref, ms.DRAW_KEY, value)
        assert ms.read(d.doc, m.xref) is None
        m.set_width(2)
    import base64
    huge = base64.b64encode(json.dumps({"t": "cloud", "arc": 1e-9, "rot": 45, "size": 1e99,
                                        "hatch": {"p": "dots", "s": 0, "w": -3}}).encode()).decode()
    d.doc.xref_set_key(m.xref, ms.DRAW_KEY, f"({huge})")
    spec = ms.read(d.doc, m.xref)
    assert spec["arc"] == 4 and spec["rot"] == 0 and spec["hatch"]["s"] == 1
    m.set_width(1)
    assert ours(m)


@pytest.mark.parametrize("pattern", ms.HATCHES)
def test_hatches_are_clipped_vectors_and_capped(pattern, tmp_path):
    d = new_doc()
    m = hatched(d, pattern)
    assert ms.hatch_of(m) == {"pattern": pattern, "color": (0, 0, 1), "spacing": 8, "width": 0.7}
    assert (m.rect + (-1, -1, 1, 1)).contains(ink(d))
    assert "Pattern" not in "".join(d.doc.xref_object(x) for x in range(1, d.doc.xref_length()))
    d.grayscale()
    assert coloured(d) == 0
    big = Document()
    big.doc.new_page(width=14000, height=14000)
    a = big.add_rect(0, (0, 0, 14000, 14000))
    ms.set_hatch(find(big, a.xref), pattern, spacing=1)
    n = int(big.doc.xref_get_key(a.xref, "AP/N")[1].split()[0])
    assert len(big.doc.xref_stream(n)) < 400_000


def test_hatch_polygon_area_removal_and_refusals():
    d = new_doc()
    a, value = d.add_area(0, POLY)
    m = find(d, a.xref)
    ms.set_hatch(m, "cross")
    m = find(d, a.xref)
    assert ms.hatch_of(m)["color"] is None and m.measurement()[1] == pytest.approx(value)
    ms.set_hatch(m, None)
    assert ms.hatch_of(find(d, a.xref)) is None and not ours(find(d, a.xref))
    line = find(d, d.add_line(0, (0, 0), (50, 50)).xref)
    with pytest.raises(ValueError):
        ms.set_hatch(line, "cross")
    with pytest.raises(ValueError):
        ms.set_hatch(m, "tartan")


def test_takeoff_is_unchanged_by_the_new_markups():
    d = new_doc()
    d.set_scale(Scale("ft", 0.1))
    d.add_length(0, [(10, 500), (110, 500)])
    d.add_area(0, [(300, 300), (400, 300), (400, 400)])
    before = d.takeoff()
    for make, *_ in MAKE.values():
        make(d)
    assert d.takeoff() == before


def test_apply_style_on_shapes():
    d = new_doc()
    m = MAKE["arc"][0](d)
    assert apply_style(m, pattern="Dashed", end="Closed arrow")
    assert ours(find(d, m.xref))
    dim = MAKE["dimension"][0](d)
    assert apply_style(dim, start="Circle", end="Diamond")
    assert ours(find(d, dim.xref))


def test_text_formatting_and_set_text():
    d = new_doc()
    m = formatted(d)
    got = ms.text_format(m)
    assert (got["font"], got["bold"], got["italic"], got["size"], got["align"]) == ("times", True, True, 13, "center")
    assert got["border_width"] == 2 and got["fill"] == (1, 1, 0.8)
    d.flatten()
    text = d.doc[0].get_text()
    for ch in "é°Ø±½⅜⌀":
        assert ch in text, ch
    d.undo()
    x = d.markups()[0].xref
    ms.set_text(find(d, x), "Changed Ø")
    ms.format_text(find(d, x), font="courier", bold=False, italic=False, fill=(), border_color=())
    got = ms.text_format(find(d, x))
    assert (got["font"], got["fill"], got["border_width"]) == ("courier", None, 0)
    assert find(d, x).comment == "Changed Ø" and ours(find(d, x))
    apply_style(find(d, x), fontsize=20)
    assert ms.text_format(find(d, x))["size"] == 20 and ours(find(d, x))
    with pytest.raises(ValueError):
        ms.format_text(find(d, x), font="comic")
    with pytest.raises(ValueError):
        ms.set_text(find(d, x), "  ")


def test_callout_and_dimension_text():
    d = new_doc()
    a = d.add_callout(0, (100, 100, 220, 150), "call", (300, 300))
    ms.format_text(find(d, a.xref), bold=True, color=(0, 0, 0))
    assert ms.text_format(find(d, a.xref))["bold"]
    dim = MAKE["dimension"][0](d)
    ms.format_text(dim, size=18, color=(0, 0, 1), font="courier")
    ms.set_text(find(d, dim.xref), "3'-0\"")
    dim = find(d, dim.xref)
    assert ms.text_format(dim)["size"] == 18 and dim.comment == "3'-0\"" and ours(dim)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_dimension_text_stays_readable(rotation):
    """A label written left to right: its glyph baseline never runs right-to-left or downwards on screen."""
    for p1, p2 in [((100, 300), (300, 300)), ((300, 300), (100, 300)), ((200, 400), (200, 100)), ((300, 100), (100, 300))]:
        d = new_doc(rotation)
        d.add_dimension(0, p1, p2, "ABCDEFGH", fontsize=14)
        d.flatten()
        page = d.doc[0]
        line = next(l for b in page.get_text("dict")["blocks"] for l in b.get("lines", []))
        o = fitz.Point(0, 0) * page.rotation_matrix
        v = fitz.Point(line["dir"]) * page.rotation_matrix - o
        assert v.x > 0.01 or (abs(v.x) <= 0.01 and v.y < 0), (p1, p2, tuple(v))


def test_cloud_plus_parts_move_delete_and_edit():
    d = new_doc()
    cloud = MAKE["cloudplus"][0](d)
    parts = {m.subject: m for m in d.markups()}
    assert set(parts) == {"Cloud+", "Cloud+ text", "Cloud+ leader"}
    assert len({ms.group_id(m) for m in parts.values()}) == 1
    box, leader = parts["Cloud+ text"], parts["Cloud+ leader"]
    start, tip = leader.points()
    assert (box.rect + (-1, -1, 1, 1)).contains(fitz.Point(start))
    assert (cloud.rect + (-1, -1, 1, 1)).contains(fitz.Point(tip))
    # moving every member keeps the leader attached, whatever the order
    for order in (("Cloud+", "Cloud+ text", "Cloud+ leader"), ("Cloud+ leader", "Cloud+ text", "Cloud+")):
        was = {m.subject: m.points() for m in d.markups() if m.subject == "Cloud+ leader"}["Cloud+ leader"]
        for s in order:
            next(m for m in d.markups() if m.subject == s).move(10, 5)
        now = next(m for m in d.markups() if m.subject == "Cloud+ leader").points()
        for a, b in zip(was, now):
            assert b == pytest.approx((a[0] + 10, a[1] + 5), abs=0.5)
    # text, box and leader can each be edited
    ms.set_text(find(d, cloud.xref), "Edited")
    assert {m.comment for m in d.markups() if m.subject != "Cloud+ leader"} == {"Edited"}
    ms.set_callout(find(d, cloud.xref), rect=(30, 400, 150, 440), anchor=(100, 100))
    box = next(m for m in d.markups() if m.subject == "Cloud+ text")
    start, tip = next(m for m in d.markups() if m.subject == "Cloud+ leader").points()
    assert box.rect.y0 == pytest.approx(400, abs=1) and (box.rect + (-1, -1, 1, 1)).contains(fitz.Point(start))
    ms.format_text(find(d, cloud.xref), bold=True)
    assert ms.text_format(find(d, cloud.xref))["bold"]
    find(d, cloud.xref).set_colors(stroke=(0, 0, 1))
    assert coloured(d) and tuple(next(m for m in d.markups() if m.subject == "Cloud+ leader").annot.colors["stroke"]) == (0, 0, 1)
    for m in d.markups():
        d.delete(find(d, m.xref))
    assert ink(d).is_empty


def test_eraser_splits_and_deletes():
    d = new_doc(90, True)
    pen = d.add_freehand(0, [(50, 100), (250, 100)]).xref
    hl = d.add_highlighter(0, [(50, 200), (250, 200)]).xref
    dot = d.add_freehand(0, [(100, 300), (102, 300)]).xref
    n = len(d._undo)
    assert ms.erase(d, 0, [(150, 60), (150, 240)], 10) == 2
    assert len(d._undo) == n + 1
    strokes = find(d, pen).points()
    assert len(strokes) == 2
    assert strokes[0][-1][0] == pytest.approx(139, abs=0.2) and strokes[1][0][0] == pytest.approx(161, abs=0.2)
    assert len(find(d, hl).points()) == 2 and ours(find(d, hl))
    assert pix(d).pixel(150, 100) == (255, 255, 255)
    assert ms.erase(d, 0, [(101, 300)], 20) == 1 and dot not in [m.xref for m in d.markups()]
    assert ms.erase(d, 0, [(400, 400)], 5) == 0 and len(d._undo) == n + 2
    d.undo(), d.undo()
    assert len(find(d, pen).points()) == 1
    ms.set_locked(find(d, pen))
    assert ms.erase(d, 0, [(150, 100)], 10) == 0


def test_format_painter():
    d = new_doc()
    src = hatched(d, "diagonal")
    src.set_colors(stroke=(0, 0, 1))
    src.set_width(3)
    src = find(d, src.xref)
    poly = d.add_polygon(0, POLY).xref
    line = d.add_line(0, (10, 400), (200, 400)).xref
    text = d.add_text(0, (10, 450, 200, 500), "t").xref
    high = d.add_highlight(0, (10, 510, 200, 530)).xref
    n = len(d._undo)
    assert ms.paint_format(src, [find(d, x) for x in (poly, line, text, high)]) == 4
    assert len(d._undo) == n + 1
    assert ms.hatch_of(find(d, poly))["pattern"] == "diagonal" and find(d, poly).annot.border["width"] == 3
    assert tuple(find(d, line).annot.colors["stroke"]) == (0, 0, 1) and ms.hatch_of(find(d, line)) is None
    assert ms.text_format(find(d, text))["color"] == (0, 0, 1)
    assert tuple(find(d, high).annot.colors["stroke"]) == (0, 0, 1)
    t = formatted(d)
    other = d.add_text(0, (10, 550, 200, 590), "u").xref
    dim = MAKE["dimension"][0](d)
    ms.paint_format(t, [find(d, other), find(d, dim.xref)])
    got = ms.text_format(find(d, other))
    assert (got["font"], got["bold"], got["size"], got["fill"]) == ("times", True, 13, (1, 1, 0.8))
    assert ms.text_format(find(d, dim.xref))["font"] == "times"


@pytest.mark.parametrize("kind", ["highlight", "underline", "strikeout", "squiggly"])
def test_text_markups_can_be_copied(kind):
    d = new_doc(90, True, pages=2)
    a = getattr(d, f"add_{kind}")(0, (100, 100, 250, 120))
    data = json.loads(json.dumps(ms.copy_markup(find(d, a.xref))))
    m = ms.paste_markup(d, 1, data)
    assert m.kind.lower() == kind and differing(pix(d, 1), pix(d, 0)) < 40
    assert ms.duplicate(m, (0, 40)).kind == m.kind


@pytest.mark.parametrize("source,target", [(0, 0), (0, 90), (90, 0), (270, 180)])
def test_stamps_and_images_can_be_copied_across_documents(source, target, tmp_path):
    from openrevu.stamp_library import _add_annot
    img = tmp_path / "i.png"
    p = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 20))
    p.set_rect(p.irect, (0, 0, 200))
    p.set_rect(fitz.IRect(0, 0, 10, 10), (200, 0, 0))
    p.save(str(img))
    d = new_doc(source)
    d.add_stamp(0, (100, 100, 250, 145), "OK", date=False)
    d.add_image_stamp(0, (100, 200, 220, 260), str(img))
    art = fitz.open()
    art.new_page(width=100, height=50).draw_rect((5, 5, 60, 20), fill=(0, 0.6, 0))
    _add_annot(d.doc, d._page(0), d._ru(0, (100, 300, 220, 360)), art, 0.6).update()
    for m in d.markups():
        e = new_doc(target)
        before = pix(e)
        data = json.loads(json.dumps(ms.copy_markup(m)))
        pasted = ms.paste_markup(e, 0, data)
        assert pasted.kind == "Stamp" and pasted.subject == m.subject
        one = new_doc(source)
        ms.paste_markup(one, 0, data)
        a, b = pix(one), pix(e)
        clip = fitz.IRect(m.rect)
        diff = sum(abs(u - v) > 60 for y in range(clip.y0, clip.y1) for x in range(clip.x0, clip.x1)
                   for u, v in zip(a.pixel(x, y), b.pixel(x, y)))
        assert diff < clip.width * clip.height * 0.08, (m.subject, diff)
        assert differing(b, before) > 0
        pasted.set_opacity(0.5)
        pasted.move(5, 5)
        assert differing(pix(e), before) > 0


def test_measurements_paste_with_the_destination_scale():
    d = new_doc(pages=2)
    d.set_scale(Scale("ft", 0.1), page=0)
    d.set_scale(Scale("ft", 0.5), page=1)
    a, v = d.add_area(0, [(100, 100), (200, 100), (200, 200), (100, 200)])
    m = find(d, a.xref)
    ms.set_hatch(m, "dots")
    d.doc.xref_set_key(a.xref, "OR_ReviewID", "(abc)")
    m = ms.paste_markup(d, 1, json.loads(json.dumps(ms.copy_markup(find(d, a.xref)))))
    assert m.measurement()[1] == pytest.approx(v * 25) and ms.hatch_of(m)["pattern"] == "dots"
    assert d.doc.xref_get_key(m.xref, "OR_ReviewID")[0] == "null"
    assert any(c.info["content"] == "2500.00 ft²" for c in m._children())
    e = ms.duplicate(find(d, a.xref))
    assert e.measurement()[1] == pytest.approx(v)


def test_order():
    d = new_doc()
    red = d.add_rect(0, (100, 100, 200, 200), color=(1, 0, 0), fill=(1, 0, 0)).xref
    blue = d.add_rect(0, (100, 100, 200, 200), color=(0, 0, 1), fill=(0, 0, 1)).xref
    area = d.add_area(0, [(10, 10), (60, 10), (60, 60)])[0].xref
    ms.bring_to_front(d, [find(d, red)])
    assert pix(d).pixel(150, 150) == (255, 0, 0) and [m.xref for m in d.markups()] == [blue, area, red]
    ms.send_to_back(d, [find(d, area)])
    assert [m.xref for m in d.markups()] == [area, blue, red]
    assert find(d, area)._children()
    d.undo(), d.undo()
    assert pix(d).pixel(150, 150) == (0, 0, 255)


def test_lock():
    d = new_doc()
    m = MAKE["cloudplus"][0](d)
    x = m.xref
    ms.set_locked(m)
    n = len(d._undo)
    held, generation = find(d, x), d.generation
    for call in (lambda: held.set_colors(stroke=(0, 0, 1)), lambda: held.set_width(3), lambda: held.set_opacity(0.5),
                 lambda: held.set_comment("x"), lambda: held.move(1, 1), lambda: d.delete(held),
                 lambda: ms.set_text(held, "x")):
        with pytest.raises(ValueError, match="locked"):
            call()
        assert d.generation == generation and held.subject == "Cloud+"
    assert all(ms.is_locked(p) for p in d.markups())
    for call in (lambda m: m.move(1, 1), lambda m: m.resize(m.rect + (0, 0, 5, 5)), d.delete,
                 lambda m: m.set_colors(stroke=(0, 0, 1)), lambda m: m.set_width(3), lambda m: m.set_opacity(0.5),
                 lambda m: m.set_comment("x"), lambda m: m.set_subject("x"), lambda m: m.reshape(POLY),
                 lambda m: ms.set_hatch(m, "cross"), lambda m: ms.set_text(m, "x"),
                 lambda m: ms.format_text(m, bold=True), lambda m: apply_style(m, pattern="Dashed"),
                 lambda m: ms.set_callout(m, rect=(0, 0, 50, 50))):
        with pytest.raises(ValueError, match="locked"):
            call(find(d, x))
    assert len(d._undo) == n
    find(d, x).set_status("Accepted")
    ms.set_locked(find(d, x), False)
    find(d, x).move(1, 1)
    r = find(d, d.add_rect(0, (10, 10, 40, 40)).xref)
    ms.set_locked(r)
    with pytest.raises(ValueError):
        ms.paint_format(find(d, x), [r])


def test_duplicate_hatched_ellipse_area_is_offset():
    d = new_doc(90, True)
    a, value = d.add_ellipse_area(0, (100, 100, 220, 180))
    ms.set_hatch(find(d, a.xref), "cross")
    original = find(d, a.xref).rect
    copy = ms.duplicate(find(d, a.xref), offset=(150, 0))
    assert max(abs(p - q) for p, q in zip(copy.rect, original + (150, 0, 150, 0))) < 0.5
    assert copy.measurement()[1] == pytest.approx(value) and ms.hatch_of(copy)["pattern"] == "cross"


@pytest.mark.parametrize("formatted_box", [False, True])
def test_text_copy_keeps_size_and_opacity(formatted_box, tmp_path):
    d = new_doc()
    a = d.add_text(0, (100, 100, 300, 160), "Twenty point")
    apply_style(find(d, a.xref), fontsize=20)
    if formatted_box:
        ms.format_text(find(d, a.xref), bold=True)
    find(d, a.xref).set_opacity(0.5)
    copy = ms.duplicate(find(d, a.xref), offset=(0, 100))
    assert ms.text_format(copy)["size"] == 20 and copy.annot.opacity == pytest.approx(0.5)
    if formatted_box:
        chest = ToolChest(str(tmp_path / "c.json"))
        chest.add("t", find(d, a.xref))
        placed = chest.place(d, "t", 0, (100, 400))
        assert placed.opacity == pytest.approx(0.5)


def test_duplicated_pages_keep_independent_drawings():
    page_clip = pytest.importorskip("openrevu.page_clip")
    d = new_doc()
    for name in ("arc", "dimension", "cloudplus", "hatch", "textbox"):
        MAKE[name][0](d)
    original = pix(d, 0)
    page_clip.duplicate(d, [0])
    assert differing(pix(d, 1), original) == 0
    for m in d.markups(page_no=1):
        if m.subject in ("Arc", "Dimension", "Rectangle", "Text", "Cloud+"):
            next(x for x in d.markups(page_no=1) if x.xref == m.xref).set_width(4)
    ms.set_text(next(m for m in d.markups(page_no=1) if m.subject == "Cloud+"), "Only the copy")
    assert differing(pix(d, 0), original) == 0 and differing(pix(d, 1), original) > 0


def test_reshape_of_arc_and_grouped_leader():
    d = new_doc()
    a = MAKE["arc"][0](d)
    with pytest.raises(ValueError, match="three"):
        a.reshape(a.points() + [(10, 10)])
    MAKE["cloudplus"][0](d)
    leader = next(m for m in d.markups() if m.subject == "Cloud+ leader")
    start, tip = leader.points()
    leader.reshape([start, (100, 100)])
    new_tip = next(m for m in d.markups() if m.subject == "Cloud+ leader").points()[1]
    assert new_tip == pytest.approx((100, 100), abs=8) and new_tip != pytest.approx(tip, abs=1)


def test_order_refuses_to_lose_annotations():
    d = new_doc()
    a = d.add_rect(0, (10, 10, 40, 40))
    page = d.doc.page_xref(0)
    d.doc.xref_set_key(page, "Annots", f"[{a.xref} 0 R null]")
    with pytest.raises(ValueError, match="safely"):
        ms.bring_to_front(d, [find(d, a.xref)])
