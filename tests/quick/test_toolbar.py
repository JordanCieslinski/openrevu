"""The toolbar: every tool one click away, folding by groups when the window is narrow."""
import pytest
from PySide6.QtCore import Property, QPointF, Qt, Signal, Slot
from PySide6.QtTest import QTest

from conftest import NONE, Window, make_pdf, pump

GROUPS = {
    "": {"Pan": "pan", "Select": "select", "Select Text": "textSelect"},
    "Pen and highlight": {"Pen": "pen", "Highlight": "highlight"},
    "Shapes": {"Rectangle": "rectangle", "Ellipse": "ellipse", "Line": "line", "Arrow": "arrow", "Cloud": "cloud",
               "Polygon": "polygon"},
    "Text": {"Text box": "text", "Callout": "callout", "Note": "note"},
    "Measure": {"Length": "length", "Area": "area", "Perimeter": "perimeter", "Count": "count",
                "Calibrate scale": "calibrate"},
}
WIDTHS = [800, 1000, 1200, 1440, 1920]


def box(item):
    at = item.mapToScene(QPointF(0, 0))
    return at.x(), at.y(), at.x() + item.width(), at.y() + item.height()


def named(w, name):
    return next(w.items(lambda i: i.objectName() == name), None)


def buttons(w, label):
    return list(w.items(lambda i: i.property("label") == label and "Button" in i.metaObject().className()))


def resize(w, width, sidebar=True):
    w.root.setWidth(width)
    w.root.setProperty("sidebarShown", sidebar)
    w.settle(6)                                         # the sidebar slides


def pick(w, group, name):
    """Choose a tool with the mouse; the number of clicks it took."""
    if buttons(w, name):
        w.click(w.centre(buttons(w, name)[0]))
        return 1
    w.click(w.centre(buttons(w, group + " tools")[0]))
    w.settle(5)
    row = next(w.items(lambda i: i.property("text") == name and "MenuRow" in i.metaObject().className()))
    w.click(w.centre(row))
    w.settle(5)
    return 2


def overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def check_layout(w):
    width, height = w.root.width(), w.root.height()
    boxes = {name: box(named(w, name)) for name in ("toolbar", "rightGroup", "history")}
    chip = named(w, "detailText")
    if chip:
        boxes["heading"] = box(chip.parentItem())
    show = buttons(w, "Show sidebar")
    if show:
        boxes["showSidebar"] = box(show[0])
    else:
        boxes["sidebar"] = box(next(w.items(lambda i: i.property("headerHeight") is not None)))
    for name, b in boxes.items():
        assert b[0] >= 0 and b[2] <= width and b[3] <= height, (width, name, b)
    names = list(boxes)
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            assert not overlaps(boxes[first], boxes[second]), (width, first, second, boxes)
    # nothing in the bar spills out of its panel
    bar = named(w, "toolbar")
    inside = [box(i) for i in w.items(lambda i: "Button" in i.metaObject().className(), bar)]
    assert min(b[0] for b in inside) >= boxes["toolbar"][0] + 5
    assert max(b[2] for b in inside) == pytest.approx(boxes["toolbar"][2] - 5, abs=0.5), (width, "uneven")
    assert named(w, "toolbar").width() <= named(w, "toolbar").property("room")


def test_every_tool_is_one_click_away_on_a_wide_window(window):
    w, b = window, window.backend
    w.root.setHeight(900)
    resize(w, 1440)
    assert named(w, "toolbar").property("folds") == 0
    for group, tools in GROUPS.items():
        for name, tool in tools.items():
            assert pick(w, group, name) == 1 and b.tool == tool, name
            assert buttons(w, name)[0].property("on")
    assert not any(buttons(w, group + " tools") for group in GROUPS if group)
    assert named(w, "detailText") is not None


@pytest.mark.parametrize("sidebar", [True, False], ids=["sidebar", "no-sidebar"])
@pytest.mark.parametrize("width", WIDTHS)
def test_every_tool_is_reachable_and_nothing_overlaps(window, width, sidebar):
    w, b = window, window.backend
    resize(w, width, sidebar)
    check_layout(w)
    for group, tools in GROUPS.items():
        for name, tool in tools.items():
            clicks = pick(w, group, name)
            assert b.tool == tool, (name, clicks)
    for label in ("Snap to drawing", "More", "Search", "Markups list", "Share", "Undo", "Redo"):
        assert buttons(w, label), label
    check_layout(w)


