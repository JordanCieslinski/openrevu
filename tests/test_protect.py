import fitz
import pytest
from PyQt5 import QtWidgets as W

from openrevu import docs_ui, protect
from openrevu.core import Document


@pytest.fixture
def pdf(tmp_path):
    d = fitz.open()
    d.new_page().insert_text((72, 72), "Secret plan")
    path = str(tmp_path / "a.pdf")
    d.save(path)
    return path


def read(path):
    with open(path, "rb") as f:
        return fitz.open("pdf", f.read())


def test_bits():
    assert protect.bits([]) == fitz.PDF_PERM_ACCESSIBILITY
    assert not protect.bits(["print_hq"]) & fitz.PDF_PERM_PRINT_HQ
    assert protect.bits(["annotate"]) & fitz.PDF_PERM_FORM
    with pytest.raises(ValueError):
        protect.bits(["fly"])


def test_protect_change_and_remove(pdf, tmp_path):
    d = Document(pdf)
    d.add_rect(0, (10, 10, 50, 50))
    with pytest.raises(ValueError):
        protect.protect(d, pdf, "a", "a", [])
    with pytest.raises(ValueError):
        protect.protect(d, pdf, "a", "", [])
    protect.protect(d, pdf, "open-me", "boss", ["print", "copy"])
    assert not d._undo and not d.modified
    raw = read(pdf)
    assert raw.needs_pass and not raw.authenticate("nope")
    assert raw.authenticate("open-me") == 2
    assert raw.permissions & fitz.PDF_PERM_PRINT and not raw.permissions & fitz.PDF_PERM_MODIFY
    assert "AES" in raw.metadata["encryption"] and "256" in raw.metadata["encryption"]
    d2 = Document(pdf, "open-me")
    assert protect.allowed(d2) == {"print", "copy"}
    assert "not allowed" in protect.describe(d2)
    for wrong in ("", "open-me", "guess"):
        with pytest.raises(PermissionError):
            protect.unprotect(d2, pdf, wrong)
    assert read(pdf).needs_pass
    d2.add_rect(0, (60, 60, 90, 90))          # a normal save keeps the protection and the owner password
    d2.save()
    assert protect.owner_password_ok(Document(pdf, "open-me"), "boss")
    protect.unprotect(d2, pdf, "boss")
    out = read(pdf)
    assert not out.needs_pass and out.permissions == -4 and "Secret" in out[0].get_text()
    assert len(list(out[0].annots())) == 2


def test_owner_only(pdf):
    d = Document(pdf)
    protect.protect(d, pdf, "", "boss", ["print"])
    raw = read(pdf)
    assert not raw.needs_pass and not raw.permissions & fitz.PDF_PERM_COPY
    d2 = Document(pdf)
    assert protect.is_protected(d2)
    with pytest.raises(PermissionError):
        protect.unprotect(d2, pdf)
    protect.unprotect(d2, pdf, "boss")
    assert read(pdf).permissions == -4


def test_window(pdf, tmp_path, monkeypatch):
    from .test_integration_ui import start
    made = []
    w = start(made, pdf)
    out = str(tmp_path / "locked.pdf")
    seen = []

    def run(dlg):
        dlg.user.setText("u")
        dlg.user2.setText("u")
        dlg.owner.setText("boss")
        dlg.owner2.setText("bos")
        warned = []
        monkeypatch.setattr(W.QMessageBox, "warning", lambda *a: warned.append(a[2]))
        dlg.save_button.click()
        seen.append(warned)
        dlg.owner2.setText("boss")
        dlg.checks["modify"].setChecked(False)
        dlg.save_button.click()
        return dlg.result()

    monkeypatch.setattr(docs_ui.SecurityDialog, "exec_", run)
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: (out, ""))
    docs_ui.security(w)
    assert seen[0] and "differ" in seen[0][0]
    assert w.doc.path == out and read(out).needs_pass
    for key, value in w.prefs.mem.items():
        assert "boss" not in str(value), key
    made[0].close()
    made[0].mcp.stop()


def test_an_encrypted_copy_has_no_guessable_owner_password(tmp_path):
    import pymupdf as fitz
    from openrevu.core import Document
    plain, copy = str(tmp_path / "plain.pdf"), str(tmp_path / "copy.pdf")
    pdf = fitz.open()
    pdf.new_page()
    pdf.save(plain)
    Document(plain).save_encrypted(copy, "open")
    with fitz.open(copy) as f:
        assert not f.authenticate("open-owner")
        assert f.authenticate("open") == 2
