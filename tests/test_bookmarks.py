import json

import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W

from openrevu import bookmarks, links
from openrevu.core import Document
from openrevu.gui import Main


def make(path, rotation=0):
    d = fitz.open()
    for i in range(3):
        p = d.new_page(width=600, height=800)
        p.insert_text((480, 760), f"A-10{i + 1}", fontsize=18)
        p.set_rotation(rotation)
    d.save(path)
    return str(path)


def titles(d):
    return [(n["level"], n["title"]) for n in bookmarks.read(d)]


def page(i):
    return {"kind": "page", "page": i, "x": None, "y": None, "zoom": 0.0}


@pytest.fixture
def win(tmp_path):
    w = Main(make(tmp_path / "a.pdf"))
    w.show(); w.resize(1300, 900)
    W.QApplication.processEvents()
    yield w
    for cv in w.canvases():
        cv.doc.modified = False
    w.close()


@pytest.mark.parametrize("rotation", [0, 90])
def test_outline_changes_keep_targets_through_a_save(tmp_path, rotation):
    d = Document(make(tmp_path / "a.pdf", rotation))
    view = {"kind": "page", "page": 2, "x": 40.0, "y": 70.0, "zoom": 2.0}
    bookmarks.add(d, "One", view)
    bookmarks.add(d, "Two", {"kind": "uri", "uri": "https://example.org"})
    bookmarks.add(d, "Child (é)", page(1), 2)
    assert titles(d) == [(1, "One"), (1, "Two"), (2, "Child (é)")]
    assert bookmarks.shift(d, 1, -1) == 0 and titles(d) == [(1, "Two"), (2, "Child (é)"), (1, "One")]
    bookmarks.rename(d, 2, "First")
    out = str(tmp_path / "s.pdf"); d.save(out)
    e = Document(out)
    assert [t[:2] for t in e.doc.get_toc()] == [[1, "Two"], [2, "Child (é)"], [1, "First"]]
    where = bookmarks.target(e, bookmarks.read(e)[2]["xref"])
    assert where["page"] == 2 and (where["x"], where["y"], where["zoom"]) == pytest.approx((40, 70, 2), abs=.01)
    assert bookmarks.target(e, bookmarks.read(e)[0]["xref"])["kind"] == "uri"
    bookmarks.delete(e, 0)
    assert titles(e) == [(1, "First")]
    assert e.undo() and titles(e)[0] == (1, "Two") and not e.undo()


def test_export_import_is_checked_and_all_or_nothing(tmp_path):
    d = Document(make(tmp_path / "a.pdf"))
    bookmarks.add(d, "One", {"kind": "page", "page": 1, "x": 5.0, "y": 6.0, "zoom": 1.0})
    bookmarks.add(d, "Two", {"kind": "file", "path": "b.pdf", "page": 0}, 2)
    path = tmp_path / "b.json"
    assert bookmarks.export_file(d, path) == 2
    good = json.loads(path.read_text("utf-8"))
    assert bookmarks.import_file(d, path) == 2 and len(bookmarks.read(d)) == 4
    assert bookmarks.import_file(d, path, replace=True) == 2 and titles(d) == [(1, "One"), (2, "Two")]
    before = d.doc.tobytes(), len(d._undo)

    def bad(change):
        value = json.loads(json.dumps(good))
        change(value)
        path.write_text(json.dumps(value), "utf-8")
        with pytest.raises(ValueError):
            bookmarks.import_file(d, path)

    bad(lambda v: v["bookmarks"][1].update(level=3))
    bad(lambda v: v["bookmarks"][1]["target"].update(path="//server/a.pdf"))
    bad(lambda v: v["bookmarks"][1]["target"].update(path="a.exe"))
    bad(lambda v: v["bookmarks"][0]["target"].update(page=9))
    bad(lambda v: v["bookmarks"][0]["target"].update(x=float("nan")))
    bad(lambda v: v["bookmarks"][1].update(target={"kind": "uri", "uri": "javascript:alert(1)"}))
    bad(lambda v: v["bookmarks"][0].update(extra=1))
    bad(lambda v: v.update(openrevu_bookmarks=2))
    for data in (b"\xff\x00", b"[" * 100000, b" " * (bookmarks.MAX_FILE + 1)):
        path.write_bytes(data)
        with pytest.raises(ValueError):
            bookmarks.import_file(d, path)
    assert len(d._undo) == before[1] and titles(d) == [(1, "One"), (2, "Two")]


