"""The shape tools in the real window: mouse and key gestures, undo, files, clipboard, locks, Cloud+."""
import csv
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import fitz
import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W  # noqa: E402

from openrevu import markup_shapes as ms  # noqa: E402
from openrevu.core import Document, Scale  # noqa: E402
from openrevu.gui import SHORTCUTS, TOOL_GROUPS, Main  # noqa: E402
from openrevu.mcp_tools import Refused, Tools  # noqa: E402

Qt = QtCore.Qt
CORNERS = [(100, 100), (240, 100), (240, 190), (100, 190)]


@pytest.fixture
def win(tmp_path):
    d = Document()
    d.doc.new_page(width=612, height=792)
    path = str(tmp_path / "blank.pdf")
    d.save(path)
    w = Main(path)
    w.chest.path, w.chest.items = str(tmp_path / "toolchest.json"), {}      # never the user's own tools
    w.resize(1400, 900)
    w.show()
    w.activateWindow()
    assert QtTest.QTest.qWaitForWindowActive(w)
    pump()
    yield w
    w.mcp.stop()
    for i in range(w.tabs.count()):
        cv = w.tabs.widget(i)
        cv.cancel()
        cv.doc.modified = False
    w.close()
    w.deleteLater()
    pump()


def pump():
    for _ in range(3):
        W.QApplication.processEvents()


def at(w, x, y):
    return w.cv.mapFromScene(w.cv._to_scene(0, (x, y)))


def click(w, x, y, mods=Qt.NoModifier):
    QtTest.QTest.mouseClick(w.cv.viewport(), Qt.LeftButton, mods, at(w, x, y))
    pump()


def double(w, x, y):
    """As a real double click arrives: press, release, double click, release."""
    vp = w.cv.viewport()
    QtTest.QTest.mouseClick(vp, Qt.LeftButton, pos=at(w, x, y))
    QtTest.QTest.mouseDClick(vp, Qt.LeftButton, pos=at(w, x, y))
    QtTest.QTest.mouseRelease(vp, Qt.LeftButton, pos=at(w, x, y))
    pump()


def move(w, p):
    """A move with the button held. QTest.mouseMove alone is not delivered by every platform."""
    pos = at(w, *p)
    QtTest.QTest.mouseMove(w.cv.viewport(), pos)
    W.QApplication.sendEvent(w.cv.viewport(), QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pos, Qt.NoButton,
                                                              Qt.LeftButton, Qt.NoModifier))


def drag(w, *points):
    vp = w.cv.viewport()
    QtTest.QTest.mousePress(vp, Qt.LeftButton, pos=at(w, *points[0]))
    for p in points[1:]:
        move(w, p)
    QtTest.QTest.mouseRelease(vp, Qt.LeftButton, pos=at(w, *points[-1]))
    pump()


def key(widget, k, mods=Qt.NoModifier):
    QtTest.QTest.keyClick(widget, k, mods)
    pump()


def marks(w):
    return w.doc.markups()


def one(w, subject):
    found = [m for m in marks(w) if m.subject == subject]
    assert len(found) == 1, [m.subject for m in marks(w)]
    return found[0]


def near(a, b, tol=1.5):
    assert len(a) == len(b)
    for p, q in zip(a, b):
        assert tuple(p) == pytest.approx(tuple(q), abs=tol)


def type_text(w, text):
    ed = w.cv.text_editor
    assert ed is not None and ed.isVisible()
    QtTest.QTest.keyClicks(ed, text)
    return ed


def one_undo_step(w, count):
    """The last action added what is there now, and one Undo takes all of it away again."""
    assert len(marks(w)) == count
    w.undo()
    assert not marks(w)
    w.redo()
    assert len(marks(w)) == count


# ---------- making each shape ----------
def outline(w, tool, *, enter=False):
    w.set_tool(tool)
    for p in CORNERS[:-1]:
        click(w, *p)
    if enter:
        click(w, *CORNERS[-1])
        key(w.cv, Qt.Key_Return)
    else:
        double(w, *CORNERS[-1])


def make_cloud_plus(w, text="Check this"):
    outline(w, "CloudPlus")
    drag(w, (300, 220), (440, 270))
    ed = type_text(w, text)
    key(ed, Qt.Key_Return, Qt.ControlModifier)


