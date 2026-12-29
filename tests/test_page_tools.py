"""Flatten and unflatten, stamping many pages, flipping and the page views."""
import base64
import os

import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W

from openrevu import flattening, flip, page_clip, page_tools_ui, stamp_pages, views
from openrevu.core import Document
from openrevu.gui import Main
from openrevu.stamp_library import Stamp, StampLibrary

QT = QtCore.Qt
COST = base64.b64encode(b'{"Cost": "secretcost"}').decode()
SECRETS = ("secretnote", "secretreply", COST)


def make(rotation=0, crop=False):
    d = Document()
    page = d.doc.new_page(width=600, height=800)
    page.insert_text((72, 100), "Base drawing text")
    page.draw_rect((50, 50, 300, 300), fill=(0.8, 0.9, 1))
    if crop:
        page.set_cropbox(fitz.Rect(20, 30, 580, 770))
    page.set_rotation(rotation)
    d._invalidate_pages()
    d.add_column("Cost")
    d.add_rect(0, (60, 60, 200, 160), fill=(1, 1, 0), opacity=0.4)
    d.add_highlight(0, (70, 90, 180, 105))
    d.add_note(0, (250, 200), "secretnote")
    d.add_text(0, (100, 200, 250, 240), "hello box")
    d.add_callout(0, (300, 300, 420, 340), "callme", (250, 420))
    d.add_stamp(0, (300, 100, 460, 150))
    d.add_length(0, [(100, 500), (300, 500)])
    d.add_area(0, [(100, 550), (300, 550), (200, 650)])
    d.add_cloud_plus(0, [(350, 450), (480, 450), (480, 560), (350, 560)], "cloud text", (380, 600, 500, 640))
    d.add_highlighter(0, [(60, 700), (250, 720)])
    d.add_freehand(0, [(300, 700), (350, 720), (400, 690)])
    rect = d.markups()[0]
    d.add_reply(rect, "secretreply")
    d.markups()[0].set_custom("Cost", "secretcost")
    d._reopen(d._snapshot())          # draw as a file that was opened does
    d.clear_history()
    return d


def pixels(d, pno=0):
    return d.doc[pno].get_pixmap(dpi=72)


def reopened(d, pno=0):
    """The page drawn from a new copy: MuPDF scales an image it has decoded for a larger view a little differently."""
    with fitz.open("pdf", d.doc.tobytes()) as copy:
        return copy[pno].get_pixmap(dpi=72)


def differing(a, b, tolerance=8):
    assert (a.width, a.height) == (b.width, b.height)
    x, y = a.samples, b.samples
    return 0 if x == y else sum(abs(p - q) > tolerance for p, q in zip(x, y))


def facts(d, pno=0):
    return [(m.kind, m.subject, m.comment, m.custom(), m.measurement(), m.replies()) for m in d.markups(page_no=pno)]


def found_in(path, password=None):
    """Which of the secrets are anywhere in the saved file, in any object or decoded stream."""
    with fitz.open(path) as d:
        if password:
            assert d.authenticate(password)
        text = []
        for x in range(1, d.xref_length()):
            text.append(d.xref_object(x))
            if d.xref_is_stream(x):
                text.append(d.xref_stream(x).decode("latin-1"))
    text = " ".join(text)
    return [s for s in SECRETS if s in text or s.encode().hex().upper() in text.upper()]


def saved(d, tmp_path, name, password=None):
    path = str(tmp_path / name)
    d.save_encrypted(path, password) if password else d.save(path)
    return Document(path, password), path


# ---------- flatten and unflatten ----------
@pytest.mark.parametrize("rotation,crop", [(0, False), (90, False), (180, False), (270, True)])
def test_flatten_looks_the_same_and_unflatten_restores(rotation, crop):
    d = make(rotation, crop)
    before, content, info = pixels(d), d.doc[0].read_contents(), facts(d)
    result = flattening.flatten(d, recoverable=True)
    assert result["markups"] and not list(d.doc[0].annots())
    assert differing(before, pixels(d), 40) < 100          # anti-aliasing only
    assert flattening.unflatten(d) == result["markups"]
    assert differing(before, pixels(d), 0) == 0
    assert d.doc[0].read_contents() == content and facts(d) == info


