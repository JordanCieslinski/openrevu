"""Text boxes and callouts: resizing, font size, the editor, and the properties new markups take."""
import math

import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, Qt

from openrevu import markup_shapes
from openrevu.core import Document
from openrevu.quick import editor, textbox
from openrevu.quick.backend import Backend

from conftest import PAGES, Hand, make_pdf, pump

pages = pytest.mark.parametrize("opened", PAGES, indirect=True, ids=lambda o: "-".join(map(str, o.values())) or "plain")
WORDS = "Verify every dimension on site before any material is ordered"


def add_text(b, rect=(100, 100, 260, 180), words=WORDS):
    b.setTool("text")
    Hand(b).drag(rect[:2], rect[2:])
    b._text["filling"] = False                  # 12 pt, as a box placed with a click has
    b.commitText(words)
    b.setTool("select")
    Hand(b).click((rect[0] + 10, rect[1] + 8))
    assert b.selection["count"] == 1
    return box(b)


def box(b, pno=0):
    return next(m for m in b.document.markups(page_no=pno) if m.kind == "FreeText")


def size(m):
    return textbox.style(m)[0]


def fits(m):
    """The box is at least as big as its text needs."""
    font_size, pad, font = textbox.style(m)
    r = m.rect
    w, h = (r.height, r.width) if textbox.sideways(m) else (r.width, r.height)
    least_w, least_h = textbox.needed(m.comment, font, font_size, pad, w)
    return least_w <= w + .01 and least_h <= h + .01


def snug(m):
    font_size, pad, font = textbox.style(m)
    r = m.rect
    w, h = (r.height, r.width) if textbox.sideways(m) else (r.width, r.height)
    return (w, h) == pytest.approx(textbox.snug(m.comment, font, font_size, pad, w), abs=1)


def lines(m):
    font_size, pad, font = textbox.style(m)
    return markup_shapes._wrap(m.comment, font, font_size, m.rect.width - 2 * pad)


def drag_handle(b, handle, by):
    r = box(b).rect
    fx, fy = editor.HANDLES[handle]
    start = (r.x0 + fx * r.width, r.y0 + fy * r.height)
    Hand(b).drag(start, (start[0] + by[0], start[1] + by[1]))


@pages
def test_a_corner_scales_the_box_and_its_text_together(opened):
    m = add_text(opened)
    before, was, words = fitz.Rect(m.rect), size(m), lines(m)
    assert len(opened.overlay["handles"]) == 8 and was == 12
    steps = len(opened.document._undo)
    drag_handle(opened, 4, (before.width * .5, before.height * .5))       # bottom right, half again
    m = box(opened)
    assert size(m) == 18 and len(opened.document._undo) == steps + 1
    r = m.rect
    assert (r.x0, r.y0) == pytest.approx((before.x0, before.y0), abs=.5)
    assert (r.width - 4) / (before.width - 4) == pytest.approx(1.5, rel=.02)
    assert (r.height - 4) / (before.height - 4) == pytest.approx(1.5, rel=.02)
    assert lines(m) == words and fits(m)
    drag_handle(opened, 0, (r.width / 3, r.height / 3))                   # top left, inwards
    m = box(opened)
    assert size(m) == 12 and (m.rect.x1, m.rect.y1) == pytest.approx((r.x1, r.y1), abs=.5)
    opened.run("undo")
    opened.run("undo")
    assert size(box(opened)) == was and tuple(box(opened).rect) == pytest.approx(tuple(before), abs=.5)


@pages
def test_sides_rewrap_and_nothing_is_clipped(opened):
    m = add_text(opened, (60, 60, 360, 100))
    before = fitz.Rect(m.rect)
    drag_handle(opened, 3, (-190, 0))                                    # right side, much narrower
    m = box(opened)
    assert size(m) == 12 and len(lines(m)) > 2 and fits(m)
    assert m.rect.x0 == pytest.approx(before.x0, abs=.5) and m.rect.height > before.height
    drag_handle(opened, 5, (0, -500))                                    # bottom up past the text
    assert fits(box(opened))
    drag_handle(opened, 3, (-500, 0))                                    # narrower than the longest word
    m = box(opened)
    assert fits(m) and all(word in " ".join(lines(m)).split() for word in WORDS.split())
    bottom = box(opened).rect.y1
    drag_handle(opened, 1, (0, 40))                                      # top side: the bottom stays
    assert box(opened).rect.y1 == pytest.approx(bottom, abs=.5) and fits(box(opened))


