"""Pan, Select and Select Text."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication, QMouseEvent
from PySide6.QtQml import QQmlComponent, QQmlExpression, qmlEngine
from PySide6.QtTest import QTest

from openrevu.core import Document
from openrevu.quick.app import QML

from conftest import LEFT, MIDDLE, NONE, PAGES, Hand, pump

SHIFT = Qt.ShiftModifier.value
pages = pytest.mark.parametrize("opened", PAGES, indirect=True, ids=lambda o: "-".join(map(str, o.values())) or "plain")


def double(b, x, y, modifiers=0):
    """What the pointer does on a double-click: press, release, press, the double-click, release."""
    b.press(x, y, modifiers)
    b.release(x, y)
    b.press(x, y, modifiers)
    b.doubleClick(x, y, modifiers)
    b.release(x, y)


def rectangle(b, a=(100, 120), z=(200, 200)):
    b.setTool("rectangle")
    Hand(b).drag(a, z)
    b.clearSelection()                                  # drawing left it selected, with Pan chosen


def test_pan_is_where_everything_starts_and_ends(opened):
    assert opened.tool == "pan"
    rectangle(opened)
    Hand(opened).click((100, 160))
    assert opened.selection["count"] == 1 and len(opened.overlay["handles"]) == 8
    opened.setTool("select")
    assert opened.selection["count"] == 1 and len(opened.overlay["handles"]) == 8
    opened.escape()
    assert not opened.selection and opened.tool == "select"
    opened.escape()
    assert opened.tool == "pan"
    opened.escape()
    assert opened.tool == "pan"


def test_drag_pans_and_a_click_picks(opened):
    hand = Hand(opened)
    rectangle(opened)
    rectangle(opened, (300, 120), (380, 200))
    view = opened.view
    view.set_zoom(3.0)
    before, rects = (view.sx, view.sy), [tuple(m.rect) for m in hand.markups()]
    steps = len(opened.document._undo)
    opened.press(500, 500, 0)
    opened.pointerMoved(440, 470)
    opened.pointerMoved(420, 450)
    opened.release(420, 450)
    assert (view.sx - before[0], view.sy - before[1]) == pytest.approx((80, 50), abs=1)
    assert not opened.selection and [tuple(m.rect) for m in hand.markups()] == rects
    assert len(opened.document._undo) == steps
    view.fit_page()
    hand.click((100, 160))
    assert opened.selection["count"] == 1
    hand.click((300, 160), modifiers=SHIFT)
    assert opened.selection["count"] == 2
    hand.click((560, 380))
    assert not opened.selection


@pages
def test_double_click_opens_the_zoom_box_at_the_pointer(opened):
    view = opened.view
    view.set_zoom(3.0)                  # wide enough that the page is not held in the middle
    at = (430, 390)
    world, zoom = view.to_world(*at), view.zoom
    double(opened, *at)
    assert opened.zoomBox["active"] and view.zoom == zoom                # it no longer zooms by itself
    assert (opened.zoomBox["x"], opened.zoomBox["y"]) == pytest.approx(world)
    opened.zoomBoxStep(1)
    pump(lambda: not view._zoomer.isActive())
    assert view.zoom == pytest.approx(zoom * 1.25) and view.to_world(*at) == pytest.approx(world, abs=1)
    opened.zoomBoxStep(-1)
    pump(lambda: not view._zoomer.isActive())
    assert view.zoom == pytest.approx(zoom) and view.to_world(*at) == pytest.approx(world, abs=1)
    opened.middleDoubleClick(*at)
    assert view._fit == "page"


@pages
def test_holding_the_second_click_and_dragging_zooms(opened):
    view = opened.view
    view.set_zoom(2.0)
    at = (430, 390)
    world, zoom = view.to_world(*at), view.zoom
    opened.press(*at, 0)
    opened.release(*at)
    opened.press(*at, 0)
    opened.doubleClick(*at, 0)
    assert view.zoom == zoom                                   # nothing until it moves or is let go
    for y in range(385, 289, -5):
        opened.pointerMoved(430, y)
    opened.pointerMoved(460, 290)                              # sideways does nothing
    assert view.zoom == pytest.approx(zoom * 2) and view.to_world(*at) == pytest.approx(world, abs=1)
    opened.pointerMoved(430, 490)
    assert view.zoom == pytest.approx(zoom / 2)
    opened.pointerMoved(430, -5000)                            # past the limit: turning back answers at once
    top = view.zoom
    opened.pointerMoved(430, -4900)
    assert view.zoom == pytest.approx(top / 2)
    opened.release(430, -4900)
    pump()
    assert view.zoom == pytest.approx(top / 2) and not view._zoomer.isActive()
    opened.pointerMoved(430, 100)
    assert view.zoom == pytest.approx(top / 2) and not opened.selection


def test_double_click_on_a_text_markup_opens_the_box_and_picks_nothing(opened):
    hand = Hand(opened)
    opened.setTool("text")
    hand.drag((100, 120), (260, 170))
    opened.commitText("note")
    opened.clearSelection()
    zoom = opened.view.zoom
    double(opened, *hand.at((110, 128)))
    assert opened.zoomBox["active"] and opened.view.zoom == zoom
    assert not opened.textEdit["active"] and not opened.selection
    opened.setTool("select")
    assert not opened.zoomBox["active"]
    opened.doubleClick(*hand.at((110, 128)))
    assert opened.textEdit["text"] == "note"


# --- page text -----------------------------------------------------------------------------------------------------
LINES = ["The quick brown fox", "jumps over the lazy dog.", "Second paragraph here"]


def words_pdf(path, rotation=0, crop=False, blank=False):
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    if not blank:
        for n, line in enumerate(LINES):
            page.insert_text((80, 100 + 24 * n), line, fontsize=14)
    page.draw_rect((60, 60, 420, 300))
    if crop:
        page.set_cropbox(fitz.Rect(30, 20, 580, 390))
    if rotation:
        page.set_rotation(rotation)
    doc.save(str(path))
    doc.close()
    return str(path)


def shown(path, word, occurrence=0):
    """Where a word is on screen (visual coordinates), by way of MuPDF's own search."""
    with fitz.open(path) as doc:
        page = doc[0]
        return page.search_for(word)[occurrence] * page.rotation_matrix


