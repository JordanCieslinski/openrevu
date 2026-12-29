import os
import shutil
import time

import pymupdf as fitz
import pytest
from PyQt5 import QtCore, QtWidgets as W

from openrevu import batchlink, links
from openrevu.core import Document
from openrevu.gui import Main
from openrevu.batchlink_ui import BatchLinkDialog

fitz.TOOLS.mupdf_display_errors(False)


def make(path, pages, rotation=0, crop=None):
    """pages: [(sheet number, body text)]"""
    d = fitz.open()
    for number, body in pages:
        p = d.new_page(width=612, height=792)
        p.insert_text((450, 740), number, fontsize=28)
        p.insert_text((72, 100), body, fontsize=12)
        if crop:
            p.set_cropbox(fitz.Rect(crop))
        p.set_rotation(rotation)
    d.save(str(path))
    return str(path)


def targets(path, pno):
    d = Document(path)
    return [(links.read_target(d.doc, x), r) for x, r in links.rects(d, pno)]


@pytest.fixture
def two(tmp_path):
    a = make(tmp_path / "plans.pdf", [("A-101", "see 3/A-102 and S-201."), ("A-102", "back to A-101")])
    b = make(tmp_path / "struct.pdf", [("S-201", "over A-101, not X-999")])
    return a, b


def test_mask_is_a_simple_pattern():
    assert batchlink.mask_regex("") is None
    assert batchlink.mask_regex("@-###").fullmatch("a-101")
    assert not batchlink.mask_regex("@-###").fullmatch("A-10")
    assert batchlink.mask_regex("(a+)+").fullmatch("(a+)+")                  # no regex power at all
    for bad in ("*" * 3, "x" * 30):
        with pytest.raises(ValueError):
            batchlink.mask_regex(bad)
    rx = batchlink.mask_regex("*a*b")
    start = time.process_time()
    assert not rx.fullmatch("a" * batchlink.MAX_WORD)
    assert time.process_time() - start < .5


def test_scan_and_write_copies_with_relative_links(two, tmp_path):
    scan = batchlink.scan(list(two))
    got = sorted((r.file, r.page, r.text, r.target_file, r.target_page) for r in scan.references)
    assert got == [(0, 0, "A-102", 0, 1), (0, 0, "S-201", 1, 0), (0, 1, "A-101", 0, 0), (1, 0, "A-101", 0, 0)]
    out = tmp_path / "out"
    out.mkdir()
    before = [open(p, "rb").read() for p in two]
    outputs = batchlink.output_paths(two, str(out))
    results = batchlink.write(scan, scan.references, outputs)
    assert all(ok for _p, ok, _m in results), results
    assert [open(p, "rb").read() for p in two] == before
    kinds = sorted((t["kind"], t.get("path", ""), t["page"]) for t, _ in targets(outputs[0], 0))
    assert kinds == [("file", "struct.pdf", 0), ("page", "", 1)]
    assert targets(outputs[1], 0)[0][0]["path"] == "plans.pdf"
    moved = tmp_path / "moved"
    shutil.copytree(out, moved)                        # relative: it still opens after the folder moved
    assert links.resolve_file("struct.pdf", str(moved / "plans.pdf"))
    assert sorted(os.listdir(out)) == ["plans.pdf", "struct.pdf"]
    # a second run adds nothing where a link already is
    assert batchlink.scan(outputs).references == []


