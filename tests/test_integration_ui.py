"""The finished engines as the window uses them: real mouse and key events, offscreen, every dialog patched."""
import json
import os
import socket
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W  # noqa: E402

from openrevu import page_tools_ui
from openrevu import form_ui, forms, page_clip, stamp_ui  # noqa: E402
from openrevu.core import Document, Scale  # noqa: E402
from openrevu.gui import Main  # noqa: E402
from openrevu.print_ui import PrintDialog  # noqa: E402
from openrevu.stamp_library import Stamp  # noqa: E402

Qt = QtCore.Qt


@pytest.fixture(autouse=True)
def private_folders(tmp_path, monkeypatch):
    """Never the user's stamps or Claude connection file, and no pages left over on the page clipboard."""
    monkeypatch.setenv("OPENREVU_STAMPS_DIR", str(tmp_path / "stamps"))
    monkeypatch.setenv("OPENREVU_MCP_DIR", str(tmp_path / "mcp"))
    page_clip.clipboard = None
    yield
    page_clip.clipboard = None


def form_pdf(path, pages=4, *, extra=None):
    """Pages with a text field and a checkbox each."""
    d = Document()
    for i in range(pages):
        d.doc.new_page(width=612, height=792).insert_text((72, 60), f"Sheet {i + 1}")
    for i in range(pages):
        forms.add_field(d, i, (72, 100, 272, 124), f"name{i}", value=f"value {i}")
        forms.add_field(d, i, (72, 150, 92, 170), f"ok{i}", "checkbox")
    if extra:
        extra(d)
    d.save(str(path))
    return str(path)


@pytest.fixture
def windows():
    """Keeps windows alive for the test and closes them after it."""
    made = []
    yield made
    for w in made:
        w.mcp.stop()
        for i in range(w.tabs.count()):
            cv = w.tabs.widget(i)
            cv.forms.cancel()
            cv.doc.modified = False
        w.close()
        w.deleteLater()
    W.QApplication.processEvents()


def pump(n=3):
    for _ in range(n):
        W.QApplication.processEvents()


def start(windows, path=None):
    w = Main(path)
    windows.append(w)
    w.resize(1400, 900)
    w.show()
    w.activateWindow()
    assert QtTest.QTest.qWaitForWindowActive(w)
    pump()
    return w


@pytest.fixture
def win(windows, tmp_path):
    return start(windows, form_pdf(tmp_path / "form.pdf"))


def at(w, pno, x, y):
    cv = w.cv
    return cv.mapFromScene(cv._to_scene(pno, (x, y)))


def click(w, pno, x, y):
    QtTest.QTest.mouseClick(w.cv.viewport(), Qt.LeftButton, pos=at(w, pno, x, y))
    pump(1)


def drag(w, pno, a, b):
    vp = w.cv.viewport()
    QtTest.QTest.mousePress(vp, Qt.LeftButton, pos=at(w, pno, *a))
    QtTest.QTest.mouseMove(vp, at(w, pno, *b))
    QtTest.QTest.mouseRelease(vp, Qt.LeftButton, pos=at(w, pno, *b))
    pump(1)


def key(widget, k, mods=Qt.NoModifier):
    QtTest.QTest.keyClick(widget, k, mods)
    pump(1)


def action(w, *path):
    """The menu action at a path such as ("Document", "Forms", "Add field", "Checkbox")."""
    menu = w.menuBar()
    found = None
    for part in path:
        found = next(a for a in menu.actions() if a.text().replace("&&", "\0").replace("&", "").replace("\0", "&") == part)
        menu = found.menu()
    return found


def value(w, name):
    return next(f.value for f in forms.fields(w.doc) if f.name == name)


def box_markup(d, pno, rect, **kw):
    """A rectangle markup marked "box" or with `subject`."""
    d.add_rect(pno, fitz.Rect(rect), color=kw.get("color", (1, 0, 0)))
    m = d.markups(pno)[-1]
    m.set_subject(kw.get("subject", "box"))
    return d.markups(pno)[-1]


def type_into_field(w, pno, text):
    click(w, pno, 150, 112)
    editor = w.cv.forms.editor
    assert editor is not None and w.cv.forms.editing
    key(editor, Qt.Key_A, Qt.ControlModifier)
    QtTest.QTest.keyClicks(editor, text)
    return editor


def reopened(path):
    return Document(str(path))


# ---- 1. reordering keeps what a page carries ----
def carried_pdf(tmp_path):
    def extra(d):
        d.doc.set_page_labels([{"startpage": 0, "prefix": "A-", "style": "D", "firstpagenum": 101}])
        d.set_toc([[1, f"Part {i + 1}", i + 1] for i in range(4)])
        d.set_scale(Scale("m", 0.01), page=1)
        box_markup(d, 2, (100, 300, 200, 360), subject="kept")

    return form_pdf(tmp_path / "carried.pdf", extra=extra)


