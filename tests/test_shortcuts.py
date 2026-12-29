import json

import pymupdf as fitz
import pytest
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W

from openrevu import shortcuts
from openrevu.gui import Main, Prefs
from openrevu.shortcuts_ui import ShortcutsDialog

Qt = QtCore.Qt


def pdf(tmp_path):
    d = fitz.open()
    d.new_page()
    d.save(str(tmp_path / "a.pdf"))
    return str(tmp_path / "a.pdf")


def show(w):
    w.show()
    w.activateWindow()
    W.QApplication.processEvents()


def test_defaults_have_no_conflicts_and_stable_names(qt_lifetime):
    w = Main()
    book = w.shortcuts
    assert book.conflicts(book.defaults()) == {}
    for ident in ("File/Save As…", "Edit/Undo", "Tools/Rectangle", "View/Zoom in", "Help/Keyboard shortcuts…",
                  "Edit/Find and count symbols…", "Measure/Find and count symbols…"):
        assert ident in book.commands, ident
    assert not [i for i in book.commands if "Workspace" in i]
    assert book.commands["Tools/Rectangle"].defaults == ["R"]
    w.close()


def test_key_names():
    assert shortcuts.key_name("Ctrl+Shift+S", True) == "Command+Shift+S"
    assert shortcuts.key_name("Meta+Alt+F", True) == "Control+Option+F"
    assert shortcuts.key_name("Meta+F", False) == "Win+F"
    assert shortcuts.key_name("Ctrl++", True) == "Command++"
    assert shortcuts.portable("Ctrl+K, Ctrl+C") == "Ctrl+K" and shortcuts.portable("nonsense key") == ""


def test_change_store_and_reload_through_real_settings(tmp_path, qt_lifetime):
    """QSettings on disk, not the dictionary the other tests use."""
    prefs = Prefs()
    prefs.mem, prefs.q = None, QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = Main(prefs=prefs)
    keys = w.shortcuts.current()
    keys["Tools/Rectangle"], keys["Tools/Ellipse"], keys["File/Save"] = ["Q"], [], ["Ctrl+Alt+J"]
    w.shortcuts.store(keys)
    prefs.q.sync()
    again = Prefs()
    again.mem, again.q = None, QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w2 = Main(prefs=again)
    assert w2.tool_actions["Rectangle"].shortcut().toString() == "Q"
    assert w2.tool_actions["Ellipse"].shortcut().isEmpty()
    assert "(Q)" in w2.tool_actions["Rectangle"].toolTip() and "(E)" not in w2.tool_actions["Ellipse"].toolTip()
    with pytest.raises(ValueError):
        keys["File/Save"] = ["Q"]
        w2.shortcuts.store(keys)
    w.close()
    w2.close()


def test_single_letters_do_not_fire_while_typing(tmp_path, qt_lifetime):
    w = Main(pdf(tmp_path))
    show(w)
    w.cv.setFocus()
    QtTest.QTest.keyClick(w.cv, Qt.Key_R)
    assert w.tool_actions["Rectangle"].isChecked()                 # the test can tell
    w.set_tool("Select")
    holder = W.QDialog(w)
    holder.setWindowModality(Qt.NonModal)
    fields = [W.QLineEdit(w), W.QPlainTextEdit(w), W.QSpinBox(w), W.QDoubleSpinBox(w), W.QComboBox(w, editable=True)]
    table = W.QTableWidget(1, 1, w)
    table.setItem(0, 0, W.QTableWidgetItem(""))
    for field in [*fields, w.p_comment, w.search_edit, table]:
        field.show()
        if field is table:
            table.editItem(table.item(0, 0))
        else:
            field.setFocus()
        W.QApplication.processEvents()
        target = W.QApplication.focusWidget()
        assert target is not None and target is not w.cv, field
        QtTest.QTest.keyClick(target, Qt.Key_R)
        QtTest.QTest.keyClick(target, Qt.Key_E, Qt.ShiftModifier)
        assert w.tool_actions["Select"].isChecked(), field
    # the text box on the drawing
    w.set_tool("Select")
    w.cv.doc.add_text(0, fitz.Rect(100, 100, 300, 160), "abc")
    w.cv.reload()
    assert w.cv.edit_text(w.cv.doc.markups()[0])
    W.QApplication.processEvents()
    editor = w.cv.text_editor
    assert W.QApplication.focusWidget() is editor
    QtTest.QTest.keyClick(editor, Qt.Key_R)
    assert w.tool_actions["Select"].isChecked() and "r" in editor.value()
    w.cv.cancel_text()
    w.doc.modified = False
    w.close()