def centre(rect, fx=.5):
    """A point of a word, `fx` of the way along the text."""
    (x0, y0, x1, y1) = rect
    return (x0 + x1) / 2, (y0 + y1) / 2


def along(rect, rotation, end):
    """Just inside the first or last edge of a word, as its text reads."""
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    dx, dy = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[rotation]
    half = abs(rect.width * dx + rect.height * dy) / 2 - .5
    sign = 1 if end else -1
    return cx + sign * half * dx, cy + sign * half * dy


@pytest.fixture(params=[(0, False), (90, False), (0, True), (90, True), (270, True), (180, False)],
                ids=lambda p: f"rot{p[0]}{'-cropped' if p[1] else ''}")
def texts(request, backend, tmp_path):
    rotation, crop = request.param
    path = words_pdf(tmp_path / "words.pdf", rotation, crop)
    backend.openFile(path)
    backend.view.fit_page()
    backend.setTool("textSelect")
    pump(lambda: backend._page_text(0) is not None)
    return backend, path, rotation


def test_drag_selects_in_reading_order(texts):
    b, path, rotation = texts
    hand = Hand(b)
    start, end = along(shown(path, "quick"), rotation, False), along(shown(path, "over"), rotation, True)
    hand.drag(start, end)
    assert b.selectedText == "quick brown fox\njumps over"
    assert len(b.overlay["highlights"]) == 2 and len(b.overlay["textBar"]) == 4
    first = b.overlay["highlights"][0]
    word = shown(path, "quick")
    x, y = b.view.page_to_world(0, ((word.x0 + word.x1) / 2, (word.y0 + word.y1) / 2))
    assert first[0] <= x <= first[0] + first[2] and first[1] <= y <= first[1] + first[3]
    hand.drag(end, start)                                        # backwards is the same
    assert b.selectedText == "quick brown fox\njumps over"
    b.run("copy")
    assert QGuiApplication.clipboard().text() == "quick brown fox\njumps over"
    hand.click((300, 350) if rotation == 0 else (20, 20))
    assert not b.selectedText and not b.overlay["textBar"]


