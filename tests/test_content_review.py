"""Harder cases for erase, layers and page editing: what is removed is gone from the saved file."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")

from openrevu import contentstream as cs, erase, layers, pagecontent as pc, printing  # noqa: E402
from openrevu.core import Document  # noqa: E402
from openrevu.pdfobject import Ref  # noqa: E402

SECRET = "SECRET"


def open_saved(pdf, tmp_path, name="a.pdf"):
    path = str(tmp_path / name)
    pdf.save(path)
    return Document(path)


def leftovers(d, tmp_path, *needles):
    """Which of the byte strings are anywhere in the saved file."""
    path = str(tmp_path / "saved.pdf")
    d.save(path)
    found = set()
    with fitz.open(path) as pdf:
        for x in range(1, pdf.xref_length()):
            blob = pdf.xref_object(x).encode("utf-8", "replace") + ((pdf.xref_stream(x) or b"") if pdf.xref_is_stream(x) else b"")
            found |= {n for n in needles if n.lower() in blob.lower()}
    return found


def secret_needles():
    return SECRET.encode(), SECRET.encode().hex().encode(), b"123.25 456.5"


def secret_page(form, oc=False):
    def fill(p, group=0):
        p.insert_text((100, 150), SECRET, fontsize=12, oc=group)
        p.draw_line((123.25, 400 - 456.5 + 100), (200, 100), oc=group)
        p.insert_text((20, 350), "kept")

    pdf = fitz.open()
    page = pdf.new_page(width=400, height=400)
    group = pdf.add_ocg("B", on=False) if oc else 0
    if form:
        source = fitz.open()
        fill(source.new_page(width=400, height=400))
        page.show_pdf_page(page.rect, source, 0, oc=group)
    else:
        fill(page, group)
    return pdf


def marked_line(p, oc=0):
    """A line whose coordinates can be looked for in the file."""
    shape = p.new_shape()
    shape.draw_line((123.25, p.rect.height - 456.5), (223.25, p.rect.height - 456.5))
    shape.finish(oc=oc)
    shape.commit()


@pytest.mark.parametrize("form", [False, True])
def test_erased_text_and_lines_are_gone_from_the_file(tmp_path, form):
    pdf = fitz.open()
    page = pdf.new_page(width=400, height=600)
    if form:
        source = fitz.open()
        p = source.new_page(width=400, height=600)
        p.insert_text((100, 150), SECRET)
        marked_line(p)
        page.show_pdf_page(page.rect, source, 0)
    else:
        page.insert_text((100, 150), SECRET)
        marked_line(page)
    d = open_saved(pdf, tmp_path)
    assert leftovers(d, tmp_path, *secret_needles())
    erase.erase(d, 0, [(50, 100), (300, 200)])
    assert leftovers(d, tmp_path, *secret_needles()) == set()


@pytest.mark.parametrize("form", [False, True])
def test_flattened_hidden_content_is_gone_from_the_file(tmp_path, form):
    pdf = fitz.open()
    page = pdf.new_page(width=400, height=600)
    group = pdf.add_ocg("B", on=False)
    if form:
        source = fitz.open()
        p = source.new_page(width=400, height=600)
        p.insert_text((100, 150), SECRET)
        marked_line(p)
        page.show_pdf_page(page.rect, source, 0, oc=group)
    else:
        page.insert_text((100, 150), SECRET, oc=group)
        marked_line(page, group)
    d = open_saved(pdf, tmp_path)
    layers.flatten(d)
    assert leftovers(d, tmp_path, *secret_needles()) == set()


@pytest.mark.parametrize("form", [False, True])
@pytest.mark.parametrize("how", ["delete", "replace"])
def test_old_pictures_are_gone_from_the_file(tmp_path, form, how):
    pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 37, 1), 0)
    for x in range(37):
        pix.set_pixel(x, 0, (65 + x % 26,))
    raw = bytes(pix.samples)
    pdf = fitz.open()
    page = pdf.new_page(width=200, height=200)
    if form:
        source = fitz.open()
        source.new_page(width=200, height=200).insert_image(fitz.Rect(20, 20, 120, 40), pixmap=pix)
        page.show_pdf_page(page.rect, source, 0)
    else:
        page.insert_image(fitz.Rect(20, 20, 120, 40), pixmap=pix)
    d = open_saved(pdf, tmp_path)
    assert leftovers(d, tmp_path, raw)
    if how == "delete":
        pc.change_picture(d, 0, 0, delete=True)
    else:
        other = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 9, 9), 0)
        other.set_rect(other.irect, (0, 255, 0))
        pc.change_picture(d, 0, 0, image=other.tobytes("png"))
    assert leftovers(d, tmp_path, raw) == set()


@pytest.mark.parametrize("kind", ["gray", "decode", "mask"])
def test_one_bit_scans(tmp_path, kind):
    """A scan with ink on the left of every pair of bytes."""
    pdf = fitz.open()
    pdf.new_page(width=160, height=160)
    bits = bytes([0x00, 0xFF] * 10) * 160                       # 160 x 160, one bit a pixel
    if kind == "decode":
        bits = bytes(255 - b for b in bits)
    extra = {"gray": "/ColorSpace/DeviceGray", "decode": "/ColorSpace/DeviceGray/Decode[1 0]",
             "mask": "/ImageMask true"}[kind]
    image = cs.new_stream(pdf, bits, f"<</Type/XObject/Subtype/Image/Width 160/Height 160/BitsPerComponent 1{extra}>>")
    pdf.xref_set_key(pdf.page_xref(0), "Resources", f"<</XObject<</S {image} 0 R>>>>")
    content = cs.new_stream(pdf, b"q 0 g 160 0 0 160 0 0 cm /S Do Q")
    cs.set_contents(pdf, pdf.page_xref(0), [content])
    pdf.fullcopy_page(0)
    d = open_saved(pdf, tmp_path)

    def shot(pno):
        path = str(tmp_path / "s.pdf")
        d.doc.save(path)
        with fitz.open(path) as fresh:
            return fresh[pno].get_pixmap(colorspace=fitz.csGRAY)

    before, other = shot(0), shot(1).samples
    assert before.pixel(2, 20) == (0,) and before.pixel(12, 20) == (255,)
    erase.erase(d, 0, [(40, 40), (120, 120)])
    after = shot(0)
    assert {after.pixel(x, y)[0] for x in range(41, 119) for y in range(41, 119)} == {255}
    assert all(after.pixel(x, y) == before.pixel(x, y) for x in range(160) for y in range(160)
               if not (38 <= x <= 122 and 38 <= y <= 122))
    assert shot(1).samples == other


def test_erase_takes_what_is_on_hidden_layers_too_and_leaves_them_hidden(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=300, height=300)
    group = pdf.add_ocg("H", on=False)
    page.insert_text((100, 100), SECRET, oc=group)
    page.insert_text((100, 120), "shown")
    d = open_saved(pdf, tmp_path)
    before = layers.rows(d)
    erase.erase(d, 0, [(50, 80), (250, 140)])
    assert layers.rows(d) == before and leftovers(d, tmp_path, SECRET.encode(), SECRET.encode().hex().encode()) == set()
    assert d.doc[0].get_text().strip() == ""


def test_tight_lines_keep_their_neighbours(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=300, height=300)
    for i, text in enumerate(("first line gjpq", "second line gjpq", "third line bdfh")):
        page.insert_text((40, 100 + 12 * i), text, fontsize=12)
    d = open_saved(pdf, tmp_path)
    line = next(x for x in pc.lines(d, 0) if x.text.startswith("second"))
    pc.replace_text(d, 0, line, "changed")
    assert [x.text for x in pc.lines(d, 0)] == ["first line gjpq", "third line bdfh", "changed"] or sorted(
        x.text for x in pc.lines(d, 0)) == ["changed", "first line gjpq", "third line bdfh"]
    erase.erase(d, 0, [(20, 104), (280, 112)])                  # through the middle of the second line's place
    assert sorted(x.text for x in pc.lines(d, 0)) == ["first line gjpq", "third line bdfh"]


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_page_whose_box_does_not_start_at_zero(tmp_path, rotation):
    pdf = fitz.open()
    page = pdf.new_page(width=300, height=300)
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 4, 4), 0)
    pix.set_rect(pix.irect, (0, 0, 255))
    pdf.xref_set_key(page.xref, "MediaBox", "[100 200 400 500]")
    page = pdf.reload_page(page)
    page.draw_line((20, 150), (280, 150), width=3)
    page.insert_image(fitz.Rect(20, 20, 60, 60), pixmap=pix)
    page.set_rotation(rotation)
    d = open_saved(pdf, tmp_path)

    def shot():
        path = str(tmp_path / "s.pdf")
        d.doc.save(path)
        with fitz.open(path) as fresh:
            return fresh[0].get_pixmap()

    turn = d.doc[0].rotation_matrix
    at = lambda x, y: shot().pixel(*(int(v) for v in fitz.Point(x, y) * turn))
    assert at(150, 150) == (0, 0, 0) and at(40, 40) == (0, 0, 255)
    erase.erase(d, 0, [fitz.Point(100, 130) * turn, fitz.Point(200, 170) * turn])
    assert at(150, 150) == (255, 255, 255) and at(60, 150) == (0, 0, 0) and at(250, 150) == (0, 0, 0)
    pc.change_picture(d, 0, 0, rect=(fitz.Rect(200, 200, 240, 240) * turn).normalize())
    assert at(220, 220) == (0, 0, 255) and at(40, 40) == (255, 255, 255)


def test_deleting_a_layer_shows_its_content_and_leaves_other_memberships(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=200, height=200)
    a, b, c = pdf.add_ocg("A"), pdf.add_ocg("B", on=False), pdf.add_ocg("C")
    page.draw_rect((50, 50, 100, 100), fill=(0, 0, 0), oc=b)
    other, shared, listed = (pdf.get_new_xref() for _ in range(3))
    pdf.update_object(other, f"<</Type/OCMD/VE[/Not {c} 0 R]/OCGs {c} 0 R>>")
    pdf.update_object(listed, f"[{a} 0 R {b} 0 R]")
    pdf.update_object(shared, f"<</Type/OCMD/OCGs {listed} 0 R/VE[/And {a} 0 R {b} 0 R]>>")
    pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties/D/Order", f"[[(Gr\\374n \\(1\\)) {a} 0 R] {b} 0 R {c} 0 R]")
    cs.own_resources(pdf, page.xref, Properties={"M1": Ref(other), "M2": Ref(shared)})     # something uses them
    d = open_saved(pdf, tmp_path)
    assert d.doc[0].get_pixmap().pixel(75, 75) == (255, 255, 255)
    number = {r["name"]: r["xref"] for r in layers.rows(d)}
    assert [r["name"] for r in layers.rows(d)][0] == "Grün (1)"
    layers.rename(d, number["A"], "A2")
    layers.move(d, (0,), 1)
    assert "Grün (1)" in [r["name"] for r in layers.rows(d)]
    number = {r["name"]: r["xref"] for r in layers.rows(d)}
    layers.delete(d, number["B"])
    path = str(tmp_path / "gone.pdf")
    d.save(path)
    with fitz.open(path) as fresh:
        assert fresh[0].get_pixmap().pixel(75, 75) == (0, 0, 0)
        members = [fresh.xref_object(x, compressed=True) for x in range(1, fresh.xref_length())
                   if fresh.xref_get_key(x, "Type")[1] == "/OCMD"]
    kept = [m for m in members if "/Not" in m]
    assert len(kept) <= 1 and all("/VE" not in m for m in members if "/And" in m)
    xref = next((x for x in range(1, d.doc.xref_length()) if "/Not" in d.doc.xref_object(x, compressed=True)), None)
    assert xref and "/VE" in d.doc.xref_object(xref, compressed=True)


def test_printing_still_shows_hidden_markups_in_bands(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=300, height=200)
    a = pdf.add_ocg("A")
    page.draw_rect((20, 20, 80, 80), fill=(0, 0, 0), oc=a)
    page.set_rotation(90)
    d = open_saved(pdf, tmp_path)
    d.add_rect(0, (100, 200, 160, 260), color=(1, 0, 0), fill=(1, 0, 0))
    clip = fitz.Rect(0, 100, 200, 300)
    want = printing.render(d, 0, 1, clip)
    layers.set_print(d, a, False)
    got = printing.render(d, 0, 1, clip)
    assert (got.irect, got.pixel(150 - got.x, 130 - got.y)) == (want.irect, want.pixel(150 - want.x, 130 - want.y))


@pytest.mark.parametrize("form", [False, True])
def test_a_deleted_line_of_text_is_gone_from_the_file(tmp_path, form):
    d = open_saved(secret_page(form), tmp_path)
    needles = (SECRET.encode(), SECRET.encode().hex().encode())
    assert leftovers(d, tmp_path, *needles)
    pc.replace_text(d, 0, next(x for x in pc.lines(d, 0) if x.text == SECRET), "")
    assert leftovers(d, tmp_path, *needles) == set()