def test_window_search_conflicts_and_files(tmp_path, monkeypatch, qt_lifetime):
    w = Main()
    d = ShortcutsDialog(w)
    d.search.setText("rectangle area")
    assert not d.items["Tools/RectArea"].isHidden() and d.items["File/Save"].isHidden()
    d.search.setText("")
    d.select("Tools/Ellipse")
    d.editor.setKeySequence(QtGui.QKeySequence("R"))
    asked = []
    monkeypatch.setattr(W.QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or W.QMessageBox.No))
    d.assign()
    assert "Rectangle" in asked[0] and d.keys["Tools/Ellipse"] == ["E"]
    monkeypatch.setattr(W.QMessageBox, "question", staticmethod(lambda *a, **k: W.QMessageBox.Yes))
    d.assign()
    assert d.keys["Tools/Ellipse"] == ["R"] and d.keys["Tools/Rectangle"] == []
    d.editor.setKeySequence(QtGui.QKeySequence("F8"))
    d.assign()
    assert "drawing" in d.status.text() and d.keys["Tools/Ellipse"] == ["R"]
    d.select("Tools/Rectangle")
    d.reset()
    assert not d.ok.isEnabled() and "used by" in d.status.text()      # R is on two commands now
    d.accept()
    assert w.tool_actions["Ellipse"].shortcut().toString() == "E"       # nothing stored while in conflict
    d.clear()
    assert d.ok.isEnabled()
    out = str(tmp_path / "k.orkeys")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (out, "")))
    d.export_file()
    d.reset_all()
    assert d.keys["Tools/Ellipse"] == ["E"]
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (out, "")))
    d.import_file()
    assert d.keys["Tools/Ellipse"] == ["R"]
    d.accept()
    assert w.tool_actions["Ellipse"].shortcut().toString() == "R"
    w.close()


@pytest.mark.parametrize("text", ["", "[]", '{"openrevu_shortcuts":1}', '{"keys":{}}', "[" * 100000,
                                  '{"openrevu_shortcuts":1,"keys":{}}' + " " * shortcuts.MAX_BYTES])
def test_hostile_files_are_refused(tmp_path, text, qt_lifetime):
    w = Main()
    (tmp_path / "k").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        w.shortcuts.read(str(tmp_path / "k"))
    w.close()


def test_bad_entries_and_clashes_from_a_file(tmp_path, qt_lifetime):
    w = Main()
    (tmp_path / "k").write_text(json.dumps({"openrevu_shortcuts": 1, "keys": {
        "Tools/Ellipse": "R", "Tools/Line": 7, "No/Such": "Q", "Tools/Pan": "x" * 500, "Tools/Pen": "F8"}}))
    changes, left = w.shortcuts.read(str(tmp_path / "k"))
    assert changes == {"Tools/Ellipse": "R", "Tools/Pen": "F8"} and left == 3
    keys = w.shortcuts.merged(changes)
    assert set(w.shortcuts.conflicts(keys)) == {"R", "F8"}
    w.prefs.set("shortcuts", json.dumps(changes))             # even if it got into the settings
    w.shortcuts.apply(w.shortcuts.saved())
    assert w.tool_actions["Rectangle"].shortcut().toString() == "R"
    assert w.tool_actions["Ellipse"].shortcut().isEmpty() and w.tool_actions["Pen"].shortcut().isEmpty()
    w.close()
