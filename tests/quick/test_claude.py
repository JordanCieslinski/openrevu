"""The Claude connection in the Qt Quick interface: the operations against the real window, the switch, and the
stdio server launched as Claude would launch it."""
import asyncio
import base64
import csv
import json
import os
import pathlib
import subprocess
import sys
import threading
import time

import numpy as np
import pymupdf as fitz
import pytest
from PySide6.QtCore import QCoreApplication, QMetaObject, QObject
from PySide6.QtGui import QGuiApplication

from openrevu import mcp_server
from openrevu.core import Document, Scale
from openrevu.mcp_bridge import McpBridge
from openrevu.quick.claude import QuickHost, _on_screen

from conftest import make_pdf, pump
from test_pages import assert_screen_shows, drawn, screen

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLAN = ROOT / "docs" / "riverbend.pdf"
ROOMS = [(72, 360), (360, 612), (612, 1008)]           # rooms 101-103 on A-101, wall centrelines, y 162..396


def corners(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def threaded(job):
    """Run job() in another thread while this one runs the event loop."""
    out = {}

    def run():
        try:
            out["value"] = job()
        except BaseException as e:  # noqa: BLE001 - raised again below
            out["error"] = e

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    end = time.monotonic() + 180
    while thread.is_alive():
        assert time.monotonic() < end, "no reply"
        QCoreApplication.processEvents()
        time.sleep(.002)
    if "error" in out:
        raise out["error"]
    return out["value"]


def call(method, **params):
    return threaded(lambda: mcp_server.call_app(method, params))


def refused(method, match, **params):
    with pytest.raises(mcp_server.AppError, match=match):
        call(method, **params)


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENREVU_MCP_DIR", str(tmp_path / "mcp"))     # never the person's own connection file


@pytest.fixture
def app():
    """The real window, the connection off."""
    from PySide6.QtCore import qInstallMessageHandler

    from openrevu.quick.app import create

    printed = []
    qInstallMessageHandler(lambda kind, context, text: printed.append(text))
    engine, backend, warnings = create()
    root = engine.rootObjects()[0]
    root.setWidth(1200)
    root.setHeight(800)
    backend.run("snap")
    said = []
    backend.message.connect(said.append)
    backend.root, backend.said = root, said
    pump()
    yield backend
    assert not warnings + [t for t in printed if ".qml" in t or "QML" in t]
    root.setProperty("closing", True)
    root.close()
    engine.deleteLater()
    pump()
    backend.shutdown()
    qInstallMessageHandler(None)


@pytest.fixture
def on(app):
    app.run("claude")
    assert app.claude.on
    close_sheets(app)
    return app


def named(backend, name):
    return backend.root.findChild(QObject, name)


def sheet(backend):
    return named(backend, "claudeSheet")


def close_sheets(backend):
    for name in ("claudeSheet", "newSheet"):
        if named(backend, name).property("visible"):
            named(backend, name).setProperty("visible", False)
    pump(lambda: not _on_screen())


@pytest.fixture
def plan(on, tmp_path):
    """A copy of the sample plan, open in the window."""
    path = tmp_path / "plan.pdf"
    path.write_bytes(PLAN.read_bytes())
    on.openFile(str(path))
    on.view.fit_page()
    pump(lambda: not on.view.busy)
    return path


# ---------- the switch ----------
def test_the_switch_is_off_until_turned_on_and_is_remembered(app, tmp_path):
    assert not app.claude.on and not os.path.exists(mcp_server.connection_file())
    refused("status", "turn on the AI connection")
    app.claude.restore()                                   # never chosen: stays off
    assert not app.claude.on
    app.run("claude")                                      # no document is needed
    info = mcp_server.read_connection()
    assert app.claude.on and info["pid"] == os.getpid() and app.settings.get("claude") is True
    pump(lambda: sheet(app).property("opened"))
    assert named(app, "claudeCommand").property("text") == app.claude.command
    assert app.claude.command.startswith('claude mcp remove openrevu; claude mcp add --scope user openrevu -- "')
    QMetaObject.invokeMethod(named(app, "claudeCopy"), "clicked")
    assert QGuiApplication.clipboard().text() == app.claude.command
    close_sheets(app)
    badge = named(app, "claudeBadge")
    assert badge.property("visible") and badge.property("label") == "AI Can Connect"
    assert call("status")["connected"] and app.claude.used and app.claude.client == "Claude"
    assert badge.property("label") == "AI Connected"
    app.claude.shutdown()                                  # closing the app keeps the choice
    assert not os.path.exists(mcp_server.connection_file()) and app.settings.get("claude") is True
    app.claude.restore()
    assert app.claude.on and not sheet(app).property("visible")
    app.run("claude")
    assert not app.claude.on and app.settings.get("claude") is False
    assert not os.path.exists(mcp_server.connection_file())


def test_the_sheet_explains_chatgpt_too(app):
    app.run("claude")
    pump(lambda: sheet(app).property("opened"))
    assert not sheet(app).property("chatgpt") and "Terminal" in named(app, "claudeSteps").property("text")
    QMetaObject.invokeMethod(named(app, "chooseChatgpt"), "clicked")
    assert "Add server" in named(app, "claudeSteps").property("text")
    line = named(app, "claudeCommand").property("text")
    assert line == app.claude.chatgptCommand == " ".join(mcp_server.mcp_command()) and "claude mcp" not in line
    QMetaObject.invokeMethod(named(app, "claudeCopy"), "clicked")
    assert QGuiApplication.clipboard().text() == line


@pytest.mark.parametrize("client, who", [
    (None, "Claude"), ("claude-code", "Claude"), ("claude-ai", "Claude"), ("local-agent-mode-openrevu", "Claude"),
    ("codex-mcp-client", "ChatGPT"), ("ChatGPT", "ChatGPT"), ("openai-mcp", "ChatGPT"), ("something", "AI"),
    (["x"], "Claude")])
def test_who_a_client_is(client, who):
    assert mcp_server.client_name(client) == who


def test_the_work_of_each_is_signed(plan, on):
    def place(client):
        threaded(lambda: mcp_server.call_app("place_counts", dict(page=1, points=[[10, 10]], group="x"), client=client))
    for client in ("codex-mcp-client", "claude-code", "codex-mcp-client"):
        place(client)
    assert [m.author for m in on.document.markups()] == ["ChatGPT", "Claude", "ChatGPT"]
    assert on.claude.client == "ChatGPT" and on.document.author not in ("Claude", "ChatGPT")


def test_another_openrevu_has_it_on(app):
    other = McpBridge(app, QuickHost(app))
    assert other.start()
    try:
        app.run("claude")
        assert not app.claude.on and app.said[-1].startswith("Another OpenRevu")
        assert app.settings.get("claude") is None and not sheet(app).property("visible")
    finally:
        other.stop()


def test_shutdown_removes_the_connection_file(tmp_path):
    from openrevu.quick.backend import Backend
    b = Backend()
    b.run("claude")
    assert os.path.exists(mcp_server.connection_file())
    b.shutdown()
    assert not os.path.exists(mcp_server.connection_file())


# ---------- busy ----------
def test_refused_while_the_user_is_busy(plan, on):
    b = on
    place = dict(page=1, points=[[10, 10]], group="x")
    b.setTool("polygon")
    x, y = b.view.page_to_screen(0, (100, 100))
    b.press(x, y, 0)
    b.release(x, y)
    refused("place_counts", "drawing a markup", **place)
    assert call("get_page_info", page=1)["page"] == 1      # reading is still possible
    b.setTool("pan")
    b.press(x, y, 0)
    b.pointerMoved(x + 30, y + 30)
    refused("list_markups", "dragging")
    b.release(x + 30, y + 30)
    b.setTool("text")
    b.press(x, y, 0)
    b.pointerMoved(x + 150, y + 60)
    b.release(x + 150, y + 60)
    pump(lambda: b.textEdit["active"])
    refused("place_counts", "typing", **place)
    b.cancelText()
    b.setTool("pan")
    b.uiRequest.emit("new")                                # a sheet is up
    pump(lambda: _on_screen())
    refused("get_page_info", "a dialog is open", page=1)
    assert call("status")["busy"] == "a dialog is open"
    close_sheets(b)
    b.uiRequest.emit("search")
    pump(lambda: _on_screen())
    refused("place_counts", "menu is open", **place)
    b.root.setProperty("searchShown", False)
    pump(lambda: not _on_screen())
    assert not b.document.markups() and call("place_counts", **place)["placed"] == 1


def test_errors_open_no_dialog(plan, on, tmp_path):
    asked = []
    on.passwordNeeded.connect(lambda *a: asked.append(a))
    refused("open_document", "no such file", path=str(tmp_path / "missing.pdf"))
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    refused("open_document", "cannot open", path=str(bad))
    locked = tmp_path / "locked.pdf"
    d = fitz.open()
    d.new_page()
    d.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    refused("open_document", "password", path=str(locked))
    refused("open_document", "absolute", path="plan.pdf")
    refused("get_page_info", "page must be between", page=4)
    refused("get_page_info", "no open document", page=1, document="nope")
    assert on.tabRows.count == 1 and not on.modified and not asked


@pytest.mark.parametrize("rotation, corner", [
    (0, lambda x, y: (x, y)), (90, lambda x, y: (300 - y, x)),
    (180, lambda x, y: (400 - x, 300 - y)), (270, lambda x, y: (y, 400 - x))])
def test_slanted_box_on_a_turned_page(on, tmp_path, rotation, corner):
    """PyMuPDF reports a slanted four-sided shape as a Quad, whose corners are not named like a Rect's."""
    path = tmp_path / "slanted.pdf"
    d = fitz.open()
    p = d.new_page(width=400, height=300)
    p.draw_quad(fitz.Quad((100, 60), (180, 90), (80, 120), (160, 150)), width=1)
    p.draw_rect((250, 200, 300, 240), width=1)
    p.set_rotation(rotation)
    d.save(path)
    assert {i[0] for x in fitz.open(path)[0].get_drawings() for i in x["items"]} == {"qu", "re"}
    call("open_document", path=str(path))
    around = [corner(*c) for c in ((100, 60), (180, 90), (160, 150), (80, 120))]
    wanted = around + [corner(*c) for c in ((250, 200), (300, 200), (300, 240), (250, 240))]
    snapped = call("snap_points", page=1, points=[[x + 1, y - 1] for x, y in wanted])["points"]
    assert [q["snapped"] for q in snapped] == ["endpoint"] * 8
    assert [q["point"] for q in snapped] == [pytest.approx(c, abs=.01) for c in wanted]
    width, height = (300, 400) if rotation % 180 else (400, 300)
    vectors = call("get_vectors", page=1, clip=[0, 0, width, height])
    sides = {frozenset(((round(s[0]), round(s[1])), (round(s[2]), round(s[3])))) for s in vectors["lines"]}
    assert sides == {frozenset(s) for s in zip(around, around[1:] + around[:1])} and len(vectors["rects"]) == 1


# ---------- the operations ----------
def test_rooms_show_on_screen_and_undo_works_for_the_user(plan, on):
    b = on
    info = call("get_page_info", page=1)
    assert info["calibrated"] and info["sheet_number"] == "A-101" and info["width"] == 1080
    vectors = call("get_vectors", page=1, clip=[60, 150, 1020, 420])
    assert [s for s in vectors["lines"] if s[4] == 6]
    snapped = call("snap_points", page=1, points=[[74, 163.5]])["points"]
    assert snapped[0]["point"] == [72, 162]
    items = [{"subject": "Carpet tile", "points": corners(x0, 162, x1, 396), "color": "#008080"}
             for x0, x1 in ROOMS]
    b.setMarkupsOpen(True)
    out = call("measure_area", page=1, items=items)["results"]
    assert [r["value"] for r in out] == [208, 182, 286]
    assert [m.author for m in b.document.markups()] == ["Claude"] * 3 and b.document.author != "Claude"
    assert b.modified and b.canUndo and b.markupRows.count == 3 and b.tabRows.rows[0]["modified"]
    drawn(b.view)
    assert_screen_shows(b.view, b.document, 0)
    assert call("takeoff_summary")["groups"][0]["quantity"] == 676
    call("set_assembly", name="Floor", subject="Carpet tile", kind="area", unit="ft", material=2, labor=1)
    assert call("takeoff_summary", by="space")["total"] == 2028
    assert call("list_assemblies")["assemblies"][0]["name"] == "Floor"
    assert call("undo")["more_of_yours_to_undo"] == 1
    b.run("undo")                                          # the person's own undo takes Claude's step back
    assert not b.document.markups() and b.markupRows.count == 0
    refused("undo", "not made through this connection")
    b.run("redo")
    assert len(b.document.markups()) == 3


def test_a_failed_batch_is_rolled_back(plan, on, monkeypatch):
    real = Document.add_area

    def fail_second(self, *a, **kw):
        if kw["subject"] == "b":
            raise RuntimeError("boom")
        return real(self, *a, **kw)

    monkeypatch.setattr(Document, "add_area", fail_second)
    items = [{"subject": s, "points": corners(72, 162, 360, 396)} for s in "ab"]
    refused("measure_area", "boom. Nothing was added", page=1, items=items)
    assert not on.document.markups() and not on.canUndo
    drawn(on.view)
    assert_screen_shows(on.view, on.document, 0)


def test_other_operations(plan, on, tmp_path):
    b = on
    assert call("measure_perimeter", page=1, items=[{"subject": "Base", "points": corners(72, 162, 360, 396)}]
                )["results"][0]["value"] == 58
    wall = call("measure_length", page=1, items=[{"subject": "Wall", "points": [[72, 162], [360, 162]]}])
    assert wall["results"][0]["value"] == 16
    wid = wall["results"][0]["id"]
    assert call("set_measurement", markup_id=wid, height=8, total_as="wall area")["value"] == 128
    assert call("set_units", area="sy")["units"]["area"] == "yd"
    changed = call("update_markup", markup_id=wid, subject="Renamed", comment="c", status="Accepted",
                   color="#ff0000")
    assert changed["subject"] == "Renamed" and changed["status"] == "Accepted"
    items = [{"type": "rectangle", "rect": [100, 100, 150, 130]}, {"type": "cloud", "rect": [200, 100, 300, 160]},
             {"type": "text", "rect": [320, 100, 450, 130], "text": "Hold"},
             {"type": "callout", "rect": [460, 100, 600, 130], "text": "See detail", "tip": [500, 200]},
             {"type": "highlight", "rect": [40, 30, 300, 60]}, {"type": "note", "point": [700, 100], "text": "ask"}]
    made = call("add_markup", page=1, items=items)["results"]
    assert len(made) == 6 and call("list_markups")["total"] >= 8
    before = len(b.document.markups())
    call("delete_markups", ids=[made[3]["id"], made[3]["leader_id"]])
    assert len(b.document.markups()) == before - 2
    assert call("set_scale", preset='1/4" = 1\'', page=2)["calibrated"]
    assert call("get_scale", page=2)["presets"]
    words = call("get_page_text", page=1, clip=[0, 0, 400, 80])["words"]
    assert any(w[4] == "RIVERBEND" for w in words)
    r = call("render_page", page=1, clip=[72, 162, 360, 396], max_px=600)
    pix = fitz.Pixmap(base64.b64decode(r["png"]))
    assert (pix.width, pix.height) == (r["width_px"], r["height_px"])
    found = call("find_symbols", page=3, box=[119, 240, 169, 264])
    assert found["count"] == 18
    assert call("place_symbol_counts", search_id=found["search_id"], group="Light", exclude=[0])["placed"] == 17
    for name in ("t.xlsx", "t.csv"):
        out = str(tmp_path / name)
        assert call("export_takeoff", path=out)["rows"] > 0
        refused("export_takeoff", "already exists", path=out)
    with open(tmp_path / "t.csv", encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.reader(f))) > 1
    copy = tmp_path / "copy.pdf"
    call("save_copy", path=str(copy))
    assert Document(str(copy)).markups() and b.filePath == str(plan) and b.modified
    assert plan.read_bytes() == PLAN.read_bytes()
    b.run("save")
    assert any(m["id"] == wid for m in call("list_markups")["markups"])     # ids survive saving