def make_dimension(w, text="12 ft", a=(100, 300), b=(300, 300)):
    w.set_tool("Dimension")
    drag(w, a, b)
    ed = type_text(w, text)
    key(ed, Qt.Key_Return)


@pytest.mark.parametrize("enter", [False, True])
@pytest.mark.parametrize("tool, subject", [("Polygon", "Polygon"), ("PolyCloud", "Cloud")])
def test_outline_tools(win, tool, subject, enter):
    outline(win, tool, enter=enter)
    m = one(win, subject)
    assert m.kind == "Polygon"
    near(m.points(), CORNERS)
    assert win.cv.tool == "Select" and not win.cv.drawing()
    assert (ms.read(win.doc.doc, m.xref) or {}).get("t") == ("cloud" if tool == "PolyCloud" else None)
    one_undo_step(win, 1)


def test_an_outline_needs_three_corners(win):
    win.set_tool("Polygon")
    click(win, 100, 100)
    double(win, 200, 100)
    assert not marks(win) and win.cv.drawing()
    assert "three corners" in win.statusBar().currentMessage()


def test_arc_takes_start_end_and_a_point_on_the_curve(win):
    win.set_tool("Arc")
    for p in ((100, 300), (260, 300), (180, 240)):
        click(win, *p)
    m = one(win, "Arc")
    near(m.points(), [(100, 300), (180, 240), (260, 300)])
    one_undo_step(win, 1)


@pytest.mark.parametrize("clicks", [False, True])
def test_dimension_by_drag_or_two_clicks(win, clicks):
    win.set_tool("Dimension")
    if clicks:
        click(win, 100, 300)
        assert win.cv.text_editor is None
        click(win, 300, 300)
    else:
        drag(win, (100, 300), (300, 300))
    assert not marks(win)                                  # nothing is written until the text is in
    key(type_text(win, "12 ft"), Qt.Key_Return)
    m = one(win, "Dimension")
    assert m.comment == "12 ft"
    near(m.points(), [(100, 300), (300, 300)])
    assert win.cv.text_editor is None and win.cv.tool == "Select"
    one_undo_step(win, 1)


def test_cloud_plus_is_one_action(win):
    make_cloud_plus(win)
    assert len(marks(win)) == 3
    cloud = one(win, "Cloud+")
    near(cloud.points(), CORNERS)
    assert cloud.comment == one(win, "Cloud+ text").comment == "Check this"
    near([one(win, "Cloud+ text").rect], [(300, 220, 440, 270)])
    one_undo_step(win, 3)


def test_freehand_highlighter_keeps_a_closed_loop(win):
    win.set_tool("Highlighter")
    drag(win, (100, 100), (180, 110), (190, 160), (100, 100))
    m = one(win, "Highlighter")
    assert m.kind == "Ink" and len(m.points()[0]) == 4 and m.annot.opacity == pytest.approx(0.5)
    one_undo_step(win, 1)
    win.set_tool("Highlighter")
    click(win, 300, 300)                                   # a click draws nothing
    assert len(marks(win)) == 1


def test_eraser_rubs_out_once_for_each_drag(win):
    win.set_tool("Pen")
    drag(win, (100, 200), (200, 200), (300, 200))
    revision = win.doc.revision
    win.set_tool("Eraser")
    drag(win, (200, 170), (200, 230))
    assert win.doc.revision == revision + 1 and len(marks(win)[0].points()) == 2
    assert win.cv.tool == "Eraser"                          # stays until Esc
    drag(win, (500, 100), (520, 120))                      # touches nothing: no undo step
    assert win.doc.revision == revision + 1
    win.undo()
    assert len(marks(win)[0].points()) == 1
    key(win.cv, Qt.Key_Escape)
    assert win.cv.tool == "Select"


