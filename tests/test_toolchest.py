"""Tool sets, the two modes of a tool, recent tools, number keys, set scales, set files and grouped tools."""
import json
import os

import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtTest, QtWidgets as W

from openrevu import markup_shapes as ms
from openrevu import tool_files, tool_look
from openrevu.core import Document, Scale
from openrevu.gui import Main
from openrevu.selection import group_id
from openrevu.toolchest import MY, RECENT, ToolChest, group_snapshot, place_tool, tool_snapshot

Qt = QtCore.Qt
FEET = Scale("ft", 0.1)


def blank(tmp_path, name="a.pdf"):
    d = fitz.open()
    d.new_page(width=612, height=792)
    path = str(tmp_path / name)
    d.save(path)
    return path


@pytest.fixture
def win(tmp_path):
    w = Main(blank(tmp_path))
    w.chest.path = str(tmp_path / "chest.json")
    w.resize(1400, 900)
    w.show()
    QtWidgets_app().processEvents()
    yield w
    for i in range(w.tabs.count()):
        w.tabs.widget(i).doc.modified = False
    w.close()


def QtWidgets_app():
    return W.QApplication.instance()


def at(cv, pt, pno=0):
    return cv.mapFromScene(cv._to_scene(pno, pt))


def click(cv, pt, dbl=False):
    (QtTest.QTest.mouseDClick if dbl else QtTest.QTest.mouseClick)(cv.viewport(), Qt.LeftButton, pos=at(cv, pt))


def drag(cv, a, b):
    vp = cv.viewport()
    QtTest.QTest.mousePress(vp, Qt.LeftButton, pos=at(cv, a))
    QtTest.QTest.mouseMove(vp, at(cv, b))
    QtTest.QTest.mouseRelease(vp, Qt.LeftButton, pos=at(cv, b))


def marks(w):
    return w.doc.markups()


def answer(monkeypatch, text):
    monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: (text, True)))


# ---------- storage ----------
def a_tool(tmp_path, color=(0, 0, 1)):
    d = Document(blank(tmp_path, "src.pdf"))
    d.add_rect(0, fitz.Rect(10, 10, 60, 40), color=color, width=3)
    return tool_snapshot(d.markups()[0])


def test_sets_persist_and_tools_move_between_them(tmp_path):
    path = str(tmp_path / "t.json")
    chest = ToolChest(path)
    one, two = chest.new_set("Doors"), chest.new_set("Doors")
    assert chest.set_name(two) == "Doors (2)"
    tool = a_tool(tmp_path)
    chest.add_tool(one, "A", tool)
    chest.add_tool(one, "B", tool)
    chest.transfer(one, "B", one, before="A")
    assert list(chest.tools(one)) == ["B", "A"]
    chest.transfer(one, "B", MY, copy=True)
    chest.transfer(one, "A", two)
    chest.move_set(two, one)
    chest.set(one, "collapsed", True)
    chest.set(two, "view", "grid")
    chest.rename_set(MY, "Mine")
    chest.set_active(two)
    again = ToolChest(path)
    assert list(again.tools(one)) == ["B"] and list(again.tools(two)) == ["A"] and list(again.items) == ["B"]
    assert again.order.index(two) < again.order.index(one)
    assert again.get(one, "collapsed") and again.get(two, "view") == "grid" and again.active == two
    assert again.set_name(MY) == "Mine"
    again.delete_set(two)
    assert ToolChest(path).active == MY and two not in ToolChest(path).order
    with pytest.raises(ValueError):
        again.delete_set(MY)
    assert json.load(open(path)) == again.items      # My Tools keeps the format older versions read


def test_tools_saved_before_there_were_sets_appear_in_my_tools_unchanged(tmp_path):
    tool = a_tool(tmp_path)
    old = {"zeta": tool, "alpha": tool}
    path = tmp_path / "t.json"
    path.write_text(json.dumps(old, indent=1))
    chest = ToolChest(str(path))
    assert chest.items == old and list(chest.items) == ["alpha", "zeta"]      # listed by name, as before


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", "\x00\x01"])
def test_a_damaged_file_is_set_aside_not_lost(tmp_path, text):
    path = tmp_path / "t.json"
    path.write_text(text)
    chest = ToolChest(str(path))
    assert chest.items == {} and chest.problems
    kept = [p for p in os.listdir(tmp_path) if p.startswith("t.json.damaged")]
    assert len(kept) == 1 and (tmp_path / kept[0]).read_text() == text
    chest.add_tool(MY, "x", a_tool(tmp_path))
    assert (tmp_path / kept[0]).read_text() == text