def test_double_click_takes_a_word_and_a_third_the_line(texts):
    b, path, rotation = texts
    at = Hand(b).at(centre(shown(path, "brown")))
    double(b, *at)
    assert b.selectedText == "brown"
    b.press(*at, 0)
    b.release(*at)
    assert b.selectedText == LINES[0]
    b.run("selectAll")
    assert b.selectedText == "\n".join(LINES)
    b.escape()
    assert not b.selectedText and b.tool == "textSelect"
    b.escape()
    assert b.tool == "pan"


@pytest.mark.parametrize("kind, annot", [("highlight", "Highlight"), ("underline", "Underline"),
                                         ("strikeout", "StrikeOut")])
def test_marking_the_selection_follows_the_lines(texts, tmp_path, kind, annot):
    b, path, rotation = texts
    Hand(b).drag(along(shown(path, "quick"), rotation, False), along(shown(path, "over"), rotation, True))
    steps = len(b.document._undo)
    b.markText(kind)
    assert len(b.document._undo) == steps + 1 and not b.selectedText
    (m,) = b.document.markups()
    assert m.kind == annot
    page = b.document.doc[0]
    quads = [fitz.Quad(m.annot.vertices[i:i + 4]) for i in range(0, len(m.annot.vertices), 4)]
    assert len(quads) == 2
    for quad, word, other in zip(quads, ("quick", "jumps"), ("jumps", "quick")):
        inside = lambda w: quad.rect.contains((lambda r: (r.tl + r.br) / 2)(page.search_for(w)[0]))
        assert inside(word) and not inside(other)
        # the corners run as the text reads: the underline goes under it, not over or beside it
        assert quad.ul.x < quad.ur.x and quad.ul.y < quad.ll.y
    saved = str(tmp_path / "marked.pdf")
    b.saveAs(saved)
    assert [x.kind for x in Document(saved).markups()] == [annot]
    b.run("undo")
    assert not b.document.markups()


@pytest.mark.parametrize("before", [True, False], ids=["drag-before-the-text", "text-first"])
def test_a_page_without_text_says_so_once_it_is_known(backend, tmp_path, before):
    said = []
    backend.message.connect(said.append)
    backend.openFile(words_pdf(tmp_path / "blank.pdf", blank=True))
    backend.view.fit_page()
    backend.setTool("textSelect")
    if not before:
        pump(lambda: backend._page_text(0) is not None)
        assert not said
    Hand(backend).drag((100, 100), (200, 100))
    pump(lambda: said)
    assert said == ["No selectable text on this page"] and not backend.selectedText


def test_a_drag_made_before_the_text_arrives_is_kept(backend, tmp_path):
    path = words_pdf(tmp_path / "words.pdf")
    backend.openFile(path)
    backend.view.fit_page()
    backend.setTool("textSelect")
    backend._page_texts.clear()
    Hand(backend).drag(along(shown(path, "quick"), 0, False), along(shown(path, "fox"), 0, True))
    pump(lambda: backend.selectedText)
    assert backend.selectedText == "quick brown fox"


def test_the_text_tools_in_the_window(window, tmp_path):
    w, b = window, window.backend
    path = words_pdf(tmp_path / "words.pdf")
    b.openFile(path)
    w.settle()
    assert b.tool == "pan"
    w.key(Qt.Key_V)
    assert b.tool == "select"
    w.key(Qt.Key_V, Qt.ShiftModifier)
    assert b.tool == "pan"
    w.key(Qt.Key_T, Qt.ShiftModifier)
    assert b.tool == "textSelect"
    pump(lambda: b._page_text(0) is not None)
    word = shown(path, "quick")
    w.drag(w.point((word.x0 + .5, word.y0 + 8)), w.point((word.x1 - .5, word.y0 + 8)))
    w.settle()
    assert b.selectedText == "quick"
    bar = w.root.findChild(QObject, "textBar")
    assert bar.property("visible") and bar.property("x") >= 250          # not under the sidebar
    copy = next(w.items(lambda i: i.property("text") == "Copy" and "Button" in i.metaObject().className()))
    QGuiApplication.clipboard().setText("")
    w.click(w.centre(copy))
    assert QGuiApplication.clipboard().text() == "quick"
    QGuiApplication.clipboard().setText("")
    w.key(Qt.Key_C, Qt.ControlModifier)
    assert QGuiApplication.clipboard().text() == "quick"
    w.key(Qt.Key_A, Qt.ControlModifier)
    assert b.selectedText == "\n".join(LINES)


