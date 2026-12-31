import pymupdf as fitz
import pytest

from openrevu.core import Document

from conftest import Hand, make_pdf


def draw(backend):
    backend.view.fit_page()
    backend.setTool("rectangle")
    Hand(backend).drag((100, 100), (200, 180))
    backend.setTool("select")


def test_save_and_reopen(opened, tmp_path):
    draw(opened)
    assert opened.modified
    opened.save()
    assert not opened.modified
    assert [m.subject for m in Document(opened.document.path).markups()] == ["Rectangle"]
    other = tmp_path / "other.pdf"
    opened.saveAs(str(other))
    assert opened.title == "other" and Document(str(other)).markups()


def test_selection_survives_saving(opened):
    draw(opened)
    Hand(opened).click((150, 140))
    opened.save()
    assert opened.selection["kind"] == "Rectangle"
    opened.setSelectionProperty("subject", "after save")
    assert opened.document.markups()[0].subject == "after save"


def test_a_file_changed_on_disk_is_not_replaced_without_asking(opened):
    draw(opened)
    path = opened.document.path
    make_pdf(path, text="Someone else")
    asked = []
    opened.replaceQuestion.connect(asked.append)
    opened.save()
    assert asked and not Document(path).markups() and opened.modified
    opened.answerReplace(False)
    assert not Document(path).markups()
    opened.save()
    opened.answerReplace(True)
    assert Document(path).markups() and not opened.modified


def test_unsaved_changes_are_asked_about(opened, tmp_path):
    second = make_pdf(tmp_path / "second.pdf")
    asked, ui = [], []
    opened.unsavedQuestion.connect(asked.append)
    opened.uiRequest.connect(ui.append)
    assert opened.requestClose() and ui == ["close"]     # nothing to lose
    draw(opened)
    assert not opened.requestClose() and asked == ["plan"]
    opened.answerUnsaved("cancel")
    opened.openFile(second)                              # a new tab: nothing is lost, nothing to ask
    assert len(asked) == 1 and opened.title == "second"
    opened.closeTab(0)
    assert asked == ["plan", "plan"] and opened.title == "plan"      # shown while it is asked about
    opened.answerUnsaved("save")
    assert opened.title == "second" and opened.tabRows.count == 1
    assert Document(str(tmp_path / "plan.pdf")).markups()
    draw(opened)
    assert not opened.requestClose()
    opened.answerUnsaved("discard")
    assert ui[-1] == "close" and not Document(second).markups()


def test_password_protected_file(backend, tmp_path):
    source = make_pdf(tmp_path / "plain.pdf")
    locked = str(tmp_path / "locked.pdf")
    with fitz.open(source) as doc:
        doc.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="open-me", owner_pw="own-me")
    asked = []
    backend.passwordNeeded.connect(lambda name, wrong: asked.append(wrong))
    backend.openFile(locked)
    assert asked == [False] and not backend.hasDocument
    backend.openWithPassword("no")
    assert asked == [False, True]
    backend.openWithPassword("open-me")
    backend.answerUnlock(False)
    assert backend.hasDocument
    draw(backend)
    backend.save()
    with fitz.open(locked) as doc:
        assert doc.needs_pass


def test_broken_and_missing_files_are_reported(backend, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    said = []
    backend.message.connect(said.append)
    backend.openFile(str(bad))
    backend.openFile(str(tmp_path / "none.pdf"))
    assert len(said) == 2 and not backend.hasDocument


@pytest.mark.parametrize("flatten", [False, True])
def test_save_a_copy_leaves_the_open_file(opened, tmp_path, flatten):
    draw(opened)
    path, copy = opened.document.path, tmp_path / "copy.pdf"
    opened.saveCopy(str(copy), flatten)
    assert opened.document.path == path and opened.modified
    assert len(opened.document.markups()) == 1
    saved = Document(str(copy))
    assert bool(saved.markups()) != flatten
    if flatten:
        assert saved.render(0, 1).pixel(100, 140)[0] > 200 and saved.render(0, 1).pixel(100, 140)[1] < 80
    assert not Document(path).markups()


def test_a_copy_cannot_replace_the_open_file(opened):
    draw(opened)
    said = []
    opened.message.connect(said.append)
    opened.saveCopy(opened.document.path, False)
    assert said and not Document(opened.document.path).markups()
