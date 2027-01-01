"""Runs a whole update on a copy of the Mac app, with a stand-in for GitHub on this computer. Nothing installed is touched.

python packaging/try_update.py OLD.zip NEW.zip NEWVERSION        (two results of release.py)
"""
import hashlib
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from openrevu.quick import installer, product  # noqa: E402


class GitHub(BaseHTTPRequestHandler):
    content, digest, version = b"", "", ""

    def do_GET(self):
        here = f"http://127.0.0.1:{self.server.server_port}"
        if self.path == "/file":
            self.send_response(302)
            self.send_header("Location", here + "/stored")
            self.end_headers()
            return
        body = self.content if self.path == "/stored" else json.dumps([{
            "tag_name": product.TAG_PREFIX + self.version, "assets": [{
                "name": product.FILE, "state": "uploaded", "size": len(self.content),
                "digest": "sha256:" + self.digest, "browser_download_url": here + "/file"}]}]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, form, *words):
        print("  asked for", self.path)


def version(app):
    with open(app / "Contents" / "Info.plist", "rb") as f:
        return plistlib.load(f)["CFBundleShortVersionString"]


def processes(app):
    lines = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True).stdout.splitlines()
    return [line.strip() for line in lines if f"{app}/Contents/MacOS/{product.NAME} " in line + " "
            and "multiprocessing" not in line]


def wait(until, seconds, what):
    end = time.monotonic() + seconds
    while not until():
        if time.monotonic() > end:
            raise SystemExit("FAILED: " + what)
        time.sleep(0.2)
    print("ok:", what)


def main(old, new, new_version):
    GitHub.content, GitHub.version = Path(new).read_bytes(), new_version
    good = hashlib.sha256(GitHub.content).hexdigest()
    server = ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    folder = Path(os.path.realpath(tempfile.mkdtemp(prefix="openrevu-try-")))
    apps = folder / "Applications"
    apps.mkdir()
    subprocess.run(["ditto", "-x", "-k", old, apps], check=True)
    app = apps / f"{product.NAME}.app"
    before = version(app)
    plan = folder / "plan.pdf"
    plan.write_bytes((ROOT / "openrevu" / "quick" / "sample.pdf").read_bytes())
    own = {"OPENREVU_UPDATE_API": f"http://127.0.0.1:{server.server_port}", "OPENREVU_NO_SETTINGS": "1",
           "QT_QPA_PLATFORM": "offscreen", "OPENREVU_RECOVERY_DIR": str(folder / "recovery"),
           "OPENREVU_MCP_DIR": str(folder / "mcp")}
    # the app is started again with /usr/bin/open, which does not pass these on by itself
    tools = folder / "bin"
    tools.mkdir()
    (tools / "open").write_text('#!/bin/sh\nexec /usr/bin/open ' + " ".join(f'--env "{k}={v}"' for k, v in own.items())
                                + ' "$@"\n')
    (tools / "open").chmod(0o755)
    env = {**os.environ, **own, "PATH": f"{tools}:{os.environ['PATH']}"}
    program = app / "Contents" / "MacOS" / product.NAME
    mcp = subprocess.Popen([app / "Contents" / "MacOS" / "OpenRevuMCP"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, env=env, text=True)

    def ask(**message):
        mcp.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        mcp.stdin.flush()
        return json.loads(mcp.stdout.readline()) if "id" in message else None
    try:
        ask(id=1, method="initialize", params={"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "try", "version": "1"}})
        ask(method="notifications/initialized")

        print("1. a damaged download")
        GitHub.digest = "0" * 64
        running = subprocess.Popen([program, "--accept-update"], env=env, stderr=subprocess.DEVNULL)
        time.sleep(15)
        assert running.poll() is None, "the app closed"
        assert version(app) == before and [p.name for p in apps.iterdir()] == [app.name], list(apps.iterdir())
        print("ok: it is refused, version", before, "stays and keeps running")
        running.kill()                                     # as in a crash
        running.wait()

        print("2. the real one")
        GitHub.digest = good
        running = subprocess.Popen([program, str(plan), "--accept-update"], env=env, stderr=subprocess.DEVNULL)
        wait(lambda: running.poll() is not None, 60, f"version {before} closed by itself")
        wait(lambda: processes(app), 30, "the app started again")
        line = processes(app)[0]
        assert "--updated" in line and str(plan) in line, line
        assert version(app) == new_version, version(app)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        wait(lambda: [p.name for p in apps.iterdir()] == [app.name], 15, "nothing is left beside it")
        time.sleep(3)
        assert processes(app), "the new version did not stay open"
        print("ok: version", new_version, "runs, with the drawing open again")
        answer = ask(id=2, method="tools/call", params={"name": "status", "arguments": {}})
        assert "result" in answer, answer
        print("ok: an AI connection from before the update still answers")
    finally:
        mcp.kill()
        for line in processes(app):
            os.kill(int(line.split()[0]), 15)
        server.shutdown()
        subprocess.run(["rm", "-rf", folder])
    print("PASSED")


if __name__ == "__main__":
    main(*sys.argv[1:])
