"""Measurement properties, units, the new tools and the Count tool in the real window. 12 pt is 1 ft."""
import pytest

pytest.importorskip("PyQt5")
import fitz  # noqa: E402
from PyQt5 import QtCore, QtWidgets as W  # noqa: E402

from openrevu import counting, quantities as q, quantity_ui, visual_search as search  # noqa: E402
from openrevu.core import Document, Scale  # noqa: E402

from .test_markup_tools_ui import click, double, drag, pump, win  # noqa: E402,F401

FOOT = Scale("ft", 1 / 12)


@pytest.fixture
def foot(win):
    win.doc.set_scale(FOOT)
    win._after_change()
    win.cv.set_zoom(1.0)                 # a click is on a whole pixel: here that is a whole point
    pump()
    return win


def get(w, subject):
    return next(m for m in w.doc.markups() if m.subject == subject)


def label(w, subject):
    return next(c.comment for c in get(w, subject)._children_markups() if c.subject == "Label")


def select(w, subject):
    w.set_tool("Select")
    w.cv.select(get(w, subject))
    w._load_props()
    pump()


def type_in(w, key_, text):
    edit = w.measure_props.texts[key_]
    edit.setText(text)
    edit.editingFinished.emit()
    pump()


def row(w, subject):
    t = w.mk_table
    heads = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
    for i in range(t.rowCount()):
        if t.item(i, 1).text() == subject:
            return {h: t.item(i, c).text() for c, h in enumerate(heads)}


def test_properties_panel_edits_depth_slope_and_units(foot):
    w = foot
    w.set_tool("Area")
    for p in ((100, 100), (220, 100), (220, 220)):
        click(w, *p)
    double(w, 100, 220)
    select(w, "Area")
    panel = w.measure_props
    assert panel.isVisibleTo(w) or panel.isVisibleTo(panel.parentWidget())
    steps = len(w.doc._undo)
    type_in(w, "depth", "8'")
    assert len(w.doc._undo) == steps + 1
    assert q.quantities(get(w, "Area"))["wall area"][0] == pytest.approx(320, abs=2)
    type_in(w, "depth", panel.texts["depth"].text())             # leaving the field changes nothing
    assert len(w.doc._undo) == steps + 1
    type_in(w, "openings", "20")
    panel.sides.activated.emit(1)
    panel.sides.setCurrentIndex(1)
    panel.sides.activated.emit(1)
    pump()
    assert q.quantities(get(w, "Area"))["wall area"][0] == pytest.approx(600, abs=4)      # (40 x 8 - 20) x 2
    type_in(w, "slope", "9:12")
    assert q.reported(get(w, "Area"))[1] == pytest.approx(125, abs=1)
    assert panel.texts["slope"].text() == "9:12"
    shown = row(w, "Area")
    assert shown["Value"] == q.text(get(w, "Area")) and "Wall area (ft²)" in shown and "Volume (ft³)" in shown
    assert q.text(get(w, "Area")) == label(w, "Area")
    combo = panel.units["area"]
    combo.setCurrentIndex(combo.findData("yd"))
    combo.activated.emit(combo.currentIndex())
    pump()
    assert label(w, "Area").endswith("yd²") and row(w, "Area")["Value"] == label(w, "Area")
    assert w.meas_table.item(0, 3).text() == "yd²"
    type_in(w, "slope", "not a slope")
    assert "slope" in w.statusBar().currentMessage() and panel.texts["slope"].text() == "9:12"
    w.undo()
    pump()
    assert label(w, "Area").endswith("ft²")


def test_context_menu_and_label(foot):
    w = foot
    w.doc.add_length(0, [(100, 100), (220, 100)])
    w.cv.invalidate()
    q.set_properties(get(w, "Length"), depth_in=96)
    menu = w.build_context_menu(get(w, "Length"), 0, (150, 100))
    sub = next(a.menu() for a in menu.actions() if a.text() == "Measurement")
    w.cv.select(get(w, "Length"))
    totals = next(a.menu() for a in sub.actions() if a.text() == "Total as")
    next(a for a in totals.actions() if a.text() == "Wall area").trigger()
    pump()
    assert q.reported(get(w, "Length"))[0] == "wall area"
    assert w.meas_table.item(0, 2).text() == "80.00"
    next(a for a in sub.actions() if a.text() == "Show label").trigger()
    pump()
    assert not any(c.subject == "Label" for c in get(w, "Length")._children_markups())


