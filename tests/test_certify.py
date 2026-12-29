"""Certifying (DocMDP) signatures."""
import shutil

import pymupdf as fitz
import pytest

pytest.importorskip("pyhanko")
pytest.importorskip("PyQt5")
from PyQt5 import QtWidgets as W

from openrevu.core import Document
from openrevu.filesafety import FileChangedError
from openrevu.gui import Main
from openrevu.sign import describe, sign_pdf, verify_signatures
from tests.test_features import _selfsigned


@pytest.fixture
def ids(tmp_path):
    return _selfsigned(tmp_path)


def make(path, field=False, rotation=0, crop=False):
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    if field:
        w = fitz.Widget()
        w.field_name, w.field_type, w.rect = "name", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(50, 200, 250, 220)
        p.add_widget(w)
    if crop:
        p.set_cropbox((30, 40, 580, 760))
    p.set_rotation(rotation)
    d.save(path)
    return str(path)


@pytest.mark.parametrize("certify,level,rotation,crop", [("none", 1, 0, False), ("forms", 2, 90, True),
                                                          ("comments", 3, 270, False)])
def test_certify_and_check(tmp_path, ids, certify, level, rotation, crop):
    p12, pem = ids
    out = str(tmp_path / "c.pdf")
    sign_pdf(make(tmp_path / "a.pdf", True, rotation, crop), out, p12, "pw", certify=certify)
    (s,) = verify_signatures(out, [pem])
    assert (s["certified"], s["changes"], s["verdict_ok"]) == (level, "none", True)
    assert "Certified, allowing" in describe(s) and "Nothing was changed" in describe(s)
    with fitz.open(out) as d:                       # a proper DocMDP signature: the catalogue points at it
        assert d.xref_get_key(d.pdf_catalog(), "Perms/DocMDP")[0] == "xref"

    with fitz.open(out) as d:                       # another program changes the page afterwards
        d[0].insert_text((100, 100), "changed")
        d.save(out, incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP)
    (s,) = verify_signatures(out, [pem])
    assert s["certified"] == level and s["changes"] == ("unchecked" if level == 3 else "not allowed")
    assert not s["verdict_ok"] and "EDITED AFTER SIGNING" in describe(s)


def test_an_ordinary_signature_is_not_a_certification(tmp_path, ids):
    p12, pem = ids
    out = str(tmp_path / "s.pdf")
    sign_pdf(make(tmp_path / "a.pdf"), out, p12, "pw")
    (s,) = verify_signatures(out, [pem])
    assert (s["certified"], s["changes"]) == (None, None) and "Certified" not in describe(s)
    bad = tmp_path / "bad.pdf"
    with pytest.raises(ValueError, match="already signed"):
        sign_pdf(out, str(bad), p12, "pw", certify="forms")
    assert not bad.exists()


def test_signing_after_certification(tmp_path, ids):
    p12, pem = ids
    base = make(tmp_path / "a.pdf", True)
    closed, open_ = str(tmp_path / "1.pdf"), str(tmp_path / "2.pdf")
    sign_pdf(base, closed, p12, "pw", certify="none")
    with pytest.raises(ValueError, match="no changes allowed"):
        sign_pdf(closed, str(tmp_path / "x.pdf"), p12, "pw")
    sign_pdf(base, open_, p12, "pw", certify="forms")
    out = str(tmp_path / "3.pdf")
    sign_pdf(open_, out, p12, "pw")
    first, second = verify_signatures(out, [pem])
    assert (first["certified"], first["changes"]) == (2, "allowed")
    assert second["certified"] is None and second["verdict_ok"]
    assert "Changed afterwards, as the certification allows" in describe(first) and "EDITED" not in describe(first)


def test_editing_a_certified_file_warns(tmp_path, ids):
    out = str(tmp_path / "c.pdf")
    sign_pdf(make(tmp_path / "a.pdf"), out, ids[0], "pw", certify="forms")
    before = open(out, "rb").read()
    d = Document(out)
    assert d.signed
    d.add_rect(0, (10, 10, 100, 100))
    with pytest.raises(FileChangedError) as caught:
        d.save(out)
    assert caught.value.signed and open(out, "rb").read() == before


def test_menu_certifies_at_the_chosen_level(tmp_path, ids, monkeypatch):
    out = str(tmp_path / "c.pdf")
    w = Main(make(tmp_path / "a.pdf"))
    shown = []
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *a: (ids[0], ""))
    monkeypatch.setattr(W.QInputDialog, "getText", lambda *a: ("pw", True))
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: (out, ""))
    monkeypatch.setattr(W.QFileDialog, "getOpenFileNames", lambda *a: ([ids[1]], ""))
    monkeypatch.setattr(W.QMessageBox, "information", lambda *a: shown.append(a[2]))
    sign = next(a.menu() for a in w.menuBar().actions() if a.text() == "&Sign")
    certify = next(a.menu() for a in sign.actions() if a.text().startswith("Certify"))
    certify.actions()[1].trigger()
    assert w.doc.path == out and w.doc.signed
    w.verify_signatures()
    assert "VALID and TRUSTED" in shown[-1] and "allowing filling in forms and signing" in shown[-1]
    w.close()


@pytest.mark.parametrize("certify", ["forms", "comments"])
def test_certify_a_form_with_an_empty_signature_field(tmp_path, ids, certify):
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields
    p12, pem = ids
    plain, form = make(tmp_path / "a.pdf", True), str(tmp_path / "form.pdf")
    with open(plain, "rb") as f, open(form, "wb") as out:
        w = IncrementalPdfFileWriter(f)
        fields.append_signature_field(w, fields.SigFieldSpec("Signature1", box=(300, 40, 500, 100)))
        w.write(out)
    first, second = str(tmp_path / "1.pdf"), str(tmp_path / "2.pdf")
    sign_pdf(form, first, p12, "pw", certify=certify)
    sign_pdf(first, second, p12, "pw")
    found = {s["field"]: s for s in verify_signatures(second, [pem])}
    assert set(found) == {"Signature1", "Signature2"}
    assert found["Signature2"]["changes"] == "allowed" and found["Signature2"]["certified"]
    assert found["Signature1"]["certified"] is None and found["Signature1"]["verdict_ok"]
