"""Editing several markups at once, the Markups List (filters, columns, grouping, totals, hiding),
column types and custom statuses, mostly through the real window."""
import pymupdf as fitz
import pytest
from PyQt5 import QtCore, QtWidgets as W
from PyQt5.QtTest import QTest

from openrevu import markup_meta as meta
from openrevu import markup_rows as R
from openrevu import markup_shapes as ms
from openrevu.core import Document
from openrevu.gui import Main
from openrevu.selection import group_id
from openrevu.takeoff_model import set_formula, values

RED, BLUE = (1, 0, 0), (0, 0, 1)


@pytest.fixture
def win(tmp_path):
    d = fitz.open()
    for _ in range(3):
        d.new_page()
    path = tmp_path / "a.pdf"
    d.save(path)
    w = Main(str(path))
    w.show()
    w.resize(1300, 900)
    W.QApplication.processEvents()
    yield w
    for cv in list(w.canvases()):
        cv.doc.modified = False
    w.close()


def three(w):
    """Two rectangles on page 1 and an ellipse on page 2."""
    d = w.doc
    for pno, kind, box, colour, subject in ((0, "add_rect", (100, 100, 200, 160), RED, "Wall"),
                                            (0, "add_rect", (250, 100, 330, 200), BLUE, "Door"),
                                            (1, "add_ellipse", (100, 100, 180, 180), RED, "Wall")):
        a = getattr(d, kind)(pno, box, color=colour)
        a.set_info(subject=subject)
        a.update()
    d.revision += 1
    w._after_change()


def by_subject(w):
    return [(m.page_no, m.subject, m.status) for m in w.doc.markups()]


def column(w, title):
    t = w.mk_table
    c = [t.horizontalHeaderItem(i).text().split(" (")[0] for i in range(t.columnCount())].index(title)
    return [t.item(r, c).text() for r in range(t.rowCount())]


def undo_depth(w):
    return len(w.doc._undo)


# ---------- several markups at once ----------
def test_status_and_colour_apply_to_rows_on_several_pages_as_one_step(win):
    three(win)
    win.mk_table.selectAll()
    assert len(win.units()) == 3 and "3 markups selected on 2 pages" in win.p_info.text()
    assert win.p_subject.text() == "" and win.p_subject.placeholderText() == "(mixed)"
    before = undo_depth(win)
    win.p_status.setCurrentText("Accepted")
    win.p_status.activated.emit(win.p_status.currentIndex())
    assert [s for _, _, s in by_subject(win)] == ["Accepted"] * 3 and undo_depth(win) == before + 1
    assert len(win.units()) == 3                      # the selection survives the refresh
    win.undo()
    assert [s for _, _, s in by_subject(win)] == [""] * 3


def test_a_mixed_field_left_alone_changes_nothing(win):
    three(win)
    win.mk_table.selectAll()
    before = undo_depth(win)
    for edit in (win.p_subject, win.p_label):
        edit.editingFinished.emit()
    QtCore.QCoreApplication.sendEvent(win.p_comment, __import__("PyQt5").QtGui.QFocusEvent(QtCore.QEvent.FocusOut))
    assert undo_depth(win) == before and [s for _, s, _ in by_subject(win)] == ["Wall", "Door", "Wall"]
    assert win.w_width.text().endswith("1.50") or "mixed" not in win.w_width.text()
    QTest.keyClicks(win.p_subject, "Window")
    win.p_subject.editingFinished.emit()
    assert [s for _, s, _ in by_subject(win)] == ["Window"] * 3 and undo_depth(win) == before + 1
    assert {round(c, 2) for m in win.doc.markups() for c in m.annot.colors["stroke"]} == {0, 1}    # colours kept


def test_width_shows_mixed_and_sets_every_markup(win):
    three(win)
    win.doc.markups()[0].set_width(4)
    win._after_change()
    win.mk_table.selectAll()
    assert "mixed" in win.w_width.text()
    win.w_width.setValue(6)
    assert [m.annot.border["width"] for m in win.doc.markups()] == [6, 6, 6]
    win.mk_table.clearSelection()
    win.cv.select(None)
    assert "mixed" not in win.w_width.text() and win.w_width.minimum() == 0.25