def carried(d, order):
    """Everything is where its page went."""
    assert [p.get_text().split()[1] for p in d.doc] == [str(i + 1) for i in order]
    assert {f.name: (f.page, f.value) for f in forms.fields(d) if f.kind == "text"} == \
        {f"name{old}": (new, f"value {old}") for new, old in enumerate(order)}
    assert [d.doc[i].get_label() for i in range(4)] == [f"A-{101 + old}" for old in order]
    assert {t: page - 1 for _lvl, t, page in d.doc.get_toc()} == {f"Part {old + 1}": order.index(old) for old in order}
    assert d.scale_for(order.index(1)).unit == "m" and d.scale_for(order.index(0)).unit != "m"
    assert [(m.page_no, m.subject) for m in d.markups()] == [(order.index(2), "kept")]


@pytest.mark.parametrize("change, order", [(lambda d: d.move_page(0, 3), [1, 2, 3, 0]),
                                           (lambda d: d.reorder([2, 0, 3, 1]), [2, 0, 3, 1])])
def test_move_and_reorder_keep_fields_labels_bookmarks_scales_and_markups(tmp_path, change, order):
    d = Document(carried_pdf(tmp_path))
    steps = len(d._undo)
    change(d)
    assert len(d._undo) == steps + 1
    carried(d, order)
    assert d.undo()
    carried(d, [0, 1, 2, 3])
    assert d.redo()
    d.save(str(tmp_path / "moved.pdf"))
    carried(reopened(tmp_path / "moved.pdf"), order)


def test_reorder_errors_are_unchanged(tmp_path):
    d = Document(carried_pdf(tmp_path))
    with pytest.raises(ValueError):
        d.reorder([0, 1, 2])
    with pytest.raises(IndexError):
        d.move_page(0, 4)


def test_delete_pages_leaves_no_orphan_fields(tmp_path):
    d = Document(carried_pdf(tmp_path))
    d.delete_pages([1, 2])
    assert sorted(f.name for f in forms.fields(d)) == ["name0", "name3", "ok0", "ok3"]
    kind, fields = d.doc.xref_get_key(d.doc.pdf_catalog(), "AcroForm/Fields")
    if kind == "xref":
        fields = d.doc.xref_object(int(fields.split()[0]))
    assert fields.count(" 0 R") == 4
    d.save(str(tmp_path / "deleted.pdf"))
    assert len(forms.fields(reopened(tmp_path / "deleted.pdf"))) == 4


# ---- 2. thumbnails and the page commands ----
def thumbs_focus(w, rows):
    w.thumbs.select_rows(rows)
    w.thumbs.setFocus()
    pump()
    assert w.thumbs.hasFocus()


def test_page_keys_act_on_pages_and_leave_the_markup_clipboard(win):
    w = win
    mark = box_markup(w.doc, 0, (300, 300, 400, 380))
    w.cv.invalidate()
    w.cv.select(mark)
    w.copy_markup()
    held = dict(w.clipboard)
    w.cv.select(w.doc.markups()[0])
    thumbs_focus(w, [1])
    key(w.thumbs, Qt.Key_X, Qt.ControlModifier)
    assert w.doc.page_count == 3 and w.thumbs.count() == 3 and w.page_lbl.text() == " / 3 "
    assert [f.name for f in forms.fields(w.doc) if f.kind == "text"] == ["name0", "name2", "name3"]
    thumbs_focus(w, [2])
    key(w.thumbs, Qt.Key_V, Qt.ControlModifier)
    assert w.doc.page_count == 4 and "Sheet 2" in w.doc.doc[3].get_text()
    thumbs_focus(w, [0])
    key(w.thumbs, Qt.Key_C, Qt.ControlModifier)
    assert page_clip.clipboard.count == 1
    key(w.thumbs, Qt.Key_D, Qt.ControlModifier)
    assert w.doc.page_count == 5
    thumbs_focus(w, [4])
    key(w.thumbs, Qt.Key_Delete)
    assert w.doc.page_count == 4
    assert w.clipboard == held                      # page commands never touch the markup clipboard
    assert [m.subject for m in w.doc.markups()] == ["box", "box"]        # the duplicate of page 1 has its own


def test_markup_keys_act_on_markups_while_the_canvas_has_the_focus(win):
    w = win
    mark = box_markup(w.doc, 0, (300, 300, 400, 380))
    w.cv.invalidate()
    page_clip.copy(w.doc, [1])
    held = page_clip.clipboard
    w.thumbs.select_rows([2])
    w.cv.setFocus()
    pump()
    w.cv.select(mark)
    key(w.cv, Qt.Key_X, Qt.ControlModifier)
    assert not w.doc.markups() and w.clipboard["subject"] == "box"
    key(w.cv, Qt.Key_V, Qt.ControlModifier)
    assert len(w.doc.markups()) == 1
    w.cv.select(w.doc.markups()[0])
    key(w.cv, Qt.Key_D, Qt.ControlModifier)
    assert len(w.doc.markups()) == 2
    w.cv.select(w.doc.markups()[0])
    key(w.cv, Qt.Key_Delete)
    assert len(w.doc.markups()) == 1
    assert w.doc.page_count == 4 and page_clip.clipboard is held