def test_one_bad_tool_does_not_take_the_others_and_a_newer_file_is_not_written(tmp_path):
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"good": a_tool(tmp_path), "bad": 3}))
    chest = ToolChest(str(path))
    assert list(chest.items) == ["good"] and any(p.startswith("t.json.damaged") for p in os.listdir(tmp_path))
    side = tmp_path / "t_sets.json"
    side.write_text(json.dumps({"version": 99}))
    newer = ToolChest(str(path))
    with pytest.raises(OSError):
        newer.new_set("x")
    assert json.loads(side.read_text()) == {"version": 99}


def test_without_settings_the_users_own_file_is_never_touched():
    assert ToolChest().path is None


# ---------- draw with the tool's look ----------
def _look_shape(d):
    d.add_rect(0, fitz.Rect(20, 20, 80, 60), color=(0, 0, 1), width=4, fill=(0, 1, 0), opacity=0.5)
    ms.set_hatch(d.markups()[0], "cross")


def _look_ellipse(d):
    d.add_ellipse(0, fitz.Rect(20, 20, 80, 60), color=(0, 0, 1), width=4)


def _look_line(d):
    a = d.add_line(0, (20, 20), (90, 60), color=(0, 0, 1), width=4, arrow=True)
    a.set_border(style="D", dashes=[6, 3])
    a.update()


def _look_polyline(d):
    d.add_polyline(0, [(20, 20), (50, 70), (90, 20)], color=(0, 0, 1), width=4)


def _look_polygon(d):
    d.add_polygon(0, [(20, 20), (90, 20), (60, 70)], color=(0, 0, 1), width=4)


def _look_cloud(d):
    d.add_cloud(0, fitz.Rect(20, 20, 120, 90), color=(0, 0, 1), width=4)


def _look_polycloud(d):
    d.add_cloud_polygon(0, [(20, 20), (120, 20), (60, 90)], (0, 0, 1), 4)


def _look_text(d):
    d.add_text(0, fitz.Rect(20, 20, 140, 60), "note", color=(0, 0, 1), fontsize=17)
    ms.format_text(d.markups()[-1], font="times", bold=True)


def _look_highlight(d):
    d.add_highlight(0, fitz.Rect(20, 20, 90, 34), color=(0, 0, 1))


def _look_length(d):
    d.add_length(0, [(20, 20), (90, 20)], color=(0, 0, 1))


def _look_perimeter(d):
    d.add_perimeter(0, [(20, 20), (90, 20), (60, 70)], color=(0, 0, 1))


def _look_area(d):
    d.add_area(0, [(20, 20), (90, 20), (60, 70)], color=(0, 0, 1))


def _look_volume(d):
    d.add_area(0, [(20, 20), (90, 20), (60, 70)], color=(0, 0, 1), depth=3)


def _look_radius(d):
    d.add_radius(0, (60, 60), (90, 60), color=(0, 0, 1))


def _look_radius3(d):
    d.add_radius_arc(0, (20, 60), (50, 30), (80, 60), color=(0, 0, 1))


def _look_diameter(d):
    d.add_diameter(0, (20, 60), (80, 60), color=(0, 0, 1))


def _look_count(d):
    d.add_count(0, (60, 60), color=(0, 0, 1), group="Doors")


def _d_box(cv):
    drag(cv, (100, 200), (220, 300))


def _d_points(*pts, close=False):
    def draw(cv):
        for p in pts:
            click(cv, p)
        if close:
            click(cv, pts[-1], dbl=True)
    return draw


def _look_pen(d):
    d.add_freehand(0, [(20, 20), (50, 70), (90, 20)], color=(0, 0, 1), width=4)


def _look_highlighter(d):
    d.add_highlighter(0, [(20, 20), (90, 30)], (0, 0, 1))


def _look_arc(d):
    d.add_arc(0, (20, 60), (50, 30), (80, 60), color=(0, 0, 1), width=4)


