"""Formatting of words in text boxes and callouts: the document, then the editor in the real window."""
import base64
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W  # noqa: E402

from openrevu import markup_rich as mr, markup_shapes as ms  # noqa: E402
from openrevu.core import Document  # noqa: E402
from tests.test_markup_tools_ui import drag, double, key, marks, one, pump, win  # noqa: E402,F401

Qt = QtCore.Qt
TEXT = "alpha beta gamma\nsecond line\nthird"


def doc_with_box(tmp_path, rotation=0, crop=None, text="plain"):
    d = Document()
    page = d.doc.new_page(width=500, height=500)
    if crop:
        page.set_cropbox(fitz.Rect(*crop))
    page.set_rotation(rotation)
    d.add_text(0, (40, 40, 300, 200), text, color=(0, 0, 0))
    d.save(str(tmp_path / "a.pdf"))
    return d, box(d)


def box(d):
    return next(m for m in d.markups() if m.kind == "FreeText")


def key_of(d, name):
    return d.doc.xref_get_key(box(d).xref, name)


def pixels(d, tmp_path, name="p.pdf"):
    path = str(tmp_path / name)
    d.save(path)
    with fitz.open(path) as fresh:
        return fresh[0].get_pixmap().samples


def dark(d, tmp_path):
    return sum(1 for v in pixels(d, tmp_path)[::3] if v < 128)


def test_runs_lists_and_the_standard_keys_survive_a_reopen_as_one_step(tmp_path):
    d, m = doc_with_box(tmp_path)
    before, steps = pixels(d, tmp_path), len(d._undo)
    mr.apply(box(d), TEXT, [[6, {}], [4, {"b": True, "c": [1, 0, 0], "z": 18}], [len(TEXT) - 10, {}]], [0, 1, 2],
             spacing=1.5, valign=1, margin=6)
    assert len(d._undo) == steps + 1
    assert key_of(d, "Contents")[1] == TEXT
    rc = key_of(d, "RC")[1]
    assert "<body" in rc and "font-weight:bold" in rc and "#FF0000" in rc and "• " in rc and "1. " in rc
    assert "Helv" in key_of(d, "DA")[1]
    d.save(str(tmp_path / "b.pdf"))
    again = Document(str(tmp_path / "b.pdf"))
    state = mr.state(box(again))
    assert state["r"][1] == [4, {"b": True, "z": 18.0, "c": [1.0, 0.0, 0.0]}]
    assert (state["l"], state["sp"], state["va"], state["m"]) == ([0, 1, 2], 1.5, 1, 6.0)
    d.undo()
    assert box(d).comment == "plain" and key_of(d, "RC")[0] == "null" and pixels(d, tmp_path) == before


def test_an_ordinary_box_keeps_its_old_look(tmp_path):
    d, m = doc_with_box(tmp_path)
    before = pixels(d, tmp_path)
    mr.apply(box(d), "plain", [[5, {}]], [0])             # nothing special: not even a step
    assert key_of(d, mr.KEY)[0] == "null" and key_of(d, "RC")[0] == "null"
    again = box(d)
    again.annot.update()
    assert pixels(d, tmp_path) == before


def test_words_changed_elsewhere_drop_the_word_styles_but_keep_the_box_settings(tmp_path):
    d, m = doc_with_box(tmp_path)
    mr.apply(box(d), "one two", [[3, {"b": True}], [4, {}]], [1], spacing=2.0)
    box(d).set_comment("something else")
    state = mr.state(box(d))
    assert state["r"] == [] and state["l"] == [] and state["sp"] == 2.0
    assert "something else" in key_of(d, "RC")[1] and "bold" not in key_of(d, "RC")[1].split("<p")[1]