def test_thumbnail_menu_is_the_page_menu(win):
    from openrevu.page_panel import build_menu
    w = win
    thumbs_focus(w, [1])
    menu = build_menu(w.page_ops)
    assert menu.property("glass")
    texts = [a.text().split("\t")[0] for a in menu.actions() if a.text()]
    assert texts[:4] == ["Cut", "Copy", "Paste after", "Duplicate"] and "Print selected pages…" in texts
    assert w.thumbs.contextMenuPolicy() == Qt.DefaultContextMenu


def test_document_menu_page_commands(win, tmp_path, monkeypatch):
    w = win
    answers = iter([(1, True), (3, True)])
    monkeypatch.setattr(W.QInputDialog, "getInt", staticmethod(lambda *a, **k: next(answers)))
    action(w, "Document", "Pages", "Move page…").trigger()
    assert [p.get_text().split()[1] for p in w.doc.doc] == ["2", "3", "1", "4"]
    assert len(forms.fields(w.doc)) == 8
    monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: ("2", True)))
    action(w, "Document", "Pages", "Delete pages…").trigger()
    assert w.doc.page_count == 3 and w.thumbs.count() == 3 and len(forms.fields(w.doc)) == 6
    out = str(tmp_path / "part.pdf")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (out, "")))
    monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: ("1", True)))
    action(w, "Document", "Pages", "Extract pages…").trigger()
    assert len(forms.fields(reopened(out))) == 2 and w.doc.page_count == 3
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (out, "")))
    monkeypatch.setattr(W.QInputDialog, "getInt", staticmethod(lambda *a, **k: (2, True)))
    action(w, "Document", "Pages", "Insert pages from PDF…").trigger()
    assert w.doc.page_count == 4 and "Sheet 2" in w.doc.doc[1].get_text()
    action(w, "Document", "Pages", "Insert blank page…").trigger()
    png = str(tmp_path / "picture.png")
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 30))
    pix.clear_with(90)
    pix.save(png)
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (png, "")))
    action(w, "Document", "Pages", "Insert image as page…").trigger()
    assert w.doc.page_count == 6 and w.thumbs.count() == 6


# ---- 3. printing ----
def test_print_to_pdf_from_the_menu_and_the_thumbnails(win, tmp_path, monkeypatch):
    w = win
    out = str(tmp_path / "printed.pdf")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (out, "")))
    seen = []

    def run(dialog):
        dialog.printer_box.setCurrentIndex(dialog.printer_box.findData(None))       # never a real printer
        dialog.device.setResolution(72)
        seen.append((dialog.selected, dialog.some.isChecked()))
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(PrintDialog, "exec_", run)
    action(w, "File", "Print…").trigger()
    with fitz.open(out) as pdf:
        assert len(pdf) == 4
    thumbs_focus(w, [1, 2])
    w.page_ops.print_pages(w.thumbs.rows())
    with fitz.open(out) as pdf:
        assert len(pdf) == 2
    assert seen == [([0], False), ([1, 2], True)] or seen == [([], False), ([1, 2], True)]


# ---- 4. forms ----
def test_click_type_and_save_fills_the_field(win):
    w = win
    type_into_field(w, 0, "Ada Lovelace")
    action(w, "File", "Save").trigger()                 # commits the value that is still being typed
    assert not w.cv.forms.editing and not w.doc.modified
    assert value(w, "name0") == "Ada Lovelace"
    assert {f.name: f.value for f in forms.fields(reopened(w.doc.path))}["name0"] == "Ada Lovelace"


def test_ctrl_s_in_an_open_field_saves_it(win):
    w = win
    editor = type_into_field(w, 0, "by key")
    key(editor, Qt.Key_S, Qt.ControlModifier)
    assert {f.name: f.value for f in forms.fields(reopened(w.doc.path))}["name0"] == "by key"


def test_enter_commits_and_the_window_shows_the_change(win):
    w = win
    editor = type_into_field(w, 0, "typed")
    key(editor, Qt.Key_Return)
    assert value(w, "name0") == "typed" and w.tabs.tabText(0).startswith("*")
    key(w.cv, Qt.Key_Z, Qt.ControlModifier)
    assert value(w, "name0") == "value 0"


def test_tick_a_checkbox_with_either_tool(win):
    w = win
    mark = box_markup(w.doc, 0, (300, 300, 400, 380))
    w.cv.invalidate()
    w.cv.select(mark)
    click(w, 0, 82, 160)
    assert value(w, "ok0") != "Off" and w.cv.selected is None
    w.set_tool("Pan")
    click(w, 0, 82, 160)
    assert value(w, "ok0") == "Off" and w.cv._mode is None
    key(w.cv, Qt.Key_Delete)                            # nothing selected: the field and the markup stay
    assert len(w.doc.markups()) == 1 and len(forms.fields(w.doc)) == 8