def test_locked_markups_are_skipped_and_reported(win):
    three(win)
    ms.set_locked(win.doc.markups()[0])
    win._after_change()
    win.mk_table.selectAll()
    win._set_stroke((0, 1, 0))
    assert "1 locked markup was skipped" in win.statusBar().currentMessage()
    assert [tuple(m.annot.colors["stroke"]) for m in win.doc.markups()] == [RED, (0, 1, 0), (0, 1, 0)]
    win.delete_selected()
    assert by_subject(win) == [(0, "Wall", "")] and "1 locked markup was skipped" in win.statusBar().currentMessage()


def test_delete_from_the_list_is_one_step_and_keeps_the_rest(win):
    three(win)
    win.mk_table.selectRow(0)
    win.mk_table.selectionModel().select(win.mk.model.index(2, 0),
                                         QtCore.QItemSelectionModel.Select | QtCore.QItemSelectionModel.Rows)
    before = undo_depth(win)
    win.delete_selected()
    assert by_subject(win) == [(0, "Door", "")] and undo_depth(win) == before + 1
    win.undo()
    assert len(win.doc.markups()) == 3


def test_copy_paste_keeps_places_pages_and_groups(win):
    three(win)
    cv = win.cv
    cv.select_all()
    cv.group_selection()
    win.mk_table.selectAll()
    assert win.copy_markup() and len(win.clipboard["items"]) == 3
    before = undo_depth(win)
    win.paste_markup(1)                            # page 1's markups land on page 2, page 2's on page 3
    assert undo_depth(win) == before + 1
    new = [m for m in win.doc.markups() if m.page_no in (1, 2)]
    assert sorted(m.page_no for m in new) == [1, 1, 1, 2]
    pasted = [m for m in win.doc.markups(page_no=1) if m.kind == "Square"]
    original = [m for m in win.doc.markups(page_no=0)]
    assert [tuple(round(v - o) for v, o in zip(p.rect, q.rect)) for p, q in zip(pasted, original)] == [(12,) * 4] * 2
    assert len({group_id(m) for m in pasted}) == 1 and group_id(pasted[0]) != group_id(original[0])


def test_paste_in_place_and_to_another_tab(win, tmp_path):
    three(win)
    win.cv.select_all()
    win.copy_markup()
    win.cv.goto_page(2)
    win.paste_in_place()
    assert [tuple(map(round, m.rect)) for m in win.doc.markups(page_no=2)] == \
        [tuple(map(round, m.rect)) for m in win.doc.markups(page_no=0)]
    other = fitz.open()
    other.new_page()
    other.save(tmp_path / "b.pdf")
    win.open(str(tmp_path / "b.pdf"))
    win.paste_in_place()
    assert [m.subject for m in win.doc.markups()] == ["Wall", "Door"]


def test_cut_moves_several_and_cloud_plus_stays_whole(win):
    win.doc.add_cloud_plus(0, [(100, 100), (200, 100), (200, 180)], "Note", (250, 200, 350, 240))
    win.doc.add_rect(0, (300, 300, 340, 340))
    win._after_change()
    win.cv.select_all()
    assert len(win.units()) == 2
    win.cut_markup()
    assert win.doc.markups() == [] and len(win.clipboard["items"]) == 2
    win.paste_in_place()
    assert len(ms.without_parts(win.doc.markups())) == 2 and len(win.doc.markups()) == 4


def test_right_click_inside_the_selection_keeps_it(win, monkeypatch):
    three(win)
    win.mk_table.selectAll()
    seen = []
    monkeypatch.setattr(W.QMenu, "exec_", lambda self, *a: seen.append(len(win.units())))
    win._table_menu(win.mk_table.visualRect(win.mk.model.index(1, 0)).center())
    assert seen == [3]


