"""The question about unlocking a protected PDF when it is opened."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QMetaObject, QObject

from openrevu.core import Document

from conftest import Hand, make_pdf, pump

ALL = (fitz.PDF_PERM_PRINT | fitz.PDF_PERM_MODIFY | fitz.PDF_PERM_COPY | fitz.PDF_PERM_ANNOTATE | fitz.PDF_PERM_FORM
       | fitz.PDF_PERM_ACCESSIBILITY | fitz.PDF_PERM_ASSEMBLE | fitz.PDF_PERM_PRINT_HQ)
CIPHERS = [fitz.PDF_ENCRYPT_RC4_40, fitz.PDF_ENCRYPT_RC4_128, fitz.PDF_ENCRYPT_AES_128, fitz.PDF_ENCRYPT_AES_256]


def lock(path, name="locked.pdf", user="", permissions=fitz.PDF_PERM_ACCESSIBILITY | fitz.PDF_PERM_COPY,
         cipher=fitz.PDF_ENCRYPT_AES_256):
    """A PDF with text, a comment and a form field, protected with an owner password nobody gives."""
    source = make_pdf(path / "source.pdf", pages=2)
    out = str(path / name)
    with fitz.open(source) as doc:
        doc.set_metadata({"title": "Pay application"})
        doc[0].add_text_annot((200, 200), "a comment")
        field = fitz.Widget()
        field.field_name, field.field_type, field.field_value = "total", fitz.PDF_WIDGET_TYPE_TEXT, "1,250"
        field.rect = fitz.Rect(100, 320, 200, 340)
        doc[1].add_widget(field)
        doc.save(out, encryption=cipher, user_pw=user, owner_pw="owner", permissions=permissions)
    return out


@pytest.fixture
def asked(backend):
    questions = []
    backend.unlockQuestion.connect(lambda name, text: questions.append((name, text)))
    return questions


@pytest.mark.parametrize("cipher", CIPHERS)
def test_unlocking_keeps_everything_else(backend, asked, tmp_path, cipher):
    path = lock(tmp_path, cipher=cipher)
    before = open(path, "rb").read()
    backend.openFile(path)
    assert len(asked) == 1 and asked[0][0] == "locked" and not backend.hasDocument
    assert "changes, comments and printing" in asked[0][1]
    backend.answerUnlock(True)
    assert backend.title == "locked" and backend.modified and open(path, "rb").read() == before
    pump(lambda: not backend.view.busy)
    assert not backend.view._broken
    backend.view.fit_page()
    backend.setTool("rectangle")
    Hand(backend).drag((100, 100), (200, 180))
    backend.run("undo")
    backend.run("redo")
    backend.save()
    with fitz.open(path) as doc:
        assert not doc.needs_pass and not doc.is_encrypted and doc.xref_get_key(-1, "Encrypt")[0] == "null"
        assert doc.permissions & ALL == ALL and doc.metadata["title"] == "Pay application"
        assert "Alpha beta page 1" in doc[0].get_text() and "Alpha beta page 2" in doc[1].get_text()
        assert {a.info["content"] for a in doc[0].annots()} >= {"a comment"} and len(list(doc[0].annots())) == 2
        assert [w.field_value for w in doc[1].widgets()] == ["1,250"]
    backend.closeTab(0)
    backend.openFile(path)                       # not asked again
    assert len(asked) == 1 and backend.hasDocument


def test_keeping_it_locked(backend, asked, tmp_path):
    path = lock(tmp_path)
    backend.openFile(path)
    backend.answerUnlock(False)
    assert backend.hasDocument and not backend.modified and backend.document.lock()
    backend.openFile(path)                       # open already: only shown
    assert len(asked) == 1
    backend.document.modified = True
    backend.save()
    assert Document(path).lock()


def test_a_password_is_taken_off_too(backend, asked, tmp_path):
    path = lock(tmp_path, user="secret", permissions=ALL)
    backend.openFile(path)
    assert not asked
    backend.openWithPassword("secret")
    assert "opening without the password" in asked[0][1]
    backend.answerUnlock(True)
    pump(lambda: not backend.view.busy)
    assert not backend.view._broken
    backend.save()
    with fitz.open(path) as doc:
        assert not doc.needs_pass


def test_a_file_that_restricts_nothing_is_not_asked_about(backend, asked, tmp_path):
    backend.openFile(lock(tmp_path, permissions=ALL))
    assert backend.hasDocument and not asked
    backend.openFile(make_pdf(tmp_path / "plain.pdf"))
    assert not asked


def test_several_files_are_asked_about_in_turn(backend, asked, tmp_path):
    files = [lock(tmp_path, "one.pdf"), make_pdf(tmp_path / "plain.pdf"), lock(tmp_path, "two.pdf")]
    backend.openFiles(files)
    assert [a[0] for a in asked] == ["one"]
    backend.answerUnlock(True)
    assert [a[0] for a in asked] == ["one", "two"]
    backend.answerUnlock(False)
    assert [t["name"] for t in backend.tabRows.rows] == ["one", "plain", "two"] and backend.title == "two"
    assert [t["modified"] for t in backend.tabRows.rows] == [True, False, False]


def test_a_failure_opens_it_locked(backend, asked, tmp_path, monkeypatch):
    said = []
    backend.message.connect(said.append)
    backend.openFile(lock(tmp_path))
    monkeypatch.setattr(Document, "unlock", lambda self: (_ for _ in ()).throw(ValueError("no")))
    backend.answerUnlock(True)
    assert backend.hasDocument and backend.document.lock() and "Could not unlock" in said[0]


def test_a_signature_is_mentioned(backend, asked, tmp_path, monkeypatch):
    load = backend._load

    def signed(path, password):
        tab = load(path, password)
        tab.document.signed = True
        return tab
    monkeypatch.setattr(backend, "_load", signed)
    backend.openFile(lock(tmp_path))
    assert "signature" in asked[0][1]


def test_the_pop_up(tmp_path):
    from openrevu.quick.app import create
    engine, backend, warnings = create()
    try:
        root = engine.rootObjects()[0]
        sheet = root.findChild(QObject, "unlockSheet")
        for button, locked in (("unlock", False), ("keepLocked", True)):
            backend.openFile(lock(tmp_path, button + ".pdf"))
            pump(lambda: sheet.property("opened"))
            assert sheet.property("title") == f"Unlock {button}?"
            QMetaObject.invokeMethod(root.findChild(QObject, button), "clicked")
            pump(lambda: not sheet.property("visible"))
            assert backend.title == button and bool(backend.document.lock()) == locked
        assert not warnings
    finally:
        backend.shutdown()
        engine.deleteLater()
        pump()
