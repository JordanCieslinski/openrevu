"""Finding, downloading and installing updates, with a stand-in for GitHub on this computer."""
import hashlib
import json
import os
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PySide6.QtCore import QMetaObject, QObject

from conftest import Hand, make_pdf, pump
from openrevu import __version__
from openrevu.quick import installer, updates
from openrevu.quick.product import FILES, NAME, TAG_PREFIX

NEW = "99.0.1"


def release(version, file="app.zip", **more):
    asset = {"name": file, "state": "uploaded", "browser_download_url": "u" + version, "size": 5, "digest": "sha256:0"}
    return {"tag_name": TAG_PREFIX + version, "body": "Fix\nmore", "assets": [asset], **more}


def test_newest():
    releases = [release("2.0.9"), release("2.0.10"), release("2.0.11", draft=True), release("2.0.12", file="other"),
                release("2.0.13", prerelease=True), {"tag_name": "v9.0.0", "assets": []}, {"tag_name": None}]
    found = updates.newest(releases, "2.0.0", "app.zip")
    assert (found["version"], found["notes"], found["url"]) == ("2.0.10", "Fix", "u2.0.10")
    assert updates.newest(releases, "2.0.10", "app.zip") is None and updates.newest([], "2.0.0", "app.zip") is None


class GitHub:
    """Lists one release and sends its file on from another address, as GitHub does."""

    def __init__(self):
        self.content, self.digest, self.status, self.asked = b"", None, 200, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.asked.append((self.path, dict(self.headers)))
                if "/releases" in self.path and outer.status == 200:
                    body = json.dumps([outer.release()]).encode()
                elif self.path == "/download":
                    self.send_response(302)
                    self.send_header("Location", outer.address + "/stored")
                    self.end_headers()
                    return
                elif self.path == "/stored" and outer.status == 200:
                    body = outer.content
                else:
                    self.send_error(outer.status if outer.status != 200 else 404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def release(self):
        digest = self.digest or hashlib.sha256(self.content).hexdigest()
        return {"tag_name": TAG_PREFIX + NEW, "body": "Better", "assets": [
            {"name": FILES.get(sys.platform, ""), "state": "uploaded", "size": len(self.content),
             "browser_download_url": self.address + "/download", "digest": "sha256:" + digest}]}


@pytest.fixture
def github(monkeypatch):
    if sys.platform not in FILES:
        pytest.skip("there are no releases for this system")
    g = GitHub()
    monkeypatch.setattr(updates, "API", g.address)
    monkeypatch.setattr(updates, "LOCAL", True)
    yield g
    g.server.shutdown()


@pytest.fixture
def app(github, tmp_path, monkeypatch):
    """The window, as if it were installed in a folder of its own."""
    from openrevu.quick.app import create
    target = tmp_path / "Apps" / (NAME + ".app")
    target.mkdir(parents=True)
    (target / "old").write_text("old")
    monkeypatch.setattr(installer, "installed_at", lambda: target)
    engine, backend, warnings = create()
    backend.root, backend.target = engine.rootObjects()[0], target
    backend.swaps = []
    monkeypatch.setattr(installer, "swap_mac", lambda *a: backend.swaps.append(a))
    monkeypatch.setattr(installer, "swap_windows", lambda *a: backend.swaps.append(a))

    def unpack(archive, version, mac=None):
        if archive.read_bytes() == b"not a zip":
            raise installer.Problem("The update could not be unpacked. This version stays")
        fresh = archive.parent / "new"
        fresh.mkdir()
        return fresh
    monkeypatch.setattr(installer, "unpack", unpack)
    pump()
    yield backend
    assert not warnings
    backend.root.setProperty("visible", False)
    backend.shutdown()
    backend.updates.finish()
    engine.deleteLater()
    pump()


def named(app, name):
    return app.root.findChild(QObject, name)


def press(app, name):
    QMetaObject.invokeMethod(named(app, name), "clicked")
    pump()


def said(app):
    return named(app, "updateText").property("text")


def look(app):
    app.updates.check()
    pump(lambda: not app.updates.checking)


def download(app):
    look(app)
    press(app, "updateGo")
    press(app, "updateGo")
    pump(lambda: not app.updates.working or app.updates.stage == "swap")


def test_the_banner_asks_then_installs(app, github):
    banner = named(app, "updateBanner")
    top = named(app, "tabStrip").property("height")
    assert not banner.property("visible") and banner.property("height") == 0
    github.content = b"x" * 300_000
    look(app)
    assert banner.property("visible") and banner.property("y") == top
    assert said(app) == f"Update available: OpenRevu {NEW}"
    assert app.root.property("barTop") >= top + banner.property("height")          # nothing lies under it
    press(app, "updateGo")
    assert "Download and install" in said(app) and not any("/download" == p for p, _ in github.asked)
    press(app, "updateGo")
    pump(lambda: app.updates.stage == "swap")                                       # nothing was open: it goes ahead
    assert not app.swaps and (app.target / "old").exists()                          # and only once the window is closed
    app.updates.finish()
    assert len(app.swaps) == 1 and app.swaps[0][0] == app.target
    for _, headers in github.asked:
        assert "Authorization" not in headers and headers["User-Agent"] == "OpenRevu"


def test_later_hides_it_for_a_day(app, github):
    look(app)
    press(app, "updateGo")
    press(app, "updateLater")
    assert not named(app, "updateBanner").property("visible") and app.updates.available == NEW
    look(app)
    assert not named(app, "updateBanner").property("visible")
    app.updates.hidden = (NEW, 0.0)
    app.updates.check_if_due()
    pump()
    assert named(app, "updateBanner").property("visible")


def test_unsaved_changes_come_first_and_cancel_keeps_the_app(app, github, tmp_path):
    app.openFile(make_pdf(tmp_path / "plan.pdf"))
    app.setTool("rectangle")
    Hand(app).drag((100, 100), (200, 200))
    assert app.modified
    github.content = b"new"
    download(app)
    assert app.updates.ready and named(app, "unsavedSheet").property("visible") and not app.root.property("closing")
    named(app, "unsavedSheet").setProperty("visible", False)
    app.answerUnsaved("cancel")
    pump()
    assert app.updates.ready and app.modified and not app.root.property("closing")
    assert "ready" in said(app)
    # quitting the usual way now installs nothing that was not asked for again
    app.requestClose()
    app.answerUnsaved("cancel")
    press(app, "updateGo")
    app.answerUnsaved("save")
    pump(lambda: app.updates.stage == "swap")
    assert not app.modified
    app.updates.finish()
    assert app.swaps[0][3] == [str(tmp_path / "plan.pdf")]                          # opened again afterwards


def test_closing_the_window_with_an_update_ready_installs_nothing(app, github, monkeypatch):
    monkeypatch.setattr(app, "closeForUpdate", lambda: False)
    github.content = b"new"
    download(app)
    assert app.updates.ready
    app.requestClose()
    app.updates.finish()
    assert not app.swaps and [p.name for p in app.target.parent.iterdir()] == [app.target.name]


@pytest.mark.parametrize("content, digest, words", [
    (b"new", "0" * 64, "damaged"), (b"not a zip", None, "This version stays")])
def test_a_bad_download_changes_nothing(app, github, content, digest, words):
    github.content, github.digest = content, digest
    download(app)
    assert words in said(app) and app.updates.failed
    assert [p.name for p in app.target.parent.iterdir()] == [app.target.name] and (app.target / "old").exists()
    app.updates.finish()
    assert not app.swaps


def test_no_answer_from_github(app, github):
    github.status = 503
    look(app)
    assert "503" in app.updates.status and not named(app, "updateBanner").property("visible")
    github.status = 200
    look(app)
    github.status = 404
    press(app, "updateGo")
    press(app, "updateGo")
    pump(lambda: app.updates.failed)
    assert "404" in said(app) and list(app.target.parent.iterdir()) == [app.target]


def test_another_open_window_holds_it_back(app, github, tmp_path):
    app.updates.running = updates.Running(tmp_path / "running")
    app.updates.running.enter()
    code = ("import sys; from pathlib import Path; from PySide6.QtCore import QCoreApplication; "
            "from openrevu.quick.updates import Running; a = QCoreApplication([]); "
            "r = Running(Path(sys.argv[1])); r.enter(); print('in', flush=True); sys.stdin.read()")
    other = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "running")], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, cwd=Path(updates.__file__).parents[2])
    try:
        assert other.stdout.readline().strip() == b"in"
        heard = []
        app.message.connect(heard.append)
        github.content = b"new"
        download(app)
        assert app.updates.ready and "Another OpenRevu window" in heard[0]
    finally:
        other.kill()                                      # as in a crash: its lock file stays
        other.wait()
    press(app, "updateGo")
    pump(lambda: app.updates.stage == "swap")