def test_the_corner_preview_stretches_the_box(opened):
    add_text(opened)
    r = box(opened).rect
    hand = Hand(opened)
    opened.press(*hand.at((r.x1, r.y1)), 0)
    opened.pointerMoved(*hand.at((r.x1 + r.width, r.y1 + r.height)))
    floating = opened.view.floating
    assert floating["source"] and floating["pw"] == pytest.approx(2 * (r.width + 4), rel=.1)
    assert opened.overlay["label"] == "24 pt"
    opened.escape()
    assert not opened.view.floating["source"] and size(box(opened)) == 12 and tuple(box(opened).rect) == tuple(r)


def test_font_size_from_the_inspector_grows_the_box(opened):
    add_text(opened)
    assert opened.selection["fontSize"] == 12
    steps = len(opened.document._undo)
    opened.setSelectionProperty("fontsize", 36)
    m = box(opened)
    assert size(m) == 36 and fits(m) and len(opened.document._undo) == steps + 1
    opened.setSelectionProperty("fontsize", 36)
    assert len(opened.document._undo) == steps + 1
    opened.setSelectionProperty("fontsize", 8)
    assert snug(box(opened))
    drag_handle(opened, 5, (0, 100))                                     # made taller by hand: it stays so
    tall = box(opened).rect.height
    opened.setSelectionProperty("fontsize", 6)
    assert box(opened).rect.height == pytest.approx(tall)


def test_font_size_of_several(opened):
    add_text(opened)
    add_text(opened, (300, 100, 420, 150), "two")
    opened.setTool("rectangle")
    Hand(opened).drag((100, 300), (160, 340))
    opened.setTool("select")
    opened.run("selectAll")
    assert opened.selection["count"] == 3 and opened.selection["fontSize"] == 12
    steps = len(opened.document._undo)
    opened.setSelectionProperty("fontsize", 24)
    assert len(opened.document._undo) == steps + 1
    boxes = [m for m in opened.document.markups() if m.kind == "FreeText"]
    assert [size(m) for m in boxes] == [24, 24] and all(map(fits, boxes))


@pages
def test_a_callout_resizes_as_one_and_its_leader_follows(opened):
    hand = Hand(opened)
    opened.setTool("callout")
    hand.click((110, 300))
    hand.drag((160, 120), (260, 160))
    opened.commitText("See detail four for the flashing")
    opened.setTool("select")
    m = box(opened)
    hand.click((m.rect.x0 + 10, m.rect.y0 + 8))
    assert opened.selection["kind"] == "Callout" and opened.selection["one"] and len(opened.overlay["handles"]) == 8
    assert opened.selection["fontSize"] == 11

    def leader():
        return next(x for x in opened.document.markups() if x.kind == "Line")

    def joined():
        assert leader().points()[0] == pytest.approx(textbox.anchor(box(opened), leader().points()[-1]), abs=.6)
        assert leader().points()[-1] == pytest.approx((110, 300), abs=1)

    steps = len(opened.document._undo)
    drag_handle(opened, 4, (box(opened).rect.width * 4 / 11, box(opened).rect.height * 4 / 11))
    assert size(box(opened)) == 15 and len(opened.document._undo) == steps + 1
    joined()
    drag_handle(opened, 7, (60, 0))
    joined()
    opened.setSelectionProperty("fontsize", 36)
    assert fits(box(opened))
    joined()
    opened.doubleClick(*hand.at((box(opened).rect.x0 + 10, box(opened).rect.y0 + 8)))
    opened.commitText("See detail four for the flashing, and detail five for the counterflashing at the parapet")
    assert fits(box(opened))
    joined()


