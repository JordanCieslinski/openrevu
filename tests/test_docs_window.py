"""The document features in the real window: menus, clicks, clipboard, both panes."""
import os

import fitz
import pytest
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W

from openrevu import attachments, docs_ui, flags, history, pictures
from openrevu.core import Document

from .test_integration_ui import pump, start, windows  # noqa: F401

Qt = QtCore.Qt


def blank(tmp_path, name="a.pdf", pages=3):
    d = Document()
    for i in range(pages):
        d.doc.new_page(width=612, height=792).insert_text((72, 72), f"page {i + 1}")
    d.doc[1].set_rotation(90)
    d.doc[2].set_cropbox(fitz.Rect(20, 30, 600, 760))
    path = str(tmp_path / name)
    d.save(path)
    return path


def opened(windows, tmp_path, **kw):
    w = start(windows, blank(tmp_path, **kw))
    w.chest.path, w.chest.items = str(tmp_path / "toolchest.json"), {}
    w.cv.set_zoom(1.0)
    pump()
    return w


def click(w, x, y, pno=0):
    cv = w.cv
    QtTest.QTest.mouseClick(cv.viewport(), Qt.LeftButton, Qt.NoModifier, cv.mapFromScene(cv._to_scene(pno, (x, y))))
    pump()


def action(w, text):
    for a in w.findChildren(W.QAction):
        if a.text().replace("&", "") == text:
            return a
    raise AssertionError(text)


def test_flags_tool_step_copy_and_panes(windows, tmp_path, monkeypatch):
    w = opened(windows, tmp_path)
    assert w.split_view()
    pump()
    w.cv.set_zoom(1.0)
    w.set_tool("Flag")
    click(w, 100, 100)
    w.set_tool("Flag")
    click(w, 200, 100)
    d = w.doc
    assert [n for n, _ in flags.flags(d)] == [1, 2] and len(d._undo) == 2
    assert history.steps(d)[0] == ["Add page flag"] * 2
    w.cv.goto_page(1)
    w.set_tool("Flag")
    pump()
    w.cv.set_zoom(1.0)
    w.cv.goto_page(1)
    pump()
    click(w, 300, 100, 1)
    third = flags.flags(d)[2][1]
    assert third.page_no == 1 and abs(third.rect.x0 - 300) < 1.5 and abs(third.rect.y0 - 100) < 1.5
    assert third.rect.width < third.rect.height + 10          # upright on the turned page
    w.cv.goto_page(0)
    w.cv.select(None)
    for expected in (1, 2, 3, 1):
        action(w, "Next flag").trigger()
        assert flags.number(d.doc, w.cv.selected.xref) == expected
    action(w, "Previous flag").trigger()
    assert flags.number(d.doc, w.cv.selected.xref) == 3
    w.cv.select(flags.flags(d)[0][1])
    w.duplicate_selected()
    assert [n for n, _ in flags.flags(d)] == [1, 2, 3, 4]
    monkeypatch.setattr(W.QDialog, "exec_", lambda self: W.QDialog.Accepted)
    action(w, "Flag list…").trigger()
    assert flags.number(d.doc, w.cv.selected.xref) == 1


def test_paste_picture_and_markup_order(windows, tmp_path):
    w = opened(windows, tmp_path)
    d = w.doc
    d.add_rect(0, (10, 10, 60, 60))
    w.cv.invalidate()
    W.QApplication.clipboard().setText("x")
    w.cv.select(d.markups()[0])
    w.copy_markup()
    image = QtGui.QImage(200, 100, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor("red"))
    image.setDotsPerMeterX(round(96 / .0254))
    W.QApplication.clipboard().setImage(image)
    pump()
    steps = len(d._undo)
    w.paste_markup()
    assert len(d._undo) == steps + 1
    picture = d.markups()[-1]
    assert pictures.is_picture(picture) and abs(picture.rect.width - 150) < 1      # 200 px at 96 dpi
    w.cv.select(picture)
    menu = w.build_context_menu(picture, 0, (picture.rect.x0 + 5, picture.rect.y0 + 5))
    names = [a.text() for a in menu.actions()]
    assert "Crop picture…" in names and "Replace picture…" in names
    w.copy_markup()                                       # a markup copied later wins again
    w.paste_markup(1)
    assert pictures.is_picture(d.markups()[-1]) and d.markups()[-1].page_no == 1