def test_it_looks_again_while_it_stays_open(app, github, monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr(updates, "clock", lambda: clock[0])

    def count():
        app.updates.check_if_due()
        pump(lambda: not app.updates.checking)
        return len(github.asked)

    assert count() == 1 and count() == 1
    clock[0] += 31 * 60
    assert count() == 2


def test_the_settings_show_the_version(app, github):
    app.run("settings")
    pump(lambda: named(app, "settingsSheet").property("opened"))
    assert named(app, "settingsVersion").property("text") == "Version " + __version__
    assert named(app, "settingsStatus").property("text") == "Not checked yet"
    press(app, "settingsCheck")
    pump(lambda: app.updates.available)
    assert named(app, "settingsStatus").property("text") == f"{NEW} is available"
    assert "no warranty" in named(app, "settingsLicense").property("text")


# --- putting the files in place ---
def tree(folder):
    return {str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*") if p.is_file()}


def test_files_are_swapped_or_all_go_back(tmp_path, monkeypatch):
    target, fresh = tmp_path / "app", tmp_path / "fresh"
    for folder, word in ((target, "old"), (fresh, "new")):
        (folder / "lib" / "deep").mkdir(parents=True)
        for name in ("a.exe", "lib/b.dll", "lib/deep/c.qml"):
            (folder / name).write_text(word)
    (target / "lib" / "gone.dll").write_text("old")
    before, new = tree(target), tree(fresh)
    real = os.rename
    for stop in range(1, 7):                              # whichever file refuses
        calls = []

        def rename(a, b):
            calls.append(a)
            if len(calls) == stop:
                raise PermissionError("in use")
            real(a, b)
        monkeypatch.setattr(installer.os, "rename", rename)
        assert not installer.swap_files(target, fresh)
        assert tree(target) == before and tree(fresh) == new
    monkeypatch.setattr(installer.os, "rename", real)
    assert installer.swap_files(target, fresh) and tree(target) == new
    installer.clean_up(target)
    assert {p.name for p in tmp_path.iterdir()} == {"app", "fresh"}


def test_a_windows_download_is_checked(tmp_path):
    def pack(version, program=True):
        folder = tmp_path / f"{version}{program}"
        folder.mkdir()
        with zipfile.ZipFile(folder / "w.zip", "w") as z:
            z.writestr("OpenRevu/version.txt", version)
            if program:
                z.writestr("OpenRevu/OpenRevu.exe", "x")
        return folder / "w.zip"
    assert installer.unpack(pack("2.0.0"), "2.0.0", mac=False).name == "OpenRevu"
    for archive in (pack("2.0.1"), pack("2.0.0", False)):
        with pytest.raises(installer.Problem):
            installer.unpack(archive, "2.0.0", mac=False)
