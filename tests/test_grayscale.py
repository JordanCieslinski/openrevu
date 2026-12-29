import pymupdf as fitz
import pytest

from openrevu.cli import main
from openrevu.core import Document, Scale

RED, BLUE = (1, 0, 0), (0, 0, 1)


def pixels(page, annots=True):
    return page.get_pixmap(annots=annots, colorspace=fitz.csRGB, alpha=False).samples


def chroma(page, annots=True):
    s = pixels(page, annots)
    return max(max(s[i:i + 3]) - min(s[i:i + 3]) for i in range(0, len(s), 3))


def ink(page):
    s = pixels(page)
    return sum(1 for i in range(0, len(s), 3) if min(s[i:i + 3]) < 250)


def gray(page):
    return chroma(page) <= 2


def image(color, alpha=False):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20), alpha)
    pix.set_rect(pix.irect, color + ((128,) if alpha else ()))
    return pix


def obj(doc, source, stream=None):
    x = doc.get_new_xref()
    doc.update_object(x, source)
    if stream is not None:
        doc.update_stream(x, stream)
    return x


def set_page(doc, pno, content, resources):
    doc.xref_set_key(doc.page_xref(pno), "Contents", f"{obj(doc, '<<>>', content)} 0 R")
    doc.xref_set_key(doc.page_xref(pno), "Resources", resources)


@pytest.fixture
def pdf(tmp_path):
    d = fitz.open()
    for i in range(3):
        p = d.new_page(width=200, height=200)
        p.draw_rect(fitz.Rect(10, 10, 90, 90), color=RED, fill=BLUE)
        p.insert_text((10, 150), f"page {i + 1}", color=RED)
        p.insert_image(fitz.Rect(100, 10, 140, 50), pixmap=image((220, 30, 30)))
        p.insert_image(fitz.Rect(150, 10, 190, 50), stream=image((30, 200, 30), True).tobytes("png"))
    path = str(tmp_path / "colour.pdf")
    d.save(path)
    return path


def marked(pdf):
    d = Document(pdf)
    d.add_rect(0, fitz.Rect(100, 100, 160, 140), color=RED, fill=(0, 1, 0))
    d.add_text(0, fitz.Rect(20, 160, 140, 190), "red note", color=RED)
    d.set_scale(Scale("ft", 0.1))
    d.add_length(0, [(10, 120), (90, 120)])
    return d


def test_pages_become_gray_and_stay_vector(pdf, tmp_path):
    d = Document(pdf)
    text = [d.page_text(i) for i in range(3)]
    drawings = [len(d.doc[i].get_drawings()) for i in range(3)]
    images = len(d.doc[0].get_images())
    assert d.grayscale() == 3
    assert all(gray(d.doc[i]) for i in range(3))
    assert [d.page_text(i) for i in range(3)] == text
    assert [len(d.doc[i].get_drawings()) for i in range(3)] == drawings
    assert len(d.doc[0].get_images()) == images and len(d.doc) == 3
    d.save(str(tmp_path / "g.pdf"))
    again = Document(str(tmp_path / "g.pdf"))
    assert all(gray(again.doc[i]) for i in range(3)) and [again.page_text(i) for i in range(3)] == text


def test_one_undo_step_restores_colour(pdf):
    d = marked(pdf)
    before = pixels(d.doc[0])
    d.grayscale()
    assert d.undo() and pixels(d.doc[0]) == before


def test_page_range(pdf):
    d = Document(pdf)
    other = pixels(d.doc[0]), pixels(d.doc[2])
    assert d.grayscale([1, 1]) == 1
    assert gray(d.doc[1]) and (pixels(d.doc[0]), pixels(d.doc[2])) == other


def test_bad_page_leaves_document_unmodified(pdf):
    d = Document(pdf)
    before = pixels(d.doc[0])
    for bad in ([0, 7], [-1]):
        with pytest.raises(IndexError):
            d.grayscale(bad)
    assert not d.modified and not d.undo() and pixels(d.doc[0]) == before and len(d.doc) == 3


def test_markups_included(pdf, tmp_path):
    d = marked(pdf)
    takeoff = d.takeoff()
    d.grayscale()
    assert gray(d.doc[0]) and d.takeoff() == takeoff and len(d.markups()) == 3
    for m in d.markups():
        m.set_comment("edited")          # regenerates the appearance from the colour keys
        m.annot.update()
    assert gray(d.doc[0])
    d.save(str(tmp_path / "g.pdf"))
    again = Document(str(tmp_path / "g.pdf"))
    assert gray(again.doc[0]) and again.takeoff() == takeoff