@pytest.mark.parametrize("mac", [False, True], ids=["windows", "mac"])
def test_groups_fold_in_order_and_the_same_width_gives_the_same_bar(window, mac):
    w = window
    if mac:
        w.root.setProperty("macLayout", True)
        w.root.setProperty("forcedSafeTop", 28)
    bar = named(w, "toolbar")
    for sidebar in (True, False):
        resize(w, 800, sidebar)
        seen = {}
        for width in list(range(800, 1921, 80)) + list(range(1920, 799, -80)):
            w.root.setWidth(width)
            w.settle(3)
            check_layout(w)
            assert seen.setdefault(width, bar.property("folds")) == bar.property("folds")
        folds = [seen[x] for x in sorted(seen)]
        assert folds == sorted(folds, reverse=True) and folds[-1] == 0
    resize(w, 800)
    assert bar.property("folds") == 4
    order = ["Shapes", "Text", "Pen and highlight", "Measure"]
    for width in range(800, 1400, 24):
        w.root.setWidth(width)
        w.settle(2)
        folded = [g for g in order if buttons(w, g + " tools")]
        assert folded == order[:len(folded)]


def test_a_folded_group_keeps_the_tool_last_used_from_it(window):
    w, b = window, window.backend
    resize(w, 800)
    assert buttons(w, "Rectangle") and not buttons(w, "Cloud")
    pick(w, "Shapes", "Cloud")
    pick(w, "", "Pan")
    assert buttons(w, "Cloud") and not buttons(w, "Rectangle")
    assert pick(w, "Shapes", "Cloud") == 1 and b.tool == "cloud"
    # a shortcut counts too, and folding again after being wide keeps it
    w.key(Qt.Key_K)
    resize(w, 1920)
    assert buttons(w, "Cloud") and buttons(w, "Rectangle")
    pick(w, "", "Pan")
    resize(w, 800)
    assert buttons(w, "Count") and buttons(w, "Cloud")


def test_the_list_of_a_folded_group_opens_by_holding_and_closes_when_it_unfolds(window):
    w = window
    rows = lambda: list(w.items(lambda i: i.property("text") == "Ellipse", w.root.contentItem()))
    resize(w, 800)
    at = w.centre(buttons(w, "Rectangle")[0])
    QTest.mousePress(w.root, Qt.LeftButton, NONE, at)
    pump(lambda: rows(), 3)
    QTest.mouseRelease(w.root, Qt.LeftButton, NONE, at)
    w.settle(5)
    assert rows() and w.backend.tool == "pan"
    resize(w, 1920)
    w.settle(20)
    assert len(rows()) == 0


def test_the_keyboard_reaches_every_button(window):
    w = window
    resize(w, 800)
    seen = []
    for _ in range(40):
        w.key(Qt.Key_Tab)
        item = w.root.activeFocusItem()
        seen.append(item.property("label") if item else None)
    for label in ("Pan", "Select", "Select Text", "Pen", "Pen and highlight tools", "Rectangle", "Shapes tools",
                  "Text box", "Text tools", "Length", "Measure tools", "Snap to drawing", "More"):
        assert label in seen, (label, seen)


def test_undo_and_redo_have_buttons(window):
    w, b = window, window.backend
    undo, redo = buttons(w, "Undo")[0], buttons(w, "Redo")[0]
    assert not undo.isEnabled() and not redo.isEnabled()
    b.setTool("rectangle")
    w.hand.drag((100, 100), (160, 140))
    w.settle()
    assert undo.isEnabled() and not redo.isEnabled()
    w.click(w.centre(undo))
    assert not w.hand.markups() and redo.isEnabled()
    w.click(w.centre(redo))
    assert len(w.hand.markups()) == 1


def test_more_leaves_out_what_is_on_screen(window):
    w = window
    w.click(w.centre(buttons(w, "More")[0]))
    w.settle(5)
    texts = [i.property("text") for i in w.items(lambda i: i.property("text") is not None, w.root.contentItem())]
    for title in ("File", "Page", "View", "Appearance", "New Blank PDF…", "Rotate Page Left", "Set Scale…", "Dark"):
        assert title in texts, title
    for title in ("Undo", "Redo", "Snap to Drawing", "Rectangle", "Save a Copy…", "Show or Hide Markups List"):
        assert title not in texts, title