@pytest.mark.parametrize("password", [None, "pw"])
def test_unflatten_after_save_and_reopen(tmp_path, password):
    d = make(90)
    before, info = pixels(d), facts(d)
    flattening.flatten(d, recoverable=True)
    again, path = saved(d, tmp_path, "r.pdf", password)
    assert found_in(path, password) == list(SECRETS)        # the originals are in the file, as the dialog says
    assert flattening.unflatten(again)
    assert differing(before, pixels(again), 0) == 0 and facts(again) == info
    third, _ = saved(again, tmp_path, "r2.pdf", password)
    assert facts(third) == info and not flattening.restorable(third)


@pytest.mark.parametrize("password", [None, "pw"])
def test_permanent_flatten_leaves_nothing_to_recover(tmp_path, password):
    d = make()
    flattening.flatten(d, recoverable=True)
    flattening.unflatten(d)
    flattening.flatten(d)
    again, path = saved(d, tmp_path, "p.pdf", password)
    assert found_in(path, password) == [] and not flattening.restorable(again) and not again.markups()
    with pytest.raises(ValueError, match="nothing to unflatten"):
        flattening.unflatten(again)


def test_making_earlier_flattening_permanent(tmp_path):
    d = make()
    flattening.flatten(d, recoverable=True)
    d.add_rect(0, (10, 10, 30, 30))
    assert flattening.flatten(d, forget_earlier=True)["forgotten"]
    _, path = saved(d, tmp_path, "f.pdf")
    assert found_in(path) == []
    d = make()
    flattening.flatten(d, recoverable=True)
    d.flatten()                                            # the command-line flatten
    assert found_in(saved(d, tmp_path, "c.pdf")[1]) == []


def test_chosen_kinds_selection_and_layers():
    d = make()
    before, content, total = pixels(d), d.doc[0].read_contents(), len(d.markups())
    flattening.flatten(d, kinds={"measure"}, recoverable=True)
    assert len(d.markups()) == total - 2 and not any(m.measurement() for m in d.markups())
    note = next(m for m in d.markups() if m.comment == "secretnote")
    assert flattening.flatten(d, xrefs=[note.xref], recoverable=True)["markups"] == 1
    flattening.flatten(d, recoverable=True)
    assert not d.markups()
    flattening.unflatten(d)
    assert len(d.markups()) == total and differing(before, pixels(d), 0) == 0 and d.doc[0].read_contents() == content


def test_locked_and_redaction_marks_stay():
    d = make()
    from openrevu.markup_shapes import set_locked
    d.mark_redaction(0, (10, 10, 30, 30))
    set_locked(d.markups()[0])
    result = flattening.flatten(d)
    assert result["locked"] == 1 and sorted(m.kind for m in d.markups()) == ["Redact", "Square"]
    revision = len(d._undo)
    with pytest.raises(ValueError, match="nothing to flatten"):
        flattening.flatten(d)
    assert len(d._undo) == revision


def test_one_undo_step_each_way():
    d = make()
    before, info, steps = pixels(d), facts(d), len(d._undo)
    flattening.flatten(d, recoverable=True)
    assert len(d._undo) == steps + 1
    d.undo()
    assert facts(d) == info and not flattening.restorable(d) and differing(before, pixels(d), 0) == 0
    d.redo()
    flattening.unflatten(d)
    d.undo()
    assert not d.markups() and flattening.restorable(d)