@pytest.mark.parametrize("opened", [{}, {"rotation": 90}], indirect=True, ids=["plain", "rotated"])
def test_sizes_survive_saving_and_reopening(opened, tmp_path):
    add_text(opened)
    drag_handle(opened, 4, (80, 40))
    m = box(opened)
    wanted = size(m), tuple(m.rect)
    path = str(tmp_path / "kept.pdf")
    opened.saveAs(path)
    again = next(x for x in Document(path).markups() if x.kind == "FreeText")
    assert (size(again), tuple(again.rect)) == (wanted[0], pytest.approx(wanted[1], abs=.5))
    assert textbox.is_box(again) and fits(again)
    # the words are inside the box on the page as drawn
    with fitz.open(path) as doc:
        page = doc[0]
        pix = page.get_pixmap(clip=fitz.Rect(again.rect))
        red = sum(1 for y in range(pix.height) for x in range(pix.width)
                  if pix.pixel(x, y)[0] > 180 and pix.pixel(x, y)[1] < 100)
        assert red > 50


def test_a_text_box_from_another_program_is_adopted_when_it_is_resized(backend, tmp_path):
    path = make_pdf(tmp_path / "plan.pdf")
    doc = fitz.open(path)
    doc[0].add_freetext_annot((100, 100, 260, 150), "made elsewhere", fontsize=14)
    doc.saveIncr()
    doc.close()
    backend.openFile(path)
    backend.view.fit_page()
    backend.setTool("select")
    Hand(backend).click((110, 108))
    assert backend.selection["fontSize"] == 14
    drag_handle(backend, 3, (-80, 0))
    assert fits(box(backend)) and size(box(backend)) == 14


def test_set_as_default_is_per_type_and_keeps_across_sessions(opened, tmp_path, monkeypatch):
    hand = Hand(opened)
    add_text(opened)
    opened.setSelectionProperty("color", [0.0, 0.0, 1.0])
    opened.setSelectionProperty("fontsize", 18)
    opened.setSelectionProperty("fill", [1.0, 1.0, 0.0])
    opened.setSelectionProperty("subject", "Renamed")               # the name plays no part
    assert opened.selection["canDefault"]
    opened.setAsDefault()
    opened.setTool("rectangle")
    hand.drag((300, 250), (360, 300))
    opened.setTool("select")
    hand.click((300, 275))
    for name, value in (("color", [0.0, 0.5, 0.0]), ("fill", [1.0, 0.0, 0.0]), ("width", 4.0), ("opacity", 0.5)):
        opened.setSelectionProperty(name, value)
    opened.setAsDefault()
    steps = len(opened.document._undo)
    opened.setTool("rectangle")
    hand.drag((400, 250), (460, 300))
    m = opened.document.markups()[-1]
    assert len(opened.document._undo) == steps + 1                   # drawn and styled in one step
    assert list(m.annot.colors["stroke"]) == pytest.approx([0, .5, 0], abs=.01)
    assert list(m.annot.colors["fill"]) == [1, 0, 0] and m.annot.border["width"] == 4
    assert m.annot.opacity == pytest.approx(.5)
    opened.setTool("text")
    hand.click((300, 100))
    assert opened.textEdit["size"] == 18 and opened.textEdit["color"] == "#0000ff"
    assert opened.textEdit["fill"] == "#ffff00"
    opened.commitText("new one")
    new = [x for x in opened.document.markups() if x.comment == "new one"][0]
    assert size(new) == 18 and markup_shapes._da(opened.document.doc, new.xref)[1] == (0, 0, 1)
    opened.setTool("ellipse")                                        # another type is as it was
    hand.drag((100, 300), (160, 340))
    assert list(opened.document.markups()[-1].annot.colors["stroke"]) == [1, 0, 0]
    opened.setTool("callout")
    hand.click((100, 380))
    hand.drag((200, 320), (300, 350))
    assert opened.textEdit["size"] == 11