def test_panel_adds_renames_nests_deletes_and_never_takes_a_markup(win, monkeypatch):
    w = win
    w.doc.add_rect(0, (100, 100, 200, 200))
    w.cv.invalidate()
    w.cv.select(w.doc.markups()[0])
    for name in ("Alpha", "Beta"):
        monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, n=name, **k: (n, True)))
        w.add_bookmark()
    assert titles(w.doc) == [(1, "Alpha"), (1, "Beta")] and w.toc.topLevelItemCount() == 2
    # nest by moving in the tree, as a drag does
    item = w.toc.takeTopLevelItem(1); w.toc.topLevelItem(0).addChild(item); w.toc.dropped.emit()
    QtTest.QTest.qWait(30)
    assert titles(w.doc) == [(1, "Alpha"), (2, "Beta")]
    w.undo(); assert titles(w.doc) == [(1, "Alpha"), (1, "Beta")]
    w.toc.topLevelItem(1).setText(0, "Gamma"); QtTest.QTest.qWait(30)
    assert titles(w.doc) == [(1, "Alpha"), (1, "Gamma")]
    w.show_panel("Bookmarks")
    w.cv.select(w.doc.markups()[0])
    w.activateWindow(); w.toc.setFocus(); w.toc.setCurrentItem(w.toc.topLevelItem(0))
    QtTest.QTest.keyClick(w.toc, QtCore.Qt.Key_Delete)
    assert titles(w.doc) == [(1, "Gamma")] and len(w.doc.markups()) == 1
    w.undo(); assert len(titles(w.doc)) == 2
    w.toc.itemClicked.emit(w.toc.topLevelItem(0), 0)


def test_automatic_bookmarks_can_add_or_replace(win, monkeypatch):
    w = win
    bookmarks.add(w.doc, "Cover", page(0))
    monkeypatch.setattr(type(w), "_add_or_replace", lambda self, *a: "add")
    w.auto_bookmarks()
    w.undo()
    assert [t for _, t in titles(w.doc)] == ["Cover"]
    w.auto_bookmarks()
    assert [t for _, t in titles(w.doc)] == ["Cover", "A-101", "A-102", "A-103"]
    w.auto_bookmarks()
    assert len(titles(w.doc)) == 4 and "not bookmarked already" in w.statusBar().currentMessage()
    monkeypatch.setattr(type(w), "_add_or_replace", lambda self, *a: "replace")
    w.auto_bookmarks()
    assert [t for _, t in titles(w.doc)] == ["A-101", "A-102", "A-103"]


def test_another_programs_outline_exports_as_something_that_imports(tmp_path):
    path = make(tmp_path / "a.pdf")
    d = fitz.open(path)
    d.set_toc([[1, "fit", 1], [1, "fith", 2], [1, "nulls", 3], [1, " ", 1], [1, "x" * 700, 1]])
    for item, dest in zip(d.get_outline_xrefs(), ("/Fit", "/FitH 500", "/XYZ null null null")):
        d.xref_set_key(item, "A", "null")
        d.xref_set_key(item, "Dest", f"[{d.page_xref(1)} 0 R {dest}]")
    d.save(path + "2.pdf")
    doc = Document(path + "2.pdf")
    out = tmp_path / "o.json"
    assert bookmarks.export_file(doc, out) == 5
    assert bookmarks.import_file(doc, out, replace=True) == 5
    assert [t for _, t in titles(doc)] == ["fit", "fith", "nulls", "Untitled", "x" * 500]