def test_markups_kept_in_colour(pdf):
    d = marked(pdf)
    takeoff = d.takeoff()

    def looks(doc):
        out = []
        for a in doc.doc[0].annots():
            stream = doc.doc.xref_get_key(a.xref, "AP/N")[1].split()[0]
            out.append((doc.doc.xref_stream(int(stream)), a.colors, doc.doc.xref_get_key(a.xref, "DA")))
        return out
    before = looks(d)
    d.grayscale(include_markups=False)
    assert looks(d) == before and d.takeoff() == takeoff
    assert chroma(d.doc[0]) > 100 and gray_without_annots(d.doc[0])


def gray_without_annots(page):
    return chroma(page, annots=False) <= 2


def test_form_shared_between_pages(tmp_path):
    src = fitz.open()
    s = src.new_page(width=100, height=100)
    s.draw_rect(fitz.Rect(10, 10, 90, 90), color=RED, fill=(0, 1, 0))
    s.insert_image(fitz.Rect(20, 20, 50, 50), pixmap=image((0, 0, 255)))
    d = Document()
    for _ in range(2):
        d.doc.new_page(width=200, height=200).show_pdf_page(fitz.Rect(0, 0, 100, 100), src, 0)
    second = pixels(d.doc[1])
    d.grayscale([0])
    assert gray(d.doc[0]) and pixels(d.doc[1]) == second


def test_shared_shading_type3_and_shading_pattern():
    d = Document()
    for _ in range(2):
        d.doc.new_page(width=200, height=200)
    shading = ("<</ShadingType 2/ColorSpace/DeviceRGB/Coords[0 0 200 0]/Function<</FunctionType 2/Domain[0 1]"
               "/C0[1 0 0]/C1[0 0 1]/N 1>>>>")
    sh = obj(d.doc, shading)
    pattern = obj(d.doc, f"<</PatternType 2/Shading {sh} 0 R>>")
    glyph = obj(d.doc, "<<>>", b"750 0 d0 1 0 0 rg 0 0 750 750 re f")
    font = obj(d.doc, f"<</Type/Font/Subtype/Type3/FontBBox[0 0 750 750]/FontMatrix[0.001 0 0 0.001 0 0]/CharProcs<</a "
                      f"{glyph} 0 R>>/Encoding<</Differences[97/a]>>/FirstChar 97/LastChar 97/Widths[750]/Resources<<>>>>")
    for i in range(2):
        set_page(d.doc, i, b"/S sh /Pattern cs /P scn 0 0 80 80 re f BT /F 60 Tf 100 100 Td (a) Tj ET",
                 f"<</Shading<</S {sh} 0 R>>/Pattern<</P {pattern} 0 R>>/Font<</F {font} 0 R>>>>")
    second = pixels(d.doc[1])
    d.grayscale([0])
    assert gray(d.doc[0]) and ink(d.doc[0]) > 30000 and pixels(d.doc[1]) == second


def test_hatch_pattern_is_not_filled_solid(tmp_path):
    d = Document()
    d.doc.new_page(width=200, height=200)
    hatch = obj(d.doc, "<</PatternType 1/PaintType 1/TilingType 1/BBox[0 0 10 10]/XStep 10/YStep 10/Resources<<>>>>",
                b"1 0 0 rg 0 0 5 5 re f")
    set_page(d.doc, 0, b"/Pattern cs /P0 scn 0 0 100 100 re f", f"<</Pattern<</P0 {hatch} 0 R>>>>")
    before = ink(d.doc[0])
    d.add_rect(0, fitz.Rect(120, 20, 180, 80), color=RED)
    marked_ink = ink(d.doc[0])
    d.grayscale(include_markups=False)
    assert ink(d.doc[0]) == marked_ink and chroma(d.doc[0]) > 100 and gray_without_annots(d.doc[0])
    d.undo()
    d.grayscale()
    assert gray(d.doc[0]) and ink(d.doc[0]) == marked_ink and before == 2500
    d.save(str(tmp_path / "h.pdf"))
    assert gray(fitz.open(str(tmp_path / "h.pdf"))[0])


