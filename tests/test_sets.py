import json
import os
import shutil

import pymupdf as fitz
import pytest
from PyQt5 import QtCore, QtWidgets as W

from openrevu import sets
from openrevu.core import Document
from openrevu.gui import Main
from openrevu.sets_ui import SetsWindow, window_of
from tests.test_sheets import make_set

fitz.TOOLS.mupdf_display_errors(False)


@pytest.fixture
def made(tmp_path):
    (tmp_path / "issue1").mkdir()
    (tmp_path / "issue2").mkdir()
    a = make_set(tmp_path / "issue1" / "arch.pdf", [("A-101", "Ground floor plan", "old"), ("A-102", "First floor", "x")])
    b = make_set(tmp_path / "issue2" / "arch rev.pdf", [("A-101", "Ground floor plan", "new")])
    for path, rev, date in ((a, "1", "2026-01-01"), (b, "2", "2026-02-01")):
        d = Document(path)
        d.add_revision(0, rev, date=date)
        d.set_sheet(0, discipline="Architectural")
        d.save()
    value = sets.Set(str(tmp_path / "job.orset"), "Job")
    value.add(a)
    value.add(b, "Plans")
    return value, a, b


def test_saved_with_relative_paths_and_moves_with_the_folder(made, tmp_path):
    value, a, b = made
    sets.write(value)
    raw = json.loads((tmp_path / "job.orset").read_text(encoding="utf-8"))
    assert [f["path"] for f in raw["files"]] == ["issue1/arch.pdf", "issue2/arch rev.pdf"]
    moved = tmp_path / "elsewhere"
    for name in ("issue1", "issue2"):
        shutil.copytree(tmp_path / name, moved / name)
    shutil.copy(value.path, moved / "job.orset")
    again = sets.read(str(moved / "job.orset"))
    assert all(os.path.isfile(e.path) and str(moved) in e.path for e in again.files)


def test_revisions_stack_with_the_latest_on_top(made):
    value, a, b = made
    rows = sets.sheets(value)
    groups = sets.arrange(rows)
    assert [(name, [s.number for s in m]) for name, m in groups] == [("Architectural", ["A-101"]),
                                                                     ("No category", ["A-102"])]
    top = groups[0][1][0]
    assert (top.path, top.revision, [o.revision for o in top.older]) == (b, "2", ["1"])
    assert [n for n, _m in sets.arrange(rows, group="file")] == ["arch.pdf", "arch rev.pdf"]
    assert [s.number for s in sets.flat(sets.arrange(rows, text="first", sort="number"))] == ["A-102"]


def test_an_undated_newer_file_goes_on_top(made, tmp_path):
    value, a, b = made
    c = make_set(tmp_path / "addendum\u00a02.pdf", [("A-101", "Ground floor plan", "newest")])
    value.add(c)
    sets.write(value)
    top = sets.arrange(sets.sheets(sets.read(value.path)), text="A-101")[0][1][0]
    assert top.path == c and len(top.older) == 2


def test_network_places(tmp_path):
    value = sets.Set(r"\\server\job\x.orset" if os.name == "nt" else "//server/job/x.orset")
    near = os.path.join(os.path.dirname(value.path), "a.pdf")
    if os.name == "nt":
        assert value.add(near)
        with pytest.raises(ValueError):
            value.add(r"\\other\share\a.pdf")
        assert sets.stored_path(near, value.path) == "a.pdf"
    with pytest.raises(ValueError):
        sets.Set(str(tmp_path / "x.orset")).add(r"\\other\share\a.pdf")


def test_a_missing_or_damaged_file_stays(made, tmp_path):
    value, a, b = made
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"nothing")
    value.add(str(bad))
    value.add(str(tmp_path / "gone.pdf"))
    sets.write(value)
    again = sets.read(value.path)
    assert len(again.files) == 4
    rows = sets.sheets(again)
    assert sorted(r.state for r in rows if r.state) == ["Cannot be opened", "Missing"]


@pytest.mark.parametrize("text", [
    "not json", "[1]", '{"openrevu_set":1}', '{"openrevu_set":1,"files":[{"path":"//server/a.pdf"}]}',
    '{"openrevu_set":1,"files":[{"path":"\\\\\\\\server\\\\a.pdf"}]}', '{"openrevu_set":1,"files":[{"path":"run.exe"}]}',
    '{"openrevu_set":1,"files":[{"path":5}]}', '{"openrevu_set":1,"files":[{"path":"a\\u0000.pdf"}]}',
    "[" * 100000, '{"openrevu_set":1,"files":[]}' + " " * sets.MAX_BYTES])
def test_hostile_set_files_are_refused(tmp_path, text):
    path = tmp_path / "x.orset"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        sets.read(str(path))


def test_combined_keeps_markups_and_leaves_the_files(made, tmp_path):
    value, a, b = made
    d = Document(b)
    d.add_rect(0, fitz.Rect(10, 10, 80, 80))
    d.save()
    before = [open(p, "rb").read() for p in (a, b)]
    order = sets.flat(sets.arrange(sets.sheets(value)))
    out, left = sets.combined(order)
    assert left == [] and out.page_count == 2
    out.save(str(tmp_path / "set.pdf"))
    r = Document(str(tmp_path / "set.pdf"))
    assert "new" in r.page_text(0) and len(r.markups()) == 1 and [t[1] for t in r.toc()][0].startswith("A-101")
    assert [open(p, "rb").read() for p in (a, b)] == before


def test_window_opens_sheets_and_steps_across_files(made, tmp_path, monkeypatch, qt_lifetime):
    value, a, b = made
    sets.write(value)
    w = Main()
    w.show()
    w.prefs.set("last_set", value.path)
    s = window_of(w)
    assert s.set.name == "Job" and s.tree.topLevelItemCount() == 2
    s.group.setCurrentIndex(0)
    assert s.step(1) and w.doc.path == b and w.cv.current_page() == 0
    assert s.step(1) and w.doc.path == a
    QtCore.QCoreApplication.processEvents()
    assert w.cv.current_page() == 1
    assert not s.step(1) and "last sheet" in w.statusBar().currentMessage()
    assert s.step(-1) and w.doc.path == b
    out = str(tmp_path / "exported.pdf")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *x, **k: (out, "")))
    s.export()
    assert Document(out).page_count == 2
    os.remove(b)
    s.refresh()
    assert "missing" in s.status.text() and len(s.set.files) == 2
    said = []
    monkeypatch.setattr(W.QFileDialog, "getOpenFileNames", staticmethod(lambda *x, **k: ([str(tmp_path / "n.txt")], "")))
    monkeypatch.setattr(W.QMessageBox, "warning", staticmethod(lambda *x, **k: said.append(x[2])))
    s.add_files()
    assert said and len(sets.read(value.path).files) == 2
    s.close()
    w.close()