def test_formatting_the_whole_box_replaces_what_words_had(tmp_path):
    d, m = doc_with_box(tmp_path)
    mr.apply(box(d), "one two", [[3, {"b": True, "i": True}], [4, {}]])
    ms.format_text(box(d), bold=False)
    assert mr.state(box(d))["r"] == [[3, {"i": True}], [4, {}]]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotated_and_cropped_pages_draw_the_words_inside_the_box(tmp_path, rotation):
    d, m = doc_with_box(tmp_path, rotation, crop=(20, 30, 450, 460))
    mr.apply(box(d), "Ω 中文 ✓ wide", [[2, {"b": True}], [8, {"u": True}]], [2])
    path = str(tmp_path / "r.pdf")
    d.save(path)
    with fitz.open(path) as fresh:
        page = fresh[0]
        with_box = page.get_pixmap()
        annot = next(a for a in page.annots())
        area = (annot.rect * page.rotation_matrix).irect
        page.delete_annot(annot)
        bare = page.get_pixmap()
    changed = [(x, y) for y in range(with_box.height) for x in range(with_box.width)
               if with_box.pixel(x, y) != bare.pixel(x, y)]
    assert changed
    assert all(area.x0 - 2 <= x <= area.x1 + 2 and area.y0 - 2 <= y <= area.y1 + 2 for x, y in changed)


def test_underline_and_strikeout_are_drawn(tmp_path):
    d, m = doc_with_box(tmp_path, text="mmmmmmmm")
    mr.apply(box(d), "mmmmmmmm", [[8, {"b": False}]])
    base = dark(d, tmp_path)
    for k in "us":
        mr.apply(box(d), "mmmmmmmm", [[8, {k: True}]])
        assert dark(d, tmp_path) > base


def test_copy_paste_flatten_and_grayscale_keep_the_formatting(tmp_path):
    d, m = doc_with_box(tmp_path)
    mr.apply(box(d), "red word", [[3, {"c": [1, 0, 0]}], [5, {"b": True}]], [1])
    data = ms.copy_markup(box(d))
    json.dumps(data)
    pasted = ms.paste_markup(d, 0, data, (10, 220))
    assert mr.state(pasted)["r"][0] == [3, {"c": [1.0, 0.0, 0.0]}] and mr.state(pasted)["l"] == [1]
    d.grayscale()
    colour = mr.state(box(d))["r"][0][1]["c"]
    assert colour[0] == colour[1] == colour[2]
    pix = pixels(d, tmp_path)
    assert all(abs(pix[i] - pix[i + 1]) < 3 and abs(pix[i] - pix[i + 2]) < 3 for i in range(0, len(pix), 3))
    d.flatten()
    assert not d.markups() and pixels(d, tmp_path) == pix


def test_locked_boxes_and_other_programs_rich_text_are_left_alone(tmp_path):
    d, m = doc_with_box(tmp_path)
    ms.set_locked(box(d))
    steps = len(d._undo)
    with pytest.raises(Exception, match="(?i)lock"):
        mr.apply(box(d), "new", [[3, {"b": True}]])
    assert box(d).comment == "plain" and len(d._undo) == steps
    ms.set_locked(box(d), False)
    d.doc.xref_set_key(box(d).xref, "RC", "(<body><p>theirs</p></body>)")
    with pytest.raises(ValueError, match="rich text"):
        mr.apply(box(d), "new", [[3, {"b": True}]])


@pytest.mark.parametrize("data", [
    "not base64 !!", base64.b64encode(b"[1, 2").decode(), base64.b64encode(b"[" * 100000).decode(), "A" * 500000,
    base64.b64encode(json.dumps({"c": 0, "r": [[-5, {}]], "l": "x", "sp": 1e999, "va": 9, "m": None}).encode()).decode(),
    base64.b64encode(json.dumps({"r": [[10 ** 12, {"z": "big", "c": [1], "f": "comic"}]] * 9999}).encode()).decode()])
def test_damaged_formatting_is_ignored(tmp_path, data):
    d, m = doc_with_box(tmp_path)
    ms._write(d.doc, box(d).xref, {"t": "box"})
    d.doc.xref_set_key(box(d).xref, mr.KEY, f"({data})")
    again = box(d)
    again.annot.update()
    found = mr.state(box(d))
    assert found["r"] == [] and 0.8 <= found["sp"] <= 4 and found["va"] in (0, 1, 2)
    assert dark(d, tmp_path) > 0


def test_an_empty_or_huge_text_is_refused(tmp_path):
    d, m = doc_with_box(tmp_path)
    for text in ("  ", "x" * (mr.MAX_CHARS + 1)):
        with pytest.raises(ValueError):
            mr.apply(box(d), text, [[len(text), {"b": True}]])


