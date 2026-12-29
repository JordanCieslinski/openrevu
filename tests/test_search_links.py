import os

import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W

from openrevu import links, links_ui, textsearch
from openrevu.core import Document
from openrevu.gui import Main


def make(path, rotation=0, crop=False, text="Door D1 is a fire door. doorway"):
    d = fitz.open()
    for i in range(2):
        p = d.new_page(width=600, height=800)
        p.insert_text((100, 200), f"{text} page {i + 1}", fontsize=14)
        if crop:
            p.set_cropbox((30, 40, 580, 760))
        p.set_rotation(rotation)
    d.save(path)
    return str(path)


def pixels(path, pno, rect):
    """Colours of a region in a freshly opened copy."""
    with fitz.open(path) as d:
        pix = d[pno].get_pixmap(clip=rect)
        return {pix.pixel(x, y) for x in range(pix.width) for y in range(pix.height)}


@pytest.fixture
def win(tmp_path):
    w = Main(make(tmp_path / "a.pdf"))
    w.show(); w.resize(1300, 900)
    W.QApplication.processEvents()
    yield w
    for cv in w.canvases():
        cv.doc.modified = False
    w.close()


def tick(w):
    w.tick_all()


def test_matching_options():
    d = fitz.open(); p = d.new_page()
    p.insert_text((50, 100), "Door doorway DOOR see"); p.insert_text((50, 130), "A-101 now")
    a = p.add_rect_annot((10, 10, 60, 60)); a.set_info(content="replace door", subject="Note"); a.update()
    count = lambda q, **kw: len(list(textsearch.search_page(p, textsearch.pattern(q, **{k: kw.pop(k) for k in list(kw) if k in ("case", "whole")}), **kw)))
    assert count("door") == 4 and count("door", case=True) == 2 and count("door", whole=True) == 3
    assert count("door", markups=False) == 3 and count("door", text=False) == 1
    wrapped = list(textsearch.search_page(p, textsearch.pattern("see A-101")))
    assert len(wrapped) == 1 and len(wrapped[0]["quads"]) == 2 and wrapped[0]["before"].endswith("DOOR ")
    with pytest.raises(ValueError):
        textsearch.pattern("   ")


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_marks_on_rotated_cropped_pages(tmp_path, rotation):
    w = Main(make(tmp_path / "r.pdf", rotation, crop=True))
    w.show()
    w.search_edit.setText("fire"); w.do_search()
    assert len(w._results) == 2
    w.tick_all()
    w.mark_hits("highlight")
    found = w.doc.markups()
    assert len(found) == 2 and {m.kind for m in found} == {"Highlight"}
    hit = fitz.Rect(w._results[0]["rect"])
    assert abs(found[0].rect & hit) > 0.8 * abs(hit)
    out = str(tmp_path / "o.pdf"); w.doc.doc.save(out)
    assert any(r > 200 and g > 200 and b < 60 for r, g, b in pixels(out, 0, hit))     # yellow is there
    w.undo()
    assert w.doc.markups() == []
    w.doc.modified = False; w.close()


def test_every_action_is_one_undo_step_and_stale_results_are_refused(win, monkeypatch):
    w = win
    w.search_edit.setText("door"); w.search_whole.setChecked(True); w.do_search()
    assert len(w._hits) == 4 and w.search_list.count() == 4 and "[Door]" in w.search_list.item(0).text()
    w.mark_hits("underline")
    assert w.doc.markups() == [] and "Tick" in w.statusBar().currentMessage()
    w.tick_all()
    for key, kind in (("underline", "Underline"), ("strikeout", "StrikeOut"), ("redact", "Redact")):
        w.mark_hits(key)
        assert [m.kind for m in w.doc.markups()] == [kind] * 4
        w.undo()
        assert w.doc.markups() == []
        w.do_search(); w.tick_all()                 # undo renews the pages: search again
    monkeypatch.setattr(links_ui, "ask_target", lambda *a, **k: {"kind": "page", "page": 1, "x": None, "y": None, "zoom": 0})
    w.link_hits()
    assert len(links.rects(w.doc, 0)) == 2 and len(links.rects(w.doc, 1)) == 2
    w.undo()
    assert links.rects(w.doc, 0) == [] and links.rects(w.doc, 1) == []
    w.tick_all(); w.tick_all()                      # results from before the undo
    w.mark_hits("highlight")
    assert w.doc.markups() == [] and "search again" in w.statusBar().currentMessage()


