"""Finds newer versions among the releases on GitHub and installs one when asked to. backend.updates in QML.

The releases are public, so no key is needed and nothing about the person is sent."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from PySide6.QtCore import Property, QLockFile, QObject, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from openrevu import __version__

from . import installer
from .product import FILE, NAME, ORIGINAL, REPOSITORY, SOURCE, TAG

CHECK_SECONDS = 30 * 60
RETRY_SECONDS = 10 * 60             # after a check that failed
LATER_SECONDS = 24 * 60 * 60        # "Later" hides the banner for a day: the app can stay open for weeks
API = "https://api.github.com"
clock = time.monotonic               # a test sets it forward
_stand_in = os.environ.get("OPENREVU_UPDATE_API", "")
LOCAL = _stand_in.startswith("http://127.0.0.1:")          # a stand-in for GitHub, only ever on this computer
if LOCAL:
    API = _stand_in


def number(version: str) -> tuple:
    return tuple(int(part) for part in version.split("."))


def newest(releases: list, than: str, file: str = FILE) -> dict | None:
    """The newest release above `than` that has this computer's file. The other system's may still be building."""
    best = None
    for release in releases:
        tag = TAG.fullmatch(release.get("tag_name") or "")
        if not tag or release.get("draft") or release.get("prerelease"):
            continue
        found = tuple(int(part) for part in tag.groups())
        asset = next((a for a in release.get("assets", []) if a.get("name") == file and a.get("state") == "uploaded"), None)
        if asset and found > number(than) and (best is None or found > best["number"]):
            notes = (release.get("body") or "").strip().splitlines()
            best = {"number": found, "version": ".".join(map(str, found)), "notes": notes[0] if notes else "",
                    "url": asset["browser_download_url"], "size": asset.get("size", 0),
                    "digest": asset.get("digest") or ""}
    return best


class Running:
    """Which copies of the app are open: each holds a lock file. Another one may have unsaved work."""

    def __init__(self, folder: Path | None = None):
        self.folder = folder or Path(QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation)) / "running"
        self.lock = None

    def enter(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(self.folder / f"{os.getpid()}.lock"))
        self.lock.setStaleLockTime(0)                     # stale only when its process has ended
        self.lock.tryLock(0)

    def others(self) -> bool:
        mine = f"{os.getpid()}.lock"
        for file in self.folder.glob("*.lock"):
            if file.name == mine:
                continue
            lock = QLockFile(str(file))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                return True
            lock.unlock()                                 # left behind by a crash
        return False

    def leave(self):
        if self.lock:
            self.lock.unlock()


class _Unpack(QThread):
    """Unpacking takes seconds: the window must stay alive."""
    ready = Signal(str)
    failed = Signal(str)

    def __init__(self, archive, version, parent):
        super().__init__(parent)
        self.archive, self.version = archive, version

    def run(self):
        try:
            self.ready.emit(str(installer.unpack(self.archive, self.version)))
        except installer.Problem as problem:
            self.failed.emit(str(problem))


class Updates(QObject):
    changed = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.backend = backend
        self.network = None                 # made when first wanted
        self.found: dict | None = None
        self.stage = ""                     # "", "check", "download", "unpack", "ready" or "swap"
        self.problem = ""
        self.part = 0
        self.checked_at = float("-inf")     # when GitHub last answered
        self.next_check = float("-inf")
        self.hidden = ("", 0.0)             # (version, until when) after "Later"
        self.work: Path | None = None
        self.fresh: Path | None = None
        self.file = self.hash = self.reply = self.thread_ = None
        self.running = None
        self.timer = QTimer(self, interval=60_000)
        self.timer.timeout.connect(self.check_if_due)

    # --- what the window shows ---
    version = Property(str, lambda self: __version__, constant=True)
    source = Property(str, lambda self: SOURCE, constant=True)
    original = Property(str, lambda self: ORIGINAL, constant=True)
    available = Property(str, lambda self: self.found["version"] if self.found else "", notify=changed)
    checking = Property(bool, lambda self: self.stage == "check", notify=changed)
    working = Property(bool, lambda self: self.stage in ("download", "unpack", "swap"), notify=changed)
    ready = Property(bool, lambda self: self.stage == "ready", notify=changed)
    failed = Property(bool, lambda self: bool(self.problem), notify=changed)
    progress = Property(int, lambda self: self.part, notify=changed)

    @Property(bool, notify=changed)
    def offered(self):
        """Whether the banner is wanted."""
        return bool(self.found) and not (self.hidden[0] == self.found["version"] and clock() < self.hidden[1])

    @Property(str, notify=changed)
    def status(self):
        if self.problem:
            return self.problem
        if self.stage == "check":
            return "Checking for updates…"
        if self.stage == "download":
            return f"Downloading {self.available}… {self.part}%"
        if self.stage in ("unpack", "swap"):
            return f"Installing {self.available}…"
        if self.stage == "ready":
            return f"{self.available} is ready. {NAME} has to restart"
        if self.found:
            return f"{self.available} is available"
        return "Up to date" if self.checked_at > 0 else "Not checked yet"

    def _say(self, stage="", problem=""):
        self.stage, self.problem = stage, problem
        self.changed.emit()

    @Slot()
    def later(self):
        if self.found and not self.working:
            self.hidden = (self.found["version"], clock() + LATER_SECONDS)
            self.problem = ""
            self.changed.emit()

    @Slot()
    def openSource(self):
        QDesktopServices.openUrl(QUrl(SOURCE))

    # --- asking GitHub ---
    def start(self):
        """The app is running for real, not in a test: look now and then."""
        if LOCAL and "--accept-update" in sys.argv:
            self.backend.settings.set("tourSeen", True)    # the walkthrough would hold the restart back
        self.running = Running()
        try:
            self.running.enter()
            if not self.running.others():
                installer.clean_up(installer.installed_at())
        except OSError as error:
            print("updates:", error, file=sys.stderr)
        if installer.installed_at() is not None:
            self.timer.start()
            QTimer.singleShot(5000, self, self.check_if_due)

    def _get(self, url: str, accept: str) -> QNetworkReply:
        if self.network is None:
            self.network = QNetworkAccessManager(self)
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b"Accept", accept.encode())
        request.setRawHeader(b"User-Agent", NAME.encode())
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        request.setTransferTimeout(30000)                  # without a byte arriving
        self.reply = self.network.get(request)
        return self.reply

    @Slot()
    def check_if_due(self):
        if self.stage == "" and clock() >= self.next_check:
            self.check()
        elif self.found:
            self.changed.emit()                            # "Later" may be over

    @Slot()
    def check(self):
        if self.stage:
            return
        self.next_check = clock() + CHECK_SECONDS
        self._say("check")
        reply = self._get(f"{API}/repos/{REPOSITORY}/releases?per_page=30", "application/vnd.github+json")
        reply.finished.connect(lambda: self._checked(reply))

    @staticmethod
    def _problem_of(reply) -> str:
        code = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if code is None:
            return "GitHub could not be reached"
        return "GitHub is busy. Try again later" if code in (403, 429) else f"GitHub answered with error {code}"

    def _checked(self, reply):
        reply.deleteLater()
        problem = ""
        if reply.error() != QNetworkReply.NetworkError.NoError:
            problem = self._problem_of(reply)
        else:
            try:
                self.found = newest(json.loads(bytes(reply.readAll())), __version__)
                self.checked_at = clock()
            except (ValueError, KeyError, TypeError, AttributeError):
                problem = "GitHub sent an answer that could not be read"
        if problem:
            self.next_check = clock() + RETRY_SECONDS
        self._say(problem=problem)
        if LOCAL and "--accept-update" in sys.argv:        # packaging/try_update.py, which has nobody to click
            self.install()

    # --- downloading ---
    @Slot()
    def install(self):
        """Download the version that was found, check it, unpack it beside the app, then restart."""
        if self.stage == "ready":
            self.restart()
            return
        if self.stage or not self.found:
            return
        target = installer.installed_at()
        if target is None:
            self._say(problem="This copy runs from source: update it with Git")
            return
        if not LOCAL and not self.found["url"].startswith("https://"):
            self._say(problem="The download address is not secure")
            return
        try:
            self.work = installer.workplace(target)
            if shutil.disk_usage(self.work).free < 8 * self.found["size"]:
                raise installer.Problem("There is not enough free disk space for the update")
            self.file = open(self.work / FILE, "wb")
        except (installer.Problem, OSError) as problem:
            self._drop()
            self._say(problem=str(problem))
            return
        self.hash, self.part = hashlib.sha256(), 0
        self._say("download")
        reply = self._get(self.found["url"], "application/octet-stream")
        reply.readyRead.connect(lambda: self._arrived(reply))
        reply.finished.connect(lambda: self._downloaded(reply))

    def _arrived(self, reply):
        if self.file is None or reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200:
            return
        data = bytes(reply.readAll())
        try:
            self.file.write(data)
        except OSError:
            self.file.close()
            self.file = None                               # _downloaded says so
            reply.abort()
            return
        self.hash.update(data)
        part = min(99, self.file.tell() * 100 // max(1, self.found["size"]))
        if part != self.part:
            self.part = part
            self.changed.emit()

    def _downloaded(self, reply):
        reply.deleteLater()
        if self.stage != "download":                       # the app is closing
            return
        if self.file is None:
            problem = "The update could not be written to disk"
        elif reply.error() != QNetworkReply.NetworkError.NoError:
            problem = self._problem_of(reply)
        else:
            self._arrived(reply)
            problem = ""
        if self.file:
            self.file.close()
            self.file = None
        # GitHub states the checksum of every file. Without a match nothing is unpacked
        if not problem and self.found["digest"] != "sha256:" + self.hash.hexdigest():
            problem = "The download was damaged. Try again"
        if problem:
            self._drop()
            self._say(problem=problem)
            return
        self._say("unpack")
        self.thread_ = _Unpack(self.work / FILE, self.found["version"], self)
        self.thread_.ready.connect(self._unpacked, Qt.ConnectionType.QueuedConnection)
        self.thread_.failed.connect(self._unpack_failed, Qt.ConnectionType.QueuedConnection)
        self.thread_.start()

    @Slot(str)
    def _unpack_failed(self, problem):
        self._drop()
        self._say(problem=problem)

    @Slot(str)
    def _unpacked(self, fresh):
        self.fresh = Path(fresh)
        self._say("ready")
        from .claude import QuickHost
        if not QuickHost(self.backend).busy(True):         # in the middle of something: the banner has a button
            self.restart()

    def _drop(self):
        """Throw away what was downloaded."""
        if self.file:
            self.file.close()
        self.file = self.fresh = None
        if self.work:
            shutil.rmtree(self.work, ignore_errors=True)
        self.work = None

    # --- changing over ---
    @Slot()
    def restart(self):
        """Close the window as the person would: every changed document is asked about, and Cancel keeps the app open.
        The new version is put in place only after that, by finish()."""
        if self.stage != "ready":
            return
        if self.running and self.running.others():
            self.backend.message.emit(f"Another {NAME} window is open. Save your work there and close it first.")
            return
        self.backend.closeForUpdate()

    def finish(self):
        """The window is closed and the documents are let go. Called last by app.main."""
        wanted, target = self.stage == "swap", installer.installed_at()
        files, self.stage = self.backend.reopen, "closed"
        self.timer.stop()
        if self.reply is not None and self.file is not None:
            self.reply.abort()
        if self.thread_:
            self.thread_.wait()
        alone = not (self.running and self.running.others())
        if self.running:
            self.running.leave()
        if wanted and target and self.fresh and alone:
            (installer.swap_mac if installer.MAC else installer.swap_windows)(target, self.fresh, self.work, files)
        else:
            self._drop()