def test_a_callouts_defaults_apply_to_box_and_leader(opened, tmp_path):
    hand = Hand(opened)

    def draw(tip, a, z, words):
        opened.setTool("callout")
        hand.click(tip)
        hand.drag(a, z)
        opened.commitText(words)

    draw((100, 300), (150, 100), (250, 140), "first")
    opened.setTool("select")
    hand.click((160, 108))
    opened.setSelectionProperty("color", [0.0, 0.0, 1.0])
    opened.setSelectionProperty("opacity", 0.5)
    opened.setSelectionProperty("fontsize", 16)
    opened.setAsDefault()
    steps = len(opened.document._undo)
    draw((300, 330), (270, 180), (350, 220), "second one")
    assert len(opened.document._undo) == steps + 1

    def check(doc):
        new = next(m for m in doc.markups() if m.kind == "FreeText" and m.comment == "second one")
        leader = [m for m in doc.markups() if m.kind == "Line"][-1]
        assert size(new) == 16 and fits(new)
        assert markup_shapes._da(doc.doc, new.xref)[1] == (0, 0, 1)
        assert list(leader.annot.colors["stroke"]) == [0, 0, 1]
        assert new.annot.opacity == pytest.approx(.5) and leader.annot.opacity == pytest.approx(.5)
        assert textbox.is_leader(leader, new)

    check(opened.document)
    path = str(tmp_path / "callout.pdf")
    opened.saveAs(path)
    check(Document(path))


def test_defaults_of_a_line_an_arrow_and_text_marks(opened):
    hand = Hand(opened)
    opened.setTool("arrow")
    hand.drag((100, 100), (200, 100))
    opened.setTool("line")
    hand.drag((100, 140), (200, 140))
    kinds = [editor.type_of(m) for m in opened.document.markups()]
    assert kinds == ["arrow", "line"]
    opened.setTool("area")
    for p in [(300, 100), (380, 100), (380, 180)]:
        hand.click(p)
    opened.finish()
    opened.setTool("select")
    hand.click((370, 160))
    opened.setSelectionProperty("color", [0.0, 0.0, 0.0])
    opened.setAsDefault()
    assert opened.settings.get("default/area")["color"] == [0, 0, 0]
    opened.setTool("area")
    for p in [(300, 250), (380, 250), (380, 330)]:
        hand.click(p)
    opened.finish()
    areas = [m for m in opened.document.markups() if m.measurement()]
    assert [list(m.annot.colors["stroke"]) for m in areas[-1:]] == [[0, 0, 0]]