def test_rotated_page_layers_and_already_gray():
    d = Document()
    p = d.doc.new_page(width=200, height=300)
    layer = d.doc.add_ocg("Walls")
    p.draw_rect(fitz.Rect(10, 10, 90, 90), fill=RED, oc=layer)
    p.set_rotation(90)
    g = d.doc.new_page(width=200, height=200)
    g.draw_rect(fitz.Rect(10, 10, 90, 90), fill=(0.5, 0.5, 0.5))
    size, before, count = d.doc[0].rect, pixels(d.doc[1]), ink(d.doc[0])
    d.grayscale()
    assert gray(d.doc[0]) and d.doc[0].rect == size and ink(d.doc[0]) == count and pixels(d.doc[1]) == before
    assert len(d.doc.get_ocgs()) == 1
    d.set_layer(d.layers()[0]["number"], False)
    assert ink(d.doc[0]) == 0


@pytest.mark.parametrize("kind", [fitz.PDF_WIDGET_TYPE_TEXT, fitz.PDF_WIDGET_TYPE_CHECKBOX])
def test_form_fields_become_gray(kind):
    d = Document()
    p = d.doc.new_page(width=200, height=200)
    w = fitz.Widget()
    w.field_type, w.field_name, w.rect = kind, "f", fitz.Rect(20, 20, 80, 60)
    w.field_value = True if kind == fitz.PDF_WIDGET_TYPE_CHECKBOX else "value"
    w.text_color, w.fill_color, w.border_color = RED, (0, 1, 1), RED
    p.add_widget(w)
    d.grayscale(include_markups=False)          # form fields are not markups
    assert gray(d.doc[0])
    page = d.doc[0]
    w = next(page.widgets())
    w.update()
    assert gray(d.doc[0])


def test_encrypted(pdf, tmp_path):
    enc = str(tmp_path / "enc.pdf")
    Document(pdf).save_encrypted(enc, "pw1")
    d = Document(enc, "pw1")
    d.grayscale([0])
    d.save()
    assert fitz.open(enc).needs_pass
    again = Document(enc, "pw1")
    assert gray(again.doc[0]) and not gray(again.doc[1])
    d.undo()
    assert not gray(d.doc[0])


def test_cli(pdf, tmp_path, capsys):
    out = str(tmp_path / "out.pdf")
    assert main(["grayscale", pdf, out, "--pages", "1-2"]) == 0 and "2 page(s)" in capsys.readouterr().out
    d = fitz.open(out)
    assert gray(d[0]) and gray(d[1]) and not gray(d[2])
    marks = marked(pdf)
    src = str(tmp_path / "marked.pdf")
    marks.save(src)
    out = str(tmp_path / "out2.pdf")          # Windows: the first output is still open above
    assert main(["grayscale", src, out, "--keep-markup-colour"]) == 0
    d = fitz.open(out)
    assert not gray(d[0]) and gray_without_annots(d[0])
    assert main(["grayscale", pdf, out, "--pages", "9"]) == 1


def test_gui_flatten_warns_and_grayscale_runs(pdf, monkeypatch):
    from PyQt5 import QtWidgets as W
    from openrevu.gui import Main
    win = Main()
    win.open(pdf)
    d = win.doc
    d.add_length(0, [(10, 120), (90, 120)])
    from openrevu import page_tools_ui
    asked = []
    monkeypatch.setattr(page_tools_ui.FlattenDialog, "exec_",
                        lambda self: asked.append((self.windowTitle(), self.warning.text())) or W.QDialog.Rejected)
    win.flatten()
    assert asked[0][0] == "Flatten" and "1 measurement markup(s)" in asked[0][1]
    monkeypatch.setattr(win, "_grayscale_options", lambda: ([0], True))
    win.grayscale()
    assert gray(d.doc[0]) and not gray(d.doc[1]) and W.QApplication.overrideCursor() is None
    assert "1 page(s)" in win.statusBar().currentMessage()
    d.modified = False
    win.close()


def test_shared_form_with_string_entries(tmp_path):
    d = Document()
    for _ in range(2):
        d.doc.new_page(width=200, height=200)
    form = obj(d.doc, "<</Type/XObject/Subtype/Form/BBox[0 0 200 200]/LastModified(D:20240101000000Z)/PieceInfo"
                      "<</App<</LastModified(D:20240101000000Z)/Private(a \\(b\\))>>>>/Resources<<>>>>",
               b"1 0 0 rg 0 0 100 100 re f")
    d.doc.update_stream(form, b"1 0 0 rg 0 0 100 100 re f " * 20)           # compressed, with a /Filter
    for i in range(2):
        set_page(d.doc, i, b"/F Do", f"<</XObject<</F {form} 0 R>>>>")
    second = pixels(d.doc[1])
    d.grayscale([0])
    d.save(str(tmp_path / "s.pdf"))
    again = fitz.open(str(tmp_path / "s.pdf"))
    assert gray(again[0]) and ink(again[0]) == 10000 and pixels(again[1]) == second
    copy = again[0].get_xobjects()[0][0]
    assert again.xref_get_key(copy, "LastModified") == ("string", "D:20240101000000Z")
    assert again.xref_get_key(copy, "PieceInfo/App/Private") == ("string", "a (b)")


