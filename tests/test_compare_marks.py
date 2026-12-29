"""Compare Documents (changes as cloud markups), alignment, and their windows."""
import random
import time

import pymupdf as fitz
import pytest

pytest.importorskip("numpy")

from openrevu import align, compare_marks as cm  # noqa: E402
from openrevu.core import Document  # noqa: E402

W, H = 612, 792
LINE = (300, 700, 500, 700)


def sheet(w=W, h=H, *, shift=(0, 0), skew=0, seed=1, line=True, text_at=(100, 500), color=(0, 0, 0), number="A-101"):
    """A page of boxes, one separate line and a note; optionally moved and turned about its middle."""
    d = fitz.open()
    p = d.new_page(width=w, height=h)
    rnd = random.Random(seed)
    middle, m = fitz.Point(w / 2, h / 2), fitz.Matrix(skew)

    def at(x, y):
        return (fitz.Point(x, y) - middle) * m + middle + fitz.Point(shift)

    s = p.new_shape()
    for _ in range(30):
        x, y = rnd.uniform(50, w - 180), rnd.uniform(50, h - 330)
        a, b = rnd.uniform(20, 120), rnd.uniform(20, 120)
        corners = [at(x, y), at(x + a, y), at(x + a, y + b), at(x, y + b)]
        for k in range(4):
            s.draw_line(corners[k], corners[(k + 1) % 4])
    s.finish(width=1, color=(0, 0, 0))
    if line:
        s.draw_line(at(*LINE[:2]), at(*LINE[2:]))
        s.finish(width=1, color=color)
    s.commit()
    p.insert_text(at(*text_at), "ROOM 101 OFFICE", fontsize=14, morph=(at(*text_at), fitz.Matrix(-skew)))
    p.insert_text(at(400, 750), number, fontsize=28, morph=(at(400, 750), fitz.Matrix(-skew)))
    return d


def near(rect, want, tol=4):
    return all(abs(a - b) <= tol for a, b in zip(rect, want))


def compare_one(a, b, **settings):
    result, = cm.compare(a, b, [(0, 0)], settings)
    return result


def test_no_change_says_so():
    r = compare_one(sheet(), sheet())
    assert r["status"] == "unchanged" and r["regions"] == [] and cm.summary([r]) == "No differences found."


def test_a_removed_line_is_found_where_it_was():
    r = compare_one(sheet(), sheet(line=False))
    (rect, kind), = r["regions"]
    assert kind == "removed" and near(rect, (300, 699.5, 500, 700.5))


def test_moved_text_is_removed_in_one_place_and_added_in_the_other():
    r = compare_one(sheet(), sheet(text_at=(100, 640)))
    found = sorted(r["regions"], key=lambda x: x[0][1])
    assert [k for _, k in found] == ["removed", "added"]
    assert near(found[0][0], (101, 490, 225, 501)) and near(found[1][0], (101, 630, 225, 641))


def test_a_change_of_colour_is_found():
    r = compare_one(sheet(), sheet(color=(1, 0, 0)))
    (rect, kind), = r["regions"]
    assert kind == "changed" and near(rect, (300, 699.5, 500, 700.5))


@pytest.mark.parametrize("shift, skew", [((23, -17), 0), ((-31, 12), -2.3)])
def test_a_shifted_and_turned_scan_is_lined_up_first(shift, skew):
    old, new = sheet(), sheet(shift=shift, skew=skew, line=False)
    r = compare_one(old, new)
    matrix = fitz.Matrix(*r["matrix"])
    middle = fitz.Point(W / 2, H / 2)
    for p in (fitz.Point(60, 60), fitz.Point(550, 700), fitz.Point(300, 400)):
        want = (p - middle) * fitz.Matrix(skew) + middle + fitz.Point(shift)
        assert abs(p * matrix - want) < 1.5
    (rect, kind), = r["regions"]
    mid = (fitz.Point(400, 700) - middle) * fitz.Matrix(skew) + middle + fitz.Point(shift)
    assert kind == "removed" and fitz.Rect(rect).contains(mid) and fitz.Rect(rect).width == pytest.approx(200, abs=5)