def test_links_between_folders_are_relative(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = make(tmp_path / "a" / "one.pdf", [("A-101", "see S-201")])
    b = make(tmp_path / "b" / "two.pdf", [("S-201", "see A-101")])
    scan = batchlink.scan([a, b])
    assert all(ok for _p, ok, _m in batchlink.write(scan, scan.references, [a, b], replace=True))
    assert targets(a, 0)[0][0]["path"] == "../b/two.pdf"


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_link_sits_on_the_text_of_turned_and_cropped_pages(tmp_path, rotation):
    path = make(tmp_path / "r.pdf", [("A-101", "see A-102"), ("A-102", "x")], rotation=rotation, crop=(20, 30, 600, 780))
    scan = batchlink.scan([path])
    ref = scan.references[0]
    d = Document(path)
    batchlink.add_links(d, scan.references, 0, [path])
    d.save(str(tmp_path / "o.pdf"))
    (target, rect), = targets(str(tmp_path / "o.pdf"), 0)
    assert target["page"] == 1 and tuple(rect) == pytest.approx(ref.rect, abs=.1)
    # the rectangle is where the pixels of the text are
    pix = Document(str(tmp_path / "o.pdf")).doc[0].get_pixmap(clip=rect, annots=False)
    assert min(pix.samples) < 100


def test_region_mask_and_ambiguous_numbers(tmp_path):
    a = make(tmp_path / "a.pdf", [("A-101", "see A-102 and S-201"), ("A-102", "x"), ("S-201", "y")])
    b = make(tmp_path / "b.pdf", [("S-201", "see A-101"), ("Z-1", "see S-201")])
    assert batchlink.scan([a], region=batchlink.REGIONS["Bottom quarter"]).references == []
    assert [r.text for r in batchlink.scan([a], mask="S-###").references] == ["S-201"]
    scan = batchlink.scan([a, b])
    # inside a file its own sheet wins; from outside both is unclear
    assert {(r.file, r.text, r.target_file) for r in scan.references} == {(0, "A-102", 0), (0, "S-201", 0), (1, "A-101", 0),
                                                                          (1, "S-201", 1)}


def test_remove_takes_only_what_a_run_made(two, tmp_path):
    a, b = two
    d = Document(a)
    links.add(d, 1, (10, 10, 60, 40), {"kind": "uri", "uri": "https://example.org"})
    scan = batchlink.scan([a], opened={a: d})
    steps = len(d._undo)
    made, _ = batchlink.add_links(d, scan.references, 0, [a])
    assert made and len(d._undo) == steps + 1
    d.save()
    d = Document(a)
    assert batchlink.remove_links(d) == made
    assert [links.read_target(d.doc, x)["kind"] for i in (0, 1) for x, _r in links.rects(d, i)] == ["uri"]
    d.undo()
    assert len(batchlink.marked(d)) == made


def test_damaged_and_locked_files_do_not_stop_the_rest(two, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.7\nnot really")
    locked = str(tmp_path / "locked.pdf")
    d = fitz.open()
    d.new_page()
    d.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    paths = [str(bad), locked, str(tmp_path / "missing.pdf"), *two]
    scan = batchlink.scan(paths)
    assert sorted(scan.problems) == [0, 1, 2] and len(scan.references) == 4
    out = tmp_path / "out"
    out.mkdir()
    results = batchlink.write(scan, scan.references, batchlink.output_paths(paths, str(out)))
    assert [ok for _p, ok, _m in results] == [False, False, False, True, True]
    assert sorted(os.listdir(out)) == ["plans.pdf", "struct.pdf"]


def test_window_on_the_open_document(two, qt_lifetime):
    a, _b = two
    w = Main(a)
    w.show()
    d = BatchLinkDialog(w)
    assert d.live() and not d.copies.isEnabled()
    d.find()
    assert d.table.rowCount() == 2                                # S-201 is not in this file
    d.table.item(1, 0).setCheckState(QtCore.Qt.Unchecked)
    d.apply()
    assert len(batchlink.marked(w.doc)) == 1 and w.doc.modified
    w.undo()
    assert batchlink.marked(w.doc) == []
    d.close()
    w.doc.modified = False
    w.close()


def test_window_on_several_files(two, tmp_path, monkeypatch, qt_lifetime):
    out = tmp_path / "out"
    out.mkdir()
    w = Main()
    d = BatchLinkDialog(w)
    for p in two:
        d.add_path(p)
    d.add_path(two[0])
    assert d.paths() == list(two)
    d.find()
    assert d.table.rowCount() == 4
    said = []
    monkeypatch.setattr(W.QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(out)))
    monkeypatch.setattr(W.QMessageBox, "information", staticmethod(lambda *a, **k: said.append(a[2])))
    d.apply()
    assert sorted(os.listdir(out)) == ["plans.pdf", "struct.pdf"] and "3 link(s) added" in said[0]
    d.close()
    w.close()
