"""The look of the window chrome, and the thin glass bars that float over the drawing.

Qt has no backdrop blur, so each bar samples the canvas below it (the scene that is already rendered,
never a new MuPDF render), blurs that small picture, tints it and draws a hairline edge. The result is cached
and refreshed at most about 30 times a second. Menus get the same material from one grab as they open.
Glass is used only there: panels, tables and lists stay solid.

Each bar is two sibling widgets over the document area:
  * a surface that draws the shadow and the glass and lets the mouse through, and
  * a GlassPanel on top, masked to the same shape, that holds the controls and keeps the mouse.
They are never children of the canvas viewport, because scrolling a viewport moves its children."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets as W, sip

from . import icons
from .canvas import BACKDROPS

# One small radius scale: floating bars, menus and popups, then buttons, fields and tabs.
BAR_RADIUS = 10
MENU_RADIUS = 8
RADIUS = 6
HEIGHT = 40          # bar height
BUTTON = 32          # (HEIGHT - BUTTON) / 2 on every side
PAD = 4
INSET = 8            # distance from the edge of the drawing area
SHADOW = 12          # room around a bar for its soft shadow
INTERVAL_MS = 33     # at most ~30 blur refreshes a second
BUDGET_MS = 8.0      # if a typical refresh costs more than this, fall back to opaque bars

# tint: the glass colour. strength: how much of it covers the drawing; it is the least that keeps text at 4.5:1
# over solid black (light theme) or solid white (dark theme). menu: the same for menus, which hold muted text.
GLASS = {
    "light": dict(tint=(236, 236, 238), strength=0.65, menu=0.84, highlight=200, outline=34, shadow=3),
    "dark": dict(tint=(40, 40, 42), strength=0.84, menu=0.90, highlight=26, outline=120, shadow=9),
}


def theme_name() -> str:
    app = W.QApplication.instance()
    name = app.property("openrevu-theme") if app else None
    return name if name in GLASS else "light"


def pref_on(value) -> bool:
    """A saved switch. QSettings can hand back strings, and the string 'false' is truthy."""
    return str(value).strip().lower() in ("on", "true", "1")


def os_reduces_transparency() -> bool:
    """The operating system's 'reduce transparency' setting, when it is cheap to read. Otherwise False."""
    try:
        if sys.platform == "win32":
            import winreg
            path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return winreg.QueryValueEx(key, "EnableTransparency")[0] == 0
        if sys.platform == "darwin":
            out = subprocess.run(["defaults", "read", "com.apple.universalaccess", "reduceTransparency"],
                                 capture_output=True, text=True, timeout=1)
            return out.stdout.strip() == "1"
    except (OSError, subprocess.SubprocessError):
        pass
    return False


_os_setting = None


def wants_reduced(prefs) -> bool:
    """View > Reduce transparency. Until the user chooses, it follows the operating system."""
    global _os_setting
    saved = prefs.get("reduce_transparency")
    if saved is not None:
        return pref_on(saved)
    if _os_setting is None:
        _os_setting = os_reduces_transparency()
    return _os_setting


def apply_font(app):
    """The system interface font. macOS already uses San Francisco."""
    if sys.platform != "win32":
        return
    families = QtGui.QFontDatabase().families()
    for family in ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI"):
        if family in families:
            font = app.font()
            if font.family() != family:
                font.setFamily(family)
                app.setFont(font)
            return


def round_menu(menu):
    """Give a menu and its submenus rounded corners and the glass material. Call before it is first shown."""
    if sys.platform == "darwin" and isinstance(menu.parentWidget(), W.QMenuBar):
        return  # the native menu bar draws these
    if menu.property("glass"):
        return
    menu.setProperty("glass", True)
    menu.setWindowFlags(menu.windowFlags() | QtCore.Qt.FramelessWindowHint | QtCore.Qt.NoDropShadowWindowHint)
    menu.setAttribute(QtCore.Qt.WA_TranslucentBackground)
    menu.installEventFilter(MenuGlass(menu))