def test_page_moves_duplicates_extract_and_split(tmp_path):
    d = make()
    before = pixels(d)
    d.doc.new_page()
    flattening.flatten(d, recoverable=True)
    d.move_page(0, 1)
    page_clip.duplicate(d, [1])
    assert list(flattening.restorable(d)) == [1, 2]
    page_clip.extract(d, [1], tmp_path / "ex.pdf")
    part = d.split(str(tmp_path / "parts"), ranges=[(1, 1)])[0]
    for path in (tmp_path / "ex.pdf", part):
        other = Document(str(path))
        assert flattening.unflatten(other) and differing(before, pixels(other), 0) == 0
    flattening.unflatten(d, [2])
    d.markups(page_no=2)[0].move(30, 30)
    assert differing(before, pixels(d, 1), 40) < 100          # the other copy is untouched
    flattening.unflatten(d, [1])
    assert differing(before, pixels(d, 1), 0) == 0
    names = [m.annot.info["id"] for m in d.markups()]
    assert len(names) == len(set(names))
    again, _ = saved(d, tmp_path, "dup.pdf")
    assert len(again.markups(page_no=1)) == len(again.markups(page_no=2)) > 5


def test_rotate_and_watermark_afterwards_still_restore(tmp_path):
    d = make()
    info = facts(d)
    flattening.flatten(d, recoverable=True)
    d.rotate_pages([0], 90)
    d.watermark("WM")
    d.optimize(str(tmp_path / "o.pdf"))
    for doc in (d, Document(str(tmp_path / "o.pdf"))):
        flattening.unflatten(doc)
        assert facts(doc) == info


def test_rewritten_page_is_refused_and_nothing_changes():
    d = make()
    flattening.flatten(d, recoverable=True)
    d.grayscale()
    before, steps = pixels(d), len(d._undo)
    with pytest.raises(ValueError, match="cannot be restored"):
        flattening.unflatten(d)
    assert len(d._undo) == steps and differing(before, pixels(d), 0) == 0


@pytest.mark.parametrize("recoverable", [False, True])
def test_redaction_removes_kept_originals(tmp_path, recoverable):
    d = make()
    flattening.flatten(d, recoverable=recoverable)
    assert d.mark_redaction_text("secretreply") == (1 if recoverable else 0)
    if recoverable:
        d.apply_redactions()
        assert not flattening.restorable(d) and found_in(saved(d, tmp_path, "x.pdf")[1]) == []


def test_form_fields_flatten_on_chosen_pages(tmp_path):
    d = Document()
    for n, value in enumerate(("hiddenvalue", "keptvalue")):
        page = d.doc.new_page()
        w = fitz.Widget()
        w.field_name, w.field_type, w.field_value = f"f{n}", fitz.PDF_WIDGET_TYPE_TEXT, value
        w.rect = fitz.Rect(50, 50, 250, 80)
        page.add_widget(w)
    d._invalidate_pages()
    before = pixels(d)
    result = flattening.flatten(d, pages=[0], widgets=True, recoverable=True)
    assert result["fields"] == 1 and not list(d.doc[0].widgets()) and differing(before, pixels(d), 40) < 100
    assert [w.field_value for w in d.doc[1].widgets()] == ["keptvalue"]
    assert not flattening.restorable(d)
    again, path = saved(d, tmp_path, "w.pdf")
    with fitz.open(path) as pdf:
        objects = " ".join(pdf.xref_object(x) for x in range(1, pdf.xref_length()))
    assert "hiddenvalue" not in objects and "(f0)" not in objects and "keptvalue" in objects


# ---------- stamps on many pages ----------
def plain(sizes, rotations):
    d = Document()
    for (w, h), rotation in zip(sizes, rotations):
        d.doc.new_page(width=w, height=h).set_rotation(rotation)
    d._invalidate_pages()
    return d


SIZES, TURNS = [(600, 800), (600, 800), (1000, 700), (200, 100)], [0, 90, 270, 0]


