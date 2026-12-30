"""The QML itself: it loads, every panel can be shown, and nothing is printed."""
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, qInstallMessageHandler
from PySide6.QtQuick import QQuickItem

from openrevu.quick.app import create

from conftest import Hand, make_pdf, pump

QML = Path(__file__).resolve().parents[2] / "openrevu" / "quick" / "qml"


@pytest.fixture
def window(tmp_path):
    printed = []
    qInstallMessageHandler(lambda kind, context, text: printed.append(text))
    engine, backend, warnings = create()
    root = engine.rootObjects()[0]
    pump()
    yield root, backend, printed, warnings
    root.setProperty("closing", True)
    root.close()
    engine.deleteLater()
    pump()
    backend.shutdown()
    qInstallMessageHandler(None)


def complaints(printed, warnings):
    return warnings + [t for t in printed if ".qml" in t or "QML" in t]


def test_every_screen_without_warnings(window, tmp_path):
    root, backend, printed, warnings = window
    backend.openFile(make_pdf(tmp_path / "plan.pdf", pages=2, rotation=90))
    pump(lambda: not backend.view.busy and backend.view.sheets.rows[0]["thumb"])
    hand = Hand(backend)
    backend.setTool("area")
    for p in [(60, 100), (180, 100), (180, 200)]:
        hand.click(p)
    backend.pointerMoved(*hand.at((60, 200)))
    pump()
    backend.finish()
    backend.setTool("text")
    hand.drag((100, 300), (220, 340))
    pump()
    backend.commitText("hello")
    backend.setTool("select")
    hand.click((150, 120))
    pump()
    for name in ("markups", "search", "sidebar", "sidebar", "markups", "appearanceDark", "appearanceLight"):
        backend.run(name)
        pump()
    backend.scaleRequested.emit("")
    pump()
    backend.unsavedQuestion.emit("plan")
    backend.passwordNeeded.emit("x.pdf", True)
    backend.replaceQuestion.emit("changed")
    backend.message.emit("a message")
    pump()
    backend.run("delete")
    backend.run("undo")
    pump()
    assert not complaints(printed, warnings)


def _find(item, text):
    for child in item.childItems():
        if child.property("text") == text:
            return child
        found = _find(child, text)
        if found:
            return found
    return None


def test_title_is_shown_and_controls_have_names(window, tmp_path):
    root, backend, printed, warnings = window
    backend.openFile(make_pdf(tmp_path / "plan.pdf"))
    pump()
    title = _find(root.contentItem(), "plan")
    assert title is not None and title.width() > 10
    inspector = root.findChild(QObject, "inspector")
    assert inspector is not None and not inspector.property("visible")

    def buttons(item: QQuickItem):
        for child in item.childItems():
            if "Button" in child.metaObject().className() and child.isVisible():
                yield child
            yield from buttons(child)

    names = [b.property("label") or b.property("text") for b in buttons(root.contentItem())]
    # at this width nothing is folded away
    assert {"Pan", "Select", "Select Text", "Pen", "Highlight", "Rectangle", "Ellipse", "Line", "Arrow", "Cloud",
            "Polygon", "Text box", "Callout", "Note", "Length", "Area", "Perimeter", "Count", "Calibrate scale",
            "Snap to drawing", "Undo", "Redo", "More", "Search", "Markups list", "Share"} <= set(names)
    assert not complaints(printed, warnings)


def luminance(hex_colour):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    r, g, b = (int(hex_colour[-6:][i:i + 2], 16) for i in (0, 2, 4))
    return .2126 * channel(r) + .7152 * channel(g) + .0722 * channel(b)


def test_text_contrast_is_at_least_4_5():
    theme = (QML / "Theme.qml").read_text(encoding="utf-8")
    pair = dict((n, (light, dark)) for n, dark, light in re.findall(r'color (\w+): dark \? "(#\w+)" : "(#\w+)"', theme))
    fixed = dict(re.findall(r'color (\w+): "(#\w+)"', theme))

    def ratio(a, b):
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + .05) / (low + .05)

    for mode in (0, 1):
        for ink in ("ink", "soft", "accentText", "danger"):
            for ground in ("bg", "panelSolid", "strip"):
                assert ratio(pair[ink][mode], pair[ground][mode]) >= 4.5, (ink, ground, mode)
    assert ratio(fixed["accentInk"], fixed["accentFill"]) >= 4.5


def test_colours_live_only_in_the_theme():
    for path in QML.glob("*.qml"):
        if path.name != "Theme.qml":
            found = re.findall(r'"#[0-9a-fA-F]{3,8}"', path.read_text(encoding="utf-8"))
            assert not found, (path.name, found)
