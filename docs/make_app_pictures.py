"""Takes the README's pictures of the app, without showing a window: python docs/make_app_pictures.py

Needs PySide6 and no PyQt5 (the environment that packaging/build-quick-mac.sh makes). The drawing is the sample plan."""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM="offscreen", OPENREVU_NO_SETTINGS="1", QT_SCALE_FACTOR="1.5",
                  OPENREVU_MCP_DIR=tempfile.mkdtemp(), OPENREVU_RECOVERY_DIR=tempfile.mkdtemp())
from PySide6.QtCore import QCoreApplication, QObject  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from openrevu import mcp_server  # noqa: E402
from openrevu.mcp_tools import Tools  # noqa: E402
from openrevu.quick.app import create  # noqa: E402
from openrevu.quick.claude import QuickHost  # noqa: E402

OUT = ROOT / "docs" / "app"
mcp_server.mcp_command = lambda: ["/Applications/OpenRevu.app/Contents/MacOS/OpenRevuMCP"]      # not this computer's
ROOMS = [("Carpet tile", 72, 360, "#2f9e62"), ("Carpet tile", 360, 612, "#2f9e62"), ("Carpet tile", 612, 1008, "#2f9e62")]
TOP, MIDDLE, BOTTOM = 162, 396, 576


def main():
    app = QApplication([])
    app.setApplicationName("OpenRevu")
    engine, backend, _ = create()
    window = engine.rootObjects()[0]
    window.setWidth(1440)
    window.setHeight(900)
    window.setProperty("macLayout", False)

    def settle(seconds=1.5):
        end = time.monotonic() + seconds
        while time.monotonic() < end or backend.view.busy:
            QCoreApplication.processEvents()
            time.sleep(.005)

    def picture(name):
        settle()
        image = window.grabWindow()
        bar = round(40 * image.width() / window.width())         # the menu bar, which a Mac shows at the top of the screen
        assert image.copy(0, bar, image.width(), image.height() - bar).save(str(OUT / name)), name
        print(name)

    def box(x0, x1, y0, y1):
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

    backend.appearance = "light"
    backend.openSample()
    settle()
    tools = Tools(backend, QuickHost(backend))
    tools.author = "Estimator"
    tools.op_measure_area(1, [{"points": box(x0, x1, TOP, MIDDLE), "subject": name, "color": color}
                              for name, x0, x1, color in ROOMS])
    tools.op_measure_length(1, [{"points": [[72, MIDDLE], [275, MIDDLE]], "subject": "Base trim", "color": "#0a6cff"},
                                {"points": [[612, MIDDLE], [923, MIDDLE]], "subject": "Base trim", "color": "#0a6cff"}])
    tools.op_place_counts(1, [[302, MIDDLE], [554, MIDDLE], [950, MIDDLE]], "Door", color="#8e44c9")
    tools.op_add_markup(1, [{"type": "cloud", "rect": [690, 420, 950, 560], "subject": "Revision", "color": "#e5392f"},
                            {"type": "callout", "rect": [470, 490, 640, 540], "tip": [690, 500],
                             "text": "Confirm the table size before ordering.", "color": "#e5392f"}])
    backend.view.fit_page()
    window.setProperty("listShown", True)
    settle()
    backend.view.fit_page()
    picture("main-window.png")
    backend.appearance = "dark"
    picture("dark-theme.png")
    backend.appearance = "light"
    window.setProperty("listShown", False)
    settle()
    backend.view.fit_width()
    first = next(m for m in backend.document.markups(page_no=0) if m.subject == "Carpet tile")
    backend._selection = [(0, first.xref)]
    backend._update_selection()
    picture("measure.png")
    backend._selection = []
    backend._update_selection()
    backend.view.fit_page()
    backend.run("claude")
    picture("ai-connection.png")
    window.findChild(QObject, "claudeSheet").setProperty("visible", False)
    backend.run("claude")
    backend.updates.found = {"number": (1, 0, 12), "version": "1.0.12", "notes": ""}
    backend.updates.changed.emit()
    picture("update.png")
    window.setProperty("closing", True)
    window.close()
    backend.shutdown()


if __name__ == "__main__":
    main()
    os._exit(0)
