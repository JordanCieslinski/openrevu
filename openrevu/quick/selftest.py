"""Check a build: open a file, wait for the render process, draw, save and reopen, in the real window.

Run by the packaged program as `--selftest [picture.png]`. QT_QPA_PLATFORM decides where the window appears.
A windowed program on Windows has no console, so what is printed also goes to the file that OPENREVU_SELFTEST_REPORT names.
"""
from __future__ import annotations

import builtins
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback

TIMEOUT = 120                      # seconds for the whole test, even if the event loop is stuck
WAIT = 45                          # seconds for one thing to happen
FILL = (40, 160, 100)              # colour of the test page, looked for in the picture of the window


def print(*words, flush=True):                                              # noqa: A001 - every message of this module
    text = " ".join(map(str, words))
    if sys.stdout:
        builtins.print(text, flush=flush)
    report = os.environ.get("OPENREVU_SELFTEST_REPORT")
    if report:
        with open(report, "a", encoding="utf-8") as f:
            f.write(text + "\n")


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


def _claude(tmp, backend, root, pump):
    """One request through the listener, and in a packaged app through the OpenRevuMCP program beside it."""
    from PySide6.QtCore import QObject

    from openrevu import mcp_server

    before = os.environ.get("OPENREVU_MCP_DIR")
    os.environ["OPENREVU_MCP_DIR"] = os.path.join(tmp, "mcp")          # never the person's own connection file
    try:
        backend.run("claude")
        assert backend.claude.on, "the connection did not turn on"
        reply: list = []

        def ask():
            try:
                reply.append(mcp_server.call_app("status", {}, timeout=20))
            except Exception as error:  # noqa: BLE001
                reply.append(error)
        # the sheet that opened counts as a dialog, which status reports and answers all the same
        threading.Thread(target=ask, daemon=True).start()
        pump(lambda: reply, seconds=30, what="an answer from the app")
        assert isinstance(reply[0], dict) and reply[0]["connected"], f"status failed: {reply[0]}"
        if getattr(sys, "frozen", False):
            _server_program(mcp_server.mcp_command(), pump)
        root.findChild(QObject, "claudeSheet").setProperty("visible", False)
        backend.run("claude")
        assert not os.path.exists(mcp_server.connection_file()), "the connection file was left behind"
    finally:
        if before is None:
            del os.environ["OPENREVU_MCP_DIR"]
        else:
            os.environ["OPENREVU_MCP_DIR"] = before


def _server_program(command, pump):
    """Ask for the status through the program Claude would start."""
    messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "selftest", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "status", "arguments": {}}}]
    server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    replies: list = []
    try:
        def talk():
            for message in messages:
                server.stdin.write(json.dumps(message).encode() + b"\n")
            server.stdin.flush()
            for line in server.stdout:
                replies.append(json.loads(line))
        threading.Thread(target=talk, daemon=True).start()
        pump(lambda: any(r.get("id") == 2 for r in replies), seconds=40, what="an answer from OpenRevuMCP")
        answer = next(r for r in replies if r.get("id") == 2)
        assert '"connected"' in json.dumps(answer).replace("\\", ""), f"OpenRevuMCP said: {answer}"
    finally:
        server.kill()
        server.wait()


def _run(tmp, picture, steps, held):
    import pymupdf as fitz
    from PySide6.QtCore import QCoreApplication, QObject, qInstallMessageHandler
    from PySide6.QtGui import QColor, QGuiApplication, QImage
    from PySide6.QtWidgets import QApplication

    from . import mactitle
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
            if QGuiApplication.platformName() == "cocoa":
                assert mactitle.hidden(root), "the title is drawn over the tabs"
        steps.append("window")

        from PySide6.QtNetwork import QSslSocket
        assert QSslSocket.supportsSsl(), "secure connections did not load: updates could not be found"
        backend.run("settings")
        sheet = root.findChild(QObject, "settingsSheet")
        pump(lambda: sheet.property("opened"), what="the settings")
        sheet.setProperty("visible", False)
        pump(lambda: not sheet.property("opened"), what="the settings to close")
        steps.append(f"version {backend.updates.version}")

        backend.openSample()
        assert backend.hasDocument, "the sample plan did not open: " + "; ".join(held["said"])
        page_arrives()
        backend.closeTab(0)
        pump()
        arrived.clear()
        steps.append("sample plan")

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

        def seen():
            image = root.grabWindow()
            if image.isNull():
                return None
            x, y = backend.view.page_to_screen(0, (400, 280))
            ratio = image.devicePixelRatio()
            colour = QColor(image.pixel(int(x * ratio), int(y * ratio)))
            return colour.red(), colour.green(), colour.blue()

        def shows(wanted):
            def yes():
                colour = seen()
                return bool(colour) and wanted(colour)
            return yes

        def redraw():                                  # what a change to the pages is followed by
            backend._renew_pages()
            backend._after_edit(None)

        def green(colour):
            return all(abs(a - b) <= 24 for a, b in zip(colour, FILL))

        backend.document.grayscale()
        redraw()
        pump(shows(lambda c: max(c) - min(c) <= 6 and max(c) < 220), seconds=20, what="the page to turn gray")
        backend.run("undo")
        pump(shows(green), seconds=20, what="the colour to come back")
        steps.append("grayscale")

        backend.settings.set("stampFolder", os.path.join(tmp, "stamps"))      # nothing is kept: see above
        backend.stamps.refresh()                        # previews are drawn by a process of their own
        pump(lambda: not backend.stamps.busy, seconds=30, what="the stamp previews")
        assert all(r["source"] for r in backend.stamps.rows.rows if r["name"]), "a built-in stamp has no picture"
        steps.append("stamp previews")

        _claude(tmp, backend, root, pump)
        steps.append("Claude connection")

        from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
        assert QPrinter().pageLayout().isValid(), "print support did not load"
        QPrinterInfo.availablePrinterNames()
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(os.path.join(tmp, "printed.pdf"))
        backend.page_tools.start_print(printer, [0])         # a helper process renders it
        pump(lambda: not backend.page_tools.printing, seconds=60, what="a page to be printed")
        with fitz.open(os.path.join(tmp, "printed.pdf")) as paper:
            assert len(paper) == 1 and min(paper[0].get_pixmap().samples) < 220, "the printed page is empty"
        steps.append("print")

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
