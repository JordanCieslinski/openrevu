"""Layers: the tree, what is on a layer, flattening, printing, and the panel."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")

from openrevu import contentstream as cs, layers, markup_shapes as ms, printing  # noqa: E402
from openrevu.core import Document  # noqa: E402


def nested(tmp_path, rotation=0, crop=False):
    """A page with plain content, content on layers A and B, a form on B, a markup on B and a nested tree."""
    pdf = fitz.open()
    page = pdf.new_page(width=400, height=400)
    a, b, c = pdf.add_ocg("A"), pdf.add_ocg("B", on=False), pdf.add_ocg("C")
    page.draw_rect((20, 20, 60, 60), color=(0, 0, 0), fill=(0, 0, 0))
    page.draw_rect((100, 20, 140, 60), color=(1, 0, 0), fill=(1, 0, 0), oc=a)
    page.draw_rect((180, 20, 220, 60), color=(0, 1, 0), fill=(0, 1, 0), oc=b)
    page.insert_text((20, 100), "SHOWN", oc=a)
    page.insert_text((20, 140), "SECRET", oc=b)
    page.insert_text((20, 180), "ALWAYS")
    annot = page.add_rect_annot((260, 20, 300, 60))
    annot.set_oc(b)
    cat = pdf.pdf_catalog()
    pdf.xref_set_key(cat, "OCProperties/D/Order", f"[[(Group) {a} 0 R [{c} 0 R]] {b} 0 R]")
    if crop:
        page.set_cropbox(fitz.Rect(10, 10, 390, 390))
    page.set_rotation(rotation)
    path = str(tmp_path / "layers.pdf")
    pdf.save(path)
    return Document(path), a, b, c


def shown(d, tmp_path, name="s.pdf"):
    path = str(tmp_path / name)
    d.save(path)
    with fitz.open(path) as fresh:
        return fresh[0].get_pixmap().samples


def test_rows_keep_the_nested_tree_and_edits_are_one_step_each(tmp_path):
    d, a, b, c = nested(tmp_path)
    assert [(r["name"], r["depth"], r["on"]) for r in layers.rows(d)] == [
        ("Group", 0, True), ("A", 1, True), ("C", 2, True), ("B", 0, False)]
    steps = len(d._undo)
    new = layers.create(d, "  New   one ", under=(0,))
    assert [(r["name"], r["depth"]) for r in layers.rows(d)][3] == ("New one", 1) and len(d._undo) == steps + 1
    layers.rename(d, new, "Ω layer")
    assert layers.move(d, (0, 1), -1) and not layers.move(d, (0, 0), -1)
    assert [r["name"] for r in layers.rows(d)] == ["Group", "Ω layer", "A", "C", "B"]
    layers.delete(d, a)
    assert [(r["name"], r["depth"]) for r in layers.rows(d)] == [("Group", 0), ("Ω layer", 1), ("C", 1), ("B", 0)]
    assert len(d._undo) == steps + 4
    for _ in range(4):
        d.undo()
    assert [r["name"] for r in layers.rows(d)] == ["Group", "A", "C", "B"]


def test_visibility_lock_and_print_are_saved(tmp_path):
    d, a, b, c = nested(tmp_path)
    before = shown(d, tmp_path)
    layers.set_visible(d, b, True)
    assert shown(d, tmp_path) != before
    layers.set_visible(d, b, False)
    assert shown(d, tmp_path) == before
    layers.set_locked(d, a, True)
    for call in (lambda: layers.rename(d, a, "x"), lambda: layers.delete(d, a), lambda: layers.set_visible(d, a, False),
                 lambda: layers.flatten(d), lambda: layers.assign_pages(d, [0], a)):
        with pytest.raises(ValueError, match="(?i)lock"):
            call()
    again = Document(d.path)
    d.save(str(tmp_path / "l.pdf"))
    assert next(r for r in layers.rows(Document(d.path)) if r["name"] == "A")["locked"] and again


def test_printing_follows_the_print_state_and_the_screen_does_not(tmp_path):
    d, a, b, c = nested(tmp_path)
    clip = fitz.Rect(0, 0, 400, 400)
    screen = d.render(0, 1, clip).samples
    assert printing.render(d, 0, 1, clip).samples == screen and layers.printed_page(d, 0) is None
    layers.set_print(d, a, False)
    layers.set_print(d, b, True)
    assert d.render(0, 1, clip).samples == screen
    for content in ("markups", "document"):
        pix = printing.render(d, 0, 1, clip, content)
        assert pix.pixel(120, 40) == (255, 255, 255) and pix.pixel(200, 40) != (255, 255, 255)
    layers.set_print(d, a, None)
    layers.set_print(d, b, None)
    assert layers.printed_page(d, 0) is None


@pytest.mark.parametrize("rotation", [0, 90])
def test_flatten_drops_hidden_content_and_keeps_the_rest(tmp_path, rotation):
    d, a, b, c = nested(tmp_path, rotation, crop=True)
    before = shown(d, tmp_path)
    steps = len(d._undo)
    done = layers.flatten(d)
    assert done == {"markups": 1, "pages": 1, "kept": 0} and len(d._undo) == steps + 1
    assert shown(d, tmp_path, "after.pdf") == before and layers.rows(d) == [] and not d.markups()
    text = Document(d.path).doc[0].get_text()
    assert "SECRET" not in text and "SHOWN" in text and "ALWAYS" in text
    with fitz.open(d.path) as fresh:
        assert b"0 1 0 rg" not in fresh[0].read_contents() or len(fresh[0].get_drawings()) == 2
    d.undo()
    assert [r["name"] for r in layers.rows(d)] == ["Group", "A", "C", "B"] and len(d.markups()) == 1


def test_markups_and_page_content_go_on_layers_without_touching_a_sharing_page(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=300, height=300)
    page.draw_rect((20, 20, 80, 80), fill=(0, 0, 0))
    pdf.fullcopy_page(0)
    res = cs.new_stream(pdf, b"")             # one resource dictionary for both pages, and unbalanced content
    pdf.update_object(res, "<<>>")
    contents = cs.contents_of(pdf, pdf.page_xref(0))
    pdf.update_stream(contents[0], b"q q 1 0 0 1 0 0 cm " + pdf.xref_stream(contents[0]))
    for i in range(2):
        pdf.xref_set_key(pdf.page_xref(i), "Resources", f"{res} 0 R")
        cs.set_contents(pdf, pdf.page_xref(i), contents)
    path = str(tmp_path / "two.pdf")
    pdf.save(path)
    d = Document(path)
    d.add_rect(0, (150, 150, 200, 200))
    black = shown(d, tmp_path)
    one = layers.create(d, "Base")
    layers.assign_pages(d, [0], one)
    assert shown(d, tmp_path) == black
    layers.set_visible(d, one, False)
    d.save(str(tmp_path / "h.pdf"))
    with fitz.open(d.path) as fresh:
        assert fresh[0].get_pixmap().pixel(50, 50) == (255, 255, 255) and fresh[1].get_pixmap().pixel(50, 50) == (0, 0, 0)
        assert fresh[0].get_pixmap().pixel(150, 175) != (255, 255, 255)        # the markup is not page content
    layers.set_visible(d, one, True)
    layers.assign(d, d.markups(), one)
    layers.set_visible(d, one, False)
    d.save(str(tmp_path / "m.pdf"))
    with fitz.open(d.path) as fresh:
        assert fresh[0].get_pixmap().pixel(150, 175) == (255, 255, 255)
    layers.set_visible(d, one, True)
    layers.assign(d, d.markups(), 0)
    layers.assign_pages(d, [0], 0)
    layers.set_visible(d, one, False)
    assert shown(d, tmp_path) == black
    ms.set_locked(d.markups()[0])
    with pytest.raises(Exception, match="(?i)lock"):
        layers.assign(d, d.markups(), one)


def test_signed_files_need_a_confirmation(tmp_path):
    d, a, b, c = nested(tmp_path)
    d.signed = True
    for call in (lambda **k: layers.flatten(d, **k), lambda **k: layers.assign_pages(d, [0], a, **k)):
        with pytest.raises(cs.SignedError):
            call()
    layers.flatten(d, force=True)


@pytest.mark.parametrize("damage", [
    "<</OCGs 5/D 7>>", "<</OCGs[99999 0 R -3 0 R]/D<</Order[99999 0 R]>>>>", "null", "[1 2]",
    "<</OCGs[1 0 R]/D<</Order " + "[" * 30 + "]" * 30 + "/OFF(x)>>>>"])
def test_damaged_layer_lists(tmp_path, damage):
    d, a, b, c = nested(tmp_path)
    d.doc.xref_set_key(d.doc.pdf_catalog(), "OCProperties", damage)
    assert isinstance(layers.rows(d), list)


@pytest.mark.parametrize("data", [b"(never closed", b"BI /W 1 ID \x00\x01", b"[" * 100 + b"]" * 100])
def test_damaged_content_is_refused(data):
    with pytest.raises(ValueError):
        cs.operations(data)


def test_the_tokenizer_keeps_places():
    data = b"q % note\n1 0 0 1 2.5 -3 cm /A#20B Do (a\\)b) Tj <4142> Tj [(x) -20 (y)] TJ /OC /x BDC BI /W 1 /H 1 ID \x00 EI EMC Q"
    ops = cs.operations(data)
    assert [o.name for o in ops] == ["q", "cm", "Do", "Tj", "Tj", "TJ", "BDC", "BI", "EMC", "Q"]
    assert ops[2].args == ["A B"] and data[ops[1].start:ops[1].end] == b"1 0 0 1 2.5 -3 cm"


def test_the_panel_in_the_window(tmp_path, monkeypatch):
    from PyQt5 import QtCore, QtWidgets as W
    from openrevu import layers_ui
    from openrevu.gui import Main
    d, a, b, c = nested(tmp_path)
    w = Main(d.path)
    try:
        w.show()
        W.QApplication.processEvents()
        items = lambda: [w.layer_list.item(i).text() for i in range(w.layer_list.count())]
        assert items() == ["Group", "    A", "        C", "B"]
        monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: ("Notes", True)))
        steps = len(w.doc._undo)
        w.layer_buttons["New"].click()
        assert items()[-1] == "Notes" and len(w.doc._undo) == steps + 1
        w.layer_list.setCurrentRow(4)
        w.layer_buttons["Up"].click()
        assert items()[3] == "Notes" and w.layer_list.currentRow() == 3
        w.cv.select(w.doc.markups()[0])
        layers_ui.assign(w)
        assert w.doc.markups()[0].annot.get_oc() == w.layer_list.item(3).data(QtCore.Qt.UserRole)
        menu = W.QMenu()
        layers_ui.fill_menu(w, menu)
        assert {"Locked", "Flatten layers…", "Put selected markups on this layer"} <= {x.text() for x in menu.actions()}
        w.layer_list.item(3).setCheckState(QtCore.Qt.Unchecked)
        assert not next(r for r in layers.rows(w.doc) if r["name"] == "Notes")["on"]
        w.doc.signed = True
        steps = len(w.doc._undo)
        answers = [W.QMessageBox.Yes, W.QMessageBox.No]           # flatten: yes; a signed file: no
        monkeypatch.setattr(W.QMessageBox, "question", staticmethod(lambda *a, **k: answers.pop(0)))
        layers_ui.flatten(w)
        assert len(w.doc._undo) == steps and layers.rows(w.doc)
        answers[:] = [W.QMessageBox.Yes, W.QMessageBox.Yes]
        layers_ui.flatten(w)
        assert layers.rows(w.doc) == [] and items() == ["This PDF has no layers."] and not w.doc.markups()
    finally:
        for i in range(w.tabs.count()):
            w.tabs.widget(i).doc.modified = False
        w.close()
        w.deleteLater()