def test_a_scanned_picture_is_lined_up_too():
    def scan(doc):
        pix = doc[0].get_pixmap(dpi=150, colorspace=fitz.csGRAY)
        out = fitz.open()
        out.new_page(width=W, height=H).insert_image(fitz.Rect(0, 0, W, H), pixmap=pix)
        return out
    r = compare_one(scan(sheet()), scan(sheet(shift=(14, 9), skew=1.2, line=False)))
    assert r["status"] == "changed" and len(r["regions"]) == 1 and r["regions"][0][1] == "removed"


def test_unrelated_sheets_are_not_compared_and_never_called_the_same():
    r = compare_one(sheet(seed=1), sheet(seed=7, number="S-900", text_at=(300, 100), line=False))
    assert r["status"] == "unaligned" and r["regions"] == []
    text = cm.summary([r])
    assert "could not be lined up" in text and "No differences" not in text


def test_rotated_and_cropped_pages(tmp_path):
    old, new = sheet(), sheet(line=False)
    for d in (old, new):
        d[0].set_cropbox(fitz.Rect(20, 30, 600, 780))
        d[0].set_rotation(90)
    r = compare_one(old, new)
    (rect, kind), = r["regions"]
    page = new[0]
    want = fitz.Rect(LINE[0] - 20, LINE[1] - 30 - .5, LINE[2] - 20, LINE[3] - 30 + .5) * page.rotation_matrix
    assert kind == "removed" and near(rect, want.normalize())
    path = str(tmp_path / "new.pdf")
    new.save(path)
    doc = Document(path)
    cm.apply(doc, [r])
    (_page, _n, m), = cm.tagged(doc)
    assert m.rect.contains(fitz.Rect(rect)) and m.rect.width < rect[2] - rect[0] + 30 and m.rect.height < rect[3] - rect[1] + 30


def test_ignored_areas_margin_and_minimum_size():
    a, b = sheet(), sheet(line=False)
    for settings in (dict(ignore=[(290, 690, 510, 710)]), dict(margin=100)):
        assert compare_one(a, b, **settings)["regions"] == []
    r = compare_one(a, b, min_size=300)
    assert r["regions"] == [] and r["small"] == 1
    assert "below the minimum size" in cm.summary([r]) and "No differences" not in cm.summary([r])


def test_markups_are_compared_only_when_asked():
    a, b = sheet(), sheet()
    b[0].add_rect_annot(fitz.Rect(100, 200, 200, 260))
    assert compare_one(a, b)["regions"] == []
    assert compare_one(a, b, annots=True)["regions"]


def test_a_large_sheet_stays_within_a_bounded_size():
    import tracemalloc
    a, b = sheet(2592, 3456), sheet(2592, 3456, line=False)
    tracemalloc.start()
    try:
        r = compare_one(a, b, align="none")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(r["regions"]) == 1 and peak < 450e6


@pytest.mark.parametrize("shift", [(2.5, 0), (-2, 3)])
def test_a_shift_of_a_few_points_on_a_large_sheet_is_lined_up(shift):
    old = sheet(2592, 3456)
    r = compare_one(old, sheet(2592, 3456, shift=shift))
    assert r["regions"] == [] and abs(r["matrix"][4] - shift[0]) < .8 and abs(r["matrix"][5] - shift[1]) < .8
    r = compare_one(old, sheet(2592, 3456, shift=shift, line=False))
    (rect, kind), = r["regions"]
    assert kind == "removed" and near(rect, fitz.Rect(300, 699.5, 500, 700.5) + shift * 2)


def test_a_large_sheet_in_place_is_not_moved():
    r = compare_one(sheet(2592, 3456), sheet(2592, 3456, line=False, text_at=(100, 640)))
    assert r["matrix"] == (1, 0, 0, 1, 0, 0) and len(r["regions"]) == 3


@pytest.mark.parametrize("sensitivity", ["normal", "low"])
@pytest.mark.parametrize("before, after", [("12'-6\"", "12'-8\""), ("3", "8")])
def test_a_changed_dimension_is_marked_on_the_digit(before, after, sensitivity):
    def plan(text):
        d = sheet()
        d[0].insert_text((320, 730), text, fontsize=6)
        return d
    r = compare_one(plan(before), plan(after), sensitivity=sensitivity, min_size=40, speck=8)
    assert r["status"] == "changed"
    (rect, kind), = r["regions"]
    word = next(w for w in plan(after)[0].get_text("words") if w[4] == after)
    assert kind == "changed" and fitz.Rect(rect).intersects(fitz.Rect(word[:4])) and rect[2] - rect[0] < 40
    assert compare_one(plan(before), plan(after), ignore=[(310, 715, 380, 740)])["regions"] == []