def test_snapshot_keeps_its_size_when_pasted(windows, tmp_path):
    w = opened(windows, tmp_path)
    cv = w.cv
    w.set_tool("Snapshot")
    cv._create_markup(0, (50, 50), (250, 150), [])
    w.paste_markup()
    m = w.doc.markups()[-1]
    assert abs(m.rect.width - 200) < 1.5 and abs(m.rect.height - 100) < 1.5


def test_crop_dialog(windows, tmp_path, monkeypatch):
    w = opened(windows, tmp_path)
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 20), False)
    pictures.add(w.doc, 0, pm.tobytes("png"), fitz.Rect(100, 100, 300, 200))
    w.cv.invalidate()

    def run(dlg):
        dlg.findChildren(W.QDoubleSpinBox)[0].setValue(25)
        return W.QDialog.Accepted

    monkeypatch.setattr(docs_ui._Dialog, "exec_", run)
    m = w.doc.markups()[0]
    w.cv.select(m)
    docs_ui.crop_picture(w, m)
    assert abs(w.doc.markups()[0].rect.width - 150) < 1


def test_history_window(windows, tmp_path):
    w = opened(windows, tmp_path)
    d = w.doc
    for i in range(3):
        d.add_rect(0, (10 + 40 * i, 10, 40 + 40 * i, 40))
    d.markups()[0].set_colors(stroke=(0, 0, 1))
    w._after_change()
    action(w, "Undo history…").trigger()
    dlg = w.history_dialog
    rows = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    assert rows == ["Oldest state kept", "Add rectangle", "Add rectangle", "Add rectangle", "Change colour"]

    def go(row):
        dlg.list.itemClicked.emit(dlg.list.item(row))
        pump()

    go(1)
    assert len(d.markups()) == 1 and len(d._redo) == 3 and dlg.list.currentRow() == 1
    go(4)
    assert len(d.markups()) == 3 and tuple(d.markups()[0].annot.colors["stroke"]) == (0, 0, 1) and not d._redo
    go(0)
    assert d.markups() == []
    d.redo()
    w._reload_history()
    assert dlg.list.currentRow() == 1
    d.add_ellipse(0, (10, 100, 40, 140))
    w._after_change()
    assert dlg.list.count() == 3 and dlg.list.item(2).text() == "Add ellipse"
    dlg.close()


def test_save_all(windows, tmp_path, monkeypatch):
    w = opened(windows, tmp_path)
    first = w.doc
    w.open(blank(tmp_path, "b.pdf"))
    second = w.doc
    w.open(blank(tmp_path, "c.pdf"))
    third = w.doc
    first.add_rect(0, (10, 10, 50, 50))
    second.add_rect(0, (10, 10, 50, 50))
    before = os.path.getmtime(third.path)
    action(w, "Save All").trigger()
    assert not first.modified and not second.modified and os.path.getmtime(third.path) == before
    assert len(fitz.open("pdf", open(first.path, "rb").read())[0].annot_xrefs()) == 1
    untitled = Document()
    untitled.doc.new_page()
    w._attach(untitled, "Untitled")
    untitled.add_rect(0, (10, 10, 50, 50))
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: ("", ""))
    assert not docs_ui.save_all(w) and untitled.modified
    untitled.modified = False


def test_attachments_window(windows, tmp_path, monkeypatch):
    w = opened(windows, tmp_path)
    source = tmp_path / "notes.txt"
    source.write_bytes(b"hello")
    program = tmp_path / "run.bat"
    program.write_bytes(b"echo")
    opened_urls, asked = [], []
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", lambda url: opened_urls.append(url))
    action(w, "Attachments…").trigger()
    dlg = w.attachments_dialog
    monkeypatch.setattr(W.QFileDialog, "getOpenFileNames", lambda *a: ([str(source), str(program)], ""))
    dlg.buttons["add"].click()
    assert dlg.table.rowCount() == 2 and len(w.doc._undo) == 1
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))
    w.set_tool("Attach")
    click(w, 100, 200)
    assert dlg.table.rowCount() == 3 and dlg.items[-1].page == 0
    out = tmp_path / "saved.bin"
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    rows = {it.name: i for i, it in enumerate(dlg.items) if it.page is None}
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *a: asked.append(a[2]) or W.QMessageBox.Cancel)
    dlg.table.selectRow(rows["run.bat"])
    dlg.buttons["open"].click()
    assert asked and not out.exists() and not opened_urls
    dlg.buttons["save"].click()
    assert len(asked) == 2 and not out.exists()
    dlg.table.selectRow(rows["notes.txt"])
    dlg.buttons["open"].click()
    assert out.read_bytes() == b"hello" and len(opened_urls) == 1
    dlg.buttons["delete"].click()
    assert dlg.table.rowCount() == 2
    w.undo()
    assert dlg.table.rowCount() == 3
    dlg.close()