def mouse(window, kind, x, y, button=LEFT, held=LEFT):   # QTest spaces its clicks so that none is a double
    at = QPointF(x, y)
    QCoreApplication.sendEvent(window.root, QMouseEvent(kind, at, window.root.mapToGlobal(at), button, held, NONE))


def double_in_window(window, x, y, button=LEFT):
    mouse(window, QEvent.MouseButtonPress, x, y, button, button)
    mouse(window, QEvent.MouseButtonRelease, x, y, button, Qt.NoButton)
    mouse(window, QEvent.MouseButtonPress, x, y, button, button)
    mouse(window, QEvent.MouseButtonDblClick, x, y, button, button)
    mouse(window, QEvent.MouseButtonRelease, x, y, button, Qt.NoButton)
    pump()


def test_double_and_middle_double_click_in_the_window(window):
    w, view = window, window.backend.view
    view.set_zoom(1.0)
    w.settle()
    world = view.to_world(600, 450)
    double_in_window(w, 600, 450)
    assert window.backend.zoomBox["active"] and view.zoom == pytest.approx(1.0)
    assert (window.backend.zoomBox["x"], window.backend.zoomBox["y"]) == pytest.approx(world, abs=1)
    window.backend.closeZoomBox()
    QTest.qWait(500)
    QTest.mouseDClick(w.root, MIDDLE, NONE, QPoint(600, 450))
    QTest.mouseRelease(w.root, MIDDLE, NONE, QPoint(600, 450))
    pump(lambda: view._fit == "page")


def test_double_click_drag_in_the_window(window):
    w, view = window, window.backend.view
    view.set_zoom(1.0)
    w.settle()

    def send(kind, y, button=LEFT, held=LEFT):                 # QTest spaces its clicks so that none is a double
        at = QPointF(600, y)
        QCoreApplication.sendEvent(w.root, QMouseEvent(kind, at, w.root.mapToGlobal(at), button, held, NONE))

    send(QEvent.MouseButtonPress, 450)
    send(QEvent.MouseButtonRelease, 450, held=Qt.NoButton)
    send(QEvent.MouseButtonPress, 450)
    send(QEvent.MouseButtonDblClick, 450)
    for y in range(440, 349, -10):
        send(QEvent.MouseMove, y, Qt.NoButton)
    pump()
    assert view.zoom == pytest.approx(2.0, rel=0.02)
    send(QEvent.MouseButtonRelease, 350, held=Qt.NoButton)
    pump()
    assert view.zoom == pytest.approx(2.0, rel=0.02) and window.backend._drag is None


def test_the_mac_menu_leaves_typing_keys_alone(window):
    w = window
    context = qmlEngine(w.root).rootContext()
    component = QQmlComponent(qmlEngine(w.root), QUrl.fromLocalFile(str(QML / "MacMenu.qml")))
    menu = component.create(context)
    assert menu is not None, component.errorString()

    def enabled():
        lines = QQmlExpression(context, menu, "var out = []; for (var i = 0; i < count; i++) {"
                               " var m = menuAt(i); for (var j = 0; j < m.count; j++) {"
                               " var a = m.actionAt(j); out.push(a.text + '|' + a.enabled) } } out.join('\\n')")
        value = lines.evaluate()
        value = value[0] if isinstance(value, tuple) else value
        return {name: on == "true" for name, on in (line.rsplit("|", 1) for line in value.splitlines())}

    assert enabled()["Pan"] and enabled()["Copy"]
    menu.setProperty("typing", True)
    now = enabled()
    for name in ("Pan", "Select", "Select Text", "Rectangle", "Copy", "Select All on Page", "Undo", "Redo"):
        assert not now[name], name
    assert now["Save"] and now["Close Tab"] and now["Show Next Tab"]
    menu.deleteLater()