def test_the_hidden_text_of_a_scan_is_not_compared():
    a, b = sheet(), sheet()
    a[0].insert_text((300, 600), "OCR ONE", render_mode=3)
    b[0].insert_text((300, 600), "OCR TWO", render_mode=3)
    assert compare_one(a, b)["regions"] == []


def test_three_points():
    m = fitz.Matrix(30) * fitz.Matrix(1.5, 1.5) * fitz.Matrix(1, 0, 0, 1, 40, -20)
    pts = [fitz.Point(10, 10), fitz.Point(500, 40), fitz.Point(80, 600)]
    found = align.from_points(pts, [p * m for p in pts])
    assert all(abs(a - b) < 1e-4 for a, b in zip(found, m))
    with pytest.raises(ValueError, match="second sheet are on one line"):
        align.from_points(pts, [fitz.Point(0, 0), fitz.Point(100, 100), fitz.Point(200, 201)])
    with pytest.raises(ValueError, match="first sheet are on one line"):
        align.from_points([pts[0], pts[0], pts[1]], pts)
    with pytest.raises(ValueError, match="same order"):
        align.from_points(pts, [fitz.Point(-p.x, p.y) for p in pts])


def test_pairs_by_sheet_number_or_order():
    assert cm.pair_pages([0, 1, 2], [0, 1, 2], ["A-1", "A-2", "S-1"], ["S-1", "A-3", "A-1"]) == [
        (2, 0), (None, 1), (0, 2), (1, None)]
    assert cm.pair_pages([3, 4], [0], ["", "", "", "", ""], [""], "order") == [(3, 0), (4, None)]


def test_results_are_one_undo_step_and_a_second_run_replaces_them(tmp_path):
    old, new = sheet(), sheet(line=False, text_at=(100, 640))
    path = str(tmp_path / "new.pdf")
    new.save(path)
    doc = Document(path)
    mine = doc.add_rect(0, fitz.Rect(10, 10, 40, 40)).xref
    results = cm.compare(old, fitz.open(path), [(0, 0)])
    done = cm.apply(doc, results, color=(0, 0, 1), subject="Rev B", old_name="old.pdf")
    assert done == {"added": 3, "removed": 0, "locked": 0}
    marks = [m for _p, _n, m in cm.tagged(doc)]
    assert [m.subject for m in marks] == ["Rev B"] * 3
    assert sorted(m.comment.split()[0] for m in marks) == ["Added", "Removed", "Removed"]
    assert len(doc.markups()) == 4
    marks[0].set_status("Accepted")
    # it survives a save, and running again replaces rather than adds
    doc.save()
    doc = Document(path)
    assert len(cm.tagged(doc)) == 3
    again = cm.compare(old, fitz.open(path), [(0, 0)])
    assert len(again[0]["regions"]) == 3                        # the old clouds are not seen as changes
    assert len(cm.compare(old, fitz.open(path), [(0, 0)], {"annots": True})[0]["regions"]) == 4     # but mine is
    done = cm.apply(doc, again)
    assert done == {"added": 3, "removed": 3, "locked": 0} and len(cm.tagged(doc)) == 3
    assert doc.undo() and [m.subject for _p, _n, m in cm.tagged(doc)] == ["Rev B"] * 3
    assert doc.redo() and len(doc.markups()) == 4
    assert doc.undo() and doc.undo() is False
    assert mine


def test_a_locked_cloud_is_kept(tmp_path):
    doc = Document()
    doc.doc.insert_pdf(sheet(line=False))
    results = cm.compare(sheet(), doc.doc, [(0, 0)])
    cm.apply(doc, results)
    (_p, _n, m), = cm.tagged(doc)
    doc.doc.xref_set_key(m.xref, "F", str(m.annot.flags | fitz.PDF_ANNOT_IS_LOCKED))
    assert cm.apply(doc, results) == {"added": 1, "removed": 0, "locked": 1}


def test_comparing_some_sheets_leaves_the_clouds_on_the_others():
    doc = Document()
    for _ in range(2):
        doc.doc.insert_pdf(sheet(line=False))
    both = fitz.open()
    for _ in range(2):
        both.insert_pdf(sheet())
    cm.apply(doc, cm.compare(both, fitz.open("pdf", doc.doc.tobytes()), [(0, 0), (1, 1)]))
    cm.apply(doc, cm.compare(both, fitz.open("pdf", doc.doc.tobytes()), [(1, 1)]))
    assert [p for p, _n, _m in cm.tagged(doc)] == [0, 1]


