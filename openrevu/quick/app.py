"""Start the Qt Quick interface."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, qInstallMessageHandler
from PySide6.QtGui import QFont, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle

from openrevu import __version__

from . import mactitle
from .backend import Backend
from .view import Pictures

QML = Path(__file__).parent / "qml"


class _FileOpener(QObject):
    """macOS hands files opened from Finder to the application as events."""

    def __init__(self):
        super().__init__()
        self.backend = None                              # until the window is there to ask for passwords
        self.files: list = []

    def eventFilter(self, watched, event):
        if event.type() == QEvent.FileOpen:
            if not self.files:
                QTimer.singleShot(0, self.flush)         # several files arrive one by one: open them together
            self.files.append(event.file())
            return True
        return False

    def ready(self, backend):
        self.backend = backend
        self.flush()

    def flush(self):
        if self.backend is None:
            return
        files, self.files = self.files, []
        self.backend.openFiles(files)


def ui_font() -> QFont:
    font = QFont()
    if sys.platform == "win32":
        from PySide6.QtGui import QFontDatabase
        families = set(QFontDatabase.families())
        for family in ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI"):
            if family in families:
                font.setFamily(family)
                break
    font.setPixelSize(13)
    return font


def create(backend=None):
    """(engine, backend, warnings) with the window loaded. A QApplication must exist."""
    warnings: list = []
    if QQuickStyle.name() != "Basic":              # it cannot be set again once controls are loaded
        QQuickStyle.setStyle("Basic")
    QGuiApplication.setFont(ui_font())
    backend = backend or Backend()

    def follow_appearance():
        # the window buttons are drawn by the system: tell it which appearance they sit on
        schemes = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark, "system": Qt.ColorScheme.Unknown}
        hints = QGuiApplication.styleHints()
        hints.setColorScheme(schemes[backend.appearance])

    backend.appearanceChanged.connect(follow_appearance)
    follow_appearance()                                # the one remembered from last time
    engine = QQmlApplicationEngine()
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    engine.addImageProvider("page", Pictures(backend.view.images))
    engine.addImageProvider("stamp", Pictures(backend.stamps.images))
    engine.rootContext().setContextProperty("backend", backend)
    engine.addImportPath(str(QML))
    engine.load(QUrl.fromLocalFile(str(QML / "Main.qml")))
    if not engine.rootObjects():
        backend.shutdown()
        raise RuntimeError("the interface could not be loaded:\n" + "\n".join(warnings))
    mactitle.hide(engine.rootObjects()[0])             # the tabs are where it would be drawn
    return engine, backend, warnings


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    app = QApplication.instance() or QApplication(argv)       # with widgets, for the print dialog
    app.setApplicationName("OpenRevu")               # as the classic app: the settings are kept under it
    app.setOrganizationName("OpenRevu")
    icon = QML.parent / "icon.png"
    if icon.exists() and sys.platform != "darwin":        # there the app itself carries it
        app.setWindowIcon(QIcon(str(icon)))
    qInstallMessageHandler(lambda kind, context, text: print(text, file=sys.stderr))
    opener = _FileOpener()                               # before loading: Finder does not wait
    app.installEventFilter(opener)
    engine, backend, _ = create()
    opener.ready(backend)
    backend.claude.restore()                             # on again if it was left on
    files = [a for a in app.arguments()[1:] if not a.startswith("-") and os.path.isfile(a)]
    backend.openFiles([os.path.abspath(f) for f in files])
    QTimer.singleShot(600, backend.offerTour)            # after the files that Finder hands over
    backend.updates.start()
    if "--updated" in argv:
        backend.message.emit(f"Updated to version {__version__}")
    elif "--update-failed" in argv:
        backend.message.emit("The update could not be installed. This is still version " + __version__)
    try:
        return app.exec()
    finally:
        del engine
        backend.shutdown()
        backend.updates.finish()                         # last: the new version may be put in place now