def _look_dimension(d):
    d.add_dimension(0, (20, 20), (90, 20), "3 m", (0, 0, 1), 4)


def _look_cloudplus(d):
    d.add_cloud_plus(0, [(20, 20), (100, 20), (60, 90)], "why", fitz.Rect(150, 20, 250, 60), (0, 0, 1), 4)


def _look_ellipse_area(d):
    d.add_ellipse_area(0, fitz.Rect(20, 20, 80, 60), color=(0, 0, 1))


def _look_underline(d):
    d.add_underline(0, fitz.Rect(20, 20, 90, 34), color=(0, 0, 1))


def _look_note(d):
    d.add_note(0, (30, 30), "why")


def _d_dimension(cv):
    drag(cv, (100, 200), (220, 200))
    cv.text_editor.setPlainText("5 m") if hasattr(cv.text_editor, "setPlainText") else cv.text_editor.setText("5 m")
    cv.commit_text()


def _d_cloudplus(cv):
    _d_points(*TRI, close=True)(cv)
    drag(cv, (300, 200), (420, 260))
    cv.text_editor.setPlainText("check")
    cv.commit_text()


def _look_angle(d):
    d.add_angle(0, (90, 20), (20, 20), (20, 90), color=(0, 0, 1))


TRI = ((100, 200), (200, 200), (200, 300))
CASES = {
    "Rectangle": (_look_shape, _d_box, None),
    "Ellipse": (_look_ellipse, _d_box, None),
    "Arrow": (_look_line, _d_box, None),
    "Polyline": (_look_polyline, _d_points(*TRI, close=True), None),
    "Polygon": (_look_polygon, _d_points(*TRI, close=True), None),
    "Cloud": (_look_cloud, _d_box, None),
    "PolyCloud": (_look_polycloud, _d_points(*TRI, close=True), None),
    "Text": (_look_text, _d_box, None),
    "Highlight": (_look_highlight, _d_box, None),
    "Length": (_look_length, _d_points((100, 200), (200, 200), close=True), ("length", 10)),
    "Perimeter": (_look_perimeter, _d_points(*TRI, close=True), ("perimeter", 34.14)),
    "Area": (_look_area, _d_points(*TRI, close=True), ("area", 50)),
    "Volume": (_look_volume, _d_points(*TRI, close=True), ("volume", 150)),
    "Radius": (_look_radius, _d_points((150, 250), (200, 250)), ("radius", 5)),
    "Radius3": (_look_radius3, _d_points((100, 250), (150, 200), (200, 250)), ("radius", 5)),
    "Diameter": (_look_diameter, _d_box, ("diameter", 15.6)),
    "Count": (_look_count, _d_points((150, 250)), ("count", 1)),
    "Angle": (_look_angle, _d_points((200, 200), (100, 200), (100, 300)), ("angle", 90)),
    "Pen": (_look_pen, _d_box, None),
    "Highlighter": (_look_highlighter, _d_box, None),
    "Arc": (_look_arc, _d_points((100, 250), (200, 250), (150, 200)), None),
    "Dimension": (_look_dimension, _d_dimension, None),
    "CloudPlus": (_look_cloudplus, _d_cloudplus, None),
    "EllipseArea": (_look_ellipse_area, _d_box, ("area", 94)),
    "Underline": (_look_underline, _d_box, None),
    "Note": (_look_note, _d_points((150, 250)), None),
}


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("tool", CASES)
def test_draw_mode_gives_a_new_markup_the_look_of_the_tool(win, tmp_path, monkeypatch, tool, rotation):
    make, draw, measured = CASES[tool]
    w = win
    src = Document(blank(tmp_path, "src.pdf"))
    make(src)
    source = src.markups()[0]
    data = tool_snapshot(source)
    data["subject"], data["mode"] = "My look", "draw"
    assert tool_look.canvas_tool(data) == tool
    want = ms._style(source)
    w.doc.set_scale(FEET)
    w.doc.doc[0].set_rotation(rotation)
    w.cv.reload()
    w.chest.items = {"t": data}
    w._arm_chest("t")
    assert w.cv.tool == tool
    revision = w.doc.revision
    monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, **k: ("hello", True)))
    draw(w.cv)
    if tool == "Text":                                   # typed on the page
        w.cv.text_editor.setPlainText("hello")
        w.cv.commit_text()
    assert len(ms.without_parts(marks(w))) == 1, w.statusBar().currentMessage()
    m = ms.without_parts(marks(w))[0]
    assert m.subject == "My look"
    got = ms._style(m)
    for key in ("stroke", "width", "dashes", "ends", "fill", "opacity", "hatch"):
        if key in want:
            assert got.get(key) == want[key], key
    if "text" in want:
        assert [got["text"][k] for k in ("font", "bold", "size")] == [want["text"][k] for k in ("font", "bold", "size")]
    if measured:
        kind, value, _unit = m.measurement()
        assert kind == measured[0] and value == pytest.approx(measured[1], rel=0.05)
    assert w.doc.revision >= revision + 1
    w.undo()
    assert marks(w) == [] and w.doc.doc[0].first_annot is None          # one step: labels and all