@pytest.mark.parametrize("position", ["tl", "tr", "bl", "br", "center"])
def test_stamp_many_pages(tmp_path, position):
    library = StampLibrary(str(tmp_path / "stamps"))
    library.add(Stamp("Sheet", lines=("PAGE {page}",)))
    d = plain(SIZES, TURNS)
    steps = len(d._undo)
    assert stamp_pages.stamp_pages(d, range(4), name="Sheet", library=library, position=position, margin=20) == 4
    assert len(d._undo) == steps + 1
    for pno in range(4):
        (m,) = d.markups(page_no=pno)
        page, r = d.doc[pno].rect, m.rect
        assert m.comment == f"PAGE {pno + 1}" and page.contains(r)
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        if position == "center":
            assert abs(cx - page.width / 2) < 1 and abs(cy - page.height / 2) < 1
        else:
            assert abs((r.y0 if "t" in position else page.height - r.y1) - min(20, page.height / 4)) < 1.5
            gap = r.x0 if "l" in position else page.width - r.x1
            assert abs(gap - min(20, page.width / 4, page.height / 4)) < 1.5
    d.undo()
    assert not d.markups()


def test_stamp_as_placed_and_text_stamps():
    d = plain(SIZES, TURNS)
    d.add_stamp(0, (420, 730, 580, 778), "DRAFT")
    source = d.markups()[0]
    n = stamp_pages.stamp_pages(d, range(4), text="DRAFT", position="same", source=(0, source.rect))
    assert n == 3 and len(d.markups(page_no=0)) == 1
    for pno in (1, 2, 3):
        r, page = d.markups(page_no=pno)[0].rect, d.doc[pno].rect
        assert r.width > r.height and page.contains(r)        # upright on rotated pages
        if pno < 3:
            assert abs((page.width - r.x1) - 20) < 2 and abs((page.height - r.y1) - 22) < 2
    with pytest.raises(ValueError, match="select a stamp"):
        stamp_pages.stamp_pages(d, [1], text="DRAFT", position="same")


# ---------- flip ----------
def pump(ms=30):
    QtTest.QTest.qWait(ms)


@pytest.fixture
def window(monkeypatch, tmp_path):
    opened = []

    def start(d=None):
        if d is None:
            d = plain([(600, 800)] * 5, [0] * 5)
        path = str(tmp_path / f"w{len(opened)}.pdf")
        d.save(path)
        w = Main(path)
        w.resize(1400, 900)
        w.show()
        pump()
        opened.append(w)
        return w

    yield start
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a: W.QMessageBox.Discard)
    for w in opened:
        w.close()
        w.deleteLater()
    pump()


def shapes(rotation=0):
    d = plain([(600, 800)], [rotation])
    d.add_line(0, (50, 50), (150, 90), arrow=True)
    d.add_polyline(0, [(60, 120), (120, 130), (140, 200)])
    d.add_polygon(0, [(200, 60), (300, 70), (210, 160)])
    d.add_cloud_polygon(0, [(320, 60), (420, 60), (330, 180)])
    d.add_arc(0, (50, 250), (100, 220), (160, 260))
    d.add_freehand(0, [(200, 250), (230, 300), (300, 260)])
    d.add_rect(0, (380, 220, 450, 270))
    d.add_length(0, [(60, 350), (260, 380)])
    d.add_area(0, [(300, 320), (420, 330), (320, 430)])
    d.add_text(0, (60, 450, 200, 480), "READ ME")
    return d


def geometry(d):
    out = []
    for m in d.markups():
        pts = m.points()
        if m.kind == "Ink":
            pts = [p for st in pts for p in st]
        out.append([round(v, 1) for p in pts for v in p] or [round(v, 1) for v in m.rect])
    return out


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("horizontal", [True, False])
def test_flip_group_as_one_and_back(window, rotation, horizontal):
    w = window(shapes(rotation))
    cv = w.cv
    cv.select_all()
    before, values = geometry(w.doc), [m.measurement() for m in w.doc.markups()]
    pix, steps = pixels(w.doc), len(w.doc._undo)
    assert cv.flip_selection(horizontal)
    assert len(w.doc._undo) == steps + 1 and geometry(w.doc) != before
    assert [m.measurement() for m in w.doc.markups()] == values
    line = next(m for m in w.doc.markups() if m.kind == "Line" and not m.measurement())
    box = next(m for m in w.doc.markups() if m.comment == "READ ME")
    assert box.rect.width == pytest.approx(140, abs=1) if not rotation % 180 else box.rect.width > 0
    total = line.points()[0][0 if horizontal else 1] + before[0][0 if horizontal else 1]
    cv.select_all()
    assert cv.flip_selection(horizontal)
    assert geometry(w.doc) == before and total > 0
    assert differing(pix, pixels(w.doc), 40) < 200
    w.undo()
    w.undo()
    assert geometry(w.doc) == before