def test_cursor_shows_what_a_field_does(win):
    w = win
    vp = w.cv.viewport()
    for point, shape in (((150, 112), Qt.IBeamCursor), ((82, 160), Qt.PointingHandCursor),
                         ((400, 500), Qt.ArrowCursor)):
        pos = at(w, 0, *point)
        w.cv.mouseMoveEvent(QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pos, Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        assert vp.cursor().shape() == shape


def test_tab_moves_through_fields_and_scrolls_to_them(win):
    w = win
    editor = type_into_field(w, 0, "first")
    key(editor, Qt.Key_Tab)
    assert value(w, "name0") == "first" and w.cv.forms.field.name == "ok0"
    key(w.cv.forms.editor, Qt.Key_Tab)
    ctl = w.cv.forms
    assert ctl.field.name == "name1" and ctl.editing
    assert w.cv.viewport().rect().contains(ctl.editor.geometry())
    key(ctl.editor, Qt.Key_Backtab, Qt.ShiftModifier)
    assert ctl.field.name == "ok0"


def test_tab_from_the_view_starts_at_the_page_in_front(win):
    w = win
    w.cv.goto_page(2)
    w.cv.setFocus()
    pump()
    key(w.cv, Qt.Key_Tab)
    assert w.cv.forms.editing and w.cv.forms.field.name == "name2"


def test_the_editor_follows_scroll_and_zoom(win):
    w = win
    type_into_field(w, 0, "x")
    ctl = w.cv.forms

    def placed():
        return ctl.editor.geometry() == w.cv._field_viewport_rect(0, fitz.Rect(ctl.field.rect))

    assert placed()
    w.cv.verticalScrollBar().setValue(w.cv.verticalScrollBar().value() + 60)
    assert placed()
    w.cv.set_zoom(w.cv.zoom * 1.4)
    pump()
    assert placed() and ctl.editing


def test_highlight_toggle_is_saved_and_painted(win, windows, tmp_path):
    w = win
    act = action(w, "View", "Highlight form fields")
    assert act.isChecked()

    def shade():
        pump()
        return w.cv.viewport().grab().toImage().pixelColor(at(w, 0, 260, 112)).name()

    lit = shade()
    act.trigger()
    assert not w.cv.highlight_fields and w.prefs.get("highlight_fields") == "off"
    assert shade() != lit and shade() == "#f2f2ff"           # the field's own fill
    second = Main(prefs=w.prefs)
    windows.append(second)
    assert not second.act_highlight.isChecked()


def test_fields_are_listed_once_per_change_not_per_paint(win, monkeypatch):
    w = win
    pump()
    calls = []
    real = forms.fields
    monkeypatch.setattr(forms, "fields", lambda *a, **k: calls.append(1) or real(*a, **k))
    for _ in range(5):
        w.cv.viewport().repaint()
    assert not calls


def test_add_a_field_by_dragging(win, monkeypatch):
    w = win
    shown = []
    monkeypatch.setattr(form_ui.FieldPropertiesDialog, "exec_",
                        lambda self: shown.append(self.field.kind) or W.QDialog.Rejected)
    action(w, "Document", "Forms", "Add field", "Text field").trigger()
    drag(w, 0, (100, 400), (300, 430))
    new = w.cv.picked_field()
    assert shown == ["text"] and new.name == "Text" and w.cv.field_mode == "edit"
    assert new.rect == pytest.approx((100, 400, 300, 430), abs=1.5)
    for label, kind in (("Checkbox", "checkbox"), ("Radio button", "radio"), ("Dropdown", "combo"),
                        ("List", "list"), ("Button", "button"), ("Signature", "signature")):
        action(w, "Document", "Forms", "Add field", label).trigger()
        drag(w, 0, (350, 400), (450, 450))
        assert w.cv.picked_field().kind == kind, label
        w.undo()
    assert [f.kind for f in forms.fields(w.doc, 0)] == ["text", "checkbox", "text"]


def test_edit_fields_move_resize_duplicate_delete(win, monkeypatch):
    w = win
    action(w, "Document", "Forms", "Edit fields").trigger()
    assert w.cv.field_mode == "edit"
    click(w, 0, 150, 112)
    assert not w.cv.forms.editing and w.cv.picked_field().name == "name0"
    drag(w, 0, (150, 112), (180, 312))
    assert w.cv.picked_field().rect == pytest.approx((102, 300, 302, 324), abs=1.5)
    drag(w, 0, (302, 324), (342, 344))
    assert w.cv.picked_field().rect == pytest.approx((102, 300, 342, 344), abs=2)
    w.cv.setFocus()
    key(w.cv, Qt.Key_D, Qt.ControlModifier)
    assert len(forms.fields(w.doc, 0)) == 3
    key(w.cv, Qt.Key_Delete)
    assert len(forms.fields(w.doc, 0)) == 2
    click(w, 0, 150, 320)
    shown = []
    monkeypatch.setattr(form_ui.FieldPropertiesDialog, "exec_",
                        lambda self: (self.name.setText("renamed"), shown.append(1), self.accept(), self.result())[-1])
    action(w, "Document", "Forms", "Field properties…").trigger()
    assert shown and w.cv.picked_field().name == "renamed"
    key(w.cv, Qt.Key_Escape)
    assert w.cv.field_mode is None and not w.act_edit_fields.isChecked()
    click(w, 0, 150, 320)
    assert w.cv.forms.editing


def test_choosing_a_tool_ends_edit_mode(win):
    w = win
    action(w, "Document", "Forms", "Edit fields").trigger()
    w.tool_actions["Rectangle"].trigger()
    assert w.cv.field_mode is None and not w.act_edit_fields.isChecked()


def test_right_click_on_a_field_offers_the_field_commands(win, monkeypatch):
    w = win
    offered = []
    monkeypatch.setattr(W.QMenu, "exec_", lambda self, *a: offered.append([x.text() for x in self.actions() if x.text()]))
    w.cv.contextMenuEvent(QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, at(w, 0, 150, 112)))
    assert offered == [["Field properties…", "Duplicate", "Delete", "Set tab order…", "Edit fields"]]
    menu = w.build_field_menu(w.cv.picked_field())
    next(a for a in menu.actions() if a.text() == "Delete").trigger()
    assert [f.name for f in forms.fields(w.doc, 0)] == ["ok0"]