def test_format_painter(win):
    win.set_tool("Rectangle")
    drag(win, (100, 100), (180, 160))
    win.set_tool("Ellipse")
    drag(win, (250, 100), (330, 160))
    win.set_tool("Rectangle")
    drag(win, (400, 100), (480, 160))
    source = marks(win)[0]
    source.set_colors(stroke=(0, 0, 1), fill=(0, 1, 0))
    ms.set_hatch(marks(win)[0], "brick")
    win.cv.invalidate()
    win.set_tool("Painter")
    click(win, 140, 130)                                   # the source
    revision = win.doc.revision
    click(win, 290, 130)
    click(win, 440, 130)
    assert win.doc.revision == revision + 2 and win.cv.tool == "Painter"
    for m in marks(win)[1:]:
        assert tuple(m.annot.colors["stroke"]) == (0, 0, 1) and ms.hatch_of(m)["pattern"] == "brick"
    win.undo()
    assert ms.hatch_of(marks(win)[2]) is None and ms.hatch_of(marks(win)[1])
    click(win, 440, 130)                                   # the source is still held after an undo
    assert ms.hatch_of(marks(win)[2])["pattern"] == "brick"
    key(win.cv, Qt.Key_Escape)
    assert win.cv.tool == "Select"


@pytest.mark.parametrize("tool", ["Polygon", "PolyCloud", "CloudPlus", "Arc", "Dimension", "Highlighter"])
def test_escape_leaves_nothing_behind(win, tool):
    revision = win.doc.revision
    win.set_tool(tool)
    if tool == "Highlighter":
        QtTest.QTest.mousePress(win.cv.viewport(), Qt.LeftButton, pos=at(win, 100, 100))
        move(win, (200, 120))
        key(win.cv, Qt.Key_Escape)
        QtTest.QTest.mouseRelease(win.cv.viewport(), Qt.LeftButton, pos=at(win, 200, 120))
    else:
        click(win, 100, 100)
        click(win, 200, 120)
        key(win.cv, Qt.Key_Escape)
    assert not marks(win) and not win.cv.drawing() and win.doc.revision == revision
    assert not win.cv._overlay


def test_escape_at_each_later_stage_of_a_cloud_plus_and_a_dimension(win):
    revision = win.doc.revision
    outline(win, "CloudPlus")
    assert win.cv.drawing()
    key(win.cv, Qt.Key_Escape)                             # before the box
    outline(win, "CloudPlus")
    drag(win, (300, 220), (440, 270))
    key(type_text(win, "no"), Qt.Key_Escape)               # while typing
    assert win.cv.text_editor is None and not win.cv.drawing() and win.cv.tool == "CloudPlus"
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    key(type_text(win, "no"), Qt.Key_Escape)
    outline(win, "CloudPlus")
    drag(win, (300, 220), (440, 270))
    key(win.cv.text_editor, Qt.Key_Return, Qt.ControlModifier)     # no text: no Cloud+
    assert not marks(win) and win.doc.revision == revision


def test_shortcuts_pick_the_tools_and_do_not_fire_while_typing(win):
    assert len(set(SHORTCUTS.values())) == len(SHORTCUTS)
    for tool in ("Polygon", "Arc", "Dimension", "CloudPlus", "Highlighter", "Eraser", "Painter"):
        win.set_tool("Select")
        win.cv.setFocus()
        key(win.cv, getattr(Qt, "Key_" + SHORTCUTS[tool][-1]), Qt.ShiftModifier)
        assert win.cv.tool == tool
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    ed = win.cv.text_editor
    typed = ""
    for seq in SHORTCUTS.values():
        shift = Qt.ShiftModifier if seq.startswith("Shift+") else Qt.NoModifier
        letter = seq[-1] if shift else seq.lower()
        QtTest.QTest.keyClick(ed, letter, shift)
        typed += letter
        assert win.cv.tool == "Dimension" and win.cv.text_editor is ed, seq
    assert ed.text() == typed
    key(ed, Qt.Key_Escape)


def test_tools_sit_in_the_existing_groups(win):
    assert list(TOOL_GROUPS) == ["Shapes", "Text & Review", "Stamp & Sign", "Insert", "Measure"]
    for tool in ("Polygon", "PolyCloud", "CloudPlus", "Arc", "Dimension", "Highlighter", "Eraser", "Painter"):
        win.set_tool(tool)
        group = win.tool_to_group[tool]
        assert win.group_buttons[group].defaultAction() is win.tool_actions[tool]