def test_a_cancelled_text_box_adds_no_undo_step_and_the_look_ends_with_the_tool(win, tmp_path, monkeypatch):
    w = win
    src = Document(blank(tmp_path, "src.pdf"))
    _look_text(src)
    w.chest.items = {"t": dict(tool_snapshot(src.markups()[0]), mode="draw")}
    w._arm_chest("t")
    steps = len(w.doc._undo)
    drag(w.cv, (100, 200), (220, 300))
    w.cv.commit_text()                                   # nothing typed: nothing made
    assert len(w.doc._undo) == steps and marks(w) == []
    w.set_tool("Rectangle")
    assert w.cv.look is None
    drag(w.cv, (100, 200), (220, 300))
    assert tuple(marks(w)[0].annot.colors["stroke"]) == (1.0, 0.0, 0.0)


def test_a_double_click_and_the_mark_switch_between_the_two_modes(win, tmp_path):
    w = win
    w.chest.items = {"box": a_tool(tmp_path)}
    w._refresh_chest()
    w.show_panel("Tool Chest")
    item = w.chest_my.child(0)
    w.chest_tree.scrollToItem(item)
    w._chest_double_clicked(item, 0)
    assert w.chest.items["box"]["mode"] == "draw" and w.cv.tool == "Rectangle" and w.cv.look
    w._chest_clicked(item, 2)
    assert "mode" not in w.chest.items["box"] and w.cv.tool_chest_item
    assert "exact copy" in item.toolTip(2)


def test_copy_and_draw_work_in_the_second_pane_and_after_a_save(win, tmp_path):
    w = win
    w.chest.items = {"box": a_tool(tmp_path)}
    w.open(blank(tmp_path, "b.pdf"))
    assert w.split_view(Qt.Horizontal)
    QtWidgets_app().processEvents()
    second = w.panes[1].canvas()
    w._arm_chest("box")
    w.doc.save()
    click(second, (100, 200))
    assert [m.rect.x0 for m in second.doc.markups()] == [pytest.approx(100, abs=2)]
    assert all(c.tool_chest_item is None for c in w.canvases())
    w.chest.set_mode(MY, "box", "draw")
    w._arm_chest("box")
    drag(second, (200, 300), (260, 360))
    assert len(second.doc.markups()) == 2
    assert tuple(second.doc.markups()[1].annot.colors["stroke"]) == (0, 0, 1)


# ---------- recent tools ----------
def test_recent_tools_fill_themselves_are_limited_and_can_be_turned_off(win):
    w = win
    for _ in range(2):
        w.set_tool("Rectangle")
        drag(w.cv, (100, 150), (200, 220))
    assert list(w.chest.tools(RECENT)) == ["Rectangle"]        # the same look once
    for i in range(14):
        w.color = (i / 20, 0, 0)
        w._each_canvas("color", w.color)
        w.set_tool("Rectangle")
        drag(w.cv, (100, 250), (200, 320))
    assert len(w.chest.tools(RECENT)) == 12
    w._refresh_chest()
    assert w.chest_tree.findItems("Recent Tools", Qt.MatchExactly)
    w.chest.set_recent_on(False)
    w._refresh_chest()
    assert not w.chest_tree.findItems("Recent Tools", Qt.MatchExactly) and w.chest.tools(RECENT) == {}
    w.set_tool("Ellipse")
    drag(w.cv, (100, 350), (200, 420))
    assert w.chest.tools(RECENT) == {}