def test_tab_order_reset_export_and_import(win, tmp_path, monkeypatch):
    w = win

    def reorder(dlg):
        if dlg.windowTitle().startswith("Tab order"):
            dlg.items.insertItem(0, dlg.items.takeItem(1))
            return W.QDialog.Accepted
        raise AssertionError(dlg.windowTitle())

    monkeypatch.setattr(W.QDialog, "exec_", reorder)
    action(w, "Document", "Forms", "Set tab order…").trigger()
    assert [f.name for f in forms.fields(w.doc, 0)] == ["ok0", "name0"]
    out = tmp_path / "data"
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "CSV (*.csv)")))
    action(w, "Document", "Forms", "Export data…").trigger()
    assert "value 1" in (tmp_path / "data.csv").read_text("utf-8-sig")
    action(w, "Document", "Forms", "Reset form").trigger()
    assert value(w, "name0") == ""
    told = []
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(out) + ".csv", "")))
    monkeypatch.setattr(W.QMessageBox, "information", staticmethod(lambda *a: told.append(a[2])))
    action(w, "Document", "Forms", "Import data…").trigger()
    assert value(w, "name0") == "value 0" and "4 field(s) filled" in told[0]


def test_a_refused_change_is_shown_as_plain_text(win, monkeypatch):
    w = win
    told = []
    monkeypatch.setattr(W.QMessageBox, "warning", staticmethod(lambda *a: told.append(a[2])))

    def refuse(*a, **k):
        raise forms.FormError("<b>x</b> is already used")

    monkeypatch.setattr(forms, "duplicate_field", refuse)
    w.duplicate_field(forms.fields(w.doc, 0)[0])
    assert told and "&lt;b&gt;" in told[0]


def test_multi_select_list_shows_and_keeps_its_choices(win):
    w = win
    forms.add_field(w.doc, 0, (100, 400, 250, 480), "pick", "list", ("a", "c"), choices=("a", "b", "c"),
                    multiselect=True)
    w.cv.invalidate()
    click(w, 0, 150, 440)
    ed = w.cv.forms.editor
    assert [i.text() for i in ed.selectedItems()] == ["a", "c"]
    w.save()
    assert value(w, "pick") == ("a", "c")


@pytest.mark.parametrize("kind", ["combo", "list"])
def test_letters_in_a_choice_field_are_not_tool_shortcuts(win, kind):
    w = win
    forms.add_field(w.doc, 0, (100, 400, 250, 480), "pick", kind, choices=("alpha", "rho", "nu"))
    w.cv.invalidate()
    click(w, 0, 150, 440)
    key(w.cv.forms.editor, Qt.Key_R)
    assert w.cv.tool == "Select" and w.cv.forms.editing


def test_unsaved_text_is_committed_by_tab_switch(windows, tmp_path):
    w = start(windows, form_pdf(tmp_path / "one.pdf"))
    first = w.cv
    w.open(form_pdf(tmp_path / "two.pdf"))
    pump()
    w.tabs.setCurrentWidget(first)
    pump()
    type_into_field(w, 0, "kept on switch")
    w.tabs.setCurrentIndex(1)
    pump()
    assert not first.forms.editing
    assert next(f.value for f in forms.fields(first.doc) if f.name == "name0") == "kept on switch"
    assert w.tabs.tabText(0).startswith("*") and not w.tabs.tabText(1).startswith("*")
    assert value(w, "name0") == "value 0"


def test_unsaved_text_is_committed_by_close(win, monkeypatch):
    w = win
    path = w.doc.path
    type_into_field(w, 0, "kept on close")
    asked = []
    monkeypatch.setattr(W.QMessageBox, "question",
                        staticmethod(lambda *a: asked.append(a[2]) or W.QMessageBox.Save))
    action(w, "File", "Close tab").trigger()
    assert asked and w.tabs.count() == 0
    assert {f.name: f.value for f in forms.fields(reopened(path))}["name0"] == "kept on close"