def test_toolbar_opacity_is_part_of_the_same_step(win):
    win.opacity = 0.5
    win.cv.opacity = 0.5

    def arc():
        win.set_tool("Arc")
        for p in ((100, 300), (260, 300), (180, 240)):
            click(win, *p)

    for make, count, drawn in ((arc, 1, "arc"), (lambda: make_dimension(win), 1, "dimension"),
                               (lambda: make_cloud_plus(win), 3, "cloudplus")):
        revision = win.doc.revision
        make()
        assert len(marks(win)) == count and win.doc.revision == revision + 1, drawn
        for m in marks(win):
            assert m.annot.opacity == pytest.approx(0.5), m.subject
        assert ms.read(win.doc.doc, marks(win)[0].xref)["t"] == drawn
        win.undo()
        assert not marks(win), drawn


def test_no_shortcut_is_used_twice_in_the_window(win):
    used = {}
    for a in win.findChildren(W.QAction):
        for seq in a.shortcuts():
            if not seq.isEmpty():
                used.setdefault(seq.toString(), set()).add(a)
    for sc in win.findChildren(W.QShortcut):
        used.setdefault(sc.key().toString(), set()).add(sc)
    clashes = {k: [getattr(o, "text", lambda: "shortcut")() for o in v] for k, v in used.items() if len(v) > 1}
    mine = {SHORTCUTS[t] for t in ("Polygon", "Arc", "Dimension", "CloudPlus", "Highlighter", "Eraser", "Painter")}
    assert mine <= set(used)
    assert not mine & set(clashes), clashes


# ---------- editing text ----------
def test_double_click_edits_text_box_dimension_and_cloud_plus(win, monkeypatch):
    monkeypatch.setattr(W.QInputDialog, "getMultiLineText", staticmethod(lambda *a, **k: ("old", True)))
    win.set_tool("Text")
    drag(win, (350, 100), (500, 150))
    monkeypatch.undo()
    make_cloud_plus(win)
    make_dimension(win, a=(100, 350), b=(300, 350))
    for point, subject, enter in (((425, 125), "Text", Qt.ControlModifier), ((200, 350), "Dimension", Qt.NoModifier),
                                  ((370, 245), "Cloud+", Qt.ControlModifier)):
        revision = win.doc.revision
        double(win, *point)
        ed = win.cv.text_editor
        assert ed is not None, subject
        ed.selectAll()
        QtTest.QTest.keyClicks(ed, "new " + subject)
        key(ed, Qt.Key_Return, enter)
        assert win.cv.text_editor is None and win.doc.revision == revision + 1
        assert one(win, subject).comment == "new " + subject
    assert one(win, "Cloud+ text").comment == "new Cloud+"
    double(win, 200, 350)                                  # unchanged text: no undo step
    revision = win.doc.revision
    key(win.cv.text_editor, Qt.Key_Return)
    assert win.doc.revision == revision


def test_typed_text_is_committed_before_save_tool_change_and_undo(win):
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    type_text(win, "saved")
    win.save()
    assert win.cv.text_editor is None and not win.doc.modified
    assert [m.comment for m in Document(win.doc.path).markups()] == ["saved"]
    win.set_tool("Dimension")
    drag(win, (100, 350), (300, 350))
    type_text(win, "switched")
    win.set_tool("Rectangle")
    assert win.cv.tool == "Rectangle" and win.tool_actions["Rectangle"].isChecked()
    assert [m.comment for m in marks(win)] == ["saved", "switched"]
    win.set_tool("Dimension")
    drag(win, (100, 400), (300, 400))
    type_text(win, "undone")
    win.undo()
    assert [m.comment for m in marks(win)] == ["saved", "switched"]


def test_a_click_elsewhere_finishes_the_text(win):
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    type_text(win, "done")
    click(win, 500, 100)
    assert one(win, "Dimension").comment == "done" and win.cv.text_editor is None


def test_switching_and_closing_tabs_keeps_the_typed_text(win, tmp_path, monkeypatch):
    other = str(tmp_path / "other.pdf")
    d = Document()
    d.doc.new_page(width=612, height=792)
    d.save(other)
    win.open(other)
    win.tabs.setCurrentIndex(0)
    pump()
    first = win.cv
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    type_text(win, "moved away")
    win.tabs.setCurrentIndex(1)
    pump()
    assert first.text_editor is None and [m.comment for m in first.doc.markups()] == ["moved away"]
    assert win.tabs.tabText(0).startswith("*") and not marks(win)
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    type_text(win, "closed")
    asked = []
    monkeypatch.setattr(W.QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(1) or W.QMessageBox.Save))
    win.close_tab(1)
    assert asked and [m.comment for m in Document(other).markups()] == ["closed"]
    assert win.tabs.count() == 1


