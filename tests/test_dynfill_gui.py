"""Dynamic Fill, Spaces and table legends in the real window."""
import fitz
import pytest
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets

pytest.importorskip("scipy")

from openrevu import legends, legends_ui, spaces, spaces_ui
from openrevu.core import Document, Scale
from openrevu.gui import Main
from openrevu.takeoff_model import is_space
from openrevu.toolchest import tool_snapshot

Qt = QtCore.Qt


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def win(app, tmp_path):
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    p.draw_rect(fitz.Rect(100, 100, 300, 300), width=2)          # two rooms and an object
    p.draw_rect(fitz.Rect(300, 100, 500, 300), width=2)
    p.draw_rect(fitz.Rect(250, 420, 290, 460), width=2)
    p.insert_text((150, 180), "LOBBY", fontsize=12)
    p.insert_text((160, 196), "100", fontsize=10)
    d.save(tmp_path / "a.pdf")
    w = Main(str(tmp_path / "a.pdf"))
    w.show()
    w.resize(1400, 950)
    w.doc.set_scale(Scale("ft", 1 / 18))
    app.processEvents()
    yield w
    w.set_tool("Select")


def at(cv, x, y):
    return cv.mapFromScene(cv._to_scene(0, (x, y)))


def click(cv, x, y, button=Qt.LeftButton):
    QtTest.QTest.mouseClick(cv.viewport(), button, pos=at(cv, x, y))


def drag(cv, *points):
    vp = cv.viewport()
    QtTest.QTest.mousePress(vp, Qt.LeftButton, pos=at(cv, *points[0]))
    for p in points[1:]:                                         # QTest.mouseMove holds no button down
        QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(QtCore.QEvent.MouseMove, at(cv, *p), Qt.NoButton,
                                                              Qt.LeftButton, Qt.NoModifier))
    QtTest.QTest.mouseRelease(vp, Qt.LeftButton, pos=at(cv, *points[-1]))


def fill(w):
    w.set_tool("Fill")
    return w.cv.fill_session


def measured(w):
    return [m for m in w.doc.markups() if m.measurement()]


def test_clicks_toggle_paint_and_undo_without_touching_the_document(win):
    s, cv = fill(win), win.cv
    revision = win.doc.revision
    click(cv, 200, 250)
    assert len(s.regions()) == 1 and "1 area:" in s.bar.status.text()
    click(cv, 200, 250)
    assert not s.regions()
    drag(cv, (200, 250), (250, 250), (400, 250), (450, 250))     # paints both rooms in one stroke
    assert len(s.regions()) == 2
    win.undo()
    assert not s.regions()
    assert win.doc.revision == revision and not measured(win)


def test_apply_is_one_undo_step_and_returns_to_select(win):
    s, cv = fill(win), win.cv
    s.bar.kinds["Perimeter"].setChecked(True)
    click(cv, 200, 250)
    click(cv, 400, 250)
    QtTest.QTest.keyClick(cv, Qt.Key_Return)
    assert cv.tool == "Select" and cv.fill_session is None
    assert len(measured(win)) == 4
    win.undo()
    assert not measured(win)
    assert fill(win).bar.kinds["Perimeter"].isChecked()          # the choices are kept


def test_escape_leaves_nothing(win):
    s, cv = fill(win), win.cv
    click(cv, 200, 250)
    QtTest.QTest.keyClick(cv, Qt.Key_Escape)
    assert cv.tool == "Select" and cv.fill_session is None and not measured(win)


def test_temporary_line_and_box_and_their_deletion(win):
    s, cv = fill(win), win.cv
    click(cv, 200, 250)
    whole = s.regions()[0]
    s.set_mode("line")
    drag(cv, (100, 220), (300, 220))
    assert len(s.walls) == 1 and "ft²" in s.bar.status.text()
    assert max(y for _, y in s.regions()[0][1][0]) - min(y for _, y in s.regions()[0][1][0]) < 100
    click(cv, 200, 220, Qt.RightButton)
    assert not s.walls and s.regions()[0] == whole
    s.set_mode("box")
    drag(cv, (120, 120), (180, 160))
    assert len(s.walls) == 1
    click(cv, 150, 120)                                          # on its edge
    assert not s.walls
    win.set_tool("Select")
    assert not fill(win).walls


def test_encircle(win):
    s = fill(win)
    s.set_mode("encircle")
    drag(win.cv, (230, 400), (320, 400), (320, 480), (230, 480), (230, 405))
    (region,) = s.regions()
    xs = [x for x, _ in region[1][0]]
    assert (min(xs), max(xs)) == pytest.approx((249, 291), abs=1)


