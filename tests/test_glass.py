"""The floating glass bars: layout, legibility, event isolation, fallback and refresh cost."""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pymupdf as fitz
import pytest

pytest.importorskip('PyQt5')
from PyQt5 import QtCore, QtGui, QtTest, QtWidgets as W

from openrevu import appearance, glass, gui
from openrevu.canvas import GAP, INSET


def pump(ms=80):
    end = QtCore.QDeadlineTimer(ms)
    while not end.hasExpired():
        W.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 10)


@pytest.fixture
def make(monkeypatch, tmp_path):
    monkeypatch.setattr(glass, '_os_setting', False)       # never depend on this computer's settings
    app = W.QApplication.instance() or W.QApplication([])
    if app.style().objectName().lower() != 'fusion':       # as main() does; the Mac style is never used
        app.setStyle('Fusion')
    original = app.palette(), app.property('openrevu-theme')
    created = []

    def window(fill=None, size=(1480, 920), theme='light', pages=2):
        prefs = gui.Prefs()
        prefs.set('theme', theme)
        w = gui.Main(prefs=prefs)
        created.append(w)
        w.resize(*size)
        w.show()
        path = tmp_path / f'{len(created)}.pdf'
        with fitz.open() as pdf:
            for _ in range(pages):
                page = pdf.new_page(width=1600, height=1200)
                if fill is not None:
                    page.draw_rect(page.rect, color=None, fill=fill)
            pdf.save(path)
        w.open(str(path))
        pump()
        return w

    yield window
    for w in created:
        for i in range(w.tabs.count()):
            w.tabs.widget(i).doc.modified = False
        w.close()
        w.deleteLater()
    pump(20)
    app.setPalette(original[0])
    app.setProperty('openrevu-theme', original[1])


def area_rect(w, widget):
    return QtCore.QRect(widget.mapTo(w.pane, QtCore.QPoint(0, 0)), widget.size())    # the active pane


