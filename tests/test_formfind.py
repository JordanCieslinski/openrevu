"""Finding places for form fields."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")

from openrevu import formfind, forms  # noqa: E402
from openrevu.core import Document  # noqa: E402


def build(tmp_path, crop=False):
    pdf = fitz.open()
    page = pdf.new_page(width=500, height=600)
    page.insert_text((40, 60), "Name: ______________________", fontsize=11)
    page.insert_text((40, 100), "Company", fontsize=11)
    page.draw_line((100, 101), (300, 101))
    page.draw_rect((40, 130, 52, 142))
    page.insert_text((58, 140), "Approved", fontsize=11)
    page.insert_text((40, 190), "Project", fontsize=11)
    page.draw_rect((100, 176, 320, 196))
    page.insert_text((40, 250), "Signature", fontsize=11)
    page.draw_line((100, 251), (320, 251))
    page.draw_line((40, 300), (460, 300))                            # decoration: no label
    page.insert_text((40, 340), "Underlined heading", fontsize=11)
    page.draw_line((40, 342), (140, 342))
    if crop:
        page.set_cropbox(fitz.Rect(10, 10, 490, 590))
    path = str(tmp_path / "f.pdf")
    pdf.save(path)
    return Document(path)


@pytest.mark.parametrize("crop", [False, True])
def test_find_and_create(tmp_path, crop):
    d = build(tmp_path, crop)
    found = formfind.find(d, 0)
    assert [(p.kind, p.name) for p in found] == [("text", "Name"), ("text", "Company"), ("checkbox", "Approved"),
                                                 ("text", "Project"), ("signature", "Signature")]
    steps = len(d._undo)
    assert formfind.create(d, 0, [found[0], found[2], found[4]]) == 3 and len(d._undo) == steps + 1
    made = forms.fields(d, 0)
    assert [f.kind for f in made] == ["text", "checkbox", "signature"]
    for p, f in zip((found[0], found[2], found[4]), made):
        assert f.rect == pytest.approx(p.rect, abs=0.5)
    assert [p.name for p in formfind.find(d, 0)] == ["Company", "Project"]      # not where a field already is
    d.undo()
    assert not forms.fields(d, 0)


def test_on_a_rotated_page_the_places_are_as_seen(tmp_path):
    pdf = fitz.open()
    page = pdf.new_page(width=600, height=500)
    page.set_rotation(90)
    m = page.derotation_matrix
    page.draw_line(fitz.Point(100, 101) * m, fitz.Point(300, 101) * m)
    page.insert_text(fitz.Point(40, 100) * m, "Company", fontsize=11, rotate=90)
    path = str(tmp_path / "r.pdf")
    pdf.save(path)
    d = Document(path)
    (p,) = formfind.find(d, 0)
    assert p.name == "Company" and p.rect == pytest.approx((100, 86, 300, 100.5), abs=1)
    formfind.create(d, 0, [p])
    assert forms.fields(d, 0)[0].rect == pytest.approx(p.rect, abs=0.5)


def test_the_dialog_in_the_window(tmp_path, monkeypatch):
    from PyQt5 import QtCore, QtWidgets as W
    from openrevu import formfind_ui
    from openrevu.gui import Main
    d = build(tmp_path)
    w = Main(d.path)
    try:
        def accept(dialog):
            assert dialog.list.count() == 5
            dialog.list.item(1).setCheckState(QtCore.Qt.Unchecked)
            return W.QDialog.Accepted
        monkeypatch.setattr(formfind_ui.FindFieldsDialog, "exec_", accept)
        w.show()
        formfind_ui.find_fields(w)
        assert [f.name for f in forms.fields(w.doc, 0)] == ["Name", "Approved", "Project", "Signature"]
        assert len(w.doc._undo) == 1
    finally:
        for i in range(w.tabs.count()):
            w.tabs.widget(i).doc.modified = False
        w.close()
        w.deleteLater()