def test_flip_refuses_locked_and_text_marks(window):
    d = plain([(600, 800)], [0])
    d.add_highlight(0, (10, 10, 100, 30))
    d.add_line(0, (50, 50), (150, 90))
    w = window(d)
    cv = w.cv
    cv.select(w.doc.markups()[0])
    assert not cv.flip_selection() and "cannot be flipped" in w.statusBar().currentMessage()
    from openrevu.markup_shapes import set_locked
    set_locked(w.doc.markups()[1])
    cv.invalidate()
    cv.select(w.doc.markups()[1])
    before = geometry(w.doc)
    assert not cv.flip_selection() and geometry(w.doc) == before


def test_flip_callout_and_cloud_plus_and_image(window, tmp_path):
    d = plain([(600, 800)], [0])
    d.add_callout(0, (300, 300, 420, 340), "callme", (250, 420))
    image = fitz.Pixmap(fitz.csRGB, (0, 0, 40, 20), False)
    image.set_rect(fitz.IRect(0, 0, 40, 20), (0, 0, 255))
    image.set_rect(fitz.IRect(0, 0, 20, 20), (255, 0, 0))
    image.save(str(tmp_path / "half.png"))
    d.add_image_stamp(0, (50, 50, 130, 90), str(tmp_path / "half.png"))
    d.add_cloud_plus(0, [(100, 500), (200, 500), (200, 580), (100, 580)], "note", (260, 620, 380, 660))
    w = window(d)
    cv, doc = w.cv, w.doc
    box, leader, picture = doc.markups()[:3]
    cv.select(leader)
    rect = box.rect
    assert cv.flip_selection(True)
    box, leader = doc.markups()[:2]
    assert box.rect == rect and leader.points()[1][0] == pytest.approx(2 * 360 - 250, abs=0.5)
    picture = next(m for m in doc.markups() if m.kind == "Stamp")
    assert pixels(doc).pixel(60, 70) == (255, 0, 0)
    cv.select(picture)
    assert cv.flip_selection(True)
    assert pixels(doc).pixel(60, 70) == (0, 0, 255) and pixels(doc).pixel(120, 70) == (255, 0, 0)
    cloud = next(m for m in doc.markups() if m.subject == "Cloud+")
    cv.select(cloud)
    assert cv.flip_selection(True)
    cloud = next(m for m in doc.markups() if m.subject == "Cloud+")
    text = next(m for m in doc.markups() if m.subject == "Cloud+ text")
    assert text.rect.x1 < cloud.rect.x0 + 20 and text.comment == "note"


# ---------- the window ----------
def action(w, *path):
    menu, found = w.menuBar(), None
    for part in path:
        found = next(a for a in menu.actions() if a.text().replace("&", "") == part)
        menu = found.menu()
    return found