def luminance(colour):
    def channel(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    c = QtGui.QColor(colour)
    return 0.2126 * channel(c.redF()) + 0.7152 * channel(c.greenF()) + 0.0722 * channel(c.blueF())


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def glass_pixels(panel):
    """Colours of the composed glass inside the bar, away from the rounded ends and the rim."""
    image = panel.surface.body.toImage()
    w, h = image.width(), image.height()
    return [image.pixelColor(x, y) for x in range(h, w - h, 7) for y in range(4, h - 4, 3)]


def assert_clean_layout(w):
    viewport = area_rect(w, w.cv.viewport())
    tools, nav = w.glass.tools, w.glass.nav
    for panel in (tools, nav):
        assert viewport.contains(panel.geometry()), (panel.objectName(), panel.geometry(), viewport)
        shown = [item for item, _, _ in panel.items + [(panel.more, None, None)] if not item.isHidden()]
        for i, a in enumerate(shown):
            assert panel.rect().contains(a.geometry()), (panel.objectName(), a.geometry(), panel.rect())
            assert not any(a.geometry().intersects(b.geometry()) for b in shown[i + 1:])
    assert not tools.geometry().intersects(nav.geometry())


def test_bars_float_over_the_canvas_and_keep_the_controls(make):
    w = make()
    assert_clean_layout(w)
    viewport = area_rect(w, w.cv.viewport())
    for panel in (w.glass.tools, w.glass.nav):
        assert panel.isVisible() and panel.surface.isVisible() and panel.height() == glass.HEIGHT
        assert abs(panel.geometry().center().x() - viewport.center().x()) <= 2
        assert panel.surface.geometry().contains(panel.geometry())
    assert w.glass.tools.geometry().top() < viewport.center().y() < w.glass.nav.geometry().top()
    for button in w.group_buttons.values():
        assert button.parent() is w.glass.tools and button.accessibleName()
    assert w.zoom_box.parent() is w.glass.nav and w.page_spin.parent() is w.glass.nav
    assert {'Main', 'PropertiesBar'} <= {t.objectName() for t in w.findChildren(W.QToolBar)}


def test_start_page_has_no_bars(make):
    w = make()
    w.close_tab(0)
    pump()
    assert not w.glass.tools.isVisible() and not w.glass.nav.isVisible()
    assert not w.glass.tools.surface.isVisible()


def test_pages_can_scroll_clear_of_the_bars(make):
    w = make()
    cv = w.cv
    cv.set_zoom(1.0)
    cv.goto_page(0)
    pump()
    first = cv.mapFromScene(cv._rects[0]).boundingRect()
    assert cv.viewport().mapTo(w.tabs, first.topLeft()).y() > w.glass.tools.geometry().bottom()
    cv.verticalScrollBar().setValue(cv.verticalScrollBar().maximum())
    pump()
    last = cv.mapFromScene(cv._rects[-1]).boundingRect()
    assert cv.viewport().mapTo(w.tabs, last.bottomLeft()).y() < w.glass.nav.geometry().top()
    assert cv.sceneRect().top() == -INSET < -GAP


@pytest.mark.parametrize('width', [640, 420, 300, 220])
def test_narrow_canvas_moves_controls_into_overflow_without_overlap(make, width):
    w = make(size=(1100, 700))
    for dock in (w.left_dock, w.right_dock, w.d_markups):
        dock.hide()
    w.setMinimumSize(0, 0)
    pump()
    canvas = w.cv
    canvas.setMaximumWidth(width)
    pump()
    assert canvas.viewport().width() <= width
    for panel in (w.glass.tools, w.glass.nav):
        assert panel.width() <= canvas.viewport().width()
    assert_clean_layout(w)
    tools = w.glass.tools
    if tools.hidden_items:
        assert not tools.more.isHidden()
        reachable = tools.more_menu.actions()
        for item, _, action in tools.items:
            if item in tools.hidden_items and action is not None:
                assert action in reachable
    else:
        assert tools.more.isHidden()
    assert not w.zoom_box.isHidden() and not w.page_spin.isHidden()     # never pushed into a menu
    if width <= 300:
        assert tools.hidden_items and w.glass.nav.hidden_items
    canvas.setMaximumWidth(16777215)
    pump()
    assert not tools.hidden_items


def test_split_view_keeps_the_bars_on_the_editable_drawing(make):
    w = make()
    w.split_view()
    pump(150)
    first, second = w.tabs, w._second
    for pane in (first, second, first):
        assert w.set_active_pane(pane)
        pump(50)
        assert_clean_layout(w)
        other = w.other_pane(pane)
        assert pane.glass.tools is not None and other.glass.tools is None
        assert pane.glass.tools.parent() is pane and pane.glass.tools.isVisible()
        assert pane.glass.nav.isVisible() and other.glass.nav.isVisible()
        assert pane.glass.tools.surface.parent() is pane
    w.close_split()
    pump()
    assert first.glass.tools.isVisible() and not second.isVisible()
    assert_clean_layout(w)


@pytest.mark.parametrize('theme', ['light', 'dark'])
@pytest.mark.parametrize('fill', [(0, 0, 0), (1, 1, 1)], ids=['black-drawing', 'white-drawing'])
def test_text_on_glass_stays_readable_over_any_drawing(make, theme, fill):
    w = make(fill=fill, theme=theme)
    w.cv.set_zoom(3)               # the page covers the whole viewport, behind both bars
    w.cv.horizontalScrollBar().setValue(600)
    w.cv.verticalScrollBar().setValue(600)
    w.glass.refresh()
    assert not w.glass.opaque
    colours = appearance._THEMES[theme]
    # The zoom and page fields lay one more tint over the glass, so measure them as they appear on screen.
    pump()
    shown = w.tabs.grab().toImage()
    ratio = shown.devicePixelRatio()
    for field in (w.zoom_box, w.page_spin, w.page_lbl):
        box = area_rect(w, field)
        samples = [shown.pixelColor(int(x * ratio), int(y * ratio))
                   for x in range(box.left() + 4, box.right() - 3, 3) for y in (box.top() + 3, box.bottom() - 3)]
        assert min(contrast(colours.text, c) for c in samples) >= 4.5, field.accessibleName()
    for panel in (w.glass.tools, w.glass.nav):
        pixels = glass_pixels(panel)
        assert min(contrast(colours.text, c) for c in pixels) >= 4.5
        assert min(contrast(colours.ink, c) for c in pixels) >= 4.5        # every icon, measure tools included
    on = glass.icons.ON_COLOURS[colours.ink]
    assert contrast(on, colours.checked) >= 3.0 and contrast(colours.text, colours.checked) >= 4.5


def test_glass_shows_what_is_behind_it(make):
    seen = {}
    for name, fill in (('red', (1, 0, 0)), ('blue', (0, 0, 1))):
        w = make(fill=fill)
        w.cv.set_zoom(3)
        w.cv.verticalScrollBar().setValue(600)
        w.glass.refresh()
        seen[name] = glass_pixels(w.glass.nav)[10]
    assert seen['red'].red() > seen['red'].blue() + 15
    assert seen['blue'].blue() > seen['blue'].red() + 15


def test_theme_switch_redraws_the_glass_and_the_backdrop(make):
    w = make()
    w.glass.refresh()
    light = glass_pixels(w.glass.tools)[5].lightness()
    menu = next(m for m in w.findChildren(W.QMenu) if m.title() == 'Theme')
    assert len(menu.actions()) == 2
    menu.actions()[1].trigger()
    pump()
    w.glass.refresh()
    assert glass_pixels(w.glass.tools)[5].lightness() < 130 < light
    assert w.cv.backgroundBrush().color().lightness() < 60


def test_mouse_on_glass_never_reaches_the_drawing(make):
    w = make()
    cv = w.cv
    cv.set_zoom(1.5)
    cv.verticalScrollBar().setValue(400)
    w.set_tool('Rectangle')
    pump()
    before = len(w.doc.markups()), cv.horizontalScrollBar().value(), cv.verticalScrollBar().value()
    for panel in (w.glass.tools, w.glass.nav):
        gap = QtCore.QPoint(2, glass.HEIGHT // 2)         # bar padding, not a button
        assert panel.childAt(gap) is None
        assert w.tabs.childAt(panel.mapTo(w.tabs, gap)) is panel
        QtTest.QTest.mousePress(panel, QtCore.Qt.LeftButton, pos=gap)
        QtTest.QTest.mouseMove(panel, gap + QtCore.QPoint(60, 0))
        QtTest.QTest.mouseRelease(panel, QtCore.Qt.LeftButton, pos=gap + QtCore.QPoint(60, 0))
        QtTest.QTest.mouseDClick(panel, QtCore.Qt.LeftButton, pos=gap)
        QtTest.QTest.mouseRelease(panel, QtCore.Qt.LeftButton, pos=gap)     # or Qt thinks it is held for good
        wheel = QtGui.QWheelEvent(QtCore.QPointF(gap), QtCore.QPointF(panel.mapToGlobal(gap)), QtCore.QPoint(),
                                  QtCore.QPoint(0, -240), QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
                                  QtCore.Qt.NoScrollPhase, False)
        W.QApplication.sendEvent(panel, wheel)
        assert wheel.isAccepted()
    assert (len(w.doc.markups()), cv.horizontalScrollBar().value(), cv.verticalScrollBar().value()) == before

    # The soft shadow around a bar, and the square corner outside its round end, are still the drawing.
    for panel in (w.glass.tools, w.glass.nav):
        g = panel.geometry()
        for point in (QtCore.QPoint(g.center().x(), g.bottom() + 6), g.topLeft() + QtCore.QPoint(1, 1)):
            hit = w.tabs.childAt(point)
            assert hit is cv.viewport(), (panel.objectName(), point, hit)


def test_reduce_transparency_is_opaque_persisted_and_beats_the_os(make, monkeypatch):
    w = make(fill=(1, 0, 0))
    w.cv.set_zoom(3)
    action = next(a for a in w.findChildren(W.QAction) if a.text() == 'Reduce transparency')
    assert not action.isChecked() and not w.glass.opaque
    action.trigger()
    pump()
    w.glass.refresh()
    assert w.glass.opaque and w.prefs.get('reduce_transparency') == 'on'
    pixel = glass_pixels(w.glass.nav)[10]
    assert abs(pixel.red() - pixel.blue()) < 8          # nothing shows through
    action.trigger()
    assert w.prefs.get('reduce_transparency') == 'off' and not w.glass.opaque

    monkeypatch.setattr(glass, '_os_setting', True)     # the OS asks, the user has chosen otherwise
    assert not glass.wants_reduced(w.prefs)
    assert glass.wants_reduced(gui.Prefs())             # nothing chosen: follow the OS
    saved = gui.Prefs()
    saved.set('reduce_transparency', 'false')           # QSettings can hand back this string
    assert not glass.wants_reduced(saved)


def test_slow_painting_falls_back_to_opaque_without_saving_it(make):
    w = make()
    cv = w.cv
    cv.set_zoom(2)
    w.glass.budget_ms = 0.0
    w.glass._times.extend([1.0] * 40)
    cv.verticalScrollBar().setValue(700)
    w.glass.tools.surface._key = None
    w.glass.refresh()
    assert w.glass.auto_opaque and w.glass.opaque
    assert w.prefs.get('reduce_transparency') is None


def test_refresh_is_throttled_and_unchanged_glass_is_not_redrawn(make):
    w = make()
    cv = w.cv
    cv.set_zoom(1.0)
    pump(150)
    start = w.glass.refresh_count
    clock = QtCore.QElapsedTimer()
    clock.start()
    for i in range(100):
        cv.verticalScrollBar().setValue(i * 7)
        W.QApplication.processEvents()
    pump(100)
    allowed = clock.elapsed() / glass.INTERVAL_MS + 2
    assert 1 <= w.glass.refresh_count - start <= allowed
    settled = w.glass.refresh_count
    for _ in range(100):                                # a burst of changes is one refresh, not a hundred
        w.glass.schedule()
    assert w.glass.refresh_count == settled
    pump(100)
    assert w.glass.refresh_count == settled + 1
    settled = w.glass.refresh_count
    pump(200)
    assert w.glass.refresh_count == settled             # idle: no repaint loop
    w.glass.refresh()
    assert not w.glass.tools.surface.compose('light', w.glass._sampler(cv, w.glass.tools), False)


def test_glass_action_joins_the_bar_and_overflows(make):
    w = make()
    action = W.QAction('Claude connected', None)
    fired = []
    action.triggered.connect(lambda: fired.append(1))
    button = gui.add_glass_action(w, action)
    pump()
    assert button.parent() is w.glass.nav and button.isVisible() and action.parent() is w
    assert_clean_layout(w)
    button.click()
    assert fired == [1]
    w.cv.setMaximumWidth(300)
    pump()
    assert button.isHidden() and action in w.glass.nav.more_menu.actions()
    w.cv.setMaximumWidth(16777215)
    pump()
    assert button.isVisible()


def test_tools_still_work_from_the_bar(make):
    w = make()
    w.tool_actions['Cloud'].trigger()
    button = w.group_buttons['Shapes']
    assert button.defaultAction() is w.tool_actions['Cloud'] and w.cv.tool == 'Cloud'
    w.group_buttons['Measure'].click()
    assert w.cv.tool == 'Calibrate'


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_menus_are_glass_and_stay_readable(make, theme):
    w = make(fill=(0, 0, 0) if theme == 'light' else (1, 1, 1), theme=theme)
    w.cv.set_zoom(3)
    w.cv.verticalScrollBar().setValue(600)
    pump()
    menu = w.group_buttons['Shapes'].menu()
    at = w.cv.viewport().mapToGlobal(QtCore.QPoint(-90, 60))      # half over the panel, half the page
    menu.popup(at)
    pump()
    menu.move(at)
    picture = glass.MenuGlass.compose(menu)
    colours = appearance._THEMES[theme]
    samples = [picture.pixelColor(x, y) for x in range(10, picture.width() - 10, 9)
               for y in range(10, picture.height() - 10, 9)]
    assert min(contrast(colours.text, c) for c in samples) >= 4.5
    assert len({c.name() for c in samples}) > 1            # something of the window shows through
    menu.close()
    w.prefs.set('reduce_transparency', 'on')
    menu.popup(w.cv.viewport().mapToGlobal(QtCore.QPoint(60, 60)))
    pump()
    assert glass.MenuGlass.compose(menu).pixelColor(20, 20) == QtGui.QColor(*glass.GLASS[theme]['tint'])
    menu.close()


def test_one_small_radius_scale_and_flat_panels(make):
    w = make()
    assert (glass.RADIUS, glass.MENU_RADIUS, glass.BAR_RADIUS) == (6, 8, 10)
    bar = w.glass.tools
    corner, edge = bar.mask().contains(QtCore.QPoint(0, 0)), bar.mask().contains(QtCore.QPoint(8, 1))
    assert not corner and edge                                  # small corners, not a pill
    assert bar.mask().contains(QtCore.QPoint(3, 8))             # a pill would have cut this away
    assert w.contentsMargins().isNull() and not w.statusBar().isSizeGripEnabled()
    for tabs in (w.left_tabs, w.right_tabs):
        assert tabs.tabBar().tabSizeHint(0) == QtCore.QSize(40, 40)
    for table in (w.meas_table, w.mk_table, w.sheets_table):
        assert not table.showGrid()


def test_drawing_opens_clear_of_the_top_bar_and_panels_fit(make):
    w = make()
    pump(150)
    top = w.cv.viewport().mapTo(w.tabs, w.cv.mapFromScene(w.cv._rects[0]).boundingRect().topLeft()).y()
    assert top >= w.glass.tools.geometry().bottom()
    w.doc.add_length(0, [(100, 300), (260, 300)])
    w.show_panel('Measurements')
    w._after_change()
    pump()
    assert w.meas_table.horizontalHeader().length() <= w.meas_table.viewport().width()


@pytest.mark.parametrize('width, columns', [(150, 1), (230, 1), (300, 2), (450, 3)])
def test_thumbnails_are_whole_centred_columns(make, width, columns):
    make()
    thumbs = gui.ThumbList(viewMode=W.QListView.IconMode, iconSize=QtCore.QSize(100, 100),
                           gridSize=QtCore.QSize(124, 128), resizeMode=W.QListView.Adjust,
                           movement=W.QListView.Static)
    thumbs.resize(width, 500)
    thumbs.show()
    pump(30)
    for i in range(6):                                   # as the app adds them: sized before they have pictures
        item = W.QListWidgetItem(str(i + 1))
        item.setTextAlignment(QtCore.Qt.AlignHCenter)
        item.setSizeHint(QtCore.QSize(thumbs.cell.width() - 2, 126))
        thumbs.addItem(item)
    pump()
    boxes = [thumbs.visualItemRect(thumbs.item(i)) for i in range(6)]
    sizes = (thumbs.viewport().width(), thumbs.verticalScrollBar().width(), thumbs.cell.width(), boxes)
    assert all(r.left() >= 0 and r.right() <= thumbs.viewport().width() for r in boxes), sizes
    assert len({r.x() for r in boxes}) == columns, sizes
    if columns == 1:
        assert abs(boxes[0].center().x() - thumbs.viewport().width() / 2) <= 12
    thumbs.close()


def test_thumbnails_fit_when_the_scroll_bar_is_wider_than_the_style_says(make, monkeypatch):
    make()
    monkeypatch.setattr(W.QScrollBar, 'sizeHint', lambda self: QtCore.QSize(40, 40))
    thumbs = gui.ThumbList(viewMode=W.QListView.IconMode)
    thumbs.resize(230, 500)
    thumbs.show()
    pump(30)
    assert thumbs.cell.width() <= 230 - 40
    thumbs.close()


def test_thumbnails_fit_in_the_real_panel(make):
    w = make(pages=12)
    thumbs = w.thumbs
    boxes = [thumbs.visualItemRect(thumbs.item(i)) for i in range(thumbs.count())]
    sizes = (thumbs.viewport().width(), thumbs.verticalScrollBar().width(), thumbs.cell.width(), boxes[0])
    assert len(boxes) == 12 and all(r.left() >= 0 and r.right() <= thumbs.viewport().width() for r in boxes), sizes


def test_a_layout_saved_with_two_toolbar_rows_comes_back_as_one(make):
    w = make()
    w.addToolBarBreak()
    w.removeToolBar(w.props_bar)
    w.addToolBarBreak()
    w.addToolBar(w.props_bar)
    w.props_bar.show()
    pump()
    main = w.findChild(W.QToolBar, 'Main')
    old = w.saveState()
    assert w.restoreState(old)
    pump()
    assert w.props_bar.isVisible() and w.props_bar.y() == main.y()


def test_separator_after_keep_tool_only_with_tool_options(make):
    w = make()
    assert not w.opt_separator.isVisible()
    for tool in ('Stamp', 'Count', 'Volume'):
        w.set_tool(tool)
        assert w.opt_separator.isVisible(), tool
    w.set_tool('Select')
    assert not w.opt_separator.isVisible()


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_menu_ticks_and_scroll_corner_follow_the_theme(make, theme):
    w = make(theme=theme)
    style = w.styleSheet()
    for state in ('', ':selected', ':disabled'):
        assert f'QMenu::indicator:checked{state} {{ image: url(' in style
    w.cv.set_zoom(3)
    pump()
    corner = w.cv.cornerWidget()
    assert corner.isVisible()
    backdrop = w.cv.backgroundBrush().color().name()
    shown = w.cv.grab().toImage()
    ratio = shown.devicePixelRatio()
    v, h, at = w.cv.verticalScrollBar(), w.cv.horizontalScrollBar(), corner.geometry()
    assert v.isVisible() and h.isVisible()
    v.setValue(v.maximum() // 2)
    h.setValue(h.maximum() // 2)
    pump()
    shown = w.cv.grab().toImage()
    # the corner and the end of each scroll track beside it are all the same backdrop
    for x, y in [(at.center().x(), at.center().y()), (at.center().x(), at.top() - 3), (at.left() - 3, at.center().y())]:
        assert shown.pixelColor(int(x * ratio), int(y * ratio)).name() == backdrop, (x, y)


def test_markups_list_starts_short_and_a_saved_height_wins(make):
    w = make()
    assert 145 <= w.d_markups.height() <= 175
    w.resizeDocks([w.d_markups], [320], QtCore.Qt.Vertical)
    pump()
    tall = w.d_markups.height()
    assert tall > 250                                        # still resizable
    saved = w.saveState()
    w.resizeDocks([w.d_markups], [160], QtCore.Qt.Vertical)
    pump()
    assert w.restoreState(saved)
    pump()
    assert abs(w.d_markups.height() - tall) <= 2


class _Mac:
    """The sys module of a Mac, as far as the window is concerned."""
    platform = "darwin"

    def __getattr__(self, name):
        import sys
        return getattr(sys, name)


def test_the_window_opens_with_the_mac_code_paths(make, monkeypatch):
    monkeypatch.setattr(glass, 'sys', _Mac())
    monkeypatch.setattr(gui, 'sys', _Mac())
    w = make()
    menus = [a.menu() for a in w.menuBar().actions() if a.menu()]
    assert menus and not any(m.property('glass') for m in menus)       # the system draws the menu bar


def test_a_file_opened_in_finder_opens_in_the_window(make, tmp_path):
    w = make()
    path = tmp_path / 'finder.pdf'
    with fitz.open() as d:
        d.new_page()
        d.save(path)
    opener = gui.FileOpener(w)
    class Event:                              # PyQt cannot make a QFileOpenEvent
        type = staticmethod(lambda: QtCore.QEvent.FileOpen)
        file = staticmethod(lambda: str(path))

    assert opener.eventFilter(None, Event())
    pump()
    assert w.doc.path and os.path.samefile(w.doc.path, path)
