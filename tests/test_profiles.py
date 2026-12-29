import json

import pytest
from PyQt5 import QtCore, QtWidgets as W

from openrevu import workspaces
from openrevu.gui import Main, Prefs


def real_prefs(path):
    """QSettings on disk, not the dictionary the other tests use."""
    prefs = Prefs()
    prefs.mem, prefs.q = None, QtCore.QSettings(str(path), QtCore.QSettings.IniFormat)
    return prefs


def change(w):
    w.color, w.fill_color = (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)
    w.w_width.setValue(4)
    w.w_opacity.setValue(.5)
    w.act_keep.setChecked(True)
    keys = w.shortcuts.current()
    keys["Tools/Rectangle"] = ["Q"]
    w.shortcuts.store(keys)
    sid = w.chest.new_set("Plumbing")
    w.chest.set(sid, "hidden", True)
    return sid


def menu_action(w, text, sub=None):
    menu = next(m for m in w.findChildren(W.QMenu) if m.title() == "Workspace")
    menu.aboutToShow.emit()
    if sub:
        menu = next(a.menu() for a in menu.actions() if a.text() == sub)
    return next(a for a in menu.actions() if a.text() == text)


def test_save_switch_rename_export_import(tmp_path, monkeypatch, qt_lifetime):
    w = Main(prefs=real_prefs(tmp_path / "s.ini"))
    sid = change(w)
    monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: ("Mine", True)))
    menu_action(w, "Save current layout…").trigger()
    w.prefs.q.sync()

    w.color, w.fill_color = (1.0, 0.0, 0.0), None
    w.w_width.setValue(1)
    w.act_keep.setChecked(False)
    w.shortcuts.store(w.shortcuts.defaults())
    w.chest.set(sid, "hidden", None)
    menu_action(w, "Mine").trigger()
    assert w.color == (0.0, 0.0, 1.0) and w.fill_color == (0.0, 1.0, 0.0) and w.act_keep.isChecked()
    assert (w.w_width.value(), w.w_opacity.value()) == (4, .5)
    assert w.tool_actions["Rectangle"].shortcut().toString() == "Q" and w.chest.get(sid, "hidden", False)

    again = Main(prefs=real_prefs(tmp_path / "s.ini"))
    workspaces.apply(again, "Mine")                    # read back from disk
    assert again.color == (0.0, 0.0, 1.0) and again.tool_actions["Rectangle"].shortcut().toString() == "Q"

    monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: ("Site work", True)))
    menu_action(w, "Mine", "Rename layout").trigger()
    assert list(w.prefs.get("workspaces")) == ["Site work"]
    out = str(tmp_path / "p.orprofile")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (out, "")))
    menu_action(w, "Site work", "Export layout").trigger()
    menu_action(w, "Site work", "Remove layout").trigger()
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (out, "")))
    menu_action(w, "Import layout…").trigger()
    assert w.prefs.get("workspaces")["Site work"]["props"]["width"] == 4
    w.close()
    again.close()


def test_a_layout_from_before_profiles_still_loads(qt_lifetime):
    w = Main()
    w.prefs.set("workspaces", {"Old": dict(state=w.saveState(), left=0, right=0)})
    w.w_width.setValue(7)
    workspaces.apply(w, "Old")
    assert w.w_width.value() == 7 and w.prefs.get("profile") == "Old"
    w.close()


def test_a_clash_in_a_profile_is_said(qt_lifetime):
    w = Main()
    profile = workspaces.capture(w)
    profile["shortcuts"] = {"Tools/Ellipse": "R"}
    w.prefs.set("workspaces", {"Clash": profile})
    workspaces.apply(w, "Clash")
    assert "clash" in w.statusBar().currentMessage()
    assert w.tool_actions["Ellipse"].shortcut().toString() == "E"
    w.close()


def test_export_asks_before_replacing_the_name_with_extension(tmp_path, monkeypatch, qt_lifetime):
    w = Main()
    w.prefs.set("workspaces", {"P": workspaces.capture(w)})
    (tmp_path / "x.orprofile").write_text("mine")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path / "x"), "")))
    monkeypatch.setattr(W.QMessageBox, "question", staticmethod(lambda *a, **k: W.QMessageBox.No))
    menu_action(w, "P", "Export layout").trigger()
    assert (tmp_path / "x.orprofile").read_text() == "mine"
    w.close()


@pytest.mark.parametrize("edit", [
    dict(openrevu_profile=2), dict(state="!!"), dict(state="A" * 200000), dict(left=99), dict(name="Reading"),
    dict(name="a\nb"), dict(props={"color": [9, 0, 0], "fill": None, "width": 1, "opacity": 1, "keep": False}),
    dict(props=[]), dict(hidden_sets=[1]), dict(shortcuts=5)])
def test_hostile_profile_files_are_refused(tmp_path, edit, qt_lifetime):
    w = Main()
    w.prefs.set("workspaces", {"P": workspaces.capture(w)})
    path = str(tmp_path / "p")
    workspaces.export(w, "P", path)
    assert workspaces.read(w, path)[0] == "P"
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    raw.update(edit)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(raw, f)
    with pytest.raises(ValueError):
        workspaces.read(w, path)
    w.close()


@pytest.mark.parametrize("text", ["", "[]", "null", "[" * 100000])
def test_junk_is_refused(tmp_path, text, qt_lifetime):
    w = Main()
    (tmp_path / "p").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        workspaces.read(w, str(tmp_path / "p"))
    w.close()