# ---------- number keys ----------
def test_number_keys_pick_the_tools_of_the_marked_set_and_never_while_typing(win, tmp_path):
    w = win
    sid = w.chest.new_set("Keys")
    w.chest.add_tool(sid, "one", a_tool(tmp_path))
    w.chest.set_active(sid)
    w._refresh_chest()
    w.cv.setFocus()
    QtTest.QTest.keyClick(w.cv, Qt.Key_2)
    assert w.cv.tool_chest_item is None and "no tool 2" in w.statusBar().currentMessage()
    QtTest.QTest.keyClick(w.cv, Qt.Key_1)
    assert w.cv.tool_chest_item
    click(w.cv, (100, 200))
    assert len(marks(w)) == 1
    w.set_tool("Text")
    w.cv._open_editor({"kind": "cloudplus", "page": 0, "pts": [], "rect": fitz.Rect(10, 10, 90, 40)},
                      fitz.Rect(10, 10, 90, 40), "", 11, multiline=True)
    QtTest.QTest.keyClick(w.cv.text_editor, Qt.Key_1)
    QtTest.QTest.keyClick(w.cv, Qt.Key_1)          # an editor is open: the canvas ignores it too
    assert w.cv.tool == "Text" and w.cv.tool_chest_item is None
    w.cv.cancel_text()
    w.chest_search.setFocus()
    QtTest.QTest.keyClicks(w.chest_search, "1")
    assert w.chest_search.text() == "1" and w.cv.tool_chest_item is None


# ---------- drawing scale ----------
def test_a_set_with_a_scale_places_copies_at_the_scale_of_the_page(tmp_path):
    src = Document(blank(tmp_path, "src.pdf"))
    src.set_scale(Scale("ft", 0.1))
    src.add_length(0, [(10, 10), (110, 10)])
    src.add_rect(0, fitz.Rect(10, 30, 110, 80), width=2)
    chest = ToolChest(str(tmp_path / "t.json"))
    sid = chest.new_set("Scaled")
    for m in src.markups():
        chest.add_tool(sid, m.subject, tool_snapshot(m))
    chest.set(sid, "scale", Scale("ft", 0.1))
    target = Document(blank(tmp_path))
    target.set_scale(Scale("in", 2.4))              # 0.2 ft per point: half as many points for the same size
    chest.place(target, "Length", 0, (100, 100), sid)
    chest.place(target, "Rectangle", 0, (100, 200), sid)
    length, box = target.markups()
    value, unit = length.measurement()[1:]
    assert unit == "in" and value == pytest.approx(10 * 12, rel=0.01)
    assert box.rect.width == pytest.approx(src.markups()[1].rect.width / 2, abs=1.5)
    assert box.annot.border["width"] == 2
    unscaled = Document(blank(tmp_path, "c.pdf"))
    chest.place(unscaled, "Rectangle", 0, (100, 200), sid)
    assert "no scale" in chest.note
    assert unscaled.markups()[0].rect.width == pytest.approx(src.markups()[1].rect.width, abs=1)


# ---------- set files ----------
def test_a_set_exports_and_imports(tmp_path):
    src = Document(blank(tmp_path, "src.pdf"))
    for make in (_look_shape, _look_text, _look_line):
        make(src)
    _look_area(src)
    src.add_stamp(0, fitz.Rect(200, 200, 320, 240), "OK")
    chest = ToolChest(None)
    tools = {f"t{i}": tool_snapshot(m) for i, m in enumerate(src.markups())}
    tools["group"] = group_snapshot(src.markups()[:2])
    tools["t0"]["mode"] = "draw"
    path = str(tmp_path / "s.ortools")
    tool_files.export_set(path, "Mine", tools, Scale("m", 0.01).to_dict())
    name, scale, back, res = tool_files.import_tools(path)
    assert res.skipped == [] and name == "Mine" and scale["unit"] == "m" and list(back) == list(tools)
    assert back == json.loads(json.dumps(tools))
    target = Document(blank(tmp_path))
    for tool in back.values():
        place_tool(target, 0, (30, 30), tool)