def test_settings_are_stored_under_quick(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from openrevu.quick import settings
    stored = str(tmp_path / "s.ini")
    monkeypatch.delenv("OPENREVU_NO_SETTINGS")
    monkeypatch.setattr(settings, "QSettings", lambda *a: QSettings(stored, QSettings.Format.IniFormat))
    first = Backend()
    first.appearance = "dark"
    first.settings.set("default/rectangle", {"width": 3.0})
    first.settings._store.sync()
    first.shutdown()
    second = Backend()
    assert second.appearance == "dark" and second._defaults("rectangle") == {"width": 3.0}
    second.shutdown()
    assert all(k.startswith("quick/") for k in QSettings(stored, QSettings.Format.IniFormat).allKeys())


def test_without_settings_nothing_is_written(monkeypatch):
    b = Backend()
    assert b.settings._store is None
    b.shutdown()


def test_the_editor_and_the_font_size_field(window):
    w, b = window, window.backend
    b.setTool("text")
    w.hand.click((100, 100))
    w.settle()
    editor_ = next(w.items(lambda i: i.property("placeholderText") == "Type, then click outside"))
    assert editor_.property("font").pixelSize() == 96
    assert editor_.scale() == pytest.approx(b.view.zoom / 8)
    assert 100 < editor_.width() / 8 < 160 and editor_.height() / 8 < 25       # one line, for the hint
    for letter in "hello":
        from PySide6.QtTest import QTest
        QTest.keyClick(w.root, letter)
    w.key(Qt.Key_Return, Qt.ShiftModifier)
    QTest.keyClick(w.root, "x")
    # lines are spaced as the page will space them: 1.2 x the size
    quick = editor_.property("textDocument")
    blocks = quick.textDocument()
    assert blocks.firstBlock().blockFormat().lineHeight() == pytest.approx(1.2 * 12 * 8)
    assert editor_.property("contentHeight") == pytest.approx(2 * 1.2 * 12 * 8, abs=2)
    w.key(Qt.Key_Backspace)
    w.key(Qt.Key_Backspace)
    shown = editor_.width() / 8, editor_.height() / 8
    assert shown[0] < 40 and shown[1] < 25                  # it follows what is typed
    w.key(Qt.Key_Return)
    assert (box(b).rect.width, box(b).rect.height) == pytest.approx(shown, abs=1.5)
    b.setTool("select")
    w.hand.click((110, 108))
    w.settle(30)
    field = w.root.findChild(QObject, "fontSize")
    assert field.property("value") == "12 pt"
    w.click(w.centre(field))
    w.key(Qt.Key_A, Qt.ControlModifier)
    from PySide6.QtTest import QTest
    for letter in "24":
        QTest.keyClick(w.root, letter)
    w.key(Qt.Key_Return)
    assert size(box(b)) == 24
    w.click(w.centre(next(w.items(
        lambda i: i.property("text") == "Set as Default"))))
    assert b.settings.get("default/text")["fontsize"] == 24


@pages
@pytest.mark.parametrize("words, count", [("Hello", 1), ("Hello\nthere", 2), (WORDS, 2)])
def test_a_new_box_fits_its_text(opened, words, count):
    m = add_text(opened, (60, 60, 360, 330), words)          # dragged far too large
    r = m.rect
    assert (r.x0, r.y0) == pytest.approx((60, 60), abs=.5) and snug(m) and len(lines(m)) == count
    assert r.height < 20 * count and (r.width < 40 if "ello" in words else r.width <= 300.5)
    opened.run("undo")
    assert not opened.document.markups()


def edit(b, words):
    r = box(b).rect
    b.setTool("select")
    b.doubleClick(*Hand(b).at((r.x0 + 6, r.y0 + 6)))
    assert b.textEdit["active"]
    b.setDraftText(words)
    drawn = b.draftSize
    b.commitText(words)
    return drawn


@pages
def test_editing_keeps_the_fit(opened):
    add_text(opened, (60, 60, 360, 330), "Hello")
    drawn = edit(opened, "Hello there, everyone")
    m = box(opened)
    assert snug(m) and len(lines(m)) == 1 and drawn[:2] == pytest.approx([m.rect.width, m.rect.height], abs=1)
    edit(opened, WORDS * 3)                                  # a long text wraps, inside the page
    m = box(opened)
    assert len(lines(m)) > 2 and fits(m) and m.rect.x1 <= opened.document.doc[0].rect.x1
    edit(opened, "Ok")
    assert snug(box(opened)) and box(opened).rect.width < 30


def test_a_box_made_larger_by_hand_keeps_its_size(opened):
    add_text(opened, (60, 60, 360, 330), "Hello")
    drag_handle(opened, 3, (100, 0))
    drag_handle(opened, 5, (0, 60))
    r = fitz.Rect(box(opened).rect)
    edit(opened, "Hi")
    assert tuple(box(opened).rect) == pytest.approx(tuple(r), abs=.5)


def test_larger_letters_do_not_break_a_line(opened):
    add_text(opened, (60, 60, 360, 330), "Hello there")
    opened.setSelectionProperty("fontsize", 36)
    m = box(opened)
    assert snug(m) and len(lines(m)) == 1


def test_a_callout_fits_its_text(opened):
    hand = Hand(opened)
    opened.setTool("callout")
    hand.click((400, 300))
    hand.drag((60, 60), (300, 200))
    opened.commitText("See 4")
    m = box(opened)
    assert snug(m) and m.rect.width < 45
    leader = next(x for x in opened.document.markups() if x.kind == "Line")
    assert leader.points()[0] == pytest.approx(textbox.anchor(m, (400, 300)), abs=.6)


@pytest.mark.parametrize("words", ["Hello", "A"])
def test_a_small_box_can_be_moved_and_still_resized(opened, words):
    add_text(opened, (60, 60, 360, 330), words)
    opened.setTool("pan")
    hand, r = Hand(opened), fitz.Rect(box(opened).rect)
    middle = ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    hand.drag(middle, (middle[0] + 50, middle[1] + 40))      # by its words, not by a handle
    m = box(opened)
    assert size(m) == 12 and (m.rect.x0, m.rect.y0) == pytest.approx((r.x0 + 50, r.y0 + 40), abs=1)
    assert m.rect.width == pytest.approx(r.width, abs=.5)
    x, y = opened.view.page_to_screen(0, (m.rect.x1, m.rect.y1))
    opened.press(x + 7, y + 7, 0)                            # the corner handle, just off the box
    opened.pointerMoved(x + 47, y + 47)
    opened.release(x + 47, y + 47)
    assert size(box(opened)) > 12


@pages
@pytest.mark.parametrize("words", ["Hello", "Hello\nthere", WORDS])
def test_dragged_text_fills_the_area(opened, words):
    opened.setTool("text")
    Hand(opened).drag((60, 60), (360, 200))
    opened.setDraftText(words)
    drawn = opened.draftSize
    opened.commitText(words)
    m = box(opened)
    r = m.rect
    assert (r.x0, r.y0) == pytest.approx((60, 60), abs=.5) and fits(m) and size(m) == drawn[2]
    assert 200 < r.width <= 300.5 or 90 < r.height <= 140.5
    assert r.width <= 300.5 and r.height <= 140.5
    font_size, pad, font = textbox.style(m)
    bigger = textbox.snug(words, font, font_size + 1, pad, 299)
    assert bigger[0] > 299 or bigger[1] > 140                # as large as it can be
    assert drawn[:2] == pytest.approx([r.width, r.height], abs=1)
    drag_handle_from = fitz.Rect(r)
    drag_handle(opened, 4, (-r.width / 2, -r.height / 2))    # and it can be resized afterwards
    assert size(box(opened)) == pytest.approx(font_size / 2, abs=1.5) and box(opened).rect.width < drag_handle_from.width


def test_a_click_gives_ordinary_letters_and_a_small_area_readable_ones(opened):
    opened.setTool("text")
    Hand(opened).click((60, 60))
    opened.commitText("Hello")
    assert size(box(opened)) == 12
    opened.run("undo")
    opened.setTool("text")
    Hand(opened).drag((60, 60), (110, 80))
    opened.commitText(WORDS)
    assert size(box(opened)) == textbox.SMALL and fits(box(opened))


def test_words_that_just_fit_stay_on_one_line(window):
    """The last letter may reach past its own width, most of all an f in Arial, the font on Windows."""
    from PySide6.QtTest import QTest
    w, b = window, window.backend
    b.setTool("text")
    w.hand.drag((60, 60), (360, 160))
    w.settle()
    typed = next(w.items(lambda i: i.property("placeholderText") == "Type, then click outside"))
    for text in ("fjord f", "Hello ther", "waffle f", "Off"):
        typed.setProperty("text", text)
        w.settle(1)
        assert typed.property("lineCount") == 1, text


def test_the_letters_change_size_while_typing(window):
    from PySide6.QtTest import QTest
    w, b = window, window.backend
    b.setTool("text")
    w.hand.drag((60, 60), (360, 160))
    w.settle()
    typed = next(w.items(lambda i: i.property("placeholderText") == "Type, then click outside"))
    sizes = []
    for letter in "Hello there everyone":
        QTest.keyClick(w.root, letter)
        w.settle(1)
        sizes.append(b.draftSize[2])
        assert typed.property("contentHeight") * typed.scale() / b.view.zoom <= 100
    assert sizes[0] > 60 and sizes[-1] < sizes[0] and typed.property("text") == "Hello there everyone"
    shown = typed.width() * typed.scale() / b.view.zoom
    w.key(Qt.Key_Return)
    m = box(b)
    assert size(m) == sizes[-1] and m.rect.width == pytest.approx(shown, abs=1)
    w.settle()
    undone = b.document
    b.run("undo")
    assert not undone.markups()
