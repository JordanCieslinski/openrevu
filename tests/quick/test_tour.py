"""The walkthrough for a new user."""
import pytest
from PySide6.QtCore import QMetaObject, QObject
from PySide6.QtGui import QGuiApplication

from conftest import make_pdf, pump


@pytest.fixture
def app():
    from openrevu.quick.app import create
    engine, backend, warnings = create()
    root = backend.root = engine.rootObjects()[0]
    root.setWidth(1300)
    root.setHeight(800)
    pump()
    yield backend
    assert not warnings
    root.setProperty("visible", False)                    # a window outlives its test: its tour must not stay open
    backend.shutdown()
    engine.deleteLater()
    pump()


def named(app, name):
    return app.root.findChild(QObject, name)


def start(app):
    app.offerTour()
    pump(lambda: named(app, "tour").property("opened"))


def press(app, name):
    QMetaObject.invokeMethod(named(app, name), "clicked")
    pump()


def box(item):
    p = item.mapToItem(None, 0, 0) if hasattr(item, "mapToItem") else None
    return p.x(), p.y(), p.x() + item.width(), p.y() + item.height()


def test_someone_new_gets_it_once(app):
    start(app)
    assert not app.hasDocument and named(app, "tourTitle").property("text") == "Welcome to OpenRevu"
    titles = []
    while named(app, "tour").property("visible"):
        titles.append(named(app, "tourTitle").property("text"))
        press(app, "tourNext")
        pump(lambda: named(app, "tour").property("opened") or not named(app, "tour").property("visible"))
        assert len(titles) < 20
    assert titles[1] == "Pages" and titles[-1] == "You're ready" and len(titles) == 9
    assert app.title == "Sample plan" and not app.modified and app.pageCount == 3
    assert app.settings.get("tourSeen") is True
    app.offerTour()
    pump()
    assert not named(app, "tour").property("visible")
    app.run("tour")                                    # from the menu it always shows
    pump(lambda: named(app, "tour").property("opened"))
    press(app, "tourSkip")


def test_the_sample_is_to_scale_and_saves_elsewhere(app, tmp_path):
    from openrevu.core import Scale
    app.openSample()
    assert app.document.default_scale == Scale.from_ratio(.25, 1, "ft") and not app.document.path
    asked = []
    app.uiRequest.connect(asked.append)
    app.document.modified = True
    app.save()
    assert asked == ["saveAs"] and app.savePath.endswith("Sample plan.pdf")
    app.saveAs(str(tmp_path / "mine.pdf"))
    assert (tmp_path / "mine.pdf").exists() and not app.modified
    for dialog in app.root.findChildren(QObject):          # left open, it would block the tests that follow
        if dialog.inherits("QQuickAbstractDialog") and dialog.property("visible"):
            QMetaObject.invokeMethod(dialog, "close")
    pump(lambda: QGuiApplication.modalWindow() is None)


def test_someone_who_has_used_it_is_left_alone(app):
    app._used_before = True
    app.offerTour()
    pump()
    assert not named(app, "tour").property("visible")


def test_it_uses_the_open_drawing_and_waits_for_questions(app, tmp_path):
    app.openFile(make_pdf(tmp_path / "mine.pdf"))
    app.newDocument(0, False, 1)
    app.document.modified = True
    app.closeTab(app.tabIndex)
    pump(lambda: named(app, "unsavedSheet").property("opened"))
    app.offerTour()
    pump()
    assert not named(app, "tour").property("visible")
    named(app, "unsavedSheet").setProperty("visible", False)
    app.answerUnsaved("discard")
    pump(lambda: named(app, "tour").property("opened"))
    press(app, "tourNext")
    assert app.title == "mine" and app.tabRows.count == 1


@pytest.mark.parametrize("size", [(800, 560), (1000, 700), (1920, 1080)])
def test_every_step_points_at_its_part(app, size):
    app.root.setWidth(size[0])
    app.root.setHeight(size[1])
    start(app)
    press(app, "tourNext")
    pump(lambda: not app.view.busy)
    for _ in range(40):
        pump()                                         # the sidebar slides in
        if box(named(app, "tourGap"))[0] >= 0 and box(named(app, "tourGap"))[2] > 240:
            break
    pointed = 0
    for step in range(1, 8):
        gap, card = named(app, "tourGap"), box(named(app, "tourCard"))
        assert named(app, "tour").property("step") == step
        assert card[0] >= 0 and card[1] >= 0 and card[2] <= size[0] and card[3] <= size[1], (step, card)
        if gap.property("visible"):
            pointed += 1
            g = box(gap)
            assert g[2] - g[0] > 30 and g[3] - g[1] > 30, (step, g)
            assert card[0] >= g[2] or card[2] <= g[0] or card[1] >= g[3] or card[3] <= g[1], (step, g, card)
        press(app, "tourNext")
    assert pointed >= 6
    press(app, "tourBack")
    assert named(app, "tour").property("step") == 7
    press(app, "tourSkip")