# ---------- in the window ----------
def select(ed, start, length):
    c = ed.textCursor()
    c.setPosition(start)
    c.setPosition(start + length, c.KeepAnchor)
    ed.setTextCursor(c)


def new_box(w):
    w.cv.set_zoom(1.0)
    w.set_tool("Text")
    drag(w, (100, 250), (400, 380))
    return w.cv.text_editor


def test_typing_and_formatting_on_the_page_is_one_undo_step(win):
    steps = len(win.doc._undo)
    ed = new_box(win)
    assert ed is not None and ed.bar.isVisible() and len(win.doc._undo) == steps and not marks(win)
    QtTest.QTest.keyClicks(ed, "make this bold")
    select(ed, 5, 4)
    QtTest.QTest.mouseClick(ed.bar.toggles["b"], Qt.LeftButton)
    select(ed, 10, 4)
    key(ed, Qt.Key_I, Qt.ControlModifier)
    ed.bar.size.setFocus()                                  # typing a size does not finish the text
    pump()
    assert win.cv.text_editor is ed
    ed.bar.size.setValue(20)
    ed.setFocus()
    QtTest.QTest.mouseClick(ed.bar.bullets, Qt.LeftButton)
    QtTest.QTest.mouseClick(ed.bar, Qt.LeftButton)          # a press on the bar itself
    assert win.cv.text_editor is ed
    key(ed, Qt.Key_Return, Qt.ControlModifier)
    assert win.cv.text_editor is None and len(win.doc._undo) == steps + 1
    m = one(win, "Text")
    state = mr.state(m)
    assert state["text"] == "make this bold" and state["l"] == [1]
    assert state["r"] == [[5, {}], [4, {"b": True}], [1, {}], [4, {"i": True, "z": 20.0}]]
    win.undo()
    assert not marks(win)


def test_escape_and_no_text_leave_nothing(win):
    steps = len(win.doc._undo)
    ed = new_box(win)
    QtTest.QTest.keyClicks(ed, "abc")
    key(ed, Qt.Key_Escape)
    new_box(win)
    win.cv.commit_text()
    assert not marks(win) and len(win.doc._undo) == steps and win.cv.text_editor is None


def test_editing_again_shows_the_formatting_and_unchanged_text_adds_no_step(win):
    ed = new_box(win)
    QtTest.QTest.keyClicks(ed, "one two")
    select(ed, 0, 3)
    ed.toggle("s")
    ed.bar.valign.setCurrentIndex(2)
    ed.bar.valign.activated.emit(2)
    ed.bar.align.setCurrentIndex(1)
    ed.bar.align.activated.emit(1)
    ed.bar.margin.setValue(8)
    win.cv.commit_text()
    m = one(win, "Text")
    assert ms.text_format(m)["align"] == "center"
    steps = len(win.doc._undo)
    win.set_tool("Select")
    double(win, 250, 315)
    ed = win.cv.text_editor
    assert ed is not None and ed.box["va"] == 2 and ed.box["m"] == 8
    select(ed, 0, 1)
    assert ed.current()["s"]
    win.cv.commit_text()
    assert len(win.doc._undo) == steps
    double(win, 250, 315)
    select(win.cv.text_editor, 4, 3)
    win.cv.text_editor.toggle("u")
    win.cv.commit_text()
    assert len(win.doc._undo) == steps + 1
    assert mr.state(one(win, "Text"))["r"] == [[3, {"s": True}], [1, {}], [3, {"u": True}]]


def test_numbered_list_over_several_lines_and_zoom_while_typing(win):
    ed = new_box(win)
    QtTest.QTest.keyClicks(ed, "a")
    key(ed, Qt.Key_Return)
    QtTest.QTest.keyClicks(ed, "b")
    select(ed, 0, 3)
    ed.set_list(2)
    ed.style_selection("z", 16.0)
    win.cv.set_zoom(2.0)
    pump()
    win.cv.commit_text()
    state = mr.state(one(win, "Text"))
    assert state["l"] == [2, 2] and state["r"] == [[1, {"z": 16.0}], [1, {}], [1, {"z": 16.0}]]