def test_closing_the_window_asks_about_the_typed_text(win, monkeypatch):
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    type_text(win, "last words")
    asked = []
    monkeypatch.setattr(W.QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(1) or W.QMessageBox.Cancel))
    assert not win.close() and asked
    assert [m.comment for m in marks(win)] == ["last words"]


def test_writes_by_claude_wait_while_text_is_typed(win):
    tools = Tools(win)
    win.set_tool("Dimension")
    drag(win, (100, 300), (300, 300))
    assert not tools.busy(False) and "typing" in tools.busy(True)
    key(win.cv.text_editor, Qt.Key_Escape)
    assert not tools.busy(True)
    outline(win, "CloudPlus")                              # waiting for its text box
    assert "drawing" in tools.busy(True)


# ---------- files, clipboard, tool chest ----------
def everything(w):
    """One of each new shape, a hatched rectangle, a stamp and a text highlight."""
    make_cloud_plus(w)
    make_dimension(w)
    w.set_tool("Arc")
    for p in ((350, 320), (450, 320), (400, 290)):
        click(w, *p)
    w.set_tool("Highlighter")
    drag(w, (100, 400), (200, 405))
    w.set_tool("Rectangle")
    drag(w, (250, 370), (330, 420))
    w.cv.select(one(w, "Rectangle"))
    w.set_hatch("dots")
    w.doc.add_stamp(0, (350, 370, 470, 410), "APPROVED")
    w.doc.add_highlight(0, (100, 430, 220, 445))
    w.cv.invalidate()


def described(doc):
    return sorted((m.subject, m.kind, m.comment, (ms.read(doc.doc, m.xref) or {}).get("t", ""),
                   ((ms.hatch_of(m) or {}).get("pattern") or "") if ms.can_hatch(m) else "")
                  for m in doc.markups())


def test_save_and_reopen_keeps_every_shape(win):
    everything(win)
    before = described(win.doc)
    win.save()
    assert described(Document(win.doc.path)) == before


def test_copy_paste_duplicate_and_cut(win):
    everything(win)
    singles = [m.subject for m in ms.without_parts(marks(win))]
    for subject in singles:
        before = described(win.doc)
        win.cv.select(one(win, subject))
        win.cv.setFocus()
        key(win.cv, Qt.Key_C, Qt.ControlModifier)
        key(win.cv, Qt.Key_V, Qt.ControlModifier)
        added = list(described(win.doc))
        for row in before:
            added.remove(row)
        assert added and {r[0] for r in added} <= {subject, subject + " text", subject + " leader"}, subject
        assert len(added) == (3 if subject == "Cloud+" else 1), subject
        assert all(row in before for row in added), (subject, added)      # hatch and drawing survive
        win.undo()
        assert described(win.doc) == before
    win.cv.select(one(win, "Cloud+"))
    key(win.cv, Qt.Key_D, Qt.ControlModifier)
    assert len(ms.without_parts(marks(win))) == len(singles) + 1
    win.undo()
    total = len(marks(win))
    win.cv.select(one(win, "Cloud+ text"))                 # any part stands for the whole
    assert win.cv.selected.subject == "Cloud+"
    win.cut_markup()
    assert len(marks(win)) == total - 3
    win.paste_markup()
    assert len(marks(win)) == total


def test_tool_chest_round_trip(win, monkeypatch):
    everything(win)
    names = []
    for m_subject in [m.subject for m in ms.without_parts(marks(win))]:
        monkeypatch.setattr(W.QInputDialog, "getText", staticmethod(lambda *a, _n=m_subject, **k: (_n, True)))
        win.cv.select(one(win, m_subject))
        win.chest_add()
        names.append(m_subject)
    assert sorted(win.chest.items) == sorted(names)
    saved = json.loads(open(win.chest.path).read())
    for name in names:
        before = len(marks(win))
        win._arm_chest(name)
        click(win, 120, 450)
        assert len(marks(win)) == before + (3 if name == "Cloud+" else 1), name
        win.undo()
        assert len(marks(win)) == before
    assert saved == json.loads(json.dumps(win.chest.items))


