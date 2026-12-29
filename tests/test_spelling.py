"""Spelling: which words are checked, the dictionary, the underlines in the window and the document check."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W  # noqa: E402

from openrevu import markup_rich as mr, spell_ui, spellcheck  # noqa: E402
from openrevu.core import Document  # noqa: E402
from tests.test_markup_tools_ui import drag, marks, one, pump, win  # noqa: E402,F401


class Fake:
    name = "fake"
    bad = {"teh": ["the", "ten"], "spaicng": ["spacing"], "dimensoins": ["dimensions"]}

    def check(self, word):
        return word.lower() not in self.bad

    def suggest(self, word):
        return self.bad.get(word.lower(), [])


@pytest.fixture(autouse=True)
def fake():
    check = spellcheck.use(Fake())
    yield check
    spellcheck._checker = None


def test_codes_numbers_abbreviations_and_addresses_are_not_checked():
    text = "A-101 2x4 3/4\" RFI TYP. o.c. GWB see www.site.com a@b.com C:\\x teh A101 rebar's HVAC VERIFY"
    assert [w for _a, _n, w in spellcheck.words(text)] == ["see", "teh", "VERIFY"]
    assert [w for _a, _n, w in spellcheck.words("pre-cast wall’s 中文 Ω")] == ["pre", "cast", "wall’s"]


def test_suggestions_keep_capitals_and_the_dictionary_is_remembered(tmp_path, fake):
    path = str(tmp_path / "words" / "dictionary.txt")
    check = spellcheck.use(Fake(), path)
    assert [w for *_x, w in check.misspelled("VERIFY DIMENSOINS teh")] == ["DIMENSOINS", "teh"]
    assert check.suggestions("DIMENSOINS") == ["DIMENSIONS"]
    check.add("Teh")
    check.ignore("dimensoins")
    assert not check.misspelled("teh DIMENSOINS")
    assert [w for *_x, w in spellcheck.use(Fake(), path).misspelled("teh DIMENSOINS")] == ["DIMENSOINS"]


def test_tests_never_write_a_dictionary_and_a_damaged_one_is_read(tmp_path):
    assert spellcheck.dictionary_path() is None
    path = tmp_path / "d.txt"
    path.write_bytes(b"\xff\xfe\x00junk\nteh\n")
    assert not spellcheck.Checker(Fake(), str(path)).misspelled("teh")


def test_no_speller_checks_nothing():
    check = spellcheck.use(None)
    assert not check.available and check.misspelled("teh") == [] and check.suggestions("teh") == []


def test_word_list(tmp_path):
    path = tmp_path / "words"
    path.write_text("the\nwall\nParis\n", encoding="utf-8")
    speller = spellcheck.WordList(str(path))
    assert speller.check("Wall") and speller.check("wall's") and speller.check("Paris") and not speller.check("paris")
    assert speller.suggest("teh") == ["the"]


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows spelling service")
def test_windows_service():
    speller = spellcheck.system_speller()
    if speller is None:
        pytest.skip("no dictionary for this language")
    assert speller.check("drawing") and not speller.check("drawign") and "drawing" in speller.suggest("drawign")


@pytest.mark.skipif(sys.platform != "darwin", reason="the macOS spelling service")
def test_mac_service():
    speller = spellcheck.system_speller()
    assert isinstance(speller, spellcheck.MacSpeller)
    assert speller.check("drawing") and not speller.check("drawign") and "drawing" in speller.suggest("drawign")
    assert isinstance(speller.suggest("qzxvkjw"), list)


def underlined(editor):
    out = []
    block = editor.document().firstBlock()
    while block.isValid():
        for r in block.layout().formats():
            if r.format.underlineStyle() == QtGui.QTextCharFormat.WaveUnderline:
                out.append(block.text()[r.start:r.start + r.length])
        block = block.next()
    return out


def test_underlines_and_the_menu_while_typing(win, fake):
    win.cv.set_zoom(1.0)
    win.set_tool("Text")
    drag(win, (100, 250), (400, 380))
    ed = win.cv.text_editor
    QtTest.QTest.keyClicks(ed, "fix teh wall ")
    pump()
    assert underlined(ed) == ["teh"]
    cursor = ed.textCursor()
    cursor.setPosition(5)
    pos = ed.cursorRect(cursor).center()
    menu = ed.spelling.menu(pos)
    texts = [a.text() for a in menu.actions()]
    assert texts[:2] == ["the", "ten"] and "Add to dictionary" in texts and "Ignore" in texts
    menu.actions()[0].trigger()
    assert ed.toPlainText() == "fix the wall " and underlined(ed) == []
    win.cv.commit_text()
    assert one(win, "Text").comment.strip() == "fix the wall"
    assert mr.state(one(win, "Text"))["r"] == []              # the underlines are not formatting
    win.cv.select(one(win, "Text"))
    win._load_props()
    win.p_comment.setPlainText("teh end")
    pump()
    assert underlined(win.p_comment) == ["teh"]


def test_check_the_document(win):
    d = win.doc
    d.add_text(0, (50, 50, 250, 100), "teh wall", color=(0, 0, 0))
    mr.apply(one(win, "Text"), "teh wall", [[3, {}], [1, {}], [4, {"b": True}]])
    note = d.add_note(0, (300, 300), "check spaicng")
    d.add_reply(next(m for m in d.markups() if m.xref == note.xref), "DIMENSOINS ok")
    dialog = spell_ui.SpellDialog(win)
    seen, steps = [], len(d._undo)
    while dialog.found:
        seen.append(dialog.found["word"])
        dialog.replace()
    assert sorted(seen) == ["DIMENSOINS", "spaicng", "teh"] and len(d._undo) == steps + 3
    comments = sorted(m.comment for m in d.markups(include_children=True))
    assert comments == ["DIMENSIONS ok", "check spacing", "the wall"]
    box = next(m for m in d.markups() if m.kind == "FreeText")
    assert mr.state(box)["r"] == [[4, {}], [4, {"b": True}]]
    assert dialog.where.text() == "No more unknown words." and not dialog.buttons["Replace"].isEnabled()
    dialog.deleteLater()


def test_next_ignore_add_and_locked(win, monkeypatch, fake):
    from openrevu import markup_shapes as ms
    d = win.doc
    d.add_text(0, (50, 50, 250, 100), "teh spaicng dimensoins", color=(0, 0, 0))
    dialog = spell_ui.SpellDialog(win)
    dialog.skip()
    assert dialog.found["word"] == "spaicng"
    dialog.ignore()
    dialog.add()
    assert dialog.found is None and marks(win)[0].comment == "teh spaicng dimensoins"
    ms.set_locked(marks(win)[0])
    fake.added.clear()
    dialog.skipped.clear()
    dialog.next()
    told = []
    monkeypatch.setattr(W.QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[2])))
    dialog.replace()
    assert told and marks(win)[0].comment == "teh spaicng dimensoins"
    dialog.deleteLater()


def test_without_a_service_the_window_says_so(win):
    spellcheck.use(None)
    dialog = spell_ui.SpellDialog(win)
    assert any("No spelling service" in label.text() for label in dialog.findChildren(W.QLabel))
    assert not dialog.buttons["Replace"].isEnabled()
    dialog.deleteLater()
