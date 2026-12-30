"""Parent side of the render process.

The queue stays here and at most `SLOTS` requests are ever in the pipe, so cancelling a stale request means
never sending it. Pictures come back through one shared memory block, which bounds what is in flight.
"""
from __future__ import annotations

import atexit
import multiprocessing
import queue
import threading
from collections import OrderedDict
from multiprocessing.shared_memory import SharedMemory

from PySide6.QtCore import QObject, Signal

from . import worker

SLOTS = 2
KEEP = 3                                              # documents the render process holds open
SLOT_SIZE = 16 * 1024 * 1024                          # a 2048 x 2560 RGB picture


class RenderService(QObject):
    rendered = Signal(object, object, int, int, int, int)      # key, bytes, width, height, x, y
    failed = Signal(object, str, bool)         # key, why, whether asking again may work
    idle = Signal()                            # a slot came free without a picture
    found = Signal(int, list)
    searched = Signal(int)
    text = Signal(int, list)                   # page, its lines of text
    snapped = Signal(object, int, int, object)         # document key, page, rotation, its lines packed
    _message = Signal(int, object)

    def __init__(self, parent=None, slot_size=SLOT_SIZE):
        super().__init__(parent)
        self._message.connect(self._receive)
        self._slot = slot_size
        self._shm = SharedMemory(create=True, size=SLOTS * slot_size)
        self._process, self._out = None, None
        self._epoch = 0
        self._gen = 0
        self._source = None              # (key, how to get its bytes, password, page rotations) of the current one
        self._held: OrderedDict = OrderedDict()      # keys open in the render process, oldest first
        self._jobs: dict = {}            # key -> (pno, scale, clip), in the order to be sent
        self._texts: set = set()         # pages whose text has been asked for
        self._snaps: set = set()         # (page, rotation) whose lines have been asked for
        self._flying: dict = {}          # ident -> (key, slot, generation of the document)
        self._ident = 0
        self._restarts = 0
        self._closed = False
        self._start()
        atexit.register(self.shutdown)

    # --- process ---
    def _start(self):
        context = multiprocessing.get_context("spawn")
        requests_in, requests_out = context.Pipe(duplex=False)
        replies_in, replies_out = context.Pipe(duplex=False)
        self._process = context.Process(target=worker.run, daemon=True, name="openrevu-render",
                                        args=(requests_in, replies_out, self._shm.name, self._slot))
        self._process.start()
        requests_in.close()
        replies_out.close()
        self._epoch += 1
        self._flying.clear()
        # A thread does the sending: a large document must not hold up the interface while the child is busy.
        self._out = queue.SimpleQueue()
        threading.Thread(target=self._send_loop, args=(requests_out, self._out), daemon=True).start()
        threading.Thread(target=self._receive_loop, args=(replies_in, self._epoch), daemon=True).start()

    @staticmethod
    def _send_loop(pipe, box):
        while True:
            msg = box.get()
            try:
                pipe.send(msg)
            except (OSError, ValueError):
                return
            if msg[0] == "quit":
                return

    def _receive_loop(self, pipe, epoch):
        while True:
            try:
                msg = pipe.recv()
            except (EOFError, OSError):
                msg = ("gone",)
            try:
                self._message.emit(epoch, msg)
            except RuntimeError:                      # the service is being torn down
                return
            if msg[0] == "gone":
                return

    @property
    def pid(self):
        return self._process.pid if self._process else None

    def alive(self) -> bool:
        return bool(self._process and self._process.is_alive())

    # --- requests ---
    def open(self, key, data, password=None, rotations=()):
        """Draw document `key` from now on. `data()` returns its bytes and is only called when the render process
        does not hold it already, so they may be older than `rotations`, which says how its pages are turned now.
        Everything asked for before is dropped."""
        self._gen += 1
        self._source = (key, data, password, list(rotations))
        self._jobs.clear()
        self._texts.clear()
        self._snaps.clear()
        self._send_open()

    def _send_open(self):
        key, data, password, rotations = self._source
        held = key in self._held
        self._held[key] = True
        self._held.move_to_end(key)
        while len(self._held) > KEEP:
            self._out.put(("drop", self._held.popitem(last=False)[0]))
        self._out.put(("open", self._gen, None if held else data(), password, key, rotations))

    def forget(self, key):
        """The document is closed: free the render process's copy."""
        if self._source and self._source[0] == key:
            self._source = None
            self._gen += 1
            self._jobs.clear()
            self._texts.clear()
            self._snaps.clear()
        if self._held.pop(key, None):
            self._out.put(("drop", key))

    def request(self, jobs: dict):
        """Replace the queue with `jobs` (key -> (page, scale, clip)), most wanted first."""
        flying = set(self.in_flight())
        self._jobs = {k: v for k, v in jobs.items() if k not in flying}
        self._pump()

    def in_flight(self):
        return [key for key, _, gen in self._flying.values() if gen == self._gen]

    def pending(self) -> int:
        return len(self._jobs)

    @property
    def shared_bytes(self) -> int:
        return SLOTS * self._slot

    def cancel(self):
        self._jobs.clear()

    def want_text(self, pno: int):
        """Ask for the text of a page; it arrives through `text`."""
        if pno not in self._texts:
            self._texts.add(pno)
            self._out.put(("text", self._gen, pno))

    @property
    def key(self):
        """The document shown to the process, or None."""
        return self._source and self._source[0]

    def want_snap(self, pno: int, rotation: int):
        """Ask for the lines of a page; they arrive through `snapped`."""
        if (pno, rotation) not in self._snaps:
            self._snaps.add((pno, rotation))
            self._out.put(("snap", self._gen, pno, rotation))

    def search(self, ident: int, query: str):
        self._out.put(("search", ident, self._gen, query))

    def _pump(self):
        used = {slot for _, slot, _ in self._flying.values()}
        for slot in range(SLOTS):
            if slot in used or not self._jobs or self._closed:
                continue
            key = next(iter(self._jobs))
            pno, scale, clip = self._jobs.pop(key)
            self._ident += 1
            self._flying[self._ident] = (key, slot, self._gen)
            self._out.put(("render", self._ident, self._gen, slot, pno, scale, clip))

    def _receive(self, epoch, msg):
        if self._closed or epoch != self._epoch:
            return
        kind = msg[0]
        if kind == "gone":
            self._restart()
        elif kind in ("done", "error"):
            sent = self._flying.pop(msg[1], None)
            if sent is None:
                return
            key, slot, gen = sent
            if gen != self._gen:                  # asked of the previous document: only the slot matters
                self._pump()
                self.idle.emit()
            elif kind == "done":
                width, height, x, y = msg[2:]
                start = slot * self._slot
                data = bytes(self._shm.buf[start:start + width * height * 3])
                self._pump()
                self.rendered.emit(key, data, width, height, x, y)
            else:
                self._pump()
                self.failed.emit(key, msg[2], False)
        elif kind == "text":
            gen, pno, lines = msg[1:]
            if gen == self._gen:
                self._texts.discard(pno)
                self.text.emit(pno, lines)
        elif kind == "snap":
            gen, pno, rotation, data = msg[1:]
            if gen == self._gen:
                self._snaps.discard((pno, rotation))
                self.snapped.emit(self.key, pno, rotation, data)
        elif kind == "found":
            self.found.emit(msg[1], msg[2])
        elif kind == "searched":
            self.searched.emit(msg[1])

    def _restart(self):
        self._restarts += 1
        lost = self.in_flight()
        self._flying.clear()
        if self._restarts > 3:
            return
        self._start()
        self._held.clear()
        if self._source:
            self._send_open()
            for pno in self._texts:
                self._out.put(("text", self._gen, pno))
            for pno, rotation in self._snaps:
                self._out.put(("snap", self._gen, pno, rotation))
        for key in lost:
            self.failed.emit(key, "the render process stopped", True)

    def shutdown(self, wait=1.5):
        if self._closed:
            return
        self._closed = True
        self._jobs.clear()
        atexit.unregister(self.shutdown)
        if self._process:
            self._out.put(("quit",))
            self._process.join(wait)
            if self._process.is_alive():
                self._process.kill()
                self._process.join(1.5)
        try:
            self._shm.close()
            self._shm.unlink()
        except (OSError, BufferError):
            pass
