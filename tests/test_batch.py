import os
import time

import pymupdf as fitz
import pytest
from PyQt5 import QtCore, QtWidgets as W

from openrevu import batch, batch_files
from openrevu.batch_ui import BatchDialog
from openrevu.core import Document
from openrevu.gui import Main
from openrevu.markup_shapes import set_locked

fitz.TOOLS.mupdf_display_errors(False)


def make(path, pages=3, **save):
    d = fitz.open()
    for i in range(pages):
        p = d.new_page(width=612, height=792)
        p.insert_text((100, 200), f"page {i + 1} of {path.stem}", fontsize=18)
        p.draw_rect(fitz.Rect(100, 300, 300, 400), color=(1, 0, 0), fill=(1, 0, 0))
    d.save(str(path), **save)
    return str(path)


def run(job, paths, **options):
    got, made = {}, []

    def send(kind, i, data):
        if kind == "done":
            got[i] = data
        elif kind == "made":
            made.append(data)

    batch.run_files(job, paths, {"run": "t", "suffix": "result", **options}, send)
    return [got[i] for i in sorted(got)], made


def data(paths):
    return [open(p, "rb").read() for p in paths]


@pytest.fixture
def files(tmp_path):
    good = [make(tmp_path / "one.pdf"), make(tmp_path / "two.pdf", 2)]
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"junk that is no PDF")
    locked = make(tmp_path / "locked.pdf", encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    return [good[0], str(bad), locked, good[1]]


@pytest.mark.parametrize("job,options", [
    ("stamp", {"text": "DRAFT"}), ("header", {"footer": ["", "{page}/{pages}", ""]}), ("numbers", {"prefix": "B-"}),
    ("grayscale", {}), ("reduce", {}), ("rotate", {"degrees": 90}), ("crop", {"left": .5, "top": .5}),
    ("summary", {}), ("export", {"format": "text"}), ("export", {"format": "csv"}), ("split", {"every": 2})])
def test_each_job_reports_every_file_and_leaves_originals(files, job, options):
    before = data([files[0], files[3]])
    results, _ = run(job, files, **options)
    assert [ok for ok, _m, _f in results] == [True, False, False, True], results
    assert "locked" in results[2][1]
    assert data([files[0], files[3]]) == before
    for ok, _m, made in results:
        for path in made:
            assert os.path.getsize(path) > 0 and os.path.dirname(path) == os.path.dirname(files[0])
    assert not [n for n in os.listdir(os.path.dirname(files[0])) if n.startswith(".openrevu")]


def test_results_are_right(tmp_path):
    a, b = make(tmp_path / "a.pdf"), make(tmp_path / "b.pdf", 2)
    (ra, rb), _ = run("numbers", [a, b], prefix="X", digits=3)
    assert "X003" in Document(ra[2][0]).page_text(2) and "X004" in Document(rb[2][0]).page_text(0)
    (r,), _ = run("rotate", [a], degrees=90)
    assert Document(r[2][0]).doc[0].rotation == 90
    (r,), _ = run("crop", [a], left=1, top=2)
    assert tuple(Document(r[2][0]).doc[0].rect) == pytest.approx((0, 0, 540, 648))
    (r,), _ = run("grayscale", [a])
    pix = Document(r[2][0]).render(0)
    px = pix.pixel(200, 350)
    assert px[0] == px[1] == px[2]
    (r,), _ = run("export", [a], format="png", dpi=72)
    assert len(r[2]) == 3 and fitz.Pixmap(r[2][0]).width == 612
    (r,), _ = run("split", [a], how="pages", every=2)
    assert [Document(p).page_count for p in r[2]] == [2, 1]


def test_flatten_leaves_locked_markups(tmp_path):
    a = make(tmp_path / "a.pdf", 1)
    d = Document(a)
    d.add_rect(0, fitz.Rect(10, 10, 60, 60))
    d.add_rect(0, fitz.Rect(100, 10, 160, 60))
    set_locked(d.markups()[1])
    d.save()
    (r,), _ = run("flatten", [a])
    assert r[0] and "1 locked" in r[1]
    assert len(Document(r[2][0]).markups()) == 1 and len(Document(a).markups()) == 2


def test_never_writes_over_a_file_and_stays_in_the_folder(tmp_path):
    a = make(tmp_path / "a.pdf", 2)
    out = tmp_path / "out"
    out.mkdir()
    (out / "a.pdf").write_bytes(b"mine")
    (r,), _ = run("rotate", [a], folder=str(out), suffix="")
    assert (out / "a.pdf").read_bytes() == b"mine" and r[2] == [str(out / "a (2).pdf")]
    d = fitz.open(a)
    d.set_toc([[1, "../../evil\\name:?", 1], [1, "CON", 2]])
    d.save(str(tmp_path / "toc.pdf"))
    (r,), _ = run("split", [str(tmp_path / "toc.pdf")], how="bookmarks", folder=str(out), suffix="")
    assert r[0], r
    assert all(os.path.dirname(p) == str(out) for p in r[2]) and len(r[2]) == 2
    assert batch_files.safe_name("CON") == "_CON" and batch_files.safe_name("..\\..") == "part"


def test_split_by_size(tmp_path):
    a = make(tmp_path / "a.pdf", 6)
    one = len(Document(a).doc.tobytes())
    (r,), _ = run("split", [a], how="size", megabytes=max(.01, one * .6 / 1024 / 1024))
    assert r[0] and sum(Document(p).page_count for p in r[2]) == 6


def test_combine_skips_what_it_cannot_read(files, tmp_path):
    before = data([files[0], files[3]])
    results, made = run("combine", files, name="../all")
    assert [ok for ok, _m, _f in results] == [True, False, False, True]
    assert made == [str(tmp_path / "all.pdf")]
    d = Document(made[0])
    assert d.page_count == 5 and [t[1] for t in d.toc()] == ["one", "two"]
    assert data([files[0], files[3]]) == before


def test_replace_is_safe(tmp_path, monkeypatch):
    a, b = make(tmp_path / "a.pdf"), make(tmp_path / "b.pdf")
    (r,), _ = run("rotate", [a], replace=True)
    assert r[0] and r[2] == [a] and Document(a).doc[0].rotation == 90
    real = Document.save

    def save(self, path=None, **kw):
        real(self, path, **kw)
        with open(b, "ab") as f:                       # somebody else writes the file meanwhile
            f.write(b"\n% changed")

    monkeypatch.setattr(Document, "save", save)
    (r,), _ = run("rotate", [b], replace=True)
    assert not r[0] and "changed" in r[1] and open(b, "rb").read().endswith(b"% changed")
    assert sorted(os.listdir(tmp_path)) == ["a.pdf", "b.pdf", "recovery"] or sorted(os.listdir(tmp_path)) == ["a.pdf", "b.pdf"]


def wait(dialog, seconds=60):
    start = time.process_time()
    for _ in range(20000):
        if not dialog.running() or time.process_time() - start > seconds:
            break
        QtCore.QCoreApplication.processEvents()
        time.sleep(.02)
    assert not dialog.running()


def test_window_runs_in_a_process(files, tmp_path, qt_lifetime):
    out = tmp_path / "out"
    out.mkdir()
    w = Main()
    d = BatchDialog(w)
    for p in files:
        d.add_path(p)
    d.kind.setCurrentIndex(d.kind.findData("rotate"))
    d.folder.setText(str(out))
    d.into.setChecked(True)
    d.run()
    assert d.running() and not d.run_button.isEnabled()
    wait(d)
    assert [r[0] for r in d.results] == [True, False, False, True], d.results
    assert sorted(os.listdir(out)) == ["one.pdf", "two.pdf"]
    assert "2 of 4" in d.status.text()
    d.close()
    w.close()


def test_window_cancel_leaves_no_part_files(tmp_path, qt_lifetime):
    out = tmp_path / "out"
    out.mkdir()
    w = Main()
    d = BatchDialog(w)
    for i in range(6):
        d.add_path(make(tmp_path / f"f{i}.pdf"))
    d.folder.setText(str(out))
    d.into.setChecked(True)
    d.run()
    d.cancel()
    wait(d)
    assert "Cancelled" in d.status.text()
    assert not [n for n in os.listdir(out) if n.startswith(".")]
    d.close()
    w.close()


def test_window_refuses_open_files(tmp_path, monkeypatch, qt_lifetime):
    a = make(tmp_path / "a.pdf")
    w = Main(a)
    d = BatchDialog(w)
    assert d.paths() == [a]
    said = []
    monkeypatch.setattr(W.QMessageBox, "information", staticmethod(lambda *x, **k: said.append(x[2])))
    d.kind.setCurrentIndex(d.kind.findData("rotate"))
    d.replace.setChecked(True)
    d.run()
    assert not d.running() and "open in a tab" in said[0]
    d.kind.setCurrentIndex(d.kind.findData("split"))
    assert not d.replace.isEnabled() and d.beside.isChecked()
    d.close()
    w.close()


def test_a_file_its_author_restricts_is_never_replaced(tmp_path):
    import pymupdf as fitz
    from openrevu import batch
    path, out = str(tmp_path / "limited.pdf"), tmp_path / "out"
    out.mkdir()
    pdf = fitz.open()
    pdf.new_page()
    pdf.new_page()
    pdf.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="", owner_pw="y", permissions=int(fitz.PDF_PERM_PRINT))
    before = open(path, "rb").read()
    got = []
    batch.run_files("rotate", [path], {"replace": True, "degrees": 90}, lambda *a: got.append(a))
    assert not got[-1][2][0] and "restricts" in got[-1][2][1] and open(path, "rb").read() == before
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["limited.pdf"]
    for job, options in (("rotate", {"degrees": 90}), ("split", {"how": "pages", "every": 1})):
        got.clear()
        batch.run_files(job, [path], {"folder": str(out), **options}, lambda *a: got.append(a))
        done, message, made = got[-1][2]
        assert done and "restricts" in message and made
        for name in made:                                 # the results are restricted in the same way
            with fitz.open(name) as result:
                assert not result.permissions & fitz.PDF_PERM_MODIFY