def test_a_refused_value_stops_what_would_lose_it(windows, tmp_path, monkeypatch):
    w = start(windows, form_pdf(tmp_path / "one.pdf"))
    w.open(form_pdf(tmp_path / "two.pdf"))
    pump()
    w.tabs.setCurrentIndex(0)
    pump()
    told = []
    monkeypatch.setattr(W.QMessageBox, "warning", staticmethod(lambda *a: told.append(a[2])))

    def refuse(*a, **k):
        raise forms.FormError("not that value")

    monkeypatch.setattr(forms, "set_value", refuse)
    type_into_field(w, 0, "bad")
    w.tabs.setCurrentIndex(1)
    pump()
    assert w.tabs.currentIndex() == 0 and w.cv.forms.editing and told
    w.close_tab(0)
    assert w.tabs.count() == 2
    w.save()
    assert w.cv.forms.editing
    w.cv.forms.cancel()


@pytest.mark.parametrize("run", [
    lambda w: action(w, "Edit", "Undo").trigger(),
    lambda w: action(w, "Document", "Flatten markups").trigger(),
    lambda w: action(w, "File", "Export markups list (CSV)…").trigger()])
def test_other_commands_commit_first(win, monkeypatch, run):
    w = win
    monkeypatch.setattr(W.QMessageBox, "question", staticmethod(lambda *a: W.QMessageBox.No))
    monkeypatch.setattr(page_tools_ui.FlattenDialog, "exec_", lambda self: W.QDialog.Rejected)
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    written = []
    real = forms.set_value
    monkeypatch.setattr(forms, "set_value", lambda d, f, v: written.append(v) or real(d, f, v))
    type_into_field(w, 0, "first of all")
    run(w)
    assert written == ["first of all"] and not w.cv.forms.editing


def test_busy_while_a_field_is_open(win):
    w = win
    tools = w.mcp.tools
    assert not tools.busy(True)
    editor = type_into_field(w, 0, "x")
    assert "form field" in tools.busy(True)
    key(editor, Qt.Key_Escape)
    assert not tools.busy(True) and value(w, "name0") == "value 0"


def test_scripts_are_mentioned_once(windows, tmp_path):
    path = form_pdf(tmp_path / "s.pdf")
    with fitz.open(path) as pdf:
        js = pdf.get_new_xref()
        pdf.update_object(js, "<</S/JavaScript/JS(app.alert(1))>>")
        pdf.xref_set_key(pdf.pdf_catalog(), "Names", f"<</JavaScript<</Names[(a) {js} 0 R]>>>>")
        pdf.save(str(tmp_path / "scripted.pdf"))
    w = start(windows, str(tmp_path / "scripted.pdf"))
    assert "Calculations are kept but not run" in w.statusBar().currentMessage()


def test_dynamic_xfa_is_explained_once_without_blocking(windows, tmp_path, monkeypatch):
    path = form_pdf(tmp_path / "x.pdf")
    monkeypatch.setattr(forms, "is_dynamic_xfa", lambda d: True)
    # really showing a QMessageBox crashes the offscreen platform on Windows, with or without this app
    shown = []
    monkeypatch.setattr(W.QMessageBox, "show", lambda self: shown.append(self))
    w = start(windows, path)
    assert [b.text() for b in shown] == [forms.XFA_MESSAGE] and not shown[0].isModal()


def test_new_commands_without_a_document(windows):
    w = start(windows)
    forms_menu = action(w, "Document", "Forms").menu()
    acts = [a for a in forms_menu.actions() if not a.isSeparator() and not a.menu()]
    for a in acts + action(w, "Document", "Forms", "Add field").menu().actions() \
            + [action(w, "Document", "Grayscale…")]:
        w.statusBar().clearMessage()
        a.trigger()
        assert w.statusBar().currentMessage() == "No document is open.", a.text()
    action(w, "Edit", "Cut markup").trigger()
    assert not w.act_edit_fields.isChecked()
    w.thumbs.setFocus()
    for k in (Qt.Key_X, Qt.Key_C, Qt.Key_V, Qt.Key_D):
        key(w.thumbs, k, Qt.ControlModifier)
    key(w.thumbs, Qt.Key_Delete)
    w.thumbs.contextMenuEvent(QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Keyboard, QtCore.QPoint(5, 5)))
    action(w, "View", "Highlight form fields").trigger()


def test_menu_roles_leave_the_mac_application_menu_alone(win):
    w = win
    roles = {}

    def walk(menu):
        for a in menu.actions():
            if a.menu():
                walk(a.menu())
            elif not a.isSeparator():
                roles[a.text()] = a.menuRole()

    walk(w.menuBar())
    assert roles["About"] == W.QAction.AboutRole and roles["Quit"] == W.QAction.QuitRole
    for text in ("Field properties…", "Properties…", "Allow Claude to connect", "How to connect Claude…",
                 "Grayscale…", "Manage stamps…"):
        assert roles[text] == W.QAction.NoRole, text