def test_a_hostile_set_file_is_refused_or_loses_only_the_bad_tools(tmp_path):
    good = a_tool(tmp_path)
    path = tmp_path / "s.ortools"

    def put(tools, **extra):
        path.write_text(json.dumps({"format": "openrevu-tool-set", "version": 1, "name": "x", "tools": tools, **extra}))

    bad = [dict(good, kind="Widget"), dict(good, rect=[0, 0, 1e9, 4]), dict(good, stroke=[5, 0, 0]),
           dict(good, subject="x" * 100_000), {"kind": "Line", "rect": [0, 0, 10, 10]},
           dict(good, kind="Group", parts=[dict(good, kind="Group", parts=[good])]), "text"]
    put([{"name": "good", "tool": dict(good, evil="/JavaScript")}]
        + [{"name": f"bad{i}", "tool": t} for i, t in enumerate(bad)])
    _name, _scale, tools, res = tool_files.import_tools(str(path))
    assert list(tools) == ["good"] and len(res.skipped) == len(bad) and "evil" not in tools["good"]
    path.write_text('{"format": "openrevu-tool-set", "version": 1, "tools": [NaN]}')
    for text in (path.read_text(), "[" * 100_000, '{"format": "other"}'):
        path.write_text(text)
        with pytest.raises(ValueError):
            tool_files.import_tools(str(path))
    put([], version=7)
    with pytest.raises(ValueError):
        tool_files.import_tools(str(path))
    path.write_bytes(b" " * (tool_files.MAX_FILE + 1))
    with pytest.raises(ValueError):
        tool_files.import_tools(str(path))


def test_import_and_export_from_the_panel(win, tmp_path, monkeypatch):
    w = win
    w.chest.items = {"box": a_tool(tmp_path)}
    path = str(tmp_path / "out.ortools")
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (path, "")))
    w.export_tools(MY)
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (path, "")))
    shown = []
    monkeypatch.setattr(W.QMessageBox, "exec_", lambda self: shown.append(self.text()) or 0)
    w.import_tools()
    assert shown == ["1 tool(s) imported."]
    assert w.chest_tree.findItems("My Tools (2)", Qt.MatchExactly)[0].child(0).text(0) == "box"


# ---------- adding from the page ----------
def test_several_markups_become_one_grouped_tool_in_a_chosen_set(win, monkeypatch):
    w = win
    w.set_tool("Rectangle")
    drag(w.cv, (100, 100), (160, 140))
    w.set_tool("Ellipse")
    drag(w.cv, (200, 160), (260, 220))
    w.set_tool("Select")
    w.cv.select_all()
    sid = w.chest.new_set("Kit")
    menu = w.build_context_menu(w.cv.selected, 0, (130, 120))
    sub = next(a.menu() for a in menu.actions() if a.text() == "Add to Tool Chest…")
    assert [a.text() for a in sub.actions() if a.text()] == ["My Tools", "Kit", "New tool set…"]
    answer(monkeypatch, "Pair")
    next(a for a in sub.actions() if a.text() == "Kit").trigger()
    assert list(w.chest.tools(sid)) == ["Pair"] and len(w.chest.tools(sid)["Pair"]["parts"]) == 2
    w._arm_chest("Pair", sid)
    steps = len(w.doc._undo)
    click(w.cv, (300, 400))
    assert len(marks(w)) == 4 and len(w.doc._undo) == steps + 1
    new = marks(w)[2:]
    assert group_id(new[0]) and group_id(new[0]) == group_id(new[1])
    assert new[1].rect.x0 - new[0].rect.x0 == pytest.approx(100, abs=2)
    click(w.cv, (300, 400))
    w._arm_chest("Pair", sid)
    click(w.cv, (300, 550))
    assert group_id(marks(w)[4]) != group_id(new[0])
    w.undo()
    w.undo()
    assert len(marks(w)) == 2


def test_a_group_holds_a_cloud_plus(tmp_path):
    d = Document(blank(tmp_path))
    d.add_cloud_plus(0, [(20, 20), (100, 20), (60, 90)], "why", fitz.Rect(150, 20, 250, 60))
    d.add_rect(0, fitz.Rect(20, 120, 60, 150))
    data = group_snapshot(d.markups())
    assert len(data["parts"]) == 2
    made = place_tool(d, 0, (300, 300), data)
    whole = [m for m in d.markups() if group_id(m) == group_id(made[0])]
    assert len(d.markups()) == 8 and len(whole) == 4
    d.undo()
    assert len(d.markups()) == 4