# ---------- the list ----------
def test_column_filters_combine_show_a_state_and_clear(win):
    three(win)
    win.mk.set_filter("subject", {"values": ["Wall"]})
    assert column(win, "Subject") == ["Wall", "Wall"] and not win.mk.filtered.isHidden()
    assert win.mk.filtered.text().startswith("Filtered: 2 of 3")
    win.mk.set_filter("page", {"min": 2.0})
    assert win.mk_table.rowCount() == 1
    win.mk.set_filter("type", {"contains": "squ"})
    assert win.mk_table.rowCount() == 0
    win.mk.filtered.click()
    assert win.mk_table.rowCount() == 3 and win.mk.filtered.isHidden()


def test_saved_filter_sets(win):
    three(win)
    win.mk.set_filter("subject", {"values": ["Door"]})
    win.mk.save_set("Doors")
    win.mk.clear_filters()
    win.mk.use_set("Doors")
    assert column(win, "Subject") == ["Door"]
    win.mk.delete_set("Doors")
    assert win.mk.saved_sets() == {}


def test_filter_dialog_returns_ticks_and_ranges(win):
    from openrevu.markups_list import FilterDialog
    dlg = FilterDialog(win, "Page", "number", ["1", "2"], {})
    dlg.ticks.item(1).setCheckState(QtCore.Qt.Unchecked)
    dlg.low.setText("1")
    assert dlg.result_filter() == {"values": ["1"], "min": 1.0}
    dlg.high.setText("x")
    with pytest.raises(ValueError):
        dlg.result_filter()


def test_columns_show_hide_move_sort_and_group(win):
    three(win)
    t = win.mk_table
    titles = lambda: [t.horizontalHeaderItem(i).text() for i in range(t.columnCount())]  # noqa: E731
    assert titles() == ["Page", "Subject", "Type", "Author", "Status", "Comment", "Value"]
    for cid in ("date", "colour", "layer", "label", "lock", "check"):
        win.mk.show_column(cid)
    assert titles()[-6:] == ["Date", "Colour", "Layer", "Label", "Lock", "Checkmark"]
    assert column(win, "Colour") == ["#ff0000", "#0000ff", "#ff0000"] and column(win, "Date")[0][:2] == "20"
    win.mk.show_column("author", False)
    win.mk.move_column("subject", 0)
    assert titles()[:3] == ["Subject", "Page", "Type"]
    win.mk.sort("subject")
    assert column(win, "Subject") == ["Door", "Wall", "Wall"]
    win.mk.sort("page", True)
    assert column(win, "Page") == ["2", "1", "1"]
    win.mk.group("subject")
    assert t.rowCount() == 5 and t.item(0, 0).text().startswith("Subject: Door (1)")
    t.selectAll()
    assert len(win.units()) == 3                      # headings are not rows


def test_totals_row_follows_the_filter(win):
    d = win.doc
    d.add_column("Cost", "number")
    three(win)
    for m, cost in zip(d.markups(), (10, 20, 5.5)):
        m.set_custom("Cost", cost)
    d.add_length(0, [(10, 300), (110, 300)])
    win._after_change()
    totals = lambda: [win.mk.footer.item(0, i).text() for i in range(win.mk.footer.columnCount())]  # noqa: E731
    assert not win.mk.footer.isHidden() and totals()[-1] == "35.5" and "Length" in totals()[6]
    win.mk.set_filter("subject", {"values": ["Wall"]})
    assert totals()[-1] == "15.5" and totals()[6] == ""


def test_checkmark_ticks_all_selected_rows(win):
    three(win)
    win.mk.show_column("check")
    t = win.mk_table
    t.selectAll()
    col = t.columnCount() - 1
    before = undo_depth(win)
    win.mk.model.setData(win.mk.model.index(0, col), QtCore.Qt.Checked, QtCore.Qt.CheckStateRole)
    QTest.qWait(10)
    assert [meta.checked(m) for m in win.doc.markups()] == [True] * 3 and undo_depth(win) == before + 1
    assert t.item(1, col).checkState() == QtCore.Qt.Checked


def colour_of(rgb):
    r, g, b = rgb
    return "white" if min(rgb) > 240 else "red" if r > 200 and g < 120 else "blue" if b > 200 and r < 120 else rgb


def pixel(win, x, y, pno=0):
    return colour_of(win.doc.render(pno, 1).pixel(x, y))