def test_the_end_of_more_can_be_reached_in_the_lowest_window(window):
    w = window
    w.root.setHeight(560)
    resize(w, 800)
    w.click(w.centre(buttons(w, "More")[0]))
    w.settle(5)
    row = lambda title: next(w.items(lambda i: i.property("text") == title
                                     and "MenuRow" in i.metaObject().className()), None)
    view = row("New Blank PDF…")
    while view.property("contentY") is None:
        view = view.parentItem()
    assert box(view)[3] <= 560 - 4
    view.setProperty("contentY", view.property("contentHeight") - view.height())
    w.settle()
    dark = row("Dark")
    assert box(dark)[3] <= box(view)[3] + 0.5
    w.click(w.centre(dark))
    assert w.backend.appearance == "dark"


# --- the parts of the backend that hold a tool and snap ---
class Holding:
    """A backend with lockTool, toolLocked and snapping, whatever the real one has."""

    @staticmethod
    def make():
        from openrevu.quick.backend import Backend

        class Kept(Backend):
            keptChanged = Signal()
            snapSwitched = Signal()
            kept = ""
            snap = False

            @Slot(str)
            def lockTool(self, tool):
                self.kept = tool
                self.keptChanged.emit()

            @Slot(str)
            def setTool(self, tool):
                self.kept = ""
                super().setTool(tool)
                self.keptChanged.emit()

            @Slot(str)
            def run(self, command):
                if command == "snap":
                    self.snap = not self.snap
                    self.snapSwitched.emit()
                else:
                    super().run(command)

            toolLocked = Property(bool, lambda self: bool(self.kept), notify=keptChanged)
            snapping = Property(bool, lambda self: self.snap, notify=snapSwitched)

        return Kept()


@pytest.fixture
def holding(tmp_path):
    from PySide6.QtCore import qInstallMessageHandler

    from openrevu.quick.app import create

    printed = []
    qInstallMessageHandler(lambda kind, context, text: printed.append(text))
    engine, backend, warnings = create(Holding.make())
    root = engine.rootObjects()[0]
    root.setWidth(1440)
    root.setHeight(800)
    root.requestActivate()
    w = Window(root, backend)
    backend.openFile(make_pdf(tmp_path / "plan.pdf"))
    w.settle()
    pump(lambda: not backend.view.busy)
    yield w
    assert not warnings + [t for t in printed if ".qml" in t or "QML" in t]
    root.setProperty("closing", True)
    root.close()
    engine.deleteLater()
    pump()
    backend.shutdown()
    qInstallMessageHandler(None)


def double_click(w, item):
    at = w.centre(item)
    QTest.mouseClick(w.root, Qt.LeftButton, NONE, at)
    QTest.mouseDClick(w.root, Qt.LeftButton, NONE, at)
    QTest.mouseRelease(w.root, Qt.LeftButton, NONE, at)
    w.settle()


@pytest.mark.parametrize("width", [800, 1440])
def test_a_double_click_keeps_the_tool(holding, width):
    w, b = holding, holding.backend
    resize(w, width)
    key = buttons(w, "Rectangle")[0]
    w.click(w.centre(key))
    assert b.tool == "rectangle" and not b.toolLocked and not key.property("locked")
    assert "Double-click to keep" in key.property("note")
    QTest.qWait(600)
    double_click(w, key)
    assert b.tool == "rectangle" and b.toolLocked and key.property("locked")
    QTest.qWait(600)
    w.click(w.centre(key))                              # once more does not let go of it
    assert b.toolLocked
    w.click(w.centre(buttons(w, "Pan")[0]))
    assert b.tool == "pan" and not b.toolLocked and not key.property("locked")
    QTest.qWait(600)
    double_click(w, buttons(w, "Pan")[0])              # pointing tools stay anyway
    assert not b.toolLocked


def test_the_snap_button_shows_and_switches_snapping(holding):
    w, b = holding, holding.backend
    key = buttons(w, "Snap to drawing")[0]
    assert not key.property("on")
    w.click(w.centre(key))
    assert b.snapping and key.property("on")
    QTest.qWait(50)
    w.click(w.centre(key))                              # a quick second click is a click of its own
    assert not b.snapping and not key.property("on")