# ---- 5. grayscale ----
def test_grayscale_from_the_menu(win, monkeypatch):
    w = win
    box_markup(w.doc, 0, (100, 300, 200, 360))
    w.cv.invalidate()
    monkeypatch.setattr(W.QDialog, "exec_", lambda self: W.QDialog.Accepted)
    action(w, "Document", "Grayscale…").trigger()
    assert "4 page(s) converted" in w.statusBar().currentMessage()
    pix = w.doc.render(0, 1)
    assert all(pix.pixel(x, 300)[0] == pix.pixel(x, 300)[1] == pix.pixel(x, 300)[2] for x in range(95, 205))


# ---- 6. stamps ----
def stamp_in_library(w, name="Checked by QA"):
    w.stamp_library.add(Stamp(name, lines=("CHECKED", "{date}"), color=(0.7, 0, 0), border_color=(0.7, 0, 0)))
    w.library_changed()
    return name


def stamps_on(w):
    return [m for m in w.doc.markups() if m.subject == "Stamp"]


@pytest.mark.parametrize("rotation", [0, 90])
def test_custom_stamp_by_click_and_by_drag(win, rotation):
    w = win
    if rotation:
        w._page_op(w.doc.rotate_pages, [0], rotation)
    name = stamp_in_library(w)
    w.arm_custom_stamp(name)
    assert w.cv.tool == "Stamp" and w.w_stamp.currentText() == name
    click(w, 0, 300, 400)
    r = stamps_on(w)[0].rect
    assert ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) == pytest.approx((300, 400), abs=2)
    assert r.width > r.height and w.cv.tool == "Select"          # upright on the page as it is shown
    w.undo()
    w.set_tool("Stamp")
    drag(w, 0, (100, 200), (340, 320))
    r = stamps_on(w)[0].rect
    assert r.width == pytest.approx(240, abs=3) or r.height == pytest.approx(120, abs=3)
    assert r.x0 >= 98 and r.y0 >= 198 and r.x1 <= 342 and r.y1 <= 322
    w.undo()
    w.set_tool("Stamp")
    drag(w, 0, (300, 400), (303, 401))                           # a tiny drag is a click
    assert stamps_on(w)[0].rect.width > 100


def test_text_stamps_and_the_stamp_list(win, monkeypatch):
    w = win
    name = stamp_in_library(w, "APPROVED")          # the same words as a built-in one
    items = [w.w_stamp.itemText(i) for i in range(w.w_stamp.count())]
    assert items.count("APPROVED") == 2 and items[-1] == "Manage stamps…"
    w.set_tool("Stamp")
    custom = max(i for i, t in enumerate(items) if t == name)
    w.w_stamp.setCurrentIndex(custom)
    assert w.cv.custom_stamp == name
    w.w_stamp.setEditText("HOLD")                   # typing gives a text stamp again
    assert w.cv.custom_stamp is None and w.cv.stamp_text == "HOLD"
    opened = []
    monkeypatch.setattr(stamp_ui, "manage_stamps", lambda window: opened.append(window))
    w.w_stamp.activated.emit(w.w_stamp.count() - 1)
    w.w_stamp.setCurrentIndex(w.w_stamp.count() - 1)
    pump()
    assert opened == [w] and w.cv.stamp_text == "HOLD"
    click(w, 0, 300, 400)
    assert stamps_on(w)[0].comment == "HOLD"