def test_flatten_and_unflatten_from_the_menus(window, monkeypatch):
    w = window(make())
    count, pix = len(w.doc.markups()), reopened(w.doc)

    def accept(dialog):
        dialog.recoverable.setChecked(True)
        return W.QDialog.Accepted

    monkeypatch.setattr(page_tools_ui.FlattenDialog, "exec_", accept)
    w.cv.select_all()
    action(w, "Document", "Flatten markups").trigger()
    assert not w.doc.markups() and "Flattened" in w.statusBar().currentMessage()
    monkeypatch.setattr(page_tools_ui.UnflattenDialog, "exec_", lambda self: W.QDialog.Accepted)
    action(w, "Document", "Unflatten…").trigger()
    assert len(w.doc.markups()) == count and differing(pix, reopened(w.doc), 0) == 0

    w.cv.select(next(m for m in w.doc.markups() if m.comment == "secretnote"))
    menu = w.build_context_menu(w.cv.selected, 0, (0, 0))
    assert "Flatten selected…" in {a.text() for a in menu.actions()}
    w.cv.select(next(m for m in w.doc.markups() if m.kind == "Polygon" and m.measurement()))
    assert "Flip horizontally" in {a.text() for a in w.build_context_menu(w.cv.selected, 0, (0, 0)).actions()}
    w.cv.select(next(m for m in w.doc.markups() if m.comment == "secretnote"))
    next(a for a in menu.actions() if a.text() == "Flatten selected…").trigger()
    assert len(w.doc.markups()) == count - 1


def test_stamp_pages_from_the_window(window, monkeypatch):
    w = window()
    seen = []

    def accept(dialog):
        seen.append(dialog.stamp.currentText())
        return W.QDialog.Accepted

    monkeypatch.setattr(page_tools_ui.StampPagesDialog, "exec_", accept)
    action(w, "Document", "Stamp pages", "Apply stamp to pages…").trigger()
    assert [len(w.doc.markups(page_no=p)) for p in range(5)] == [1] * 5
    items = [w.w_stamp.itemText(i) for i in range(w.w_stamp.count())]
    assert items[-2:] == ["Apply to pages…", "Manage stamps…"]
    w.w_stamp.activated.emit(items.index("Apply to pages…"))
    pump()
    assert len(seen) == 2 and len(w.doc.markups(page_no=4)) == 2


@pytest.mark.parametrize("mode", ["two", "cover"])
def test_two_pages_side_by_side(window, mode):
    w = window()
    cv = w.cv
    action(w, "View", "Page layout", views.LAYOUTS[mode]).trigger()
    pump()
    r = cv._rects
    a, b = (0, 1) if mode == "two" else (1, 2)
    assert r[a].top() == r[b].top() and r[a].right() < r[b].left()
    if mode == "cover":
        assert r[0].left() > r[1].left() and r[0].bottom() < r[1].top()
    assert r[b].right() - r[a].left() <= cv.viewport().width()
    cv.goto_page(b)
    pump()
    assert cv.current_page() == b
    action(w, "View", "Next page").trigger()
    assert cv.current_page() == b + 1
    action(w, "View", "Previous page").trigger()
    assert cv.current_page() == a
    # a markup drawn on the right page lands there
    cv.goto_page(0)
    w.set_tool("Rectangle")
    pump()
    start, end = (cv.mapFromScene(cv._to_scene(b, p)) for p in ((100, 100), (200, 200)))
    assert cv.viewport().rect().contains(start) or mode == "cover"
    cv.goto_page(b)
    pump()
    start, end = (cv.mapFromScene(cv._to_scene(b, p)) for p in ((100, 100), (200, 200)))
    QtTest.QTest.mousePress(cv.viewport(), QT.LeftButton, pos=start)
    QtTest.QTest.mouseMove(cv.viewport(), end)
    QtTest.QTest.mouseRelease(cv.viewport(), QT.LeftButton, pos=end)
    (m,) = w.doc.markups(page_no=b)
    assert abs(m.rect.x0 - 100) < 4 and abs(m.rect.x1 - 200) < 4
    cv.set_zoom(cv.zoom * 3)
    cv.goto_page(b)
    assert cv._srect(b, (0, 0, 10, 10)).intersects(cv.mapToScene(cv.viewport().rect()).boundingRect())
    assert w.split_view(QT.Horizontal)
    pump()
    assert w.cv.page_layout == mode and w._second.canvas().page_layout == mode
    w.close_split()
    pump()
    action(w, "View", "Page layout", views.LAYOUTS["single"]).trigger()
    assert [x.left() for x in w.cv._rects] == [w.cv._rects[0].left()] * 5