def test_hide_markups_is_only_on_screen(win, tmp_path):
    three(win)
    white, red = "white", "red"
    assert pixel(win, 100, 130) == red
    win.mk.set_hide("all")
    assert pixel(win, 100, 130) == white and not win.hidden_note.isHidden()
    assert win.doc.markup_at(0, (100, 130)) is None
    win.cv.select_all()
    assert not win.cv.selection
    assert colour_of(win.doc.render(0, 1, everything=True).pixel(100, 130)) == red
    out = tmp_path / "saved.pdf"
    win.doc.save(str(out))
    again = Document(str(out))
    assert colour_of(again.render(0, 1).pixel(100, 130)) == red and all(not m.annot.flags & 2 for m in again.markups())
    win.mk.set_hide("show")
    assert pixel(win, 100, 130) == red and win.hidden_note.isHidden()


def test_hide_not_matching_follows_the_filter(win):
    three(win)
    win.mk.set_filter("subject", {"values": ["Door"]})
    win.mk.set_hide("filter")
    assert pixel(win, 100, 130) == "white" and pixel(win, 250, 130) == "blue"
    win.mk.set_filter("subject", {"values": ["Wall"]})
    assert pixel(win, 100, 130) == "red" and pixel(win, 250, 130) == "white"
    assert win.doc.hidden.xrefs(0) and len(win.doc.markups()) == 3


def test_split_views_of_one_document_keep_in_step(win):
    three(win)
    win.split_view(QtCore.Qt.Horizontal)
    W.QApplication.processEvents()
    if len({cv.doc for cv in win.canvases()}) != 1 or len(win.canvases()) != 2:
        pytest.skip("the split did not open a second view of the document")
    win.mk_table.selectAll()
    win._prop(lambda m: m.set_status("Completed"), locked_ok=True)
    assert not any(cv.stale() for cv in win.canvases())
    win.mk.set_hide("all")
    assert all(cv.doc.hidden for cv in win.canvases())


# ---------- column types ----------
def test_choice_numbers_check_date_defaults_and_functions(tmp_path):
    d = Document()
    d.doc.new_page()
    d.add_column("Finish", "choice", ["Paint=2.5", "Tile=10", "None"], "Paint")
    d.add_column("Qty", "number", default="3")
    d.add_column("Urgent", "check")
    d.add_column("Due", "date")
    set_formula(d, "Price", "[Finish] * Qty + if(Urgent = 1, 100, 0)")
    set_formula(d, "Rounded", "round(Price / 7, 2) + roundup(1.01, 1) + rounddown(1.09, 1) + max(1, min(Qty, 2)) + abs(-1)")
    d.add_rect(0, (10, 10, 50, 50))
    m = d.markups()[0]
    assert values(m)["Price"] == 7.5 and values(m)["Finish"] == "Paint" and m.custom() == {}
    m.set_custom("Finish", "Tile")
    m = d.markups()[0]
    m.set_custom("Urgent", "true")
    m.set_custom("Due", "2026-03-04")
    m = d.markups()[0]
    assert values(m)["Price"] == 130 and m.custom()["Urgent"] == "Yes" and d.column_totals("Qty") == {"Rectangle": 3.0}
    assert values(m)["Rounded"] == pytest.approx(18.57 + 1.1 + 1.0 + 2 + 1)
    for bad in (("Due", "3/4/2026"), ("Urgent", "maybe"), ("Finish", "Gold")):
        with pytest.raises(ValueError):
            m.set_custom(*bad)
    set_formula(d, "Lazy", "if(Qty > 0, 1, 1/0)")
    assert values(d.markups()[0])["Lazy"] == 1
    out = str(tmp_path / "t.pdf")
    d.save(out)
    e = Document(out)
    assert e.columns == d.columns and values(e.markups()[0])["Price"] == 130


@pytest.mark.parametrize("formula", ["__import__('os')", "open(1)", "Value.real", "round(1, 2, 3)", "min()",
                                     "round(x=1)", "(lambda: 1)()", "1 < 2 < 3", "if(1, 2)", "2 ** 9999", "[1][0]"])
def test_unsafe_formulas_are_refused(formula):
    d = Document()
    d.doc.new_page()
    with pytest.raises(ValueError):
        set_formula(d, "Bad", formula)