# written by ToolChest.add before the shape tools existed (commit 3d9f262)
OLD_TOOLCHEST = r'''{"shape":{"kind":"Square","subject":"Rectangle","comment":"","stroke":[0.0,0.0,1.0],"fill":[],"width":2.0,"opacity":-1,"rect":[9.0,9.0,91.0,61.0],"vertices":null,"arrow":false},
 "length":{"kind":"Line","subject":"Length","comment":"","stroke":[0.0,0.4000000059604645,1.0],"fill":[],"width":1.5,"opacity":-1,"rect":[8.5,98.5,111.5,101.5],"vertices":[[10.0,100.0],[110.0,100.0]],"arrow":false,"measurement":"length","label":true,"cutouts":[],"custom":{},
 "column_types":{}},
 "area":{"kind":"Polygon","subject":"Area","comment":"","stroke":[0.0,0.6000000238418579,0.20000000298023224],"fill":[0.0,0.6000000238418579,0.20000000298023224],"width":1.5,"opacity":0.25,"rect":[8.5,148.5,111.5,251.5],"vertices":[[10.0,150.0],[110.0,150.0],[110.0,250.0]],"arrow":false,"measurement":"area","label":true,"cutouts":[],"custom":{},
 "column_types":{}}}'''


def test_tool_sets_saved_by_earlier_versions_still_load(win):
    with open(win.chest.path, "w", encoding="utf-8") as f:
        f.write(OLD_TOOLCHEST)
    win.chest = type(win.chest)(win.chest.path)
    win.doc.set_scale(Scale("ft", 0.1))
    assert sorted(win.chest.items) == ["area", "length", "shape"]
    for i, name in enumerate(("shape", "length", "area")):
        win._arm_chest(name)
        click(win, 150, 150 + 150 * i)
    assert [(m.kind, m.subject) for m in marks(win)] == [("Square", "Rectangle"), ("Line", "Length"),
                                                        ("Polygon", "Area")]
    assert marks(win)[1].measurement()[1] == pytest.approx(10)
    assert marks(win)[2].measurement()[1] == pytest.approx(50)
    near([marks(win)[0].rect[:2]], [(150, 150)], 3)


# ---------- moving points ----------
def test_dragging_a_point_redraws_arcs_clouds_and_dimensions(win):
    win.set_tool("Arc")
    for p in ((100, 300), (260, 300), (180, 240)):
        click(win, *p)
    win.cv.select(one(win, "Arc"))
    drag(win, (180, 240), (180, 200))
    near(one(win, "Arc").points(), [(100, 300), (180, 200), (260, 300)])
    assert one(win, "Arc").rect.y0 < 201
    click(win, 140, 225, Qt.AltModifier)                   # alt-click must not add a fourth point to an arc
    assert len(one(win, "Arc").points()) == 3
    make_cloud_plus(win)
    win.cv.select(one(win, "Cloud+ leader"))
    text = one(win, "Cloud+ text").rect
    drag(win, CORNERS[0], (80, 80))
    near(one(win, "Cloud+").points(), [(80, 80)] + CORNERS[1:])
    near([one(win, "Cloud+ text").rect], [tuple(text)])     # only the point moved
    make_dimension(win, a=(100, 400), b=(300, 400))
    win.cv.select(one(win, "Dimension"))
    drag(win, (300, 400), (300, 500))
    m = one(win, "Dimension")
    near(m.points(), [(100, 400), (300, 500)])
    assert m.rect.y1 >= 500 and m.comment == "12 ft" and ms.read(win.doc.doc, m.xref)["t"] == "dimension"


def test_a_measurement_copies_through_the_clipboard(win):
    win.doc.add_length(0, [(100, 100), (300, 100)])
    win.cv.invalidate()
    value = marks(win)[0].measurement()
    win.cv.select(marks(win)[0])
    win.copy_markup()
    win.paste_markup()
    assert [m.measurement() for m in marks(win)] == [value, value]


def test_a_slanted_dimension_is_only_hit_near_its_line(win):
    make_dimension(win, a=(100, 100), b=(300, 300))
    assert win.doc.markup_at(0, (200, 200)) is not None
    assert win.doc.markup_at(0, (280, 120)) is None


