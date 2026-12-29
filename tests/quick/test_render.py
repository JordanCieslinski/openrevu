import os
import signal
import subprocess
import sys
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path

import numpy as np
import pymupdf as fitz
import pytest

from openrevu.core import Document
from openrevu.quick import render, view as view_module
from openrevu.quick.compose import Layer
from openrevu.quick.worker import Renderer

from conftest import make_pdf, pump

ROOT = Path(__file__).resolve().parents[2]


def test_render_process_loads_no_qt():
    code = "import sys, openrevu.quick.worker; sys.exit(any(m.startswith(('PySide6', 'PyQt5')) for m in sys.modules))"
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode == 0


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_tiles_with_markups_match_document_render(tmp_path, rotation):
    path = make_pdf(tmp_path / "a.pdf", size=(600, 400))
    base = fitz.open(path)
    widget = fitz.Widget()
    widget.field_type, widget.field_name = fitz.PDF_WIDGET_TYPE_TEXT, "name"
    widget.rect, widget.field_value = fitz.Rect(300, 310, 420, 335), "filled field"
    base[0].add_widget(widget)
    base[0].set_cropbox(fitz.Rect(30, 20, 580, 390))
    base[0].set_rotation(rotation)
    base.save(str(tmp_path / "b.pdf"))
    base.close()
    d = Document(str(tmp_path / "b.pdf"))
    d.add_highlight(0, d.doc[0].search_for("Alpha beta")[0] * d.doc[0].rotation_matrix)
    d.add_rect(0, (100, 100, 250, 220), fill=(0, 1, 0), opacity=.4, width=3)
    d.add_area(0, [(150, 150), (300, 160), (240, 290)])
    d.add_text(0, (60, 250, 200, 280), "text box")

    renderer, layer, scale, tile = Renderer(), Layer(d), 2.0, 256
    renderer.open(1, bytes(d.doc.stream), None)     # as the app sends it: the file, without the new markups
    want = d.render(0, scale)
    reference = np.frombuffer(want.samples, np.uint8).reshape(want.height, want.width, 3).astype(int)
    stitched = np.zeros_like(reference)
    for top in range(0, want.height, tile):
        for left in range(0, want.width, tile):
            pix = renderer.render(0, scale, (left, top, left + tile, top + tile), 10 ** 8)
            assert (pix.x, pix.y) == (left, top)
            rgb = layer.compose(0, bytes(pix.samples), pix.width, pix.height, pix.x, pix.y, scale)
            stitched[top:top + pix.height, left:left + pix.width] = (
                np.frombuffer(rgb, np.uint8).reshape(pix.height, pix.width, 3))
    difference = np.abs(stitched - reference).max(axis=2)
    assert difference.max() <= 12 and (difference > 3).mean() < 0.002


def test_left_out_markups_are_not_drawn(tmp_path):
    d = Document(make_pdf(tmp_path / "a.pdf"))
    d.add_rect(0, (450, 320, 550, 380), color=(1, 0, 0), fill=(1, 0, 0))
    layer = Layer(d)
    white = bytes([255]) * (600 * 400 * 3)
    assert layer.compose(0, white, 600, 400, 0, 0, 1.0) != white
    layer.excluded = {0: frozenset(m.xref for m in d.markups())}
    assert layer.compose(0, white, 600, 400, 0, 0, 1.0) == white
    data, width, height, rect = layer.floating(0, {m.xref for m in d.markups()}, 1.0)
    assert len(data) == width * height * 4 and rect.contains(fitz.Rect(460, 330, 540, 370))


def _wait_drawn(view):
    pump(lambda: not view.busy)


def test_opening_another_file_while_drawing_shows_only_the_new_one(backend, tmp_path):
    red = fitz.open()
    red.new_page(width=600, height=400).draw_rect((0, 0, 600, 400), fill=(1, 0, 0), color=None)
    red.save(str(tmp_path / "red.pdf"))
    backend.openFile(str(tmp_path / "red.pdf"))
    backend.view.update_tiles()                        # requests for the red page are now in the pipe
    assert backend.view.service.in_flight()
    backend.openFile(make_pdf(tmp_path / "plain.pdf"))
    _wait_drawn(backend.view)
    assert backend.view.tiles.rows
    for row in backend.view.tiles.rows:
        image = backend.view.images[row["source"].rsplit("/", 1)[1]]
        colour = image.pixelColor(2, 2)
        assert (colour.green(), colour.blue()) != (0, 0)


def test_render_process_is_restarted_after_a_crash(opened):
    view = opened.view
    _wait_drawn(view)
    first = view.service.pid
    os.kill(first, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    view.set_zoom(view.zoom * 3)
    pump(lambda: view.service.pid != first and view.service.alive())
    _wait_drawn(view)
    assert not view._broken and any(row["level"] == 2 for row in view.tiles.rows)


def test_stale_requests_are_never_sent(opened):
    service = opened.view.service
    pump(lambda: not service.in_flight())
    service.request({("c", 0, 1.0, n, 0): (0, 1.0, None) for n in range(20)})
    assert len(service.in_flight()) == render.SLOTS and service.pending() == 20 - render.SLOTS
    service.cancel()
    assert service.pending() == 0


def test_memory_stays_bounded(backend, tmp_path, monkeypatch):
    monkeypatch.setattr(view_module, "RAW_BUDGET", 12 * 1024 * 1024)
    backend.openFile(make_pdf(tmp_path / "many.pdf", pages=8, size=(1200, 900)))
    view = backend.view
    view.set_zoom(3.0)
    for pno in range(8):
        view.go_to(pno)
        _wait_drawn(view)
        assert view._raw_bytes <= 12 * 1024 * 1024
        assert view.memory() < 250 * 1024 * 1024
    assert all(key[1] >= 6 for key in view._shown), "pictures of far pages are dropped"
    assert len(view.images) == len(view._shown) + sum(bool(r["thumb"]) for r in view.sheets.rows)


def test_shutdown_ends_the_process_and_frees_the_block(tmp_path):
    from openrevu.quick.backend import Backend
    b = Backend()
    b.openFile(make_pdf(tmp_path / "a.pdf"))
    b.view.update_tiles()
    process, name = b.view.service._process, b.view.service._shm.name
    b.shutdown()
    assert not process.is_alive()
    if os.name != "nt":
        with pytest.raises(FileNotFoundError):
            SharedMemory(name=name)


def test_render_process_ends_when_the_app_is_killed(tmp_path):
    script = tmp_path / "app.py"
    script.write_text("\n".join([
        "import sys, time",
        f"sys.path.insert(0, {str(ROOT)!r})",
        "if __name__ == '__main__':",
        "    from PySide6.QtCore import QCoreApplication",
        "    from openrevu.quick.render import RenderService",
        "    app = QCoreApplication([])",
        "    service = RenderService()",
        "    print(service.pid, flush=True)",
        "    time.sleep(60)"]))
    parent = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    child = int(parent.stdout.readline())
    pump()
    parent.kill()
    parent.wait(10)

    def gone():
        if os.name == "nt":
            listing = subprocess.run(["tasklist", "/FI", f"PID eq {child}", "/NH"], capture_output=True, text=True)
            return str(child) not in listing.stdout
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return True
        return False

    pump(gone, seconds=20)
