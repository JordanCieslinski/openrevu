"""Bluebeam's &[Date], &[Time] and &[User] in a stamp file: filled in, in place, when the stamp is read."""
import getpass
from datetime import datetime
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from openrevu.quick import stamp_art, stamp_fields

from conftest import Hand
from test_stamp import choose, open_plan, page_picture, stamps, use

NOW = datetime(2026, 3, 7, 0, 5)
BOX = (100, 100, 300, 140)


def bluebeam(text="&[Date]", align="center", size=12, stream=None):
    """A stamp file as Bluebeam writes it: a text markup on a sheet, its look a short run of text operators."""
    pdf = fitz.open()
    page = pdf.new_page(width=612, height=792)
    annot = page.add_freetext_annot(BOX, text, fontsize=size, fontname="helv", text_color=(1, 0, 0))
    form = int(pdf.xref_get_key(annot.xref, "AP/N")[1].split()[0])
    pdf.xref_set_key(annot.xref, "DS", fitz.get_pdf_str(f"font: Helvetica {size}pt; text-align:{align}"))
    pdf.xref_set_key(form, "BBox", "[100 652 300 692]")
    pdf.xref_set_key(form, "Matrix", "[1 0 0 1 -100 -652]")
    pdf.xref_set_key(form, "Resources", "<</Font<</Helv<</Type/Font/Subtype/Type1/BaseFont/Helvetica"
                                        "/Encoding/WinAnsiEncoding>>>>>>")
    font = pdf.get_new_xref()
    pdf.update_object(font, "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>")
    pdf.xref_set_key(form, "Resources", f"<</Font<</Helv {font} 0 R>>>>")
    width = fitz.Font("helv").text_length(text, size)
    x = {"left": 104, "center": 200 - width / 2, "right": 296 - width}[align]
    pdf.update_stream(form, stream or b"q BT 1 0 0 rg /Helv %d Tf 1 0 0 1 %.4f 668 Tm (%s) Tj ET Q"
                      % (size, x, text.encode()))
    return pdf.tobytes()


def line(data):
    """(text, box, size) of the only line."""
    with fitz.open(stream=data, filetype="pdf") as pdf:
        pdf.bake()
        found, = [ln for b in pdf[0].get_text("dict")["blocks"] for ln in b.get("lines", [])]
        return "".join(s["text"] for s in found["spans"]), fitz.Rect(found["bbox"]), found["spans"][0]["size"]


def someone(name):
    return SimpleNamespace(author=name)


@pytest.mark.parametrize("now, time", ((NOW, "12:05 AM"), (datetime(2026, 3, 7, 12, 0), "12:00 PM"),
                                       (datetime(2026, 3, 7, 21, 9), "9:09 PM")))
def test_the_date_the_time_and_the_name(now, time):
    data = stamp_fields.fill(bluebeam("&[Date] &[Time] By &[User]"), someone("Ann (Lee)"), now)
    assert line(data)[0] == f"3/7/2026 {time} By Ann (Lee)"


@pytest.mark.parametrize("align", ("left", "center", "right"))
def test_the_line_keeps_its_place(align):
    before, after = line(bluebeam(align=align))[1], line(stamp_fields.fill(bluebeam(align=align), None, NOW))[1]
    edge = {"left": lambda r: r.x0, "center": lambda r: (r.x0 + r.x1) / 2, "right": lambda r: r.x1}[align]
    assert edge(after) == pytest.approx(edge(before), abs=.5) and after.y0 == pytest.approx(before.y0, abs=.1)
    assert after.width > before.width


@pytest.mark.parametrize("align", ("left", "center", "right"))
def test_a_long_name_is_made_smaller_not_cut(align):
    text, box, size = line(stamp_fields.fill(bluebeam("&[User]", align, 20), someone("A name that goes on " * 3), NOW))
    assert text.strip() == ("A name that goes on " * 3).strip()
    assert box.x0 >= 100 and box.x1 <= 300 and size < 20


def test_other_text_and_files_are_not_touched():
    for data in (bluebeam("VOID"), bluebeam("&[Other]"), b"not a PDF"):
        assert stamp_fields.fill(data, None, NOW) is data


def test_whose_name(monkeypatch):
    login = getpass.getuser()
    assert stamp_fields.person(someone("Ann")) == "Ann"
    assert stamp_fields.person() == stamp_fields.person(someone(login)) != ""


def test_placed_with_todays_date_and_the_file_unchanged(backend, tmp_path):
    root = tmp_path / "stamps"
    root.mkdir()
    file = root / "Date.pdf"
    file.write_bytes(data := bluebeam(size=20))
    open_plan(backend, tmp_path)
    use(backend, root)
    choose(backend, "Date")
    Hand(backend).click((300, 250))
    placed, = stamps(backend)
    now = datetime.now()
    text = f"{now.month}/{now.day}/{now.year}"
    assert placed.rect.width == pytest.approx(fitz.Font("helv").text_length(text, 20), abs=5)
    red = page_picture(backend.document, 0, 1)[int(placed.rect.y0):int(placed.rect.y1),
                                               int(placed.rect.x0):int(placed.rect.x1)]
    assert (red[..., 1] < 128).any()
    with stamp_art.load_art(str(file)) as made:
        assert made[0].get_text().strip() == text
    assert file.read_bytes() == data