# ---------- the panel ----------
def test_search_grid_hidden_sets_and_dragging(win, tmp_path, monkeypatch):
    w = win
    sid = w.chest.new_set("Doors")
    w.chest.add_tool(sid, "Single leaf", a_tool(tmp_path))
    w.chest.add_tool(MY, "Window", a_tool(tmp_path))
    w._refresh_chest()

    def titles():
        t = w.chest_tree
        return [t.topLevelItem(i).text(0) for i in range(t.topLevelItemCount())]

    w.chest_search.setText("leaf")
    assert titles() == ["Doors"]
    w.chest_search.setText("")
    w.chest_drop(["tool", sid, "Single leaf"], MY, "Window")
    assert list(w.chest.items) == ["Single leaf", "Window"] and w.chest.tools(sid) == {}
    w.chest_drop(["tool", MY, "Window"], sid, None, True)
    assert list(w.chest.tools(sid)) == ["Window"] and "Window" in w.chest.items
    w.chest_drop(["set", sid], MY, None)
    assert w.chest.order.index(sid) < w.chest.order.index(MY)
    w.chest.set(sid, "view", "grid")
    w._refresh_chest()
    top = w.chest_tree.findItems("Doors", Qt.MatchExactly)[0]
    grid = w.chest_tree.itemWidget(top.child(0), 0)
    assert grid.count() == 1 and grid.item(0).toolTip().startswith("Window")
    w.chest.set(sid, "hidden", True)
    w._refresh_chest()
    assert "Doors" not in titles()
    answer(monkeypatch, "New name")
    w._rename_set(MY)
    w._refresh_chest()
    assert "New name" in titles()
    for menu in (w.chest_set_menu(MY), w.chest_set_menu(None), w.chest_tool_menu(MY, "Window")):
        assert menu.actions()
    monkeypatch.setattr(W.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("0.25:1:ft", True)))
    w.chest_set_scale(MY)
    assert w.chest.get(MY, "scale")["unit_per_pt"] == pytest.approx(1 / 18)


def test_a_recent_tool_keeps_the_size_it_was_placed_at(win, tmp_path):
    w = win
    sid = w.chest.new_set("Scaled")
    w.chest.add_tool(sid, "box", a_tool(tmp_path))
    w.chest.set(sid, "scale", Scale("ft", 0.1))
    w.doc.set_scale(Scale("ft", 0.2))
    w._arm_chest("box", sid)
    click(w.cv, (100, 200))
    w._arm_chest(next(iter(w.chest.tools(RECENT))), RECENT)
    click(w.cv, (300, 200))
    first, second = marks(w)
    assert first.rect.width == pytest.approx(second.rect.width, abs=1)


def test_dropping_on_itself_changes_nothing_and_a_bad_scale_is_refused(win, tmp_path, monkeypatch):
    w = win
    w.chest.items = {"a": a_tool(tmp_path), "b": a_tool(tmp_path)}
    order = list(w.chest.order)
    w.chest_drop(["tool", MY, "a"], MY, "a")
    w.chest_drop(["set", MY], MY, None)
    assert list(w.chest.items) == ["a", "b"] and w.chest.order == order
    shown = []
    monkeypatch.setattr(W.QMessageBox, "warning", staticmethod(lambda *a: shown.append(a[2])))
    for text in ("1:1:banana", "1:0:ft", "1:-1:ft", "1:nan:ft", "1:inf:ft", "junk"):
        monkeypatch.setattr(W.QInputDialog, "getItem", staticmethod(lambda *a, **k: (text, True)))
        w.chest_set_scale(MY)
    assert len(shown) == 6 and w.chest.get(MY, "scale") is None


def test_a_tab_opened_while_drawing_with_a_tool_draws_with_it_too(win, tmp_path):
    w = win
    w.chest.items = {"box": dict(a_tool(tmp_path), mode="draw")}
    w._arm_chest("box")
    w.open(blank(tmp_path, "b.pdf"))
    QtWidgets_app().processEvents()
    drag(w.cv, (100, 200), (200, 300))
    assert tuple(marks(w)[0].annot.colors["stroke"]) == (0, 0, 1)