def test_scopes(win, tmp_path):
    w = win
    w.open(make(tmp_path / "b.pdf", text="Another door"))
    w.search_edit.setText("door")
    w.search_scope.setCurrentIndex(w.search_scope.findData("page")); w.do_search()
    assert len(w._results) == 1
    w.search_scope.setCurrentIndex(w.search_scope.findData("open")); w.do_search()
    assert len(w._results) == 8 and "a.pdf" in w.search_list.item(0).text()
    w._goto_hit_idx(7); assert w.doc.path.endswith("b.pdf")
    w._goto_hit_idx(0); assert w.doc.path.endswith("a.pdf")
    w.tick_all(); w.mark_hits("highlight")
    a, b = [cv.doc for cv in w.documents()]
    assert len(a.markups()) == 6 and len(b.markups()) == 2
    a.undo(); b.undo()
    assert not a.markups() and not b.markups()


def wait(w, seconds=60):
    end = QtCore.QDeadlineTimer(seconds * 1000)
    while w._folder_job is not None and not end.hasExpired():
        QtTest.QTest.qWait(50)
    assert w._folder_job is None


def test_folder_search_reports_bad_files_and_goes_on(win, tmp_path):
    w = win
    folder = tmp_path / "set"; (folder / "sub").mkdir(parents=True)
    make(folder / "good.pdf"); make(folder / "sub" / "deep.pdf")
    (folder / "bad.pdf").write_bytes(b"this is not a pdf")
    locked = fitz.open(); locked.new_page()
    locked.save(folder / "locked.pdf", encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    make(folder / "zlast.pdf")
    w._search_folder = str(folder)
    w.search_scope.setCurrentIndex(w.search_scope.findData("folder"))
    w.search_edit.setText("fire"); w.do_search(); wait(w)
    assert sorted({os.path.basename(h["path"]) for h in w._results}) == ["good.pdf", "zlast.pdf"]
    assert sorted(os.path.basename(p) for p, _ in w._problems) == ["bad.pdf", "locked.pdf"]
    assert "password" in w.search_note.toolTip()
    w.search_sub.setChecked(True); w.do_search(); wait(w)
    assert len(w._results) == 6
    w.tick_all(); w.mark_hits("highlight")
    assert "only listed" in w.statusBar().currentMessage()
    w._goto_hit_idx(w.search_list.count() - 1)
    assert w.doc.path.endswith(".pdf") and w.doc.path != w.documents()[0].doc.path
    w.do_search(); w.cancel_search()
    assert w._folder_job is None and "cancelled" in w.statusBar().currentMessage()


def test_folder_search_skips_a_file_that_kills_the_worker(win, tmp_path, monkeypatch):
    from openrevu import search_ui
    w = win
    files = [make(tmp_path / n) for n in ("1.pdf", "2.pdf", "3.pdf")]
    job = search_ui.FolderSearch(files, "fire", {"case": False, "whole": False, "text": True, "markups": True}, w)
    found, problems, done = [], [], []
    job.found.connect(lambda p, h: found.append(p)); job.problem.connect(lambda p, why: problems.append(p))
    job.finished.connect(done.append)
    job.start()
    job.timer.stop()
    job.job.terminate(); job.job.join()
    job.at = 1                                     # as if it died while reading the second file
    while job.conn.poll():
        try:
            job.conn.recv()
        except EOFError:
            break
    job._gave_up("stopped")
    end = QtCore.QDeadlineTimer(60000)
    while not done and not end.hasExpired():
        QtTest.QTest.qWait(50)
    assert done == [False] and problems == [files[1]] and found == [files[2]]


# ---------- links ----------
def vp(w, pno, x, y):
    return w.cv.mapFromScene(w.cv._to_scene(pno, (x, y)))


def drag(w, pno, a, b):
    v = w.cv.viewport()
    QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, pos=vp(w, pno, *a))
    QtTest.QTest.mouseMove(v, vp(w, pno, *b))
    QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, pos=vp(w, pno, *b))


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_link_targets_survive_saving_on_rotated_cropped_pages(tmp_path, rotation):
    d = Document(make(tmp_path / "a.pdf", rotation, crop=True))
    view = {"kind": "page", "page": 1, "x": 120.0, "y": 90.0, "zoom": 1.5}
    links.add(d, 0, (50, 60, 150, 90), view)
    links.add(d, 0, (50, 100, 150, 130), {"kind": "uri", "uri": "https://example.org/a?b=(1)"})
    links.add(d, 0, (50, 140, 150, 170), {"kind": "file", "path": "other sheet.pdf", "page": 2})
    out = str(tmp_path / "s.pdf"); d.save(out)
    e = Document(out)
    found = links.rects(e, 0)
    assert [tuple(round(v) for v in r) for _, r in found] == [(50, 60, 150, 90), (50, 100, 150, 130), (50, 140, 150, 170)]
    a, b, c = [links.read_target(e.doc, x) for x, _ in found]
    assert a["page"] == 1 and (a["x"], a["y"], a["zoom"]) == pytest.approx((120, 90, 1.5), abs=.01)
    assert b == {"kind": "uri", "uri": "https://example.org/a?b=(1)"}
    assert c == {"kind": "file", "path": "other sheet.pdf", "page": 2}
    assert [l["kind"] for l in e.links(0)] == [fitz.LINK_GOTO, fitz.LINK_URI, fitz.LINK_GOTOR]
    links.update(e, 0, found[0][0], rect=(60, 70, 200, 100))
    assert tuple(round(v) for v in links.rects(e, 0)[0][1]) == (60, 70, 200, 100)
    links.remove(e, 0, found[1][0])
    assert len(links.rects(e, 0)) == 2 and len(e.links(0)) == 2
    assert e.undo() and e.undo() and len(links.rects(e, 0)) == 3


