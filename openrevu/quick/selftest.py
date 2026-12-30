"""Check a build: open a file, wait for the render process, draw, save and reopen, in the real window.

Run by the packaged program as `--selftest [picture.png]`. QT_QPA_PLATFORM decides where the window appears.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import traceback

TIMEOUT = 120                      # seconds for the whole test, even if the event loop is stuck
WAIT = 45                          # seconds for one thing to happen
FILL = (40, 160, 100)              # colour of the test page, looked for in the picture of the window


def selftest(picture=None) -> int:
    """0 on success. Prints what failed otherwise."""
    os.environ["OPENREVU_NO_SETTINGS"] = "1"
    if sys.stdout:                 # None in a windowed program on Windows; print() copes with that
        sys.stdout.reconfigure(errors="replace")
    steps, held = [], {}

    def expire():
        print(f"self-test FAILED: no answer after {TIMEOUT} s, after {', '.join(steps) or 'nothing'}", flush=True)
        backend = held.get("backend")
        process = backend and backend.view.service._process
        if process:
            process.kill()
        os._exit(3)

    watchdog = threading.Timer(TIMEOUT, expire)
    watchdog.daemon = True
    watchdog.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["OPENREVU_RECOVERY_DIR"] = os.path.join(tmp, "rec")
            _run(tmp, picture, steps, held)
    except BaseException as e:  # noqa: BLE001 - report any failure: a windowed program must not show a dialog
        print(f"self-test FAILED after {', '.join(steps) or 'nothing'}: {type(e).__name__}: {e}")
        print(traceback.format_exc())
        return 1
    finally:
        watchdog.cancel()
    print("self-test passed: " + ", ".join(steps))
    return 0


def _run(tmp, picture, steps, held):
    import pymupdf as fitz
    from PySide6.QtCore import QCoreApplication, qInstallMessageHandler
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication

    from .app import create

    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("OpenRevu")
    app.setOrganizationName("OpenRevu")
    printed, errors, arrived = [], [], []
    hook = sys.excepthook
    sys.excepthook = lambda *exc: errors.append("".join(traceback.format_exception(*exc)))   # errors in slots

    def note(kind, context, text):
        printed.append(text)
        print(text)

    def pump(until=None, seconds=WAIT, what=""):
        end = time.monotonic() + (seconds if until else 0.2)
        while time.monotonic() < end:
            QCoreApplication.processEvents()
            if errors:
                raise RuntimeError(errors[0])
            if until and until():
                return
            backend = held.get("backend")
            if backend and backend.view.service._restarts > 3:
                raise RuntimeError("the render process keeps stopping")
            time.sleep(0.005)
        if until:
            raise RuntimeError("timed out waiting for " + what + "".join("\n  " + m for m in held["said"]))

    def page_arrives():
        pump(lambda: arrived and not backend.view.busy, what="a page picture from the render process")
        arrived.clear()

    qInstallMessageHandler(note)
    engine = backend = None
    try:
        engine, backend, warnings = create()
        root = engine.rootObjects()[0]
        held["backend"], held["said"] = backend, []
        backend.message.connect(held["said"].append)
        backend.replaceQuestion.connect(held["said"].append)
        backend.view.service.failed.connect(lambda key, why, retry: held["said"].append(why))
        backend.view.service.rendered.connect(lambda *a: arrived.append(a[0]))
        pump()
        if sys.platform == "darwin":
            assert root.property("menuBar") is not None, "the window has no menu bar"
        steps.append("window")

        path = os.path.join(tmp, "t.pdf")
        doc = fitz.open()
        page = doc.new_page(width=600, height=400)
        page.insert_text((80, 40), "OpenRevu self-test", fontsize=18)
        page.draw_rect((60, 60, 540, 340), color=(0, 0, 0), fill=tuple(c / 255 for c in FILL))
        doc.save(path)
        doc.close()
        backend.openFile(path)
        assert backend.document is not None, "the file did not open: " + "; ".join(held["said"])
        page_arrives()
        steps.append("page picture")

        backend.setTool("rectangle")
        start, end = backend.view.page_to_screen(0, (100, 120)), backend.view.page_to_screen(0, (220, 200))
        backend.press(*start, 0)
        backend.pointerMoved(*end)
        backend.release(*end)
        pump()
        assert len(backend.document.markups()) == 1, "the markup was not added"
        steps.append("markup")

        backend.setTool("length")                     # starts the second helper process, which reads the lines
        corner = backend.view.page_to_screen(0, (60, 60))
        near = corner[0] + 4, corner[1] + 3

        def snaps():
            backend.pointerMoved(*near)
            cue = backend.snapCue
            return cue and cue.get("x") is not None and all(
                abs(a - b) < 0.5 for a, b in zip((cue["x"], cue["y"]), backend.view.page_to_world(0, (60, 60))))
        pump(snaps, what="the corner of the drawing to be snapped to")
        backend.setTool("pan")
        steps.append("snapping")
        backend.save()
        assert not backend.modified, "not saved: " + "; ".join(held["said"])
        steps.append("save")
        arrived.clear()
        backend.setTool("select")
        backend.closeTab(backend.tabIndex)            # opening it again would only show the tab
        assert not backend.hasDocument, "the tab did not close"
        arrived.clear()
        backend.openFile(path)
        page_arrives()
        assert len(backend.document.markups()) == 1, "the markup is not in the saved file"
        steps.append("reopen")

        photo = os.path.join(tmp, "photo.png")
        image = QImage(640, 480, QImage.Format_RGB32)
        image.fill(QColor(*FILL))
        assert image.save(photo), "could not write a test picture"
        backend.openFile(photo)
        assert backend.tabRows.count == 2 and backend.modified, "the picture did not open: " + "; ".join(held["said"])
        page_arrives()
        converted = os.path.join(tmp, "photo.pdf")
        backend.saveAs(converted)
        assert os.path.getsize(converted) and not backend.modified, "the picture was not saved as a PDF"
        steps.append("picture as a PDF")
        backend.selectTab(0)
        pump(lambda: not backend.view.busy, what="the first tab to come back")
        assert len(backend.document.markups()) == 1, "the first tab lost its document"
        steps.append("tabs")

        if picture:
            shot = []

            def visible():
                image = root.grabWindow()
                if image.isNull():
                    return False
                shot[:] = [image]
                x, y = backend.view.page_to_screen(0, (400, 280))
                ratio = image.devicePixelRatio()
                seen = QColor(image.pixel(int(x * ratio), int(y * ratio)))
                return all(abs(a - b) <= 24 for a, b in zip((seen.red(), seen.green(), seen.blue()), FILL))

            end = time.monotonic() + 1.5                  # let panels slide in and thumbnails arrive
            pump(lambda: time.monotonic() > end)
            try:
                pump(visible, seconds=15, what="the page to show in the window")
            finally:
                if shot and not shot[0].save(picture):
                    raise RuntimeError("could not write " + picture)
            steps.append("picture")

        pump()
        complaints = warnings + [t for t in printed if ".qml" in t or "QML" in t]
        assert not complaints, "QML warnings:\n  " + "\n  ".join(complaints)
    finally:
        held.pop("backend", None)
        try:
            if engine:
                root = engine.rootObjects()[0]
                root.setProperty("closing", True)
                root.close()
                engine.deleteLater()
                QCoreApplication.processEvents()
        finally:
            if backend:
                backend.shutdown()              # always ends the render process
            qInstallMessageHandler(None)
            sys.excepthook = hook
