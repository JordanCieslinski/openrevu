"""The progress window of a job in another process."""
import multiprocessing
import time
import types

import pytest

pytest.importorskip("PyQt5")
from PyQt5 import QtWidgets as W  # noqa: E402

from openrevu.background import run_job  # noqa: E402

from .test_gui import app  # noqa: E402,F401


class Quick:
    """A job that is done at once: starting a real process can take longer than the delay under test."""
    pid = None

    def __init__(self, target, args, daemon):
        self.start = lambda: target(*args)

    def is_alive(self):
        return False

    def join(self, timeout=None):
        pass

    close = join


def answer(sender, value):
    sender.send(("progress", (0, 1)))
    sender.send(("result", value))


def test_the_progress_window_stays_away_after_a_short_job(app, monkeypatch):
    monkeypatch.setattr(multiprocessing, "get_context",
                        lambda _kind: types.SimpleNamespace(Pipe=multiprocessing.Pipe, Process=Quick))
    parent = W.QWidget()
    parent.show()
    started = time.monotonic()
    assert run_job(parent, "Work", answer, 5) == 5
    assert time.monotonic() - started < 3
    end = time.monotonic() + 4.5                       # Qt shows a progress window by itself after 4 seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.02)
    assert W.QApplication.activeModalWidget() is None
    parent.close()