def test_only_safe_targets():
    for bad in ("file:///c:/x", "javascript:alert(1)", "http://", "mailto:nobody", "https://a b", "C:\\x.exe", "ftp://x"):
        with pytest.raises(ValueError):
            links.safe_address(bad)
    assert links.safe_address("www.example.org") == "https://www.example.org"
    for bad in (r"\\server\share\a.pdf", "//server/a.pdf", "http://x/a.pdf", "run.exe", "missing.pdf"):
        with pytest.raises(ValueError):
            links.resolve_file(bad, __file__)
    d = fitz.open(); d.new_page()
    for bad in ({"kind": "file", "path": "a.exe"}, {"kind": "other"}, {"kind": "page", "page": 4}):
        with pytest.raises(ValueError):
            links.action(d, bad)


def test_link_tool_moves_resizes_edits_and_deletes(win, monkeypatch):
    w = win
    links.add(w.doc, 0, (100, 300, 200, 340), {"kind": "page", "page": 1, "x": None, "y": None, "zoom": 0})
    box = lambda: tuple(round(v) for v in links.rects(w.doc, 0)[0][1])
    w.set_tool("Link")
    drag(w, 0, (150, 320), (180, 350))
    assert box() == pytest.approx((130, 330, 230, 370), abs=2) and w.cv.picked_link() and w.cv.tool == "Link"
    drag(w, 0, (230, 370), (260, 390))
    assert box() == pytest.approx((130, 330, 260, 390), abs=2)
    monkeypatch.setattr(links_ui, "ask_target", lambda *a, **k: {"kind": "uri", "uri": "https://example.org"})
    w.cv.edit_link()
    target = lambda: links.read_target(w.doc.doc, links.rects(w.doc, 0)[0][0])
    assert target()["kind"] == "uri"
    w.undo()
    assert target()["kind"] == "page"
    drag(w, 0, (150, 350), (150, 350))
    w.delete_selected()                                  # what the Delete key runs
    assert links.rects(w.doc, 0) == []
    w.undo()
    assert len(links.rects(w.doc, 0)) == 1


def test_following_asks_first_and_opens_only_pdfs(win, tmp_path, monkeypatch):
    w = win
    make(tmp_path / "other.pdf")
    links.add(w.doc, 0, (100, 300, 200, 340), {"kind": "file", "path": "other.pdf", "page": 1})
    links.add(w.doc, 0, (100, 400, 200, 440), {"kind": "page", "page": 1, "x": 100, "y": 200, "zoom": 2})
    asked = []
    monkeypatch.setattr(links_ui, "confirm_open", lambda parent, title, q, what: asked.append(what) or False)
    w.set_tool("Select")
    w.cv._follow_link(0, (150, 320))
    assert asked and asked[0].endswith("other.pdf") and len(w.documents()) == 1
    w.cv._follow_link(0, (150, 420))
    assert w.cv.current_page() == 1 and w.cv.zoom == pytest.approx(2 * 96 / 72)
    top = w.cv._to_pdf(1, w.cv.mapToScene(QtCore.QPoint(0, 0)))
    assert top[1] == pytest.approx(200, abs=3)
    monkeypatch.setattr(links_ui, "confirm_open", lambda *a: True)
    w.cv.goto_page(0)
    w.cv._follow_link(0, (150, 320))
    assert w.doc.path.endswith("other.pdf") and w.cv.current_page() == 1


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_text_boxes_count_once_as_markups_and_page_text_stays_in_place(tmp_path, rotation):
    path = str(tmp_path / "t.pdf")
    d = fitz.open()
    p = d.new_page()
    p.insert_text((50, 80), "zebra crossing")
    p.set_rotation(rotation)
    expected = p.search_for("zebra")[0]
    d.save(path)
    doc = Document(path)
    doc.add_text(0, (100, 200, 300, 240), "zebra note")
    hits = list(textsearch.search_page(doc._page(0), textsearch.pattern("zebra")))
    assert [h["kind"] for h in hits] == ["text", "markup"]
    quad = fitz.Quad(*hits[0]["quads"][0])
    assert tuple(quad.rect) == pytest.approx(tuple(expected), abs=1)