def test_fill_area(plan, on):
    pytest.importorskip("scipy")
    out = call("fill_area", page=1, items=[{"subject": "Fill", "point": [500, 370]}])
    assert 100 < out["results"][0]["value"] < 190 and len(on.document.markups()) == 1


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_turned_pages(on, tmp_path, rotation):
    path = make_pdf(tmp_path / "turned.pdf", rotation=rotation)
    call("open_document", path=path)
    on.view.fit_page()
    call("set_scale", paper_inches=1, real_length=1, unit="ft", all_pages=True)
    out = call("measure_length", page=1, items=[{"subject": "L", "points": [[100, 100], [244, 100]]}])
    assert out["results"][0]["value"] == 2
    assert call("list_markups")["markups"][0]["rect"][0] == pytest.approx(100, abs=4)
    drawn(on.view)
    assert_screen_shows(on.view, on.document, 0)


def test_documents_and_tabs_that_are_not_shown(plan, on, tmp_path):
    b = on
    other = make_pdf(tmp_path / "other.pdf", pages=2)
    first = call("list_documents")["documents"][0]["document"]
    drawn(b.view)
    second = call("open_document", path=other)["document"]
    assert call("open_document", path=other)["document"] == second and b.tabRows.count == 2
    drawn(b.view)
    # writing to a tab that is not in front does not move the user
    call("place_counts", page=1, points=[[100, 100]], group="x", document=first)
    pump()
    assert b.tabIndex == 1 and b.tabRows.rows[0]["modified"] and not b.modified
    b.selectTab(0)
    drawn(b.view)
    assert len(b.document.markups()) == 1 and b.canUndo
    assert_screen_shows(b.view, b.document, 0)
    b.run("undo")
    assert not b.document.markups()
    b.selectTab(1)
    call("goto", page=3, document=first)
    assert b.tabIndex == 0 and b.view.currentPage == 2
    listed = {d["document"]: d for d in call("list_documents")["documents"]}
    assert listed[first]["active"] and listed[first]["current_page"] == 3 and listed[second]["current_page"] == 1
    call("activate_document", document=second)
    assert b.tabIndex == 1