def test_the_wheel_never_reaches_manage_stamps(win, monkeypatch):
    w = win
    opened = []
    monkeypatch.setattr(stamp_ui, "manage_stamps", lambda window: opened.append(window))
    w.set_tool("Stamp")                              # shows the stamp box
    pump()
    assert w.w_stamp.isEnabled()
    for _ in range(20):
        e = QtGui.QWheelEvent(QtCore.QPointF(5, 5), QtCore.QPointF(5, 5), QtCore.QPoint(), QtCore.QPoint(0, -120),
                              Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        W.QApplication.sendEvent(w.w_stamp, e)
    pump()
    assert not opened and w.w_stamp.currentText() == "CONFIDENTIAL"


def test_tool_chest_and_manager_reach_the_library(win, monkeypatch):
    w = win
    name = stamp_in_library(w)
    top = w.chest_tree.findItems("Stamps", Qt.MatchExactly)[0]
    mine = next(top.child(i) for i in range(top.childCount()) if top.child(i).text(0) == name)
    assert isinstance(mine.data(0, Qt.DecorationRole), QtGui.QPixmap)
    w._chest_clicked(mine)
    assert w.cv.custom_stamp == name and w.cv.tool == "Stamp"

    def remove_it(dialog):
        dialog.library.remove(name)
        dialog._changed()
        return 0

    monkeypatch.setattr(stamp_ui.StampManager, "exec_", remove_it)
    action(w, "Sign", "Manage stamps…").trigger()
    assert w.cv.custom_stamp is None and w.w_stamp.findText(name) < 0


def test_a_vanished_stamp_gives_a_message(win):
    w = win
    name = stamp_in_library(w)
    w.arm_custom_stamp(name)
    w.stamp_library.remove(name)
    click(w, 0, 300, 400)
    assert not stamps_on(w) and "Cannot place that stamp" in w.statusBar().currentMessage()


# ---- 7. Claude ----
def request(info, method):
    with socket.create_connection(("127.0.0.1", info["port"]), timeout=5) as s:
        s.sendall(f"{info['token']}\n{json.dumps({'method': method, 'params': {}})}\n".encode())
        s.setblocking(False)
        data, end = b"", time.time() + 5
        while not data.endswith(b"\n") and time.time() < end:
            pump(1)
            try:
                data += s.recv(65536)
            except BlockingIOError:
                time.sleep(0.01)
    return json.loads(data)


def test_claude_toggle_on_off_and_failed_start(win, tmp_path, monkeypatch):
    w = win
    act = action(w, "File", "Allow Claude to connect")
    assert not act.isChecked() and not w.mcp.running and w.lbl_claude.isHidden()
    act.trigger()
    assert w.mcp.running and act.isChecked() and w.lbl_claude.text() == "Claude can connect"
    info = json.loads((tmp_path / "mcp" / "connection.json").read_text())
    assert request(info, "status")["ok"]
    assert w.lbl_claude.text() == "Claude connected" and "Claude: status" in w.statusBar().currentMessage()
    act.trigger()
    assert not w.mcp.running and not act.isChecked() and w.lbl_claude.isHidden()
    assert not (tmp_path / "mcp" / "connection.json").exists()
    told = []
    monkeypatch.setattr(W.QMessageBox, "warning", staticmethod(lambda *a: told.append(a[2])))
    monkeypatch.setattr(w.mcp, "_in_use", lambda: True)
    states = []
    w.mcp.state_changed.connect(states.append)
    act.trigger()
    assert states == [False] and not act.isChecked() and "Another OpenRevu window" in told[0]


def test_closing_the_window_turns_claude_off(win, tmp_path):
    w = win
    action(w, "File", "Allow Claude to connect").trigger()
    w.close()
    assert not w.mcp.running and not (tmp_path / "mcp" / "connection.json").exists()


def test_how_to_connect_shows_the_command_and_copies_it(win, monkeypatch):
    import sys
    w = win
    dlg = w.claude_help_dialog()
    field, copy = dlg.fields[0]
    assert field.toPlainText().startswith("claude mcp remove openrevu; claude mcp add --scope user openrevu -- ")
    assert "openrevu-mcp" in field.toPlainText() or "openrevu.mcp_server" in field.toPlainText()
    copy.click()
    assert W.QApplication.clipboard().text() == field.toPlainText()
    assert json.loads(dlg.fields[1][0].toPlainText())["mcpServers"]["openrevu"]["command"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    packaged = w.claude_help_dialog().fields[0][0].toPlainText()
    assert "OpenRevuMCP" in packaged and " -m " not in packaged
    opened = []
    monkeypatch.setattr(W.QDialog, "exec_", lambda self: opened.append(self.windowTitle()) or 0)
    action(w, "File", "How to connect Claude…").trigger()
    assert opened == ["Connect Claude"]


def test_unset_scale_warns_only_when_measuring_or_measured(win):
    w = win
    assert "Not calibrated" in w.lbl_scale.text() and "background" not in w.lbl_scale.styleSheet()
    w.set_tool("Length")
    assert "UNCALIBRATED" in w.lbl_scale.text() and "background" in w.lbl_scale.styleSheet()
    w.set_tool("Select")
    assert "background" not in w.lbl_scale.styleSheet()
    w.doc.add_length(0, [(72, 72), (144, 72)])
    w._after_change()
    assert "UNCALIBRATED" in w.lbl_scale.text() and "background" in w.lbl_scale.styleSheet()


def test_page_commands_are_grouped_and_flatten_grayscale_forms_stay_on_top(win):
    w = win
    top = [a.text() for a in action(w, "Document").menu().actions() if not a.isSeparator()]
    assert top[:2] == ["Pages", "Stamp pages"] and {"Flatten markups", "Grayscale…", "Forms"} <= set(top)
    assert [a.text() for a in action(w, "Document", "Stamp pages").menu().actions()] == \
        ["Header / footer…", "Watermark (text)…", "Watermark (image)…", "Bates numbering…", "Apply stamp to pages…"]


def test_width_and_opacity_show_their_whole_text(win):
    for box in (win.w_width, win.w_opacity):
        edit = box.findChild(W.QLineEdit)
        assert edit.width() >= edit.fontMetrics().horizontalAdvance(box.text())


def test_a_menu_taller_than_the_screen_scrolls_in_one_column(win):
    menu = W.QMenu(win)
    for i in range(80):
        menu.addAction(f"Item {i}")
    menu.popup(win.mapToGlobal(QtCore.QPoint(0, 0)))
    pump()
    assert len({menu.actionGeometry(a).x() for a in menu.actions() if not menu.actionGeometry(a).isEmpty()}) == 1
    assert menu.height() <= menu.screen().availableGeometry().height()
    menu.close()