class MenuGlass(QtCore.QObject):
    """Paints a menu's background: the window behind it, blurred and tinted. The window is rendered once as the
    menu opens (never the screen, so nothing of other applications is read)."""

    def __init__(self, menu):
        super().__init__(menu)
        self.picture = None

    def eventFilter(self, menu, ev):
        if ev.type() == QtCore.QEvent.Show:
            self.picture = self.compose(menu)
            for child in menu.findChildren(W.QMenu):
                round_menu(child)
        elif ev.type() == QtCore.QEvent.Paint and self.picture is not None:
            p = QtGui.QPainter(menu)
            p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
            p.setClipPath(_rounded(QtCore.QRectF(menu.rect()), MENU_RADIUS))
            p.drawImage(QtCore.QRectF(menu.rect()), self.picture)
        return False

    @staticmethod
    def compose(menu) -> QtGui.QImage:
        name = theme_name()
        spec = GLASS[name]
        size = menu.size()
        flat = QtGui.QImage(max(1, size.width()), max(1, size.height()), QtGui.QImage.Format_RGB32)
        flat.fill(QtGui.QColor(*spec["tint"]))
        window = menu.parentWidget()
        while window is not None and not isinstance(window, W.QMainWindow):
            window = window.parentWidget()
        if window is None or wants_reduced(window.prefs):
            return flat
        behind = QtCore.QRect(window.mapFromGlobal(menu.pos()), size)
        part = behind.intersected(window.rect())
        if part.isEmpty():
            return flat
        under = QtGui.QImage(flat)
        p = QtGui.QPainter(under)
        p.drawPixmap(QtCore.QRect(part.topLeft() - behind.topLeft(), part.size()), window.grab(part))
        p.end()
        glass = frost(_blur(_shrink(under, size)), spec["tint"], spec["menu"])
        small = QtGui.QImage(glass.data, glass.shape[1], glass.shape[0], QtGui.QImage.Format_RGB32)
        return small.scaled(size, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)