def test_pages_changed_in_a_tab_that_is_not_shown(on, tmp_path):
    """Claude's forced undo of a turn made by the user, in a tab behind: right when it is shown."""
    b = on
    b.openFile(make_pdf(tmp_path / "a.pdf"))
    b.view.fit_page()
    drawn(b.view)
    b.run("rotateRight")
    drawn(b.view)
    first = call("list_documents")["documents"][0]["document"]
    b.openFile(make_pdf(tmp_path / "b.pdf"))
    drawn(b.view)
    call("undo", document=first, force=True)
    b.selectTab(0)
    drawn(b.view)
    assert b.document.doc[0].rotation == 0 and b.view.pages[0][2] == 600
    assert_screen_shows(b.view, b.document, 0)


def test_blank_documents_have_ids(on):
    on.newDocument(0, False, 1)
    doc = call("list_documents")["documents"][0]
    assert doc["name"] == "Untitled" and len(doc["document"]) == 12
    assert call("add_markup", page=1, document=doc["document"],
                items=[{"type": "rectangle", "rect": [10, 10, 100, 100]}])["results"]
    assert len(on.document.markups()) == 1


# ---------- the stdio server ----------
def test_end_to_end_over_stdio(app, tmp_path):
    mcp = pytest.importorskip("mcp")
    path = tmp_path / "plan.pdf"
    path.write_bytes(PLAN.read_bytes())
    server = mcp.StdioServerParameters(command=sys.executable, args=["-m", "openrevu.mcp_server"], cwd=ROOT,
                                       env={"OPENREVU_MCP_DIR": str(tmp_path / "mcp"), "PYTHONPATH": str(ROOT)})

    async def session(step):
        async with mcp.Client(server) as client:
            return await step(client)

    async def closed(client):
        return await client.call_tool("status", {})

    result = threaded(lambda: asyncio.run(session(closed)))
    assert result.is_error and "Open OpenRevu" in result.content[0].text
    app.run("claude")
    close_sheets(app)

    async def takeoff(client):
        async def tool(name, **args):
            r = await client.call_tool(name, args)
            assert not r.is_error, r.content[0].text
            return r.content

        await tool("open_document", path=str(path))
        image, _ = await tool("render_page", page=1, max_px=500)
        areas = await tool("measure_area", page=1, items=[
            {"subject": "Carpet", "points": corners(x0, 162, x1, 396)} for x0, x1 in ROOMS])
        found = json.loads((await tool("find_symbols", page=3, box=[119, 240, 169, 264]))[0].text)
        return image, json.loads(areas[0].text), found

    image, areas, found = threaded(lambda: asyncio.run(session(takeoff)))
    assert image.type == "image" and sum(r["value"] for r in areas["results"]) == 676 and found["count"] == 18
    assert len(app.document.markups()) == 3 and app.tabRows.rows[0]["modified"]


def test_the_server_says_who_started_it(plan, on):
    """As the ChatGPT desktop app starts it: by its command, with its own name in the first message."""
    messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "codex-mcp-client", "title": "Codex", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                    "name": "place_counts", "arguments": {"page": 1, "points": [[10, 10]], "group": "x"}}}]

    def talk():
        server = subprocess.Popen([sys.executable, "-m", "openrevu.mcp_server"], cwd=ROOT, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        try:
            for message in messages:
                server.stdin.write(json.dumps(message) + "\n")
            server.stdin.flush()
            return [json.loads(server.stdout.readline()) for _ in range(2)]
        finally:
            server.kill()
            server.communicate()

    first, second = threaded(talk)
    assert first["result"]["serverInfo"]["name"] == "openrevu" and not second["result"].get("isError")
    assert [m.author for m in on.document.markups()] == ["ChatGPT"] and on.claude.client == "ChatGPT"