def test_full_screen_and_escape(window):
    w = window(shapes())
    cv = w.cv
    action(w, "View", "Full screen").trigger()
    pump()
    assert w.isFullScreen() and w.views.full.shortcut().toString() in ("F11", "Meta+Ctrl+F")
    cv.setFocus()
    cv.select(w.doc.markups()[0])
    QtTest.QTest.keyClick(cv, QT.Key_Escape)          # first Esc deselects
    assert w.isFullScreen() and not cv.selection
    QtTest.QTest.keyClick(cv, QT.Key_Escape)
    pump()
    assert not w.isFullScreen() and not w.views.full.isChecked()


def test_presentation(window):
    w = window()
    cv = w.cv
    cv.goto_page(1)
    action(w, "View", "Presentation").trigger()
    pump()
    view = w.views.presentation
    assert view.isFullScreen() and view.pno == 1
    grabbed = view.grab().toImage()
    assert grabbed.pixelColor(2, 2).value() == 0
    assert grabbed.pixelColor(grabbed.width() // 2, grabbed.height() // 2).value() == 255
    QtTest.QTest.keyClick(view, QT.Key_Right)
    QtTest.QTest.mouseClick(view, QT.LeftButton)
    assert view.pno == 3
    QtTest.QTest.keyClick(view, QT.Key_Left)
    QtTest.QTest.keyClick(view, QT.Key_End)
    QtTest.QTest.keyClick(view, QT.Key_Right)
    assert view.pno == 4
    QtTest.QTest.keyClick(view, QT.Key_Escape)
    pump()
    assert w.views.presentation is None and cv.current_page() == 4


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("horizontal", [True, False])
def test_one_flip_is_a_mirror_image(window, rotation, horizontal):
    d = plain([(600, 600)], [rotation])
    d.add_line(0, (50, 50), (150, 90), arrow=True, width=3)
    d.add_polyline(0, [(60, 120), (120, 130), (140, 200)], width=3)
    d.add_polygon(0, [(200, 60), (300, 70), (210, 160)], width=3)
    d.add_cloud_polygon(0, [(320, 60), (420, 60), (330, 180)])
    d.add_arc(0, (50, 250), (100, 220), (160, 260))
    d.add_freehand(0, [(200, 250), (230, 300), (300, 260)])
    w = window(d)
    w.cv.select_all()
    boxes = [flip._extent(m) for m in w.doc.markups()]
    visual = fitz.Rect()
    visual.x0, visual.y0 = min(b.x0 for b in boxes), min(b.y0 for b in boxes)
    visual.x1, visual.y1 = max(b.x1 for b in boxes), max(b.y1 for b in boxes)
    total = visual.x0 + visual.x1 if horizontal else visual.y0 + visual.y1
    before = pixels(w.doc)
    assert w.cv.flip_selection(horizontal)
    after = pixels(w.doc)

    def ink(pix):
        return {(x, y) for x in range(pix.width) for y in range(pix.height) if sum(pix.pixel(x, y)) < 600}

    def near(points, others):
        grown = {(x + i, y + j) for x, y in others for i in range(-2, 3) for j in range(-2, 3)}
        return len(points - grown) / len(points)

    axis = round(total)
    want = {(axis - 1 - x, y) if horizontal else (x, axis - 1 - y) for x, y in ink(before)}
    got = ink(after)
    assert near(want, got) < 0.04 and near(got, want) < 0.04        # scallops may start at another point
    assert near(ink(before), got) > 0.2


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("horizontal", [True, False])
def test_flip_callout_of_another_program(window, rotation, horizontal):
    d = plain([(600, 600)], [rotation])
    d.add_text(0, (300, 300, 420, 340), "leader")
    x = d.markups()[0].xref
    page = d.doc[0]
    to_pdf = lambda p: fitz.Point(p) * page.derotation_matrix * ~page.transformation_matrix  # noqa: E731
    tip, knee, end = (to_pdf(p) for p in ((200, 450), (260, 320), (300, 320)))
    box = fitz.Rect(to_pdf((300, 300)), to_pdf((420, 340))).normalize()
    outer = fitz.Rect(box)
    for p in (tip, knee, end):
        outer.include_point(p)
    for key, value in (("CL", [*tip, *knee, *end]), ("Rect", list(outer)),
                       ("RD", [box.x0 - outer.x0, outer.y1 - box.y1, outer.x1 - box.x1, box.y0 - outer.y0])):
        d.doc.xref_set_key(x, key, "[%s]" % " ".join(f"{v:.3f}" for v in value))
    d.doc.xref_set_key(x, "IT", "/FreeTextCallout")
    d._page(0).load_annot(x).update()
    d._reopen(d._snapshot())
    w = window(d)

    def state():
        m = w.doc.markups()[0]
        numbers = lambda key: [float(v) for v in w.doc.doc.xref_get_key(m.xref, key)[1].strip("[]").split()]  # noqa
        return numbers("CL"), numbers("Rect"), numbers("RD"), pixels(w.doc)

    line, rect, rd, pix = state()
    w.cv.select(w.doc.markups()[0])
    assert w.cv.flip_selection(horizontal)
    line2, rect2, _rd, pix2 = state()
    assert differing(pix, pix2) > 100
    i = 0 if (rotation == 0) == horizontal else 1
    assert rect2[1 - i] == pytest.approx(rect[1 - i], abs=1.5)
    total = line[i] + line2[i]
    for k, (a, b) in enumerate(zip(line, line2)):
        assert b == pytest.approx(total - a if k % 2 == i else a, abs=1)
    # the leader's tip is drawn where /CL now says
    page = w.doc.doc[0]
    seen = fitz.Point(line2[0], line2[1]) * page.transformation_matrix * page.rotation_matrix
    assert any(sum(pix2.pixel(int(seen.x) + a, int(seen.y) + b)) < 700 for a in range(-6, 7) for b in range(-6, 7))
    w.undo()
    assert differing(pix, pixels(w.doc)) == 0


def test_two_pages_click_makes_the_right_page_current(window):
    w = window()
    cv = w.cv
    cv.set_page_layout("two")
    pump()
    cv.goto_page(0)
    pos = cv.mapFromScene(cv._rects[1].center().x(), cv._rects[0].top() + 60)
    QtTest.QTest.mouseClick(cv.viewport(), QT.LeftButton, pos=pos)
    assert cv.current_page() == 1
    cv._on_scroll()
    assert cv.current_page() == 1


def test_optimized_copy_leaves_the_open_document_usable(window, monkeypatch, tmp_path):
    w = window(shapes())
    path = str(tmp_path / "opt.pdf")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (path, "")))
    w.cv.select(w.doc.markups()[0])
    w.optimize()
    assert os.path.exists(path) and not w.doc.modified
    w.cv.select(w.doc.markups()[0])
    before = geometry(w.doc)
    assert w.cv.move_selection(10, 10) is not False and geometry(w.doc) != before


def test_the_windows_show_all_their_text(tmp_path):
    app = W.QApplication.instance() or W.QApplication([])
    path = tmp_path / 'sizes.pdf'
    with fitz.open() as d:
        d.new_page()
        d.save(path)
    doc = Document(str(path))
    doc.add_area(0, [(100, 100), (200, 100), (200, 200)])
    for dialog in (page_tools_ui.FlattenDialog(None, doc, 0),
                   page_tools_ui.StampPagesDialog(None, doc, 0, [('APPROVED', None, 'APPROVED')])):
        dialog.show()
        app.processEvents()
        assert dialog.height() > 200
        for w in dialog.findChildren((W.QLabel, W.QAbstractButton)):
            need = w.heightForWidth(w.width()) if w.hasHeightForWidth() else w.minimumSizeHint().height()
            assert not w.isVisible() or w.height() >= need, w.text()
        dialog.close()