def test_parent_field_appearance_is_not_edited():
    d = Document()
    for _ in range(2):
        d.doc.new_page(width=200, height=200)
    doc = d.doc
    field = obj(doc, "<</FT/Tx/T(f)/DA(1 0 0 rg /Helv 12 Tf)/V(x)>>")
    kids = [obj(doc, f"<</Type/Annot/Subtype/Widget/Rect[20 20 80 40]/Parent {field} 0 R>>") for _ in range(2)]
    for i, kid in enumerate(kids):
        doc.xref_set_key(doc.page_xref(i), "Annots", f"[{kid} 0 R]")
    doc.xref_set_key(field, "Kids", f"[{kids[0]} 0 R {kids[1]} 0 R]")
    d.grayscale([0])
    assert doc.xref_get_key(field, "DA")[1] == "1 0 0 rg /Helv 12 Tf"
    assert doc.xref_get_key(kids[1], "DA")[0] == "null"
    da = doc.xref_get_key(kids[0], "DA")[1].split()
    assert da[0] == da[1] == da[2] != "1" and da[3] == "rg"


def test_hatch_overlay_on_rotated_offset_page():
    d = Document()
    d.doc.new_page(width=200, height=300)
    doc, xref = d.doc, d.doc.page_xref(0)
    doc.xref_set_key(xref, "MediaBox", "[100 50 300 350]")
    hatch = obj(doc, "<</PatternType 1/PaintType 1/TilingType 1/BBox[0 0 10 10]/XStep 10/YStep 10/Resources<<>>>>",
                b"1 0 0 rg 0 0 5 5 re f")
    states = obj(doc, "<</G0<</ca 0.5>>>>")
    set_page(doc, 0, b"2 0 0 2 0 0 cm /G0 gs /Pattern cs /P0 scn 50 25 100 150 re f",     # leaves the matrix changed
             f"<</Pattern<</P0 {hatch} 0 R>>/ExtGState {states} 0 R>>")
    doc[0].set_rotation(90)
    before, size = ink(doc[0]), doc[0].rect
    d.grayscale()
    assert gray(d.doc[0]) and ink(d.doc[0]) == before > 0 and d.doc[0].rect == size


def test_hatched_markup_is_refused(pdf):
    d = Document(pdf)
    d.add_rect(0, fitz.Rect(100, 100, 160, 140), color=RED)
    hatch = obj(d.doc, "<</PatternType 1/PaintType 1/TilingType 1/BBox[0 0 10 10]/XStep 10/YStep 10/Resources<<>>>>",
                b"0 0 5 5 re f")
    ap = int(d.doc.xref_get_key(d.markups()[0].xref, "AP/N")[1].split()[0])
    d.doc.xref_set_key(ap, "Resources", f"<</Pattern<</P0 {hatch} 0 R>>>>")
    d.clear_history()
    before, pages = pixels(d.doc[1]), len(d.doc)
    with pytest.raises(ValueError, match="markup with a hatch.*keep markups in colour"):
        d.grayscale()
    assert not d.undo() and len(d.doc) == pages and pixels(d.doc[1]) == before and not gray(d.doc[0])
    assert d.grayscale(include_markups=False) == 3


def test_grayscale_dialog(pdf, monkeypatch):
    from PyQt5 import QtWidgets as W
    from openrevu.gui import Main
    win = Main()
    win.open(pdf)
    seen = {}

    def accept(dlg, pages=None):
        line = dlg.findChild(W.QLineEdit)
        seen.update(pages=line.text(), markups=dlg.findChild(W.QCheckBox).isChecked())
        if pages is not None:
            line.setText(pages)
        return W.QDialog.Accepted
    monkeypatch.setattr(W.QDialog, "exec_", accept)
    assert win._grayscale_options() == ([0, 1, 2], True) and seen == {"pages": "1-3", "markups": True}
    monkeypatch.setattr(W.QDialog, "exec_", lambda dlg: accept(dlg, "9"))
    warned = []
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *a: warned.append(a[2]))
    assert win._grayscale_options() is None and "outside 1-3" in warned[0]
    monkeypatch.setattr(W.QDialog, "exec_", lambda dlg: W.QDialog.Rejected)
    assert win._grayscale_options() is None
    win.close()