def test_excel_export_writes_the_new_formulas(tmp_path):
    import zipfile
    from openrevu.takeoff_model import export_xlsx
    d = Document()
    d.doc.new_page()
    d.add_column("Finish", "choice", ["Paint=2.5", "Tile=10"])
    d.add_column("Urgent", "check")
    set_formula(d, "Price", "if([Finish] > 3, round(Value, 1), max(Urgent, 2))")
    d.add_length(0, [(10, 10), (110, 10)])
    export_xlsx(d, str(tmp_path / "e.xlsx"))
    with zipfile.ZipFile(tmp_path / "e.xlsx") as z:
        sheet = z.read("xl/worksheets/sheet2.xml").decode()
    assert "IF(((IF(" in sheet and "ROUND(F2,1.0)" in sheet and 'IF(L2="Yes",1,0)' in sheet


def test_column_dialogs(win, monkeypatch):
    monkeypatch.setattr(win, "_form_dialog", lambda *a: {"n": "Finish", "t": "choice", "c": "Paint=1.5, Tile", "d": "Tile"})
    win.add_column_dialog()
    assert win.doc.columns == [{"name": "Finish", "type": "choice", "choices": ["Paint", "Tile"],
                                "values": {"Paint": 1.5}, "default": "Tile"}]
    monkeypatch.setattr(win, "_form_dialog", lambda title, fields: {"c": fields[0][1] + ", Stone=4", "d": ""})
    win.edit_column_dialog("Finish")
    assert win.doc.columns[0]["values"] == {"Paint": 1.5, "Stone": 4.0} and "default" not in win.doc.columns[0]


# ---------- custom statuses ----------
def test_custom_statuses_are_stored_in_the_document(win, tmp_path):
    three(win)
    d = win.doc
    meta.add_status(d, "Ask; (GC) é", "#00ff00")
    meta.move_status(d, "Ask; (GC) é", -5)
    m = d.markups()[0]
    m.set_status("Ask; (GC) é")
    d.set_scale(__import__("openrevu.core").core.Scale.from_ratio(1, 4, "ft"))
    win._after_change()
    win.cv.select(d.markups()[0])
    assert win.p_status.currentText() == "Ask; (GC) é" and win.mk_status.findText("Ask; (GC) é") > 0
    out = str(tmp_path / "s.pdf")
    d.save(out)
    e = Document(out)
    assert meta.statuses(e)[0] == ("Ask; (GC) é", "#00ff00") and e.markups()[0].status == "Ask; (GC) é"
    assert e.default_scale == d.default_scale           # the semicolon did not break the other settings
    assert meta.rename_status(e, "Ask; (GC) é", "Asked") == 1 and e.markups()[0].status == "Asked"
    assert meta.remove_status(e, "Asked") == 1 and e.markups()[0].status == "Asked"
    assert [n for n, _ in meta.statuses(e)] == [n for n, _ in meta.DEFAULT_STATUSES]
    assert e.status_list is None                        # back to the standard list: nothing extra is stored
    e.undo()
    assert meta.statuses(e)[0][0] == "Asked"
    for bad in ("", "accepted", "(mixed)"):
        with pytest.raises(ValueError):
            meta.add_status(e, bad)


def test_status_dialog(win, monkeypatch):
    from openrevu.list_ui import StatusDialog
    three(win)
    dlg = StatusDialog(win)
    monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: ("On hold", True)))
    monkeypatch.setattr(W.QColorDialog, "getColor", staticmethod(lambda *a, **k: __import__("PyQt5").QtGui.QColor("#123456")))
    dlg.add()
    assert meta.statuses(win.doc)[-1] == ("On hold", "#123456") and dlg.current() == "On hold"
    dlg.move(-1)
    assert meta.statuses(win.doc)[-2][0] == "On hold"
    dlg.remove()
    assert "On hold" not in meta.status_names(win.doc) and win.doc.status_list is None


def test_old_files_read_the_same():
    d = Document()
    d.doc.new_page()
    d.add_rect(0, (10, 10, 50, 50))
    d.doc.xref_set_key(d.markups()[0].xref, "OR_Status", "(Reviewed)")
    assert d.markups()[0].status == "Reviewed" and d.status_list is None
    assert "statuses" not in d._settings_blob()
    rows, spaces = R.build(d)
    assert rows[0].text("status") == "Reviewed" and not spaces