def test_custom_fields_go_with_a_drawn_markup(win, tmp_path):
    w = win
    w.doc.add_column("Trade", "text")
    w.doc.add_rect(0, fitz.Rect(20, 20, 60, 50))
    w.doc.add_length(0, [(20, 100), (90, 100)])
    for m in w.doc.markups():
        w.doc.markup_by_xref(0, m.xref).set_custom("Trade", "Doors") if hasattr(w.doc, "markup_by_xref") \
            else next(x for x in w.doc.markups() if x.xref == m.xref).set_custom("Trade", "Doors")
    box, run = w.doc.markups()
    w.chest.items = {"box": dict(tool_snapshot(box), mode="draw"), "run": dict(tool_snapshot(run), mode="draw")}
    w._arm_chest("box")
    drag(w.cv, (100, 200), (200, 300))
    w._arm_chest("run")
    click(w.cv, (100, 400))
    click(w.cv, (200, 400))
    click(w.cv, (200, 400), dbl=True)
    assert [m.custom().get("Trade") for m in marks(w)[2:]] == ["Doors", "Doors"]
    w.undo()
    assert len(marks(w)) == 3


# ---------- takeoff properties and count symbols ----------
def test_a_saved_wall_draws_walls_of_its_height(win, tmp_path):
    from openrevu import quantities
    src = Document(blank(tmp_path, "src.pdf"))
    src.set_scale(FEET)
    src.add_length(0, [(100, 100), (200, 100)], subject="Block wall")
    quantities.set_properties(src.markups()[0], depth_in=108, openings_sq_in=20 * 144, sides=2, main="wall area",
                              units={"area": "yd"})
    tool = dict(tool_snapshot(src.markups()[0]), mode="draw")
    assert tool_look.canvas_tool(tool) == "WallArea"
    path = str(tmp_path / "walls.ortools")
    tool_files.export_set(path, "Walls", {"9 ft": tool})
    tool = tool_files.import_tools(path)[2]["9 ft"]              # through a file, too

    win.doc.set_scale(FEET)
    win.chest.items = {"9 ft": tool}
    win._arm_chest("9 ft")
    win.cv.set_zoom(1.0)                                         # clicks fall on whole points
    assert win.cv.tool == "WallArea"
    for p in ((100, 300), (300, 300), (300, 400)):
        click(win.cv, p)
    click(win.cv, (300, 400), dbl=True)
    m, = marks(win)
    kind, value, unit = quantities.reported(m)
    assert (m.subject, kind, unit) == ("Block wall", "wall area", "yd")
    assert value == pytest.approx(30 * 9 * 2 / 9, rel=0.01)       # 20 + 10 ft long, no openings copied
    win.doc.undo()
    assert not marks(win)

    placed = place_tool(win.doc, 0, (100, 100), dict(tool, mode="copy"))[0]
    assert quantities.reported(placed)[1] == pytest.approx((10 * 9 - 20) * 2 / 9)     # a copy keeps them


@pytest.mark.parametrize("symbol", ["triangle", "number"])
def test_a_saved_count_symbol_is_drawn_again(win, tmp_path, symbol):
    from openrevu import counting
    src = Document(blank(tmp_path, "src.pdf"))
    src.add_count(0, (100, 100), color=(0, 0.5, 0), group="Valves", symbol=symbol, size=20)
    tool = dict(tool_snapshot(src.markups()[0]), mode="draw")
    win.chest.items = {"t": tool}
    win._arm_chest("t")
    click(win.cv, (200, 200))
    click(win.cv, (300, 200))
    made = marks(win)
    assert [m.subject for m in made] == ["Valves"] * 2 and counting.total(win.doc, "Valves") == 2
    specs = [counting.spec(m) for m in made]
    assert [(s["symbol"], s["size"]) for s in specs] == [(symbol, 20)] * 2
    assert [s["number"] for s in specs] == ([1, 2] if symbol == "number" else [0, 0])
    assert tuple(round(v, 1) for v in made[0].annot.colors["fill" if symbol != "number" else "stroke"]) == (0, 0.5, 0)
    click(win.cv, (300, 200))                                   # a click on a mark still takes it away
    assert len(marks(win)) == 1
