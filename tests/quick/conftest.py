"""Tests of the Qt Quick interface.

PySide6 and PyQt5 must never share a process. These tests are left out when PySide6 is missing, and, where both
bindings are installed, unless only tests/quick was asked for.
"""
import os
import sys
import time
from importlib.util import find_spec
from pathlib import Path

import pymupdf as fitz
import pytest

os.environ["OPENREVU_NO_SETTINGS"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if sys.platform == "win32":                                # without a screen Qt finds no fonts there by itself
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

HERE = Path(__file__).parent


def _usable(config) -> bool:
    if find_spec("PySide6") is None or "PyQt5" in sys.modules:
        return False
    if find_spec("PyQt5") is None:
        return True
    return all(HERE in (p := Path(a.split("::")[0]).resolve(), *p.parents) for a in config.args)


def pytest_ignore_collect(collection_path, config):
    if collection_path.suffix == ".py" and collection_path.name.startswith("test_") and not _usable(config):
        return True
    return None


# These two replace the PyQt5 fixtures of tests/conftest.py, by name.
@pytest.fixture(scope="session", autouse=True)
def qt_lifetime():
    if find_spec("PySide6") is None:
        yield None
        return
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_unexpected_dialogs():
    yield


def pump(until=None, seconds=15.0):
    """Run the event loop until `until()` is true (or for a moment without it)."""
    from PySide6.QtCore import QCoreApplication
    end = time.monotonic() + (seconds if until else 0.05)
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if until and until():
            return
        time.sleep(0.005)
    if until:
        raise AssertionError("timed out")


def make_pdf(path, rotation=0, crop=False, pages=1, text="Alpha beta", size=(600, 400)):
    doc = fitz.open()
    for n in range(pages):
        page = doc.new_page(width=size[0], height=size[1])
        page.insert_text((80, 90), f"{text} page {n + 1}", fontsize=14)
        page.draw_rect((60, 60, 420, 300), color=(0, 0, 0), fill=(.85, .9, .95))
        if crop:
            page.set_cropbox(fitz.Rect(30, 20, size[0] - 20, size[1] - 10))
        if rotation:
            page.set_rotation(rotation)
    doc.save(str(path))
    doc.close()
    return str(path)


class Hand:
    """Drives the backend with a pointer, in page coordinates."""

    def __init__(self, backend):
        self.b = backend

    def at(self, point, pno=0):
        return self.b.view.page_to_screen(pno, point)

    def click(self, point, pno=0, modifiers=0):
        x, y = self.at(point, pno)
        self.b.press(x, y, modifiers)
        self.b.release(x, y)

    def drag(self, start, end, pno=0, modifiers=0, via=()):
        self.b.press(*self.at(start, pno), modifiers)
        for p in (*via, end):
            self.b.pointerMoved(*self.at(p, pno))
        self.b.release(*self.at(end, pno))

    def markups(self, pno=0):
        return self.b.document.markups(page_no=pno)


@pytest.fixture
def backend():
    from openrevu.quick.backend import Backend
    b = Backend()
    b.run("snap")                       # off: points go where the test puts them (test_snap.py turns it on)
    b.view.set_viewport(1000, 800, 1.0)
    yield b
    b.shutdown()


@pytest.fixture
def opened(backend, tmp_path, request):
    options = getattr(request, "param", {})
    backend.openFile(make_pdf(tmp_path / "plan.pdf", **options))
    assert backend.document is not None
    backend.view.fit_page()
    return backend


CONTROL = None
LEFT, MIDDLE, NONE, RIGHT = 1, 4, 0, 2        # filled in below, when PySide6 is there
if find_spec("PySide6"):
    from PySide6.QtCore import Qt
    CONTROL = Qt.MetaModifier if sys.platform == "darwin" else Qt.ControlModifier   # the Control key itself
    LEFT, MIDDLE, NONE, RIGHT = Qt.LeftButton, Qt.MiddleButton, Qt.NoModifier, Qt.RightButton


class Window:
    def __init__(self, root, backend):
        from PySide6.QtCore import QPointF
        from PySide6.QtTest import QTest
        globals().update(QPointF=QPointF, QTest=QTest)
        self.root, self.backend, self.hand = root, backend, Hand(backend)

    def settle(self, turns=8):
        for _ in range(turns):
            pump()

    def point(self, page_point, pno=0):
        return QPointF(*self.backend.view.page_to_screen(pno, page_point)).toPoint()

    def drag(self, start, end, button=LEFT):
        QTest.mousePress(self.root, button, NONE, start)
        QTest.mouseMove(self.root, (start + end) / 2)
        QTest.mouseMove(self.root, end)
        QTest.mouseRelease(self.root, button, NONE, end)
        self.settle(2)

    def click(self, at, button=LEFT):
        QTest.mouseClick(self.root, button, NONE, at)
        self.settle(3)

    def key(self, key, modifiers=NONE):
        QTest.keyClick(self.root, key, modifiers)
        self.settle(3)

    def items(self, matches, item=None):
        for child in (item or self.root.contentItem()).childItems():
            if child.isVisible():
                if matches(child):
                    yield child
                yield from self.items(matches, child)

    def centre(self, item):
        return item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()

    def button(self, label):
        return next(self.items(lambda i: i.property("label") == label and "Button" in i.metaObject().className()))


@pytest.fixture
def window(tmp_path):
    """The real window with a two page document, and two more files at hand."""
    from PySide6.QtCore import qInstallMessageHandler

    from openrevu.quick.app import create

    printed = []
    qInstallMessageHandler(lambda kind, context, text: printed.append(text))
    engine, backend, warnings = create()
    backend.run("snap")
    root = engine.rootObjects()[0]
    root.setWidth(1200)
    root.setHeight(800)
    root.requestActivate()
    w = Window(root, backend)
    backend.openFile(make_pdf(tmp_path / "plan.pdf", pages=2))
    w.second = make_pdf(tmp_path / "other.pdf")
    w.third = make_pdf(tmp_path / "A third drawing with a long name.pdf")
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


PAGES = [{}, {"rotation": 90}, {"rotation": 180, "crop": True}, {"rotation": 270, "crop": True}, {"crop": True}]