def _shrink(image: QtGui.QImage, size: QtCore.QSize) -> QtGui.QImage:
    """A fifth of size: small enough to blur cheaply, large enough that linework still shows through."""
    small = image.scaled(max(2, size.width() // 5), max(2, size.height() // 5),
                         QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
    return small.convertToFormat(QtGui.QImage.Format_RGB32)


# ---------- the glass itself ----------
def _blur(image: QtGui.QImage) -> np.ndarray:
    """Box blur and a little extra saturation, on a tiny RGB32 image. Returns BGRA bytes as an array."""
    w, h = image.width(), image.height()
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    a = np.frombuffer(bits, np.uint8).reshape(h, w, 4)[:, :, :3].astype(np.float32)
    for _ in range(1):
        p = np.pad(a, ((1, 1), (0, 0), (0, 0)), "edge")
        a = (p[:-2] + p[1:-1] + p[2:]) / 3
        p = np.pad(a, ((0, 0), (1, 1), (0, 0)), "edge")
        a = (p[:, :-2] + p[:, 1:-1] + p[:, 2:]) / 3
    grey = a.mean(axis=2, keepdims=True)
    a = np.clip(grey + (a - grey) * 1.9, 0, 255)          # "vibrancy": colour under the glass stays lively
    out = np.full((h, w, 4), 255, np.uint8)
    out[:, :, :3] = a
    return out


def frost(pixels: np.ndarray, tint, strength: float) -> np.ndarray:
    """Lay the tint over the blurred backdrop. One strength everywhere, so what is behind keeps its shape."""
    out = pixels.copy()
    bgr = pixels[:, :, :3].astype(np.float32)
    colour = np.array(tint[::-1], np.float32)            # BGR, like the pixels
    out[:, :, :3] = np.clip(colour * strength + bgr * (1 - strength) + 0.5, 0, 255)
    return out


def _rounded(rect: QtCore.QRectF, radius: float) -> QtGui.QPainterPath:
    path = QtGui.QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def _pixmap(width, height, dpr) -> QtGui.QPixmap:
    pm = QtGui.QPixmap(max(1, round(width * dpr)), max(1, round(height * dpr)))
    pm.setDevicePixelRatio(dpr)
    pm.fill(QtCore.Qt.transparent)
    return pm


class GlassSurface(W.QWidget):
    """Draws one bar and its shadow. Never takes the mouse."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.body = None            # composed glass pixmap
        self._shadow = None
        self._key = None

    def capsule_rect(self) -> QtCore.QRect:
        return self.rect().adjusted(SHADOW, SHADOW, -SHADOW, -SHADOW)

    def _shadow_pixmap(self, name, dpr):
        key = (self.size(), name, dpr)
        if self._shadow is None or self._shadow[0] != key:
            pm = _pixmap(self.width(), self.height(), dpr)
            p = QtGui.QPainter(pm)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            box = QtCore.QRectF(self.capsule_rect())
            outside = QtGui.QPainterPath()
            outside.addRect(QtCore.QRectF(self.rect()))
            p.setClipPath(outside.subtracted(_rounded(box, BAR_RADIUS)))
            p.setPen(QtCore.Qt.NoPen)
            reach = SHADOW - 4
            for i in range(reach, 0, -1):               # one soft shadow: faint shapes, denser toward the bar
                fade = 1 - i / (reach + 1)
                p.setBrush(QtGui.QColor(0, 0, 0, max(1, round(GLASS[name]["shadow"] * (0.4 + fade)))))
                p.drawPath(_rounded(box.adjusted(-i, -i, i, i).translated(0, 2), BAR_RADIUS + i))
            p.end()
            self._shadow = key, pm
        return self._shadow[1]

    def compose(self, name: str, source, opaque: bool) -> bool:
        """Rebuild the capsule. source(size) gives the picture behind it. Returns False if nothing changed."""
        spec = GLASS[name]
        box = self.capsule_rect()
        dpr = self.devicePixelRatioF()
        if box.width() < 2 or box.height() < 2:
            return False
        backdrop = None if opaque else source(box.size())
        key = (box.size(), dpr, name, None if backdrop is None else backdrop.tobytes())
        if key == self._key:
            return False
        self._key = key

        w, h = box.width(), box.height()
        flat = _pixmap(w, h, dpr)
        flat.fill(QtGui.QColor(*spec["tint"]))
        if backdrop is not None:
            glass = frost(backdrop, spec["tint"], spec["strength"])
            small = QtGui.QImage(glass.data, glass.shape[1], glass.shape[0], QtGui.QImage.Format_RGB32)
            p = QtGui.QPainter(flat)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            p.drawImage(QtCore.QRectF(0, 0, w, h), small)
            p.end()

        body = _pixmap(w, h, dpr)
        p = QtGui.QPainter(body)
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        rect = QtCore.QRectF(0, 0, w, h)
        brush = QtGui.QBrush(flat)
        brush.setTransform(QtGui.QTransform.fromScale(1 / dpr, 1 / dpr))
        p.fillPath(_rounded(rect, BAR_RADIUS), brush)
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, spec["outline"]), 1))                  # outer hairline
        p.drawPath(_rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), BAR_RADIUS - 0.5))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, spec["highlight"]), 1))          # inner top highlight
        p.drawLine(QtCore.QPointF(BAR_RADIUS, 1.5), QtCore.QPointF(w - BAR_RADIUS, 1.5))
        p.end()
        self.body = body
        self.update()
        return True

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, self._shadow_pixmap(theme_name(), self.devicePixelRatioF()))
        if self.body is not None:
            p.drawPixmap(self.capsule_rect().topLeft(), self.body)


class GlassPanel(W.QWidget):
    """A floating bar of controls. Items that do not fit move into an overflow menu."""

    def __init__(self, parent, name):
        super().__init__(parent)
        self.surface = GlassSurface(parent)
        self.setObjectName(name)
        self.setAccessibleName(name)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setContextMenuPolicy(QtCore.Qt.PreventContextMenu)
        self.items: list[tuple] = []          # (widget, priority or None, menu action or None)
        self.more = W.QToolButton(self)
        self.more.setText("\u22ef")
        self.more.setToolTip("More controls")
        self.more.setAccessibleName("More controls")
        self.more.setPopupMode(W.QToolButton.InstantPopup)
        self.more.setFocusPolicy(QtCore.Qt.NoFocus)
        self.more.setFixedSize(BUTTON, BUTTON)
        self.more_menu = W.QMenu(self.more)
        round_menu(self.more_menu)
        self.more.setMenu(self.more_menu)
        self.hidden_items: list = []

    def add(self, widget, priority=None, action=None):
        """priority None: always shown. Otherwise the highest numbers go to the overflow menu first."""
        widget.setParent(self)
        if isinstance(widget, W.QAbstractButton):
            widget.setFocusPolicy(QtCore.Qt.NoFocus)     # the drawing keeps the keyboard
        widget.show()
        self.items.append((widget, priority, action))
        return widget

    def showEvent(self, ev):
        # Controls created before they joined the window keep Qt's unstyled look until polished again.
        for widget, _, _ in self.items + [(self.more, None, None)]:
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        super().showEvent(ev)

    def separator(self, priority=None):
        line = W.QFrame()
        line.setObjectName("glassSeparator")
        line.setFixedSize(1, 18)
        return self.add(line, priority)

    @staticmethod
    def _size(widget) -> QtCore.QSize:
        hint = widget.sizeHint().expandedTo(widget.minimumSize()).boundedTo(widget.maximumSize())
        if isinstance(widget, W.QToolButton):
            return QtCore.QSize(max(BUTTON, hint.width()), BUTTON)
        if isinstance(widget, W.QFrame) and widget.objectName() == "glassSeparator":
            return QtCore.QSize(1, 18)
        return QtCore.QSize(hint.width(), 28)

    def _width(self, shown) -> int:
        return 2 * PAD + sum(self._size(w).width() for w in shown) + 2 * max(0, len(shown) - 1)

    def fit(self, limit: int) -> int:
        """Lay the controls out in at most limit pixels, and return the width used."""
        self.ensurePolished()
        for w, _, _ in self.items:
            w.ensurePolished()
        shown = [w for w, _, _ in self.items]
        hidden = []
        order = sorted((i for i, it in enumerate(self.items) if it[1] is not None),
                       key=lambda i: (self.items[i][1], i), reverse=True)
        need_more = False
        for i in order:
            if self._width(shown + ([self.more] if need_more else [])) <= limit:
                break
            shown.remove(self.items[i][0])
            hidden.append(i)
            need_more = need_more or self.items[i][2] is not None
        if need_more:
            shown.append(self.more)
        width = self._width(shown)
        x = PAD
        for w, _, _ in self.items + [(self.more, None, None)]:
            if w in shown:
                size = self._size(w)
                w.setGeometry(x, (HEIGHT - size.height()) // 2, size.width(), size.height())
                w.show()
                x += size.width() + 2
            else:
                w.hide()
        self.hidden_items = [self.items[i][0] for i in sorted(hidden)]
        self.more_menu.clear()
        for i in sorted(hidden):
            if self.items[i][2] is not None:
                self.more_menu.addAction(self.items[i][2])
        return width

    def place(self, x, y, width):
        self.setGeometry(x, y, width, HEIGHT)
        self.surface.setGeometry(x - SHADOW, y - SHADOW, width + 2 * SHADOW, HEIGHT + 2 * SHADOW)
        # One pixel outside the painted shape, so the smooth edge is not cut and the corners stay click-through.
        path = _rounded(QtCore.QRectF(-1, -1, width + 2, HEIGHT + 2), BAR_RADIUS + 1)
        self.setMask(QtGui.QRegion(path.toFillPolygon().toPolygon()))

    def set_shown(self, shown):
        self.surface.setVisible(shown)
        self.setVisible(shown)
        if shown:
            self.surface.raise_()
            self.raise_()

    # Nothing that happens on the glass reaches the drawing or the window behind it.
    def event(self, ev):
        if ev.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.MouseMove,
                         QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.Wheel, QtCore.QEvent.ContextMenu):
            ev.accept()
            return True
        return super().event(ev)


class GlassOverlay(QtCore.QObject):
    """Keeps the bars over the current canvas of one pane and refreshes their blur.

    Each pane has a zoom and page bar. There is one bar of drawing tools: the overlay of the active pane has it."""

    def __init__(self, window, area, *, tools=True):
        super().__init__(window)
        self.window = window
        self.area = area
        self.tools = GlassPanel(self.area, "Drawing tools") if tools else None
        self.nav = GlassPanel(self.area, "Zoom and page")
        self.canvas = None
        self.budget_ms = BUDGET_MS
        self.auto_opaque = False
        self.refresh_count = 0
        self._times = deque(maxlen=60)
        self._last = 0.0
        self._timer = QtCore.QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.refresh)
        self.area.installEventFilter(self)
        area.currentChanged.connect(self.sync)
        for panel in self.panels:
            panel.set_shown(False)

    @property
    def panels(self):
        return tuple(p for p in (self.tools, self.nav) if p is not None)

    def adopt(self, tools):
        """Take over the drawing tools from the other pane."""
        tools.surface.setParent(self.area)
        tools.setParent(self.area)
        tools.surface._key = None
        self.tools = tools

    @property
    def opaque(self) -> bool:
        return self.auto_opaque or wants_reduced(self.window.prefs)

    def _live_canvas(self):
        cv = self.canvas
        return cv if cv is not None and not sip.isdeleted(cv) else None

    def sync(self, *_):
        """Follow the current tab: show the bars over its canvas, or hide them on the start page."""
        cv = self.area.canvas()
        old = self._live_canvas()
        if cv is not old:
            if old is not None:
                old.removeEventFilter(self)
                old.viewport().removeEventFilter(self)
                old.view_changed.disconnect(self.schedule)
            self.canvas = cv
            if cv is not None:
                cv.installEventFilter(self)
                cv.viewport().installEventFilter(self)
                cv.view_changed.connect(self.schedule)
        for panel in self.panels:
            panel.set_shown(cv is not None)
        if cv is not None:
            self.layout()

    def eventFilter(self, obj, ev):
        if ev.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Move, QtCore.QEvent.Show):
            self.layout()
        return False

    def layout(self):
        cv = self._live_canvas()
        if cv is None:
            return
        vp = cv.viewport()
        origin = vp.mapTo(self.area, QtCore.QPoint(0, 0)) if self.area.isAncestorOf(vp) else None
        if origin is None:
            return
        width, height = vp.width(), vp.height()
        for panel, y in ((self.tools, origin.y() + INSET),
                         (self.nav, origin.y() + max(INSET, height - HEIGHT - INSET))):
            if panel is None:                   # the drawing tools are in the other pane
                continue
            used = panel.fit(max(HEIGHT, width - 2 * INSET))
            panel.place(origin.x() + max(0, (width - used) // 2), y, used)
        self.schedule()

    def schedule(self):
        if not self._timer.isActive():
            wait = INTERVAL_MS - (time.perf_counter() - self._last) * 1000
            self._timer.start(max(0, int(wait)))

    def _sampler(self, cv, panel):
        def sample(size):
            vp = cv.viewport()
            at = panel.pos() - vp.mapTo(self.area, QtCore.QPoint(0, 0))
            # Sample at 1/3 first (thin lines survive), then average down and blur.
            first = QtGui.QImage(max(1, size.width() // 3), max(1, size.height() // 3), QtGui.QImage.Format_RGB32)
            first.fill(cv.backgroundBrush().color())
            p = QtGui.QPainter(first)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            cv.render(p, QtCore.QRectF(first.rect()), QtCore.QRect(at, size), QtCore.Qt.IgnoreAspectRatio)
            p.end()
            return _blur(_shrink(first, size))
        return sample

    def refresh(self):
        cv = self._live_canvas()
        if cv is None or not self.area.isAncestorOf(cv.viewport()):    # it has moved to another pane: mapTo would crash
            return
        start = self._last = time.perf_counter()
        opaque, name = self.opaque, theme_name()
        changed = False
        for panel in self.panels:
            changed |= panel.surface.compose(name, self._sampler(cv, panel), opaque)
        self.refresh_count += 1
        dpr = cv.devicePixelRatioF()
        if changed and dpr != int(dpr):
            # At 125% or 150% Qt rounds a partial repaint of the canvas a pixel differently from a full one,
            # which leaves a seam around the capsules. Repaint the whole viewport with them.
            cv.viewport().update()
        if changed and not opaque:
            self._times.append((time.perf_counter() - start) * 1000)
            if len(self._times) >= 30 and float(np.median(self._times)) > self.budget_ms:
                self.auto_opaque = True
                self.schedule()

    def apply_theme(self):
        for panel in self.panels:
            panel.surface._key = None
        self.layout()

    def stats(self) -> str:
        t = list(self._times) or [0.0]
        return (f"glass refreshes {self.refresh_count}, changed {len(self._times)}: median {np.median(t):.2f} ms, "
                f"max {max(t):.2f} ms; opaque={self.opaque}")


def add_glass_action(window, action) -> W.QToolButton:
    """Put an action on the floating zoom and page bar, for example a connection status.
    The button shows the action's icon, and its text when the action has one. Returns the button."""
    panel = window.glass.nav
    if action.parent() is None:
        action.setParent(window)
    if not any(w.objectName() == "glassActions" for w, _, _ in panel.items):
        panel.separator(2).setObjectName("glassActions")
        panel.items[-1][0].setStyleSheet("background: rgba(128,128,128,90); border: 0;")
    button = W.QToolButton()
    button.setDefaultAction(action)
    button.setIconSize(QtCore.QSize(18, 18))
    if action.text():
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    button.setAccessibleName(action.text() or action.toolTip())
    panel.add(button, 1, action)
    button.style().unpolish(button)          # it joined a window whose stylesheet is already set
    button.style().polish(button)
    action.changed.connect(window.glass.layout)     # a longer status text needs a wider bar
    window.glass.layout()
    return button


# ---------- the side rail ----------
class RailBar(W.QTabBar):
    """Icon tabs down the side of a panel: 40 pixels wide, icons centred, the current one tinted."""

    def tabSizeHint(self, _index):
        return QtCore.QSize(40, 40)

    minimumTabSizeHint = tabSizeHint

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        pal = self.palette()
        hover = self.mapFromGlobal(QtGui.QCursor.pos()) if self.underMouse() else None
        dpr = self.devicePixelRatioF()
        for i in range(self.count()):
            cell = self.tabRect(i)
            box = QtCore.QRectF(cell.center().x() - 15.5, cell.center().y() - 15.5, 32, 32)
            current = i == self.currentIndex()
            if current or (hover is not None and cell.contains(hover)):
                tint = QtGui.QColor(pal.color(QtGui.QPalette.Highlight if current else QtGui.QPalette.Text))
                tint.setAlpha(36 if current else 20)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(tint)
                p.drawPath(_rounded(box, RADIUS))
            # The stored icon is turned for Qt's own west-side drawing: turn it back.
            icon = self.tabIcon(i).pixmap(QtCore.QSize(round(20 * dpr), round(20 * dpr)))
            icon = icon.transformed(QtGui.QTransform().rotate(-90))
            if current:
                q = QtGui.QPainter(icon)
                q.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
                q.fillRect(icon.rect(), pal.color(QtGui.QPalette.Link))
                q.end()
            p.drawPixmap(QtCore.QRectF(box.x() + 6, box.y() + 6, 20, 20), icon, QtCore.QRectF(icon.rect()))


def _icon_file(icon: str, color: str) -> str | None:
    """A themed icon as a file, because a stylesheet can only load images from files. None if it cannot be
    written: the rule that needs it is then left out and Qt draws its own."""
    try:
        folder = Path(tempfile.gettempdir()) / "openrevu-ui"
        folder.mkdir(exist_ok=True)
        path = folder / f"{icon}-{color.lstrip('#')}.svg"
        svg = icons._svg_for(icon, color) or icons._custom_svg(icon, color)
        if not path.exists() or path.read_text(encoding="utf-8") != svg:
            path.write_text(svg, encoding="utf-8")
    except (OSError, TypeError):
        return None
    return path.as_posix()


def _icon_rules(color: str) -> str:
    """Combo box arrows and panel title buttons that follow the theme."""
    rules = ""
    arrow, close = _icon_file("page-down", color), _icon_file("close", color)
    if arrow:
        rules += f"""
    QComboBox::drop-down {{ border: 0; width: 18px; subcontrol-position: center right; }}
    QComboBox::down-arrow {{ image: url("{arrow}"); width: 12px; height: 12px; }}"""
    if close:
        rules += f"""
    QDockWidget {{ titlebar-close-icon: url("{close}"); }}"""
    return rules


def _hairline(t, x: int, y: int) -> str:
    """One pixel of line in the middle of a five pixel drag handle."""
    stops = ", ".join(f"stop:{at} {colour}" for at, colour in
                      ((0, t.chrome), (0.39, t.chrome), (0.4, t.border), (0.59, t.border), (0.6, t.chrome), (1, t.chrome)))
    return f"qlineargradient(x1:0, y1:0, x2:{x}, y2:{y}, {stops})"


def _check_rules(t) -> str:
    """Menu ticks as vectors, so they stay smooth at any screen scale."""
    rules = ""
    for state, colour in (("", t.ink), (":selected", "#ffffff"), (":disabled", t.muted)):
        path = _icon_file("check", colour)
        if path:
            rules += f"""
    QMenu::indicator:checked{state} {{ image: url("{path}"); }}"""
    if rules:
        rules = """
    QMenu::indicator { width: 14px; height: 14px; left: 7px; }""" + rules
    return rules


def _sync_box_rules(t) -> str:
    """The split view's sync box: outlined, so that it shows on the tab strip in both themes."""
    rules = f"""
    QCheckBox#paneSync::indicator {{ width: 12px; height: 12px; border: 1px solid {t.muted}; border-radius: 3px;
        background: {t.panel}; }}"""
    check = _icon_file("check", t.ink)
    if check:
        rules += f"""
    QCheckBox#paneSync::indicator:checked {{ image: url("{check}"); }}"""
        return rules
    return ""                            # without the tick image Qt draws its own box


def stylesheet(t, name: str) -> str:
    """Qt stylesheet for a theme. t is the appearance module's colour set."""
    dark = name == "dark"
    hair = "rgba(255,255,255,22)" if dark else "rgba(0,0,0,24)"
    edge = "rgba(255,255,255,30)" if dark else "rgba(0,0,0,34)"         # outline of a field
    hover = "rgba(255,255,255,18)" if dark else "rgba(0,0,0,13)"
    pressed = "rgba(255,255,255,30)" if dark else "rgba(0,0,0,26)"
    handle = "rgba(255,255,255,56)" if dark else "rgba(0,0,0,56)"
    handle_hover = "rgba(255,255,255,100)" if dark else "rgba(0,0,0,105)"
    backdrop = BACKDROPS[name]
    r = RADIUS
    # Fusion outlines an empty box or radio button in a shade of the window colour, which vanishes on dark
    boxes = f"""
    QCheckBox::indicator:unchecked, QRadioButton::indicator:unchecked {{ width: 12px; height: 12px;
        border: 1px solid {handle_hover}; border-radius: 3px; background: {t.panel}; }}
    QRadioButton::indicator:unchecked {{ border-radius: 7px; }}""" if dark else ""
    return boxes + f'''
    QMainWindow::separator {{ width: 5px; height: 5px; }}
    QMainWindow::separator:vertical {{ background: {_hairline(t, 1, 0)}; }}
    QMainWindow::separator:horizontal {{ background: {_hairline(t, 0, 1)}; }}
    QMainWindow::separator:hover {{ background: {t.ring}; }}
    QMenuBar {{ background: {t.chrome}; color: {t.text}; padding: 2px 4px 0 4px; }}
    QMenuBar::item {{ background: transparent; padding: 3px 8px; border-radius: {r}px; }}
    QMenuBar::item:selected {{ background: {hover}; }}
    QStatusBar {{ background: {t.chrome}; color: {t.muted}; border-top: 1px solid {hair}; }}
    QStatusBar QLabel {{ color: {t.muted}; }}
    QStatusBar::item {{ border: 0; }}

    QToolBar#Main, QToolBar#PropertiesBar {{ background: {t.chrome}; border: 0; border-bottom: 1px solid {hair};
        margin: 0; padding: 3px 4px 4px 4px; spacing: 4px; }}
    QToolBar::separator {{ background: {hair}; width: 1px; margin: 5px 4px; }}
    QToolButton {{ background: transparent; color: {t.text}; border: 0; border-radius: {r}px; padding: 4px; }}
    QToolButton:hover {{ background: {hover}; }}
    QToolButton:pressed {{ background: {pressed}; }}
    QToolButton:checked {{ background: {t.checked}; }}

    GlassPanel QToolButton {{ padding: 0 6px; }}
    GlassPanel QToolButton[popupMode="1"] {{ padding: 0 14px 0 6px; }}
    GlassPanel QToolButton::menu-button {{ border: 0; background: transparent; width: 14px;
        border-top-right-radius: {r}px; border-bottom-right-radius: {r}px; }}
    GlassPanel QToolButton::menu-button:hover {{ background: {hover}; }}
    GlassPanel QToolButton::menu-arrow {{ width: 7px; height: 7px; }}
    GlassPanel QToolButton::menu-indicator {{ image: none; }}
    GlassPanel QFrame#glassSeparator {{ background: {edge}; border: 0; }}
    GlassPanel QLabel {{ color: {t.text}; background: transparent; }}
    GlassPanel QComboBox, GlassPanel QSpinBox {{ background: {hover}; color: {t.text}; border: 1px solid transparent;
        border-radius: {r}px; min-height: 24px; }}
    GlassPanel QComboBox:focus, GlassPanel QSpinBox:focus {{ border-color: {t.ring}; }}
    GlassPanel QComboBox QLineEdit {{ background: transparent; border: 0; padding: 0; }}

    QDockWidget {{ color: {t.muted}; }}
    QDockWidget::title {{ background: {t.chrome}; padding: 6px 10px; }}
    QDockWidget > QWidget {{ background: {t.chrome}; color: {t.text}; }}

    QTabWidget::pane {{ border: 0; }}
    QFrame#paneAccent {{ background: {t.accent}; border: 0; }}
    QSplitter#panes::handle:horizontal {{ background: {_hairline(t, 1, 0)}; }}
    QSplitter#panes::handle:vertical {{ background: {_hairline(t, 0, 1)}; }}
    QTabWidget[inactivePane="true"] QTabBar::tab:selected {{ background: transparent; color: {t.muted}; }}
    QTabWidget#sideTabs::pane {{ border-left: 1px solid {hair}; }}
    QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
    QTabBar::tab {{ background: transparent; color: {t.muted}; border: 0; border-radius: {r}px;
        padding: 5px 12px; margin: 3px 1px; }}
    QTabBar::tab:hover {{ background: {hover}; }}
    QTabBar::tab:selected {{ background: {pressed}; color: {t.text}; }}

    QMenu {{ background: {t.panel}; color: {t.text}; border: 1px solid {edge}; border-radius: {MENU_RADIUS}px;
        padding: 4px; menu-scrollable: 1; }}          /* a short screen scrolls a menu: never two columns */
    QMenu[glass="true"] {{ background: transparent; }}
    QMenu::item {{ padding: 4px 40px 4px 28px; border-radius: {r}px; background: transparent; }}
    QMenu::item:selected {{ background: {t.accent}; color: white; }}
    QMenu::item:disabled {{ color: {t.muted}; }}
    QMenu::icon {{ padding-left: 6px; }}
    QMenu::separator {{ height: 1px; background: {hair}; margin: 4px 8px; }}
    {_check_rules(t)}
    {_sync_box_rules(t)}
    QToolTip {{ background: {t.panel}; color: {t.text}; border: 1px solid {edge}; padding: 4px 6px; }}

    QPushButton {{ background: {t.raised}; color: {t.text}; border: 1px solid transparent; border-radius: {r}px;
        padding: 4px 10px; }}
    QPushButton:hover {{ background: {t.hover}; }}
    QPushButton:pressed {{ background: {t.checked}; }}
    QPushButton:focus {{ border-color: {t.ring}; }}
    QPushButton:disabled {{ color: {t.muted}; }}
    QPushButton#startButton[primary="true"], QPushButton:default {{ background: {t.accent}; color: white; }}
    QPushButton:default:disabled {{ background: {t.raised}; color: {t.muted}; }}
    QPushButton#startButton[primary="true"]:hover {{ background: {t.ring}; }}
    QPushButton#tabClose {{ background: transparent; border: 0; border-radius: 4px; padding: 0; }}
    QPushButton#tabClose:hover {{ background: {pressed}; }}

    QLineEdit, QPlainTextEdit, QTextEdit {{ background: {t.panel}; color: {t.text}; border: 1px solid {edge};
        border-radius: {r}px; padding: 3px 7px; selection-background-color: {t.accent}; selection-color: white; }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid {t.ring}; }}
    QComboBox {{ background: {t.panel}; color: {t.text}; border: 1px solid {edge}; border-radius: {r}px;
        padding: 2px 6px; min-height: 20px; selection-background-color: {t.accent}; selection-color: white; }}
    QComboBox:focus {{ border-color: {t.ring}; }}
    {_icon_rules(t.muted)}
    QComboBox QLineEdit {{ border: 0; padding: 0; background: transparent; }}
    QComboBox QAbstractItemView {{ background: {t.panel}; color: {t.text}; border: 1px solid {edge};
        selection-background-color: {t.accent}; selection-color: white; outline: 0; }}
    QDoubleSpinBox#propField {{ background: {t.panel}; color: {t.text}; border: 1px solid {edge};
        border-radius: {r}px; padding: 2px 6px; min-height: 20px; selection-background-color: {t.accent};
        selection-color: white; }}
    QDoubleSpinBox#propField:focus {{ border-color: {t.ring}; }}
    QToolButton#swatch {{ border: 1px solid {edge}; border-radius: 4px; padding: 0; }}

    QTableView, QTreeView, QListView {{ background: {t.panel}; color: {t.text}; border: 0;
        gridline-color: {hair}; selection-background-color: {t.accent}; selection-color: white; outline: 0; }}
    QTableView::item {{ border: 0; border-bottom: 1px solid {hair}; padding: 0 4px; }}
    QTableView::item:selected {{ background: {t.accent}; color: white; }}
    QTreeView::item {{ padding: 3px 2px; }}
    QHeaderView {{ background: {t.panel}; border: 0; }}
    QHeaderView::section {{ background: {t.panel}; color: {t.muted}; border: 0; border-bottom: 1px solid {hair};
        padding: 4px 6px; font-size: 11px; }}
    QTableCornerButton::section {{ background: {t.panel}; border: 0; }}

    QAbstractScrollArea::corner {{ background: transparent; border: 0; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
    QGraphicsView QScrollBar:vertical, QGraphicsView QScrollBar:horizontal {{ background: {backdrop}; }}
    QWidget#scrollCorner {{ background: {backdrop}; }}
    QScrollBar::handle {{ background: {handle}; border: 2px solid transparent; border-radius: 4px; }}
    QScrollBar::handle:vertical {{ min-height: 32px; }}
    QScrollBar::handle:horizontal {{ min-width: 32px; }}
    QScrollBar::handle:hover {{ background: {handle_hover}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    QProgressBar {{ background: {t.raised}; color: {t.text}; border: 0; border-radius: 4px; text-align: center;
        min-height: 14px; }}
    QProgressBar::chunk {{ background: {t.ring}; border-radius: 4px; }}
    QGroupBox {{ border: 1px solid {hair}; border-radius: {r}px; margin-top: 14px; padding-top: 8px; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}

    QFrame#fillBar {{ background: {t.chrome}; border: 1px solid {edge}; border-radius: 10px; }}
    QFrame#fillBar QLabel, QFrame#fillBar QCheckBox {{ background: transparent; color: {t.text}; }}
    QFrame#fillBar QCheckBox::indicator:unchecked {{ width: 12px; height: 12px; border: 1px solid {handle_hover};
        border-radius: 3px; background: {t.panel}; }}
    QFrame#fillBar QScrollArea, QFrame#fillBar QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QFrame#fillBar QPushButton:checked, QPushButton#fillApply:enabled {{ background: {t.accent}; color: white; }}

    QWidget#startPage, QFrame#startCard {{ background: transparent; border: 0; }}
    QLabel#startTitle {{ font-size: 28px; font-weight: 600; }}
    QLabel#startSub {{ color: {t.muted}; font-size: 14px; }}
    QLabel#startTips {{ color: {t.muted}; }}
    QListWidget#recentFiles {{ background: transparent; }}
    QListWidget#recentFiles::item {{ padding: 4px 2px; }}
    QPushButton#startButton {{ font-size: 13px; padding: 5px 16px; }}
    '''