def test_units_dialog_and_feet_inches_total(foot, monkeypatch):
    w = foot
    w.doc.add_length(0, [(100, 100), (250, 100)])          # 12' 6"
    w.cv.invalidate()
    w.doc.set_unit_style("feet-inches")
    w._after_change()
    assert w.meas_table.item(0, 2).text() == "12' 6\""     # not cut at the first space
    w.doc.set_unit_style("decimal")

    def accept(dialog):
        dialog.units["length"].setCurrentIndex(dialog.units["length"].findData("m"))
        dialog.precision.setCurrentIndex(dialog.precision.findData(3))
        return W.QDialog.Accepted

    monkeypatch.setattr(quantity_ui.UnitsDialog, "exec_", accept)
    steps = len(w.doc._undo)
    quantity_ui.units_dialog(w)
    pump()
    assert len(w.doc._undo) == steps + 1
    assert label(w, "Length") == "3.810 m" and row(w, "Length")["Value"] == "3.810 m"
    assert w.meas_table.item(0, 2).text() == "3.810" and "3.810 m" in w.totals.text()


def test_polylength_and_wall_area_tools(foot):
    w = foot
    w.set_tool("Polylength")
    for p in ((100, 100), (220, 100)):
        click(w, *p)
    double(w, 220, 160)
    assert get(w, "Polylength").measurement()[1] == pytest.approx(15, abs=.1)
    w.set_tool("WallArea")
    pump()
    assert w.w_depth.isVisibleTo(w.w_depth.parentWidget()) and w.w_depth.prefix() == "Height "
    w.w_depth.setValue(9)
    steps = len(w.doc._undo)
    for p in ((100, 300), (220, 300)):
        click(w, *p)
    double(w, 220, 360)
    assert len(w.doc._undo) == steps + 1
    kind, value, unit = q.reported(get(w, "Wall area"))
    assert (kind, unit) == ("wall area", "ft") and value == pytest.approx(135, abs=1)
    assert "Wall area" in w.statusBar().currentMessage()


def test_count_symbols_remove_and_resume(foot, tmp_path):
    w = foot
    w.set_tool("Count")
    pump()
    assert w.w_symbol.isVisibleTo(w.w_symbol.parentWidget())
    w.w_group.setText("Lamp")
    for n, symbol in enumerate(counting.SYMBOLS):
        w.w_symbol.setCurrentIndex(w.w_symbol.findData(symbol))
        click(w, 80 + 40 * n, 100)
    assert counting.total(w.doc, "Lamp") == len(counting.SYMBOLS)
    assert w.cv.tool == "Count" and f"Lamp: {len(counting.SYMBOLS)}" in w.statusBar().currentMessage()
    for n, m in enumerate(counting.counts(w.doc)):
        r = m.rect
        assert ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) == pytest.approx((80 + 40 * n, 100), abs=1.5)
        assert counting.spec(m)["symbol"] == counting.SYMBOLS[n]
    steps = len(w.doc._undo)
    click(w, 160, 100)                                    # a click on a mark takes it away
    assert counting.total(w.doc, "Lamp") == len(counting.SYMBOLS) - 1 and len(w.doc._undo) == steps + 1
    w.undo()
    pump()
    assert counting.total(w.doc, "Lamp") == len(counting.SYMBOLS)

    star = next(m for m in counting.counts(w.doc) if counting.spec(m)["symbol"] == "star")
    from openrevu import markup_shapes
    markup_shapes.set_locked(star, True)
    w.cv.invalidate()
    w.set_tool("Count")
    r = next(m for m in counting.counts(w.doc) if counting.spec(m)["symbol"] == "star").rect
    steps = len(w.doc._undo)
    click(w, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    assert "locked" in w.statusBar().currentMessage() and len(w.doc._undo) == steps

    w.set_tool("Select")
    w.w_group.setText("Other")
    w.w_symbol.setCurrentIndex(0)
    check = next(m for m in counting.counts(w.doc) if counting.spec(m)["symbol"] == "check")
    menu = w.build_context_menu(check)
    next(a for a in menu.actions() if a.text() == "Resume count").trigger()
    pump()
    assert (w.cv.tool, w.cv.count_group, w.cv.count_symbol) == ("Count", "Lamp", "check")
    click(w, 80, 200)
    assert counting.total(w.doc, "Lamp") == len(counting.SYMBOLS) + 1

    path = str(tmp_path / "counted.pdf")
    w.doc.save(path)
    again = Document(path)
    assert sorted(counting.spec(m)["symbol"] for m in counting.counts(again)) == sorted(counting.SYMBOLS + ["check"])
    assert again.takeoff() == {("count", "ea"): len(counting.SYMBOLS) + 1}


def test_count_mark_copy_paste_and_colour(foot):
    w = foot
    w.doc.add_count(0, (100, 100), group="Lamp", symbol="triangle", size=20)
    w.cv.invalidate()
    select(w, "Lamp")
    w.copy_markup()
    w.paste_markup(0, (300, 300))
    pump()
    first, second = counting.counts(w.doc)
    assert counting.spec(second)["symbol"] == "triangle" and second.rect.width == pytest.approx(first.rect.width)
    second.set_colors(stroke=(0, 0, 1), fill=(0, 0, 1))
    assert second.annot.colors["fill"] == pytest.approx([0, 0, 1])
    second.move(10, 10)
    assert counting.total(w.doc, "Lamp") == 2


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_count_marks_on_a_rotated_cropped_page(win, tmp_path, rotation):
    d = Document()
    page = d.doc.new_page(width=612, height=792)
    page.set_cropbox(fitz.Rect(20, 30, 600, 760))
    page.set_rotation(rotation)
    path = str(tmp_path / f"rotated{rotation}.pdf")
    d.save(path)
    win.open(path)
    pump()
    win.set_tool("Count")
    pump()
    win.w_symbol.setCurrentIndex(win.w_symbol.findData("triangle"))
    win.w_count_size.setValue(30)
    click(win, 200, 180)
    mark, = counting.counts(win.doc)
    r = mark.rect
    assert ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) == pytest.approx((200, 180), abs=2)
    ys = [p[1] for p in mark.points()]
    assert sum(y < min(ys) + 1 for y in ys) == 1 and sum(y > max(ys) - 1 for y in ys) == 2      # apex up
    click(win, 200, 180)
    assert not list(counting.counts(win.doc))


