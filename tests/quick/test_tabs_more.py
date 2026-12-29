"""Ways of losing work with several documents open."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt

from openrevu.core import Document

from conftest import Hand, make_pdf, pump
from test_tabs import draw, names, two  # noqa: F401  (two is a fixture)


def type_box(b, words="do not lose me"):
    """A text box typed but not yet finished."""
    b.view.fit_page()
    b.setTool("text")
    Hand(b).drag((100, 200), (260, 250))
    b.setDraftText(words)


def comments(path):
    return [m.comment for m in Document(path).markups()]


@pytest.mark.parametrize("close", ["tab", "window"])
def test_closing_while_text_is_being_typed_asks(two, close):
    b, paths = two
    asked, ui = [], []
    b.unsavedQuestion.connect(asked.append)
    b.uiRequest.connect(ui.append)
    type_box(b)
    b.closeTab(1) if close == "tab" else b.requestClose()
    assert asked == ["two"] and not ui and b.tabRows.count == 2
    b.answerUnsaved("save")
    assert comments(paths[1]) == ["do not lose me"]


@pytest.mark.parametrize("how", ["save", "saveAs", "saveCopy"])
def test_saving_includes_the_text_still_being_typed(two, tmp_path, how):
    b, paths = two
    type_box(b)
    target = str(tmp_path / "out.pdf")
    if how == "save":
        b.save()
        target = paths[1]
    elif how == "saveAs":
        b.saveAs(target)
    else:
        b.saveCopy(target, False)
    assert comments(target) == ["do not lose me"] and not b.textEdit["active"]


def test_a_half_typed_field_is_asked_about_when_its_tab_is_closed(window):
    from PySide6.QtTest import QTest
    w, b = window, window.backend
    b.setTool("rectangle")
    w.hand.drag((100, 100), (160, 140))
    b.save()
    b.setTool("select")
    w.hand.click((130, 120))
    w.settle()
    field = next(w.items(lambda i: i.property("label") == "Name" and i.property("value") is not None))
    w.click(w.centre(field))
    w.key(Qt.Key_A, Qt.ControlModifier)
    for letter in "door":
        QTest.keyClick(w.root, letter)
    asked = []
    b.unsavedQuestion.connect(asked.append)
    w.key(Qt.Key_W, Qt.ControlModifier)
    assert asked == ["plan"] and b.hasDocument
    b.answerUnsaved("cancel")


@pytest.mark.parametrize("command, flat", [("saveCopy", False), ("flattenCopy", True)])
def test_a_copy_is_of_the_document_it_was_asked_for(two, tmp_path, command, flat):
    b, _ = two
    b.selectTab(0)
    draw(b)                                              # flattening needs something to flatten
    b.run(command)                                       # the file dialog opens
    b.openFile(make_pdf(tmp_path / "late.pdf"))          # and Finder hands over another file meanwhile
    target = str(tmp_path / "copy.pdf")
    b.saveCopy(target, flat)
    with fitz.open(target) as doc:
        assert doc.page_count == 4


def test_a_copy_of_a_tab_closed_meanwhile_is_not_made_of_another(two, tmp_path):
    b, _ = two
    b.run("saveCopy")
    b.closeTab(1)
    b.saveCopy(str(tmp_path / "copy.pdf"), False)
    assert not (tmp_path / "copy.pdf").exists()


def test_replacing_writes_the_document_the_question_was_about(two, tmp_path):
    b, paths = two
    draw(b)
    changed = make_pdf(tmp_path / "two.pdf", size=(400, 600), text="changed outside")
    asked = []
    b.replaceQuestion.connect(asked.append)
    b.save()
    assert asked and changed == paths[1]
    b.run("saveCopy")
    b._activate(b._tabs[0])                              # however another tab got shown
    b.answerReplace(True)
    assert b.title == "two" and len(Document(paths[1]).markups()) == 1
    assert Document(paths[0]).page_count == 4 and not Document(paths[0]).markups()


def test_cancelling_another_tabs_save_as_keeps_the_question(two, tmp_path):
    b, paths = two
    b.selectTab(0)
    draw(b)
    b.run("saveAs")                                      # a file dialog for "one"
    b.selectTab(1)
    draw(b)
    b.closeTab(1)                                        # and then a question about "two"
    b.cancelSaveAs()
    b.answerUnsaved("save")
    assert len(Document(paths[1]).markups()) == 1 and names(b) == ["one"]


def test_an_answer_to_a_question_saves_its_own_tab(two):
    b, paths = two
    b.selectTab(0)
    draw(b)
    b.closeTab(0)
    b._activate(b._tabs[1])
    b.answerUnsaved("save")
    assert len(Document(paths[0]).markups()) == 1 and names(b) == ["two"]