# ---------- Cloud+ as one ----------
def test_cloud_plus_is_one_row_and_acts_as_a_whole(win, tmp_path):
    make_cloud_plus(win)
    assert win.mk_table.rowCount() == 1
    assert win.mk_table.item(0, 1).text() == "Cloud+"
    path = str(tmp_path / "list.csv")
    win.doc.export_csv(path)
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert len(rows) == 2 and rows[1][2] == "Cloud+"
    win.cv.select(None)
    win.mk_table.selectRow(0)
    pump()
    assert len(win.cv.selection) == 3 and win.cv.selected.subject == "Cloud+"
    rects = {m.subject: m.rect for m in marks(win)}
    drag(win, (170, 145), (200, 165))
    for m in marks(win):
        if m.subject != "Cloud+ leader":
            near([m.rect], [tuple(rects[m.subject] + (30, 20, 30, 20))], 3)
    win.undo()
    win.cv.select(one(win, "Cloud+ text"))
    win.cv.setFocus()
    key(win.cv, Qt.Key_Delete)
    assert not marks(win) and win.mk_table.rowCount() == 0
    win.undo()
    assert len(marks(win)) == 3


def test_two_cloud_plus_cannot_share_a_group_and_ungroup_keeps_one_whole(win):
    make_cloud_plus(win)
    ms.duplicate(one(win, "Cloud+"), (0, 200))
    win.cv.invalidate()
    win.cv.select_all()
    win.cv.group_selection()
    assert "cannot be in one group" in win.statusBar().currentMessage()
    win.cv.select(marks(win)[0])
    revision = win.doc.revision
    menu = W.QMenu()
    win.cv.add_selection_actions(menu)
    assert not any(a.text().startswith("Ungroup") for a in menu.actions())
    win.cv.ungroup_selection()                             # one Cloud+ is one markup: nothing to ungroup
    win._after_change()
    assert win.doc.revision == revision and win.mk_table.rowCount() == 2
    win.set_tool("Rectangle")
    drag(win, (450, 60), (500, 90))
    box = one(win, "Rectangle")
    win.cv._set_selection([m for m in marks(win) if m.xref == box.xref
                          or m.xref in {c.xref for c in marks(win)[:3]}])
    win.cv.group_selection()
    assert len(win.cv.selection) == 4
    win.cv.ungroup_selection()
    win.cv.select(one(win, "Rectangle"))
    assert len(win.cv.selection) == 1
    win.cv.select(marks(win)[0])
    assert len(win.cv.selection) == 3 and win.cv.single_markup()
    assert win.mk_table.rowCount() == 3


# ---------- locks ----------
def locked_shape(w):
    w.set_tool("Rectangle")
    drag(w, (100, 100), (200, 160))
    w.cv.select(marks(w)[-1])
    w.lock_selection(True)
    assert ms.is_locked(marks(w)[-1]) and w.p_locked.isChecked()
    w.cv.select(marks(w)[-1])
    w.cv.setFocus()


def test_locked_markups_refuse_changes_with_a_message(win):
    locked_shape(win)
    revision, rect = win.doc.revision, tuple(marks(win)[0].rect)

    def refused(step):
        win.statusBar().clearMessage()
        step()
        pump()
        assert "locked" in win.statusBar().currentMessage(), step
        assert win.doc.revision == revision and len(marks(win)) == 1
        assert tuple(marks(win)[0].rect) == rect
        assert win.cv.selected is not None and win.cv.selected.xref == marks(win)[0].xref

    refused(lambda: drag(win, (150, 130), (250, 200)))
    refused(lambda: key(win.cv, Qt.Key_Delete))
    refused(lambda: key(win.cv, Qt.Key_Right))
    refused(win.cut_markup)
    refused(lambda: win._set_stroke((0, 0, 1)))
    refused(lambda: win.w_width.setValue(5))
    refused(lambda: win.set_hatch("cross"))
    refused(lambda: win.p_comment.setPlainText("x") or win._prop(lambda m: m.set_comment("x")))
    refused(lambda: win.build_context_menu(marks(win)[0]).actions()[0].trigger())     # Line style: no dialog
    win.lock_selection(False)
    win.cv.setFocus()
    key(win.cv, Qt.Key_Delete)
    assert not marks(win)