def test_copied_and_duplicated_measurements_keep_their_properties(foot):
    w = foot
    w.doc.add_length(0, [(100, 100), (220, 100)])
    w.cv.invalidate()
    q.set_properties(get(w, "Length"), depth_in=96, main="wall area")
    select(w, "Length")
    w.copy_markup()
    w.paste_markup(0, (300, 300))
    pump()
    w.cv.select(get(w, "Length"))
    w.duplicate_selected()
    pump()
    rows = [m for m in w.doc.markups() if m.subject == "Length"]
    assert len(rows) == 3
    assert [q.reported(m)[:2] for m in rows] == [("wall area", pytest.approx(80, abs=.5))] * 3


def test_turned_symbol_search_in_a_dragged_region(foot, monkeypatch):
    w = foot
    page = w.doc.doc[0]

    def flag(cx, cy, turned=False, mirror=False):
        for a, b in (((0, -12), (0, 12)), ((0, -12), (10, -7)), ((10, -7), (0, -2)), ((-4, 12), (8, 12))):
            ends = [(-x if mirror else x, y) for x, y in (a, b)]
            if turned:
                ends = [(-y, x) for x, y in ends]
            page.draw_line(*[(cx + x, cy + y) for x, y in ends], width=2)

    flag(100, 100)
    flag(200, 100, turned=True)          # already counted below
    flag(300, 100, turned=True)
    flag(200, 200, mirror=True)
    flag(100, 500)                       # outside the region
    w.doc.add_count(0, (200, 100), group="Flag", symbol="star")
    w.cv.invalidate()
    seen = []

    def accept(dialog):
        if isinstance(dialog, search._Review):
            seen.extend((round(m.x), round(m.y), m.angle, m.mirrored) for m in dialog.matches)
        else:
            boxes = {c.text(): c for c in dialog.findChildren(W.QCheckBox)}
            for box in boxes.values():
                box.setChecked(True)
            scope = next(c for c in dialog.findChildren(W.QComboBox) if c.findText("A region I drag") >= 0)
            scope.setCurrentIndex(3)
        return W.QDialog.Accepted

    monkeypatch.setattr(W.QDialog, "exec_", accept)
    search.start_search(w)
    drag(w, (88, 84), (114, 116))        # a box that is taller than it is wide
    assert w.statusBar().currentMessage().startswith("Drag the region")
    drag(w, (50, 50), (350, 250))
    found = sorted(seen)
    assert [f[2:] for f in found] == [(0, False), (0, True), (90, False)], seen
    for f, centre in zip(found, ((100, 100), (200, 200), (300, 100))):      # to the nearest point or so
        assert f[:2] == pytest.approx(centre, abs=1.5)
    assert counting.total(w.doc, "Count") == 3 and len(list(counting.counts(w.doc))) == 4

    QtCore.QTimer.singleShot(0, lambda: w.findChild(W.QProgressDialog).reject())
    assert search._run_search(w, source=0, rect=(88, 84, 114, 116), pages=[0], turns=True, mirror=True) is None
    assert len(list(counting.counts(w.doc))) == 4