def test_drawn_space_takes_its_name_from_the_room(win, monkeypatch):
    asked = []
    monkeypatch.setattr(spaces_ui, "ask", lambda parent, name="", number="", color=(0, 0, 0):
                        asked.append((name, number)) or (name, number, (1, 0, 0)))
    win.set_tool("Space")
    cv = win.cv
    for p in ((100, 100), (300, 100), (300, 300), (100, 300)):
        click(cv, *p)
    QtTest.QTest.mouseDClick(cv.viewport(), Qt.LeftButton, pos=at(cv, 100, 300))
    assert asked == [("LOBBY", "100")]
    assert [m.comment for m in win.doc.markups() if is_space(m)] == ["LOBBY"]
    win.right_tabs.setCurrentIndex(win.right_tabs.indexOf(win.spaces_panel))
    win.spaces_panel.reload()


def test_legend_is_placed_by_a_click_and_edited(win, monkeypatch):
    win.doc.add_area(0, [(120, 210), (160, 210), (160, 250), (120, 250)])
    monkeypatch.setattr(legends_ui, "_ask", lambda *a, **k: dict(legends.DEFAULTS))
    legends_ui.new_legend(win)
    click(win.cv, 320, 500)
    (legend,) = [m for m in win.doc.markups() if legends.is_legend(m)]
    assert win.cv.tool_chest_item is None
    assert any(a.text() == "Edit legend…" for a in win.build_context_menu(legend).actions())
    monkeypatch.setattr(legends_ui, "_ask", lambda *a, **k: {**legends.DEFAULTS, "columns": ["subject"]})
    width = legend.rect.width
    legends_ui.edit_legend(win, legend)
    assert next(m for m in win.doc.markups() if legends.is_legend(m)).rect.width < width


def test_two_panes_and_closing_while_filling(win, app):
    assert win.split_view()
    app.processEvents()
    win.set_tool("Fill")
    first, second = win.canvases()[:2]
    click(second, 200, 250)
    app.processEvents()
    assert len(second.fill_session.regions()) == 1 and not first.fill_session.regions()
    QtTest.QTest.keyClick(second, Qt.Key_Return)
    assert len(measured(win)) == 1
    assert first.fill_session is None and second.fill_session is None
    win.set_tool("Fill")
    click(win.cv, 400, 250)
    win.close_split()
    app.processEvents()
    win.set_tool("Select")


def test_drawn_lines_bound_the_fill_only_when_asked(win):
    s, cv = fill(win), win.cv
    click(cv, 200, 250)
    whole = s.regions()
    win.doc.add_line(0, (100, 220), (300, 220))                  # an edit while the mode is on
    cv.invalidate([0])
    s.validate()
    assert s.regions() == whole
    s.bar.markups.setChecked(True)
    assert len(s.regions()) == 1 and s.regions() != whole and "ft²" in s.bar.status.text()
    win.doc.add_line(0, (100, 270), (300, 270))
    cv.invalidate([0])
    s.validate()
    assert len(s.regions()) == 1 and min(y for _, y in s.regions()[0][1][0]) > 219


def test_a_tool_chest_look_applies_to_the_fill(win):
    win.doc.add_area(0, [(420, 500), (460, 500), (460, 540), (420, 540)], (0, 0, 1), subject="Carpet")
    data = dict(tool_snapshot(win.doc.markups()[0]), mode="draw")
    win.doc.undo()
    win.chest.items = {"t": data}
    s = fill(win)
    win._arm_chest("t")
    assert win.cv.tool == "Fill" and win.cv.fill_session is s
    click(win.cv, 200, 250)
    s.apply()
    (m,) = measured(win)
    assert m.subject == "Carpet" and m.annot.colors["stroke"] == pytest.approx((0, 0, 1))
    win.undo()
    assert not list(win.doc.markups())


def test_apply_and_cancel_stay_reachable_in_a_small_window(win, app):
    win.resize(1366, 768)
    s = fill(win)
    for box in s.bar.kinds.values():
        box.setChecked(True)
    click(win.cv, 560, 700)                                      # outside: a long message
    app.processEvents()
    for button in (s.bar.apply, s.bar.cancel, s.bar.undo):
        bottom = button.mapTo(win.cv, button.rect().bottomRight()).y()
        assert button.isVisible() and bottom < win.cv.height()


def test_spaces_panel_forgets_old_object_numbers_on_save(win, tmp_path):
    spaces.add_space_polygon(win.doc, 0, [(100, 100), (300, 100), (300, 300), (100, 300)], "Alpha")
    spaces.add_space_polygon(win.doc, 0, [(300, 100), (500, 100), (500, 300), (300, 300)], "Beta")
    win._after_change()
    panel = win.spaces_panel
    win.right_tabs.setCurrentIndex(win.right_tabs.indexOf(panel))
    panel.show()
    panel.reload()
    panel.tree.setCurrentItem(panel.tree.topLevelItem(1))
    assert panel.markup().comment == "Beta"
    win.save()
    assert panel.markup() is None or panel.markup().comment == "Beta"