# ---------- hidden markups are still printed, and import works from the menu ----------
def test_hidden_markups_are_still_printed(win):
    from openrevu import printing
    three(win)
    win.mk.set_hide("all")
    pix = printing.render(win.doc, 0, 1, fitz.Rect(0, 0, 595, 842), "markups")
    assert colour_of(pix.pixel(100, 130)) == "red"


def test_export_and_import_from_the_menu(win, tmp_path, monkeypatch):
    three(win)
    path = str(tmp_path / "m.ormk")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (path, "")))
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (path, "")))
    monkeypatch.setattr(W.QInputDialog, "getInt", staticmethod(lambda *a, **k: (0, True)))
    warnings = []
    monkeypatch.setattr(W.QMessageBox, "warning", staticmethod(lambda *a: warnings.append(a[2])))
    win.export_markups()
    assert "Exported 3" in win.statusBar().currentMessage()
    win.import_markups()
    assert len(win.doc.markups()) == 6 and win.mk_table.rowCount() == 6 and "Imported 3" in win.statusBar().currentMessage()
    win.undo()
    assert len(win.doc.markups()) == 3 and win.mk_table.rowCount() == 3
    import json
    body = json.loads(open(path, encoding="utf-8").read())
    body["markups"].append({"page": 0, "data": {"kind": "Nonsense", "rect": [1, 1, 2, 2]}})
    open(path, "w", encoding="utf-8").write(json.dumps(body))
    win.import_markups()
    assert warnings and len(win.doc.markups()) == 3 and win.mk_table.rowCount() == 3
    win.mk_table.selectRow(0)
    assert len(win.units()) == 1 and win.p_subject.text() == "Wall"


def test_the_list_and_report_show_every_quantity(tmp_path):
    from openrevu import markup_io, quantities, summary
    from openrevu.core import Scale
    d = Document()
    d.doc.new_page(width=600, height=600)
    d.set_scale(Scale.from_ratio(0.25, 1, "ft"))                       # 18 pt = 1 ft
    d.add_length(0, [(90, 90), (540, 90)], subject="Wall")             # 25 ft
    d.add_area(0, [(90, 200), (270, 200), (270, 380), (90, 380)], subject="Slab")    # 10 x 10 ft
    wall, slab = [next(m for m in d.markups() if m.subject == s) for s in ("Wall", "Slab")]
    quantities.set_properties(wall, depth_in=108, openings_sq_in=41 * 144, main="wall area")
    slab = next(m for m in d.markups() if m.subject == "Slab")
    quantities.set_properties(slab, depth_in=4, units={"volume": "yd"})
    rows, spaces = R.build(d)
    cols = {c[1]: c for c in R.columns(d, spaces, rows)}
    by = {r.text("subject"): r for r in rows}
    assert by["Wall"].text("value") == "184.00 ft²" and by["Wall"].number(cols["Length (ft)"][0]) == pytest.approx(25)
    assert by["Slab"].text(cols["Volume (yd³)"][0]) == "1.23"           # 100 x 1/3 / 27
    assert R.measure_totals(rows) == {("wall area", "ft"): pytest.approx(184), ("area", "ft"): pytest.approx(100)}
    table = summary.Report(d, columns=["subject", "value", cols["Volume (yd³)"][0]]).table()
    assert table[0] == ["Subject", "Value", "Unit", "Volume (yd³)"]
    assert ["Slab", pytest.approx(100), "ft²", pytest.approx(100 / 81)] in table

    path = str(tmp_path / "m.ormk")
    markup_io.export(d, list(d.markups()), path)
    other = Document()
    other.doc.new_page(width=600, height=600)
    other.set_scale(Scale.from_ratio(0.25, 1, "ft"))
    assert markup_io.import_file(other, path)["added"] == 2
    assert {r.text("subject"): r.text("value") for r in R.build(other)[0]} == {"Wall": "184.00 ft²", "Slab": "100.00 ft²"}