def test_page_stamps_window(windows, tmp_path, monkeypatch):
    from openrevu import pagemarks
    w = opened(windows, tmp_path)
    w.doc.header_footer(footer=("", "Page {page}", ""))
    w.doc.watermark("DRAFT")

    def run(dlg):
        kinds = [dlg.table.item(i, 0).text() for i in range(dlg.table.rowCount())]
        hf = next(i for i, k in enumerate(kinds) if "Header" in k)
        dlg.table.selectRow(hf)
        monkeypatch.setattr(dlg.window_, "_form_dialog",
                            lambda title, fields: {name: ("Sheet {page}" if name == "Footer centre" else value)
                                                   for name, value in fields})
        dlg.edit()
        dlg.table.selectRow(next(i for i in range(2) if "Header" not in dlg.table.item(i, 0).text()))
        dlg.remove()
        assert dlg.table.rowCount() == 1
        return 0

    monkeypatch.setattr(docs_ui.PageStampsDialog, "exec_", run)
    action(w, "Edit headers and watermarks…").trigger()
    text = w.doc.doc[0].get_text()
    assert "Sheet 1" in text and "DRAFT" not in text and len(pagemarks.found(w.doc)) == 1


def test_export_images(windows, tmp_path, monkeypatch):
    w = opened(windows, tmp_path)
    out = tmp_path / "pic"

    def run(dlg):
        dlg.scope.all.setChecked(True)
        dlg.dpi.setValue(1200)
        assert not dlg.ok.isEnabled() and "dpi or less" in dlg.note.text()
        dlg.dpi.setValue(72)
        assert dlg.ok.isEnabled()
        return W.QDialog.Accepted

    monkeypatch.setattr(docs_ui.ExportImagesDialog, "exec_", run)
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    action(w, "Export pages as images…").trigger()
    assert sorted(p.name for p in tmp_path.glob("pic*")) == [f"pic-p00{i}.png" for i in (1, 2, 3)]


def test_repair_from_failed_open(windows, tmp_path, monkeypatch):
    w = start(windows)
    bad = tmp_path / "bad.pdf"
    good = open(blank(tmp_path), "rb").read()
    bad.write_bytes(good[:good.rfind(b"xref")])
    out = tmp_path / "fixed.pdf"
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    monkeypatch.setattr(docs_ui.ReportDialog, "exec_", lambda self: W.QDialog.Accepted)
    report = docs_ui.repair_pdf(w, str(bad))
    assert report.pages == 3 and w.doc.path == str(out)
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"junk")
    offered = []
    monkeypatch.setattr(W.QMessageBox, "exec_", lambda self: offered.append([b.text() for b in self.buttons()]))
    w.open(str(junk))
    assert offered and "Repair…" in offered[0]


def test_cut_and_duplicate_keep_files_and_pictures_apart(windows, tmp_path):
    w = opened(windows, tmp_path)
    d = w.doc
    source = tmp_path / "a.txt"
    source.write_bytes(b"Z")
    attachments.add_markup(d, 0, (100, 100), str(source))
    d.add_rect(0, (200, 200, 260, 260))
    w.cv.invalidate()
    paperclip, rect = d.markups()
    steps = len(d._undo)
    w.cv.select(paperclip)
    w.cut_markup()
    w.duplicate_selected()
    assert len(d.markups()) == 2 and len(d._undo) == steps
    image = QtGui.QImage(20, 20, QtGui.QImage.Format_RGB32)
    image.fill(0)
    W.QApplication.clipboard().setImage(image)
    pump()
    w.cv.select(d.markups()[1])
    w.duplicate_selected()
    assert [m.kind for m in d.markups()] == ["FileAttachment", "Square", "Square"]
