"""Cut, copy and paste of markups."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, Qt

from openrevu.core import Document
from openrevu.quick import clip

from conftest import PAGES, Hand, make_pdf, pump

pages = pytest.mark.parametrize("opened", PAGES, indirect=True, ids=lambda o: "-".join(map(str, o.values())) or "plain")
CTRL = Qt.ControlModifier


@pytest.fixture(autouse=True)
def empty():
    clip.clipboard, clip.latest = None, ""


def kinds(b, pno=0):
    return sorted(m.kind for m in b.document.markups(page_no=pno))


def draw(b, tool, start, end):
    b.setTool(tool)
    Hand(b).drag(start, end)


def select_all(b):
    b.setTool("pan")
    b.run("selectAll")


def point_at(b, point, pno=0):
    b.pointerMoved(*Hand(b).at(point, pno))


@pages
def test_every_kind_is_pasted_as_it_was(opened):
    b = opened
    for n, tool in enumerate(("rectangle", "ellipse", "line", "arrow", "cloud", "highlight", "pen")):
        draw(b, tool, (70 + 40 * n, 70), (100 + 40 * n, 100))
    draw(b, "text", (70, 120), (200, 150))
    b.commitText("Hello")
    b.setTool("callout")
    Hand(b).click((80, 260))
    Hand(b).drag((120, 180), (220, 210))
    b.commitText("See 4")
    b.setTool("length")
    Hand(b).drag((250, 200), (350, 200))
    select_all(b)
    before = {m.xref: m for m in b.document.markups()}
    was = sorted((m.kind, m.subject, m.comment, *(round(v) for v in m.rect)) for m in before.values())
    b.pointerLeft()
    b.run("copy")
    b.run("pasteInPlace")
    new = [m for m in b.document.markups() if m.xref not in before]
    assert sorted((m.kind, m.subject, m.comment, *(round(v) for v in m.rect)) for m in new) == was
    assert b.selection["count"] == len(before)
    b.run("undo")                                            # one step
    assert len(b.document.markups()) == len(before)


def test_paste_goes_to_the_pointer_and_stays_on_the_page(opened):
    b = opened
    draw(b, "rectangle", (100, 100), (140, 120))
    select_all(b)
    b.run("copy")
    point_at(b, (300, 200))
    b.run("paste")
    r = b.document.markups()[-1].rect
    assert ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) == pytest.approx((300, 200), abs=1)
    b.run("paste")                                           # again, without moving: beside it
    again = b.document.markups()[-1].rect
    assert again.x0 - r.x0 == pytest.approx(14, abs=1)
    point_at(b, (598, 398))
    b.run("paste")
    r = b.document.markups()[-1].rect
    assert r.x1 <= 600.5 and r.y1 <= 400.5


def test_a_group_keeps_its_places_and_a_callout_stays_one(opened):
    b = opened
    b.setTool("callout")
    Hand(b).click((80, 260))
    Hand(b).drag((120, 180), (220, 210))
    b.commitText("See 4")
    b.clearSelection()
    b.setTool("pan")
    m = next(m for m in b.document.markups() if m.kind == "FreeText")
    middle = (m.rect.x0 + m.rect.x1) / 2, (m.rect.y0 + m.rect.y1) / 2
    Hand(b).click(middle)
    b.run("copy")
    point_at(b, (400, 200))
    b.run("paste")
    assert b.selection["kind"] == "Callout" and b.selection["one"]
    b.run("delete")
    assert kinds(b) == ["FreeText", "Line"]                  # the first one is not tied to the copy


def test_cut_moves_to_another_page_and_another_file(backend, tmp_path):
    b = backend
    b.openFile(make_pdf(tmp_path / "one.pdf", pages=2))
    draw(b, "rectangle", (100, 100), (140, 120))
    draw(b, "ellipse", (200, 100), (240, 120))
    select_all(b)
    b.run("cut")
    assert not b.document.markups()
    b.pointerLeft()
    b.view.go_to(1)
    b.run("paste")
    assert kinds(b, 1) == ["Circle", "Square"] and not b.document.markups(page_no=0)
    b.openFile(make_pdf(tmp_path / "two.pdf"))
    b.run("paste")
    assert kinds(b) == ["Circle", "Square"]
    b.saveAs(str(tmp_path / "saved.pdf"))
    assert sorted(m.kind for m in Document(str(tmp_path / "saved.pdf")).markups()) == ["Circle", "Square"]


def test_measurements_keep_value_look_and_label(opened):
    b = opened
    b.setTool("area")
    for p in [(100, 100), (200, 100), (200, 200), (100, 200)]:
        Hand(b).click(p)
    b.finish()
    b.setTool("count")
    Hand(b).click((300, 300))
    select_all(b)
    b.run("copy")
    b.pointerLeft()
    b.run("pasteInPlace")
    found = b.document.markups()
    values = sorted(str(m.measurement()) for m in found)
    assert len(found) == 4 and values[0] == values[1] and values[2] == values[3]
    labels = [c.annot.info["content"] for m in found for c in m._children_markups() if c.subject == "Label"]
    assert len(labels) == 2 and labels[0] == labels[1]


def test_a_stamp_is_copied(opened):
    b = opened
    pix = fitz.Pixmap(fitz.csRGB, (0, 0, 20, 10), False)
    pix.clear_with(90)
    page = b.document._page(0)
    page.add_stamp_annot(fitz.Rect(100, 100, 200, 150), stamp=pix)
    select_all(b)
    b.run("copy")
    point_at(b, (300, 250))
    b.run("paste")
    assert kinds(b) == ["Stamp", "Stamp"]
    b.run("duplicate")
    assert kinds(b) == ["Stamp"] * 3


def test_the_keys_and_the_page_list(window):
    w, b = window, window.backend
    b.setTool("rectangle")
    w.hand.drag((100, 100), (140, 120))
    w.settle()
    w.key(Qt.Key_C, CTRL)
    w.click(w.centre(next(w.items(lambda i: i.metaObject().className().startswith("Sidebar") is False
                                  and i.property("number") == "2"))))      # its thumbnail takes the keys
    w.settle(20)
    count = b.document.page_count
    w.key(Qt.Key_V, CTRL)
    assert b.document.page_count == count and kinds(b, 1) == ["Square"]
    w.key(Qt.Key_X, CTRL)


def test_nothing_copied(opened):
    said = []
    opened.message.connect(said.append)
    opened.run("paste")
    opened.run("copy")
    opened.run("cut")
    assert said == ["Copy a markup first."] and not opened.modified
