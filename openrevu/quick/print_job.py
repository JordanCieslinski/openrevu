"""Printing without holding the window: a helper process renders, this one paints each band onto the printer."""
from __future__ import annotations

import multiprocessing
import threading

from PySide6.QtCore import QObject, QTimer, Signal

from openrevu import printing

from . import print_worker

BAND_BYTES = 8 * 1024 * 1024        # small, so that painting one never holds the window for long


class PrintRun(QObject):
    progressed = Signal(int, int, int, int)         # bands done, of how many; sheet being painted, of how many
    ended = Signal(str, str)                        # "done", "cancelled" or "failed", and what to say about it

    def __init__(self, printer, document, password, pages, scale, content, parent=None):
        super().__init__(parent)
        self.printer = printer                      # it must live as long as the job
        self.job = printing.Printout(printer, document, pages, scale=scale, content=content, band_bytes=BAND_BYTES)
        self.notes = printing.scale_notes(document, self.job.sheets)
        data = document._dump()                     # what is on screen now, whatever is done to it next
        self.job.start()
        self._done = 0
        context = multiprocessing.get_context("spawn")
        self._pipe, theirs = context.Pipe()
        self._process = context.Process(target=print_worker.run, args=(theirs,), daemon=True, name="openrevu-print")
        self._process.start()
        theirs.close()
        bands = [(page, zoom, tuple(band)) for _, page, zoom, band in self.job.bands]
        # a large document takes a while to hand over
        threading.Thread(target=self._send, args=((data, password, content, bands),), daemon=True).start()
        self._timer = QTimer(self, interval=5)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def _send(self, work):
        try:
            self._pipe.send(work)
        except (OSError, ValueError):
            pass                                    # cancelled meanwhile

    def _poll(self):
        """Paint one band if one has arrived."""
        try:
            if not self._pipe.poll():
                if not self._process.is_alive() and not self._pipe.poll():
                    raise RuntimeError("the print helper stopped")
                return
            message = self._pipe.recv()
            if message[0] == "error":
                raise RuntimeError(message[1])
            if message[0] == "done":
                self.job.finish()
                self._close("done", "")
                return
            width, height, stride, x, y, samples = message[1:]
            self.job.draw(self._done, samples, width, height, stride, x, y)
            self._done += 1
            self._pipe.send("next")
            sheet = self.job.bands[self._done - 1][0] + 1
            self.progressed.emit(self._done, len(self.job.bands), sheet, len(self.job.sheets))
        except Exception as error:
            if self.job.painter.isActive():
                self.job.abort()
            self._close("failed", str(error) or "the print helper stopped")

    def cancel(self):
        if self._timer.isActive():
            self.job.abort()
            self._close("cancelled", "")

    def _close(self, how, why):
        self._timer.stop()
        if how != "done":
            self._process.kill()
        self._process.join(2)
        self._pipe.close()
        self.ended.emit(how, why)