def test_eraser_and_painter_leave_locked_markups(win):
    win.set_tool("Pen")
    drag(win, (100, 250), (300, 250))
    locked_shape(win)
    win.cv.select(marks(win)[0])
    win.lock_selection(True)
    assert all(map(ms.is_locked, marks(win)))
    revision = win.doc.revision
    win.set_tool("Eraser")
    drag(win, (200, 220), (200, 280))
    assert win.doc.revision == revision
    win.set_tool("Painter")
    click(win, 200, 250)
    click(win, 150, 130)
    assert "locked" in win.statusBar().currentMessage() and win.doc.revision == revision


def test_claude_respects_locks_and_deletes_the_whole_cloud_plus(win):
    make_cloud_plus(win)
    win.cv.select(one(win, "Cloud+"))
    win.lock_selection(True)
    tools = Tools(win)

    def ids():
        return {r["subject"]: r["id"] for r in tools.call("list_markups", {})["markups"]}

    for step in (("update_markup", {"markup_id": ids()["Cloud+"], "color": "#0000ff"}),
                 ("update_markup", {"markup_id": ids()["Cloud+ text"], "color": "#0000ff"}),
                 ("delete_markups", {"ids": [ids()["Cloud+ leader"]]})):
        with pytest.raises((Refused, ValueError), match="locked"):
            tools.call(*step)
    assert len(marks(win)) == 3
    win.cv.select(one(win, "Cloud+"))
    win.lock_selection(False)
    assert tools.call("delete_markups", {"ids": [ids()["Cloud+ text"]]})["deleted"] == 1
    assert not marks(win)
    win.undo()
    assert len(marks(win)) == 3


# ---------- menus and the Properties panel ----------
def menu_action(menu, *path):
    for part in path:
        found = next(a for a in menu.actions() if a.text() == part)
        menu = found.menu()
    return found


def test_context_menu_and_properties_hatch_text_order_and_lock(win):
    win.set_tool("Rectangle")
    drag(win, (100, 100), (200, 160))
    win.set_tool("Rectangle")
    drag(win, (150, 120), (260, 200))
    first, second = [m.xref for m in marks(win)]
    win.cv.select(marks(win)[0])
    menu_action(win.build_context_menu(marks(win)[0]), "Hatch", "Cross").trigger()
    assert ms.hatch_of(marks(win)[0])["pattern"] == "cross" and win.p_hatch.currentData() == "cross"
    assert win.p_hatch.isVisibleTo(win.p_hatch.parentWidget()) and not win.p_font.isVisibleTo(win.p_font.parentWidget())
    menu_action(win.build_context_menu(marks(win)[0]), "Bring to front").trigger()
    assert [m.xref for m in marks(win)] == [second, first] and win.cv.selected.xref == first
    win.p_back.click()
    assert [m.xref for m in marks(win)] == [first, second]
    win.undo()
    assert [m.xref for m in marks(win)] == [second, first]
    win.cv.select(marks(win)[0])
    menu_action(win.build_context_menu(marks(win)[0]), "Lock").trigger()
    assert ms.is_locked(win.cv.selected)
    menu_action(win.build_context_menu(win.cv.selected), "Unlock").trigger()
    assert not ms.is_locked(win.cv.selected)

    make_cloud_plus(win)
    win.cv.select(one(win, "Cloud+"))
    revision = win.doc.revision
    menu_action(win.build_context_menu(win.cv.selected), "Text format", "Bold").trigger()
    win.p_size.setValue(18)
    win.p_font.setCurrentIndex(1)
    win.p_font.activated.emit(1)
    win.p_italic.click()
    win.p_align.activated.emit(1)
    assert win.doc.revision == revision + 5
    fmt = ms.text_format(one(win, "Cloud+"))
    assert (fmt["bold"], fmt["italic"], fmt["size"], fmt["font"]) == (True, True, 18, "times")

    win.cv.select(marks(win)[0])
    menu_action(win.build_context_menu(win.cv.selected), "Format painter").trigger()
    assert win.cv.tool == "Painter" and win.cv._painter == (0, marks(win)[0].xref)