def test_a_page_that_fails_is_reported():
    r = cm.compare(sheet(), sheet(), [(0, 0), (5, 0)])
    assert r[1]["status"] == "failed" and "could not be compared" in cm.summary(r)
    assert "No differences" not in cm.summary(r)


# ---- the windows ----
@pytest.fixture
def app():
    from PyQt5.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def pump(app, seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


@pytest.fixture
def files(tmp_path):
    def two(path, *docs):
        out = fitz.open()
        for d in docs:
            out.insert_pdf(d)
        out.save(path)
        return str(path)
    return (two(tmp_path / "old.pdf", sheet(), sheet(seed=3, number="A-102")),
            two(tmp_path / "new.pdf", sheet(seed=3, number="A-102"), sheet(line=False), sheet(seed=5, number="A-103")))


def test_compare_documents_in_the_window(app, files, monkeypatch):
    from openrevu import compare_ui
    from openrevu.gui import Main
    old, new = files
    before = open(old, "rb").read(), open(new, "rb").read()
    w = Main(old)
    w.resize(1300, 900)
    w.show()
    pump(app)
    assert any(a.text() == "Compare documents…" for a in w.findChildren(type(w.act_snap)))
    dlg = compare_ui.CompareDialog(w, new_path=new)
    assert [(p[0], p[1]) for p in dlg.pairs] == [(1, 0), (0, 1), (None, 2)]
    dlg.set_pair(2, 1)                              # corrected by hand: the new sheet A-103 against old A-102
    assert [(p[0], p[1]) for p in dlg.pairs] == [(None, 0), (0, 1), (1, 2)]
    dlg.set_pair(0, 1)
    assert [(p[0], p[1]) for p in dlg.pairs] == [(1, 0), (0, 1), (None, 2)]
    dlg.run()                                       # the real worker process
    report = w.compare_report
    assert [r["status"] for r in report.results] == ["unchanged", "changed", "added"]
    assert "1 sheet(s) only in the new set" in report.summary.text()
    assert (open(old, "rb").read(), open(new, "rb").read()) == before
    assert w.doc.path == new and w.doc.modified
    (page, _n, mark), = cm.tagged(w.doc)
    assert page == 1 and mark.subject == "Change" and mark.comment.startswith("Removed")
    assert w.mk_table.rowCount() == 1
    report.step(1)
    pump(app)
    assert w.cv.selected.xref == mark.xref and "Change 1 of 1" in report.status.text()
    report.table.selectRow(1)
    report.side_by_side()
    pump(app, .5)
    assert w.split_open
    left, right = (p.canvas() for p in w.panes)
    assert (left.doc.path, right.doc.path) == (old, new) and (left.current_page(), right.current_page()) == (0, 1)
    w.show_canvas(right)
    w.undo()
    assert cm.tagged(right.doc) == []
    # after the old version was closed, side by side reads it again instead of bringing back the closed one
    w.close_split()
    closed = next(c for c in w.canvases() if c.doc.path == old).doc
    w.close_view(next(c for c in w.canvases() if c.doc is closed), every_view=True)
    report.table.selectRow(1)
    report.side_by_side()
    pump(app, .5)
    assert report.old is not closed and w.split_open and {c.doc.path for c in w.canvases()} == {old, new}
    w.close_split()
    right = next(c for c in w.canvases() if c.doc.path == new)
    right.doc.modified = False
    w.close_view(right, every_view=True)
    report.side_by_side()
    assert "closed" in report.status.text() and [c.doc.path for c in w.canvases()] == [old]
    for d in {c.doc for c in w.canvases()}:
        d.modified = False
    w.close()


def test_points_are_picked_with_snapping_and_checked(app):
    from openrevu import compare_ui
    from PyQt5 import QtWidgets
    d = fitz.open()
    p = d.new_page(width=600, height=400)
    p.draw_rect(fitz.Rect(100, 80, 500, 320), width=1)
    p.set_rotation(90)
    box = fitz.Rect(100, 80, 500, 320) * p.rotation_matrix
    box.normalize()
    parent = QtWidgets.QWidget()
    dlg = compare_ui.PointsDialog(parent, p, p, "a", "b")
    dlg.resize(1100, 700)
    dlg.show()
    pump(app)
    ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
    for picker in dlg.pickers:
        for corner in (box.tl, box.tr, box.br):
            picker.add_point(corner + (1.5, -1.5))
        assert [tuple(round(v, 2) for v in q) for q in picker.points] == [
            tuple(round(v, 2) for v in q) for q in (box.tl, box.tr, box.br)]
    assert ok.isEnabled()
    dlg.pickers[1].points[2] = (dlg.pickers[1].points[0] + dlg.pickers[1].points[1]) / 2
    dlg._update()
    assert not ok.isEnabled() and "on one line" in dlg.status.text()
    dlg.close()


def test_snapping_on_a_scan_finds_the_crossing(app):
    from openrevu import compare_ui
    from PyQt5 import QtWidgets
    d = fitz.open()
    p = d.new_page(width=600, height=400)
    p.draw_line((100, 200), (300, 200), width=2)
    p.draw_line((200, 100), (200, 300), width=2)
    scan = fitz.open()
    q = scan.new_page(width=600, height=400)
    q.insert_image(q.rect, pixmap=p.get_pixmap(dpi=200))
    picker = compare_ui.PagePicker(q)
    picker.resize(800, 600)
    picker.show()
    pump(app)
    assert abs(picker.snapped(fitz.Point(203, 197)) - fitz.Point(200, 200)) < 1


@pytest.mark.parametrize("was, now, found", [((1, 0, 0), (0, 0, 1), 1), ((0, 0, 0), (0, 0.6, 0), 1), ((0, 0.6, 0), (0, 0, 0), 1),
                                             ((1, 0, 0), (0.9, 0.05, 0.05), 0), ((1, 0, 0), (1, 0, 0), 0)])
def test_a_line_in_another_colour_is_a_change(was, now, found):
    docs = []
    for color in (was, now):
        d = fitz.open()
        page = d.new_page(width=400, height=300)
        page.draw_rect((20, 20, 380, 280), width=1)
        page.draw_line((100, 150), (250, 150), color=color, width=2)
        docs.append(d)
    r = cm.compare_page(docs[0][0], docs[1][0], fitz.Matrix(1, 1), {})
    assert len(r["regions"]) == found


@pytest.mark.parametrize("border", [True, False])
@pytest.mark.parametrize("angle, scale", [(0, .97), (-1.5, .97), (1, 1.03), (0, .5)])
def test_a_resized_and_turned_print_lines_up_exactly(angle, scale, border):
    rnd = random.Random(4)
    boxes = [(x := 60 + rnd.random() * 700, y := 60 + rnd.random() * 440, x + 60 + rnd.random() * 120, y + 50 + rnd.random() * 90)
             for _ in range(14)]
    turned = fitz.Matrix(scale, scale) * fitz.Matrix(angle)
    truth = fitz.Matrix(turned.a, turned.b, turned.c, turned.d, 12, 20)
    docs = []
    for m in (truth, fitz.Matrix(1, 1)):
        d = fitz.open()
        page = d.new_page(width=1000, height=700)
        for i, box in enumerate(boxes + [(30, 30, 970, 670)] * border):
            page.draw_quad(fitz.Rect(box).quad * m, width=1)
        for y in range(80, 600, 55):                                 # evenly spaced lines: easy to lock on to the wrong one
            page.draw_line(fitz.Point(40, y) * m, fitz.Point(960, y) * m, width=.4)
        docs.append(d)
    found = align.auto(docs[0][0], docs[1][0])
    assert found is not None
    for corner in ((40, 40), (960, 40), (40, 660), (960, 660)):
        assert abs(fitz.Point(corner) * truth * found - fitz.Point(corner)) < .7


def test_a_replaced_digit_is_a_change_even_if_it_only_adds_ink():
    docs = []
    for text in ("DOOR 113", "DOOR 118"):
        d = fitz.open()
        page = d.new_page(width=600, height=400)
        page.draw_rect((20, 20, 580, 380))
        page.insert_text((100, 200), text, fontsize=40)
        docs.append(d)
    r = cm.compare_page(docs[0][0], docs[1][0], fitz.Matrix(1, 1), {})
    assert [kind for _box, kind in r["regions"]] == ["changed"]
