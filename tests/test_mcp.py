"""The Claude connection: the bridge in a real window, and the stdio server launched as Claude would launch it."""
import asyncio
import base64
import csv
import json
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time

import pymupdf as fitz
import pytest
from PyQt5 import QtCore, QtWidgets as W

from openrevu import mcp_server
from openrevu.core import Document, Scale
from openrevu.gui import Main
from openrevu.mcp_bridge import McpBridge

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLAN = ROOT / "docs" / "riverbend.pdf"
ROOMS = [(72, 360), (360, 612), (612, 1008)]           # rooms 101-103 on A-101, wall centrelines, y 162..396
LIGHTS = sorted((x, y) for x in range(144, 960, 144) for y in (252, 324, 504))


def corners(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def pump(job):
    """Run job() in another thread while this thread runs the Qt event loop."""
    out = {}

    def run():
        try:
            out["value"] = job()
        except BaseException as e:  # noqa: BLE001 - re-raised below
            out["error"] = e

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 180
    while thread.is_alive():
        assert time.monotonic() < deadline, "no reply"
        W.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 50)
        time.sleep(.002)
    if "error" in out:
        raise out["error"]
    return out["value"]


def call(method, **params):
    return pump(lambda: mcp_server.call_app(method, params))


def refused(method, match, **params):
    with pytest.raises(mcp_server.AppError, match=match):
        call(method, **params)


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENREVU_MCP_DIR", str(tmp_path / "mcp"))
    window = Main()
    window.resize(1200, 800)
    window.show()
    yield window
    for i in range(window.tabs.count()):
        window.tabs.widget(i).doc.modified = False
    window.close()
    window.deleteLater()


@pytest.fixture
def bridge(win):
    b = McpBridge(win)
    assert b.start()
    yield b
    b.stop()


@pytest.fixture
def plan(win, bridge, tmp_path):
    """A copy of the sample plan, open in the window."""
    path = tmp_path / "plan.pdf"
    path.write_bytes(PLAN.read_bytes())
    win.open(str(path))
    return path


# ---------- the connection ----------
def test_start_stop_and_second_instance(win, bridge):
    info = mcp_server.read_connection()
    assert info["pid"] == os.getpid() and bridge.running
    states = []
    other = McpBridge(win)
    other.state_changed.connect(states.append)
    assert not other.start() and "already" in other.error and states == [False]
    other.stop()                                           # not running: leaves the file alone
    assert mcp_server.read_connection() == info
    bridge.stop()
    assert not os.path.exists(mcp_server.connection_file()) and not bridge.running
    refused("status", "turn on the AI connection")
    # a stale file (the app crashed) is replaced
    os.makedirs(mcp_server.state_dir(), exist_ok=True)
    pathlib.Path(mcp_server.connection_file()).write_text(json.dumps({"port": 9, "token": "old", "pid": 2 ** 30}))
    refused("status", "turn on the AI connection")
    assert bridge.start() and call("status")["connected"]


def test_token_and_malformed_requests(win, bridge, plan):
    port = mcp_server.read_connection()["port"]

    def send(data):
        def job():
            with socket.create_connection(("127.0.0.1", port), timeout=20) as s:
                s.sendall(data)
                got = b""
                try:
                    while chunk := s.recv(4096):
                        got += chunk
                except OSError:
                    pass
                return got
        return pump(job)

    request = json.dumps({"method": "open_document", "params": {"path": str(PLAN)}}).encode() + b"\n"
    assert b"wrong token" in send(b"nonsense\n" + request)
    assert b"wrong token" in send("tök\n".encode() + request)
    assert send(b"x" * 100_000) == b""                     # no newline: dropped without buffering it
    assert win.tabs.count() == 1
    token = mcp_server.read_connection()["token"].encode() + b"\n"
    assert b"malformed" in send(token + b"{\n")
    assert b"not allowed" in send(token + b'{"method": "goto", "params": {"page": NaN}}\n') \
        or b"malformed" in send(token + b'{"method": "goto", "params": {"page": NaN}}\n')
    assert b"unknown request" in send(token + b'{"method": "_refresh", "params": {}}\n')


def test_busy_and_errors_open_no_dialog(win, bridge, plan):
    # conftest makes every QMessageBox/QInputDialog call fail the test
    refused("open_document", "no such file", path=str(plan.parent / "missing.pdf"))
    bad = plan.parent / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    refused("open_document", "cannot open", path=str(bad))
    locked = plan.parent / "locked.pdf"
    d = fitz.open()
    d.new_page()
    d.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    refused("open_document", "password", path=str(locked))
    refused("open_document", "absolute", path="plan.pdf")
    refused("get_page_info", "page must be between", page=4)
    refused("get_page_info", "page must be", page="1")
    refused("get_page_info", "no open document", page=1, document="nope")
    refused("measure_length", "outside the page", page=1,
            items=[{"subject": "a", "points": [[0, 0], [5000, 0]]}])
    refused("goto", "wrong arguments", nonsense=1)
    assert win.tabs.count() == 1 and not win.doc.modified

    dialog = W.QDialog(win)
    dialog.setModal(True)
    dialog.show()
    try:
        refused("get_page_info", "busy: a dialog is open", page=1)
        assert call("status")["busy"] == "a dialog is open"
    finally:
        dialog.close()
    win.cv._pts = [(10, 10)]                               # half way through a polygon
    refused("place_counts", "drawing", page=1, points=[[10, 10]], group="x")
    assert call("get_page_info", page=1)["page"] == 1      # reading is still possible
    win.cv._pts = []
    win._busy = True
    refused("list_markups", "busy")
    win._busy = False


def test_failed_batch_is_rolled_back_and_reloaded(win, bridge, plan, monkeypatch):
    real = Document.add_area

    def fail_second(self, *a, **kw):
        if kw["subject"] == "b":
            raise RuntimeError("boom")
        return real(self, *a, **kw)

    monkeypatch.setattr(Document, "add_area", fail_second)
    items = [{"subject": s, "points": corners(72, 162, 360, 396)} for s in "ab"]
    generation = win.doc.generation
    refused("measure_area", "boom. Nothing was added", page=1, items=items)
    assert win.doc.generation != generation and win.doc.markups() == [] and not win.doc._undo
    assert call("render_page", page=1, max_px=300)["width_px"] <= 300


# ---------- takeoff ----------
def test_rooms_from_vectors_and_undo(win, bridge, plan):
    info = call("get_page_info", page=1)
    assert info["calibrated"] and info["sheet_number"] == "A-101" and info["width"] == 1080
    assert info["units_per_point"] == pytest.approx(1 / 18)
    vectors = call("get_vectors", page=1, clip=[60, 150, 1020, 420])
    walls = [s for s in vectors["lines"] if s[4] == 6]
    xs = sorted({s[0] for s in walls if s[0] == s[2]} | {r[i] for r in vectors["rects"] if r[4] == 8 for i in (0, 2)})
    assert xs == [72, 360, 612, 1008] and not vectors["truncated"]
    assert call("get_vectors", page=1, clip=[60, 150, 1020, 420], limit=3)["truncated"]
    snapped = call("snap_points", page=1, points=[[74, 163.5], [358, 397], [200, 250]])["points"]
    assert [p["point"] for p in snapped[:2]] == [[72, 162], [360, 396]] and snapped[2]["snapped"] is None

    items = [{"subject": "Carpet tile", "points": corners(x0, 162, x1, 396), "comment": f"room {101 + i}",
              "color": "#008080"} for i, (x0, x1) in enumerate(ROOMS)]
    out = call("measure_area", page=1, items=items)["results"]
    assert [r["value"] for r in out] == [208, 182, 286] and sum(r["value"] for r in out) == 676
    assert out[0]["unit"] == "ft²" and len({r["id"] for r in out}) == 3
    markups = win.doc.markups()
    assert [m.author for m in markups] == ["Claude"] * 3 and markups[0].comment == "room 101"
    assert win.doc.author != "Claude" and len(win.doc._undo) == 1 and win.doc.modified
    assert win.mk_table.rowCount() == 3 and win.tabs.tabText(0).startswith("*")     # the window shows them
    summary = call("takeoff_summary")
    assert summary["groups"][0]["quantity"] == 676 and summary["groups"][0]["unpriced"]
    call("set_assembly", name="Floor", subject="Carpet tile", kind="area", unit="ft", material=2, labor=1)
    assert call("takeoff_summary", by="space")["total"] == 2028
    assert call("list_assemblies")["assemblies"][0]["name"] == "Floor"

    assert call("undo")["more_of_yours_to_undo"] == 1      # the assembly
    assert call("undo")["more_of_yours_to_undo"] == 0      # the whole batch of rooms
    assert win.doc.markups() == [] and win.mk_table.rowCount() == 0
    refused("undo", "not made through this connection")


def test_uncalibrated_and_set_scale(win, bridge, tmp_path):
    path = tmp_path / "blank.pdf"
    d = fitz.open()
    d.new_page(width=1000, height=700)
    d.new_page()
    d.save(path)
    call("open_document", path=str(path))
    line = [{"subject": "Wall", "points": [[100, 100], [388, 100]]}]
    refused("measure_length", "no scale", page=1, items=line)
    refused("measure_area", "no scale", page=1, items=[{"subject": "a", "points": corners(1, 1, 50, 50)}])
    assert call("place_counts", page=1, points=[[10, 10]], group="Tag")["placed"] == 1   # counting needs no scale
    refused("set_scale", "either page or all_pages", preset='1/4" = 1\'')
    refused("set_scale", "exactly one", page=1)
    out = call("set_scale", preset='1/4" = 1\'', page=1)
    assert out["calibrated"] and out["units_per_point"] == pytest.approx(1 / 18)
    assert not call("get_scale", page=2)["calibrated"]
    assert call("measure_length", page=1, items=line)["results"][0]["value"] == 16
    out = call("set_scale", points=[[0, 0], [100, 0]], known_length=10, unit="m", all_pages=True)
    assert out["units_per_point"] == pytest.approx(.1) and call("get_scale", page=2)["calibrated"]
    assert call("set_scale", paper_inches=1, real_length=20, unit="ft", page=2)["units_per_point"] == 20 / 72


def test_other_measurements_and_validation(win, bridge, plan):
    out = call("measure_perimeter", page=1, items=[{"subject": "Base", "points": corners(72, 162, 360, 396)}])
    assert out["results"][0]["value"] == 58
    out = call("measure_area", page=1, items=[{"subject": "Slab", "points": corners(72, 162, 360, 396),
                                               "cutouts": [corners(90, 180, 126, 216)], "depth": .5}])
    assert out["results"][0]["value"] == 102 and out["results"][0]["unit"] == "ft³"
    out = call("fill_area", page=1, items=[{"subject": "Fill", "point": [500, 370]}])
    assert 100 < out["results"][0]["value"] < 190
    flat = out["results"][0]["value"]
    out = call("fill_area", page=1, items=[{"subject": "Filled", "point": [500, 370], "height": 8, "slope": "9:12"}])
    row = out["results"][0]
    assert row["value"] == pytest.approx(flat * 1.25, abs=.01)
    assert row["quantities"]["wall area"]["value"] == pytest.approx(row["quantities"]["perimeter"]["value"] * 8, abs=.01)
    before = len(win.doc.markups())
    bow = [[100, 100], [200, 200], [200, 100], [100, 200]]
    ok = {"subject": "ok", "points": corners(100, 100, 200, 200)}
    refused("measure_area", "item 1: the edges .* cross", page=1, items=[ok, {"subject": "a", "points": bow}])
    refused("measure_area", "outside its area", page=1, items=[{**ok, "cutouts": [corners(300, 300, 400, 400)]}])
    refused("measure_area", "item 0", page=1, items=[{**ok, "extra": 1}])
    refused("place_counts", "1 to 1000", page=1, points=[[1, 1]] * 1001, group="x")
    refused("measure_area", "1 to 200", page=1, items=[ok] * 201)
    refused("measure_area", "color", page=1, items=[{**ok, "color": "red"}])
    assert len(win.doc.markups()) == before


def test_cutouts_must_lie_inside_and_not_overlap(win, bridge, plan):
    ell = {"subject": "L", "points": [[100, 100], [460, 100], [460, 208], [280, 208], [280, 388], [100, 388]]}
    refused("measure_area", "outside its area", page=1, items=[{**ell, "cutouts": [corners(320, 250, 400, 320)]}])
    refused("measure_area", "outside its area", page=1, items=[{**ell, "cutouts": [corners(260, 150, 320, 230)]}])
    for second in (corners(150, 150, 230, 230), corners(118, 118, 172, 172), corners(130, 130, 150, 150)):
        refused("measure_area", "overlap", page=1,
                items=[{**ell, "cutouts": [corners(118, 118, 172, 172), second]}])
    assert win.doc.markups() == []
    # holes may touch the outline and each other
    out = call("measure_area", page=1, items=[{**ell, "cutouts": [corners(100, 100, 172, 172),
                                                                  corners(172, 100, 244, 172)]}])
    assert out["results"][0]["value"] == 220 - 32


def test_fill_area_checks_the_scale_of_the_whole_region(win, bridge, tmp_path):
    path = tmp_path / "detail.pdf"
    d = fitz.open()
    d.new_page(width=600, height=400).draw_rect((100, 100, 500, 300), width=2)
    d.save(path)
    call("open_document", path=str(path))
    # a calibrated detail in one corner; the click is inside it but the filled room is centred outside it
    win.doc.add_viewport(0, (90, 90, 180, 180), Scale.from_ratio(1, 1, "ft"))
    refused("fill_area", "no scale", page=1, items=[{"subject": "a", "point": [120, 120]}])
    assert win.doc.markups() == []
    call("set_scale", paper_inches=1, real_length=10, unit="ft", page=1)
    out = call("fill_area", page=1, items=[{"subject": "a", "point": [120, 120]}])["results"][0]
    assert out["value"] == pytest.approx(400 * 200 / 7.2 ** 2, rel=.05) and out["warnings"]


def test_a_failed_change_keeps_our_undo_history(win, bridge, plan, monkeypatch):
    call("place_counts", page=1, points=[[100, 100]], group="A")
    monkeypatch.setattr(Document, "add_area", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    refused("measure_area", "boom", page=1, items=[{"subject": "a", "points": corners(72, 162, 360, 396)}])
    assert call("undo")["undone"] and win.doc.markups() == []


def test_typing_in_the_properties_panel_is_not_overwritten(win, bridge, plan, monkeypatch):
    monkeypatch.setattr(W.QLineEdit, "hasFocus", lambda self: self is win.p_subject)
    win.p_subject.setModified(True)
    refused("place_counts", "typing", page=1, points=[[10, 10]], group="x")


def test_ids_are_never_reused(win, bridge, plan):
    a = call("place_counts", page=1, points=[[100, 100]], group="A")["ids"][0]
    call("undo")
    b = call("place_counts", page=2, points=[[100, 100]], group="B")["ids"][0]   # may get the same xref back
    refused("delete_markups", "stale", ids=[a])
    refused("update_markup", "stale", markup_id=a, subject="x")
    refused("delete_markups", "stale", ids=[b, a])
    assert len(win.doc.markups()) == 1
    # a markup the user made: an id that stops working when the object changes
    win.doc.add_count(0, (200, 200), group="Mine")
    win.cv.select(win.doc.markups()[0])
    listed = call("list_markups")["markups"]
    mine = next(m for m in listed if m["subject"] == "Mine")
    assert not mine["made_by_claude"] and mine["value"] == 1
    new = call("update_markup", markup_id=mine["id"], subject="Renamed", comment="c", status="Accepted",
               color="#ff0000")
    assert new["subject"] == "Renamed" and new["status"] == "Accepted"
    win.doc.markups()[0].move(5, 5)
    refused("delete_markups", "stale", ids=[new["id"]])
    assert call("delete_markups", ids=[b])["deleted"] == 1
    refused("delete_markups", "stale", ids=[b])
    # ids survive saving (which renumbers objects) and undo
    c = call("place_counts", page=3, points=[[300, 300]], group="C")["ids"][0]
    win.doc.save(str(plan))
    assert any(m["id"] == c for m in call("list_markups")["markups"])
    refused("delete_markups", "stale", ids=["000000000000:" + c.split(":")[1]])
    assert call("delete_markups", ids=[c])["deleted"] == 1
    call("undo")
    assert call("update_markup", markup_id=c, comment="still here")["comment"] == "still here"


def test_markup_types_text_and_render(win, bridge, plan):
    items = [{"type": "rectangle", "rect": [100, 100, 150, 130], "subject": "Check"},
             {"type": "cloud", "rect": [200, 100, 300, 160], "comment": "verify"},
             {"type": "text", "rect": [320, 100, 450, 130], "text": "Hold"},
             {"type": "callout", "rect": [460, 100, 600, 130], "text": "See detail", "tip": [500, 200]},
             {"type": "highlight", "rect": [40, 30, 300, 60]},
             {"type": "note", "point": [700, 100], "text": "ask"}]
    out = call("add_markup", page=1, items=items)["results"]
    assert len(out) == 6 and "leader_id" in out[3] and len(win.doc.markups()) == 7 and len(win.doc._undo) == 1
    refused("add_markup", "takes", page=1, items=[{"type": "rectangle", "rect": [1, 1, 9, 9], "tip": [1, 1]}])
    call("delete_markups", ids=[out[3]["id"], out[3]["leader_id"]])
    assert len(win.doc.markups()) == 5
    call("undo")
    call("undo")
    assert win.doc.markups() == []
    words = call("get_page_text", page=1, clip=[0, 0, 400, 80])["words"]
    assert any(w[4] == "RIVERBEND" for w in words)
    r = call("render_page", page=1, clip=[72, 162, 360, 396], max_px=600)
    png = base64.b64decode(r["png"])
    pix = fitz.Pixmap(png)
    assert (pix.width, pix.height) == (r["width_px"], r["height_px"]) and max(pix.width, pix.height) <= 600
    assert r["clip"][0] == pytest.approx(72, abs=r["points_per_pixel"])
    assert r["clip"][3] == pytest.approx(396, abs=2 * r["points_per_pixel"])


def test_rotated_page(win, bridge, tmp_path):
    path = tmp_path / "rotated.pdf"
    d = fitz.open()
    p = d.new_page(width=400, height=300)
    p.draw_line((10, 50), (190, 50), width=2)
    p.insert_text((200, 100), "HELLO")
    p.set_rotation(90)
    d.save(path)
    call("open_document", path=str(path))
    seg = call("get_vectors", page=1, clip=[0, 0, 300, 400])["lines"][0]
    assert seg[:4] == [250, 10, 250, 190]
    word = call("get_page_text", page=1)["words"][0]
    assert word[0] < 200 < word[2] + 10 and word[1] == pytest.approx(200, abs=1)
    call("set_scale", paper_inches=1, real_length=1, unit="ft", all_pages=True)
    out = call("measure_length", page=1, items=[{"subject": "L", "points": [seg[:2], seg[2:4]]}])
    assert out["results"][0]["value"] == 2.5
    assert call("list_markups")["markups"][0]["rect"][0] == pytest.approx(250, abs=3)


@pytest.mark.parametrize("rotation, corner", [
    (0, lambda x, y: (x, y)), (90, lambda x, y: (300 - y, x)),
    (180, lambda x, y: (400 - x, 300 - y)), (270, lambda x, y: (y, 400 - x))])
def test_slanted_box_on_a_turned_page(win, bridge, tmp_path, rotation, corner):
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


def test_lights_are_found_and_counted(win, bridge, plan):
    found = call("find_symbols", page=3, box=[119, 240, 169, 264])
    centres = sorted((round(m["point"][0]), round(m["point"][1])) for m in found["matches"])
    assert found["count"] == 18 and found["already_counted"] == 0
    assert all(abs(a - b) <= 1 and abs(c - d) <= 1 for (a, c), (b, d) in zip(centres, LIGHTS))
    assert win.doc.markups() == []
    # another of our changes in between keeps the search usable; a change by the user does not
    call("place_counts", page=1, points=[[10, 10]], group="Other")
    placed = call("place_symbol_counts", search_id=found["search_id"], group="Light", exclude=[0])
    assert placed["placed"] == 17 and len(win.doc.markups()) == 18
    assert call("takeoff_summary")["groups"][0]["quantity"] == 17
    again = call("find_symbols", page=3, box=[119, 240, 169, 264])
    assert again["already_counted"] == 17
    win.doc.add_count(0, (20, 20))
    refused("place_symbol_counts", "changed since the search", search_id=again["search_id"], group="Light")
    refused("place_symbol_counts", "unknown search_id", search_id="nope", group="Light")


def test_no_overwrite_exports(win, bridge, plan, tmp_path):
    original = plan.read_bytes()
    call("measure_area", page=1, items=[{"subject": "=A1", "points": corners(72, 162, 360, 396)}])
    for name in ("t.xlsx", "t.csv"):
        out = str(tmp_path / name)
        assert call("export_takeoff", path=out)["rows"] == 1
        data = pathlib.Path(out).read_bytes()
        refused("export_takeoff", "already exists", path=out)
        assert pathlib.Path(out).read_bytes() == data
    with open(tmp_path / "t.csv", encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f))[1][2] == "'=A1"
    copy = tmp_path / "copy.pdf"
    call("save_copy", path=str(copy))
    assert len(Document(str(copy)).markups()) == 1
    refused("save_copy", "already exists", path=str(copy))
    refused("save_copy", "already exists", path=str(plan))
    refused("save_copy", "absolute", path="copy.pdf")
    refused("save_copy", "folder does not exist", path=str(tmp_path / "no" / "c.pdf"))
    refused("save_copy", "ending in", path=str(tmp_path / "c.txt"))
    assert plan.read_bytes() == original and win.doc.path == str(plan) and win.doc.modified


def test_save_copy_keeps_encryption(win, bridge, tmp_path):
    path, copy = tmp_path / "locked.pdf", tmp_path / "locked-copy.pdf"
    d = fitz.open()
    d.new_page()
    d.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    win.open(str(path), password="o")
    call("place_counts", page=1, points=[[50, 50]], group="x")
    call("save_copy", path=str(copy))
    out = fitz.open(copy)
    assert out.needs_pass and out.authenticate("o") and len(list(out[0].annots())) == 1


def test_documents(win, bridge, plan, tmp_path):
    other = tmp_path / "other.pdf"
    d = fitz.open()
    d.new_page()
    d.save(other)
    first = call("list_documents")["documents"][0]["document"]
    second = call("open_document", path=str(other))["document"]
    assert call("open_document", path=str(other))["document"] == second and win.tabs.count() == 2
    # writing to a document that is not in front does not move the user
    call("place_counts", page=1, points=[[100, 100]], group="x", document=first)
    assert win.tabs.currentIndex() == 1 and win.tabs.tabText(0).startswith("*") and not win.doc.modified
    call("activate_document", document=first)
    assert win.tabs.currentIndex() == 0
    call("goto", page=3)
    assert win.cv.current_page() == 2


def test_what_only_the_quick_app_does(win, bridge, tmp_path):
    path = tmp_path / "plan.pdf"
    path.write_bytes(PLAN.read_bytes())
    call("open_document", path=str(path))
    refused("edit_pages", "the new OpenRevu only", action="delete", pages=[1])
    refused("print_document", "needs the new OpenRevu")
    refused("list_stamps", "the new OpenRevu only")
    refused("place_stamp", "the new OpenRevu only", page=1, stamp="builtin:Void", point=[100, 100])
    assert not [m for m in sys.modules if m.startswith(("openrevu.quick", "PySide6"))]
    assert win.doc.page_count == 3 and not win.doc.modified


# ---------- the stdio server ----------
def test_server_module_needs_neither_qt_nor_pymupdf():
    code = ("import sys; from openrevu import mcp_server; mcp_server.build_server(); "
            "print([m for m in ('PyQt5', 'pymupdf', 'fitz', 'numpy') if m in sys.modules])")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "[]", r.stderr


def test_end_to_end_over_stdio(win, tmp_path):
    from mcp import Client, StdioServerParameters

    path = tmp_path / "plan.pdf"
    path.write_bytes(PLAN.read_bytes())
    bridge = McpBridge(win)
    server = StdioServerParameters(command=sys.executable, args=["-m", "openrevu.mcp_server"], cwd=ROOT,
                                   env={"OPENREVU_MCP_DIR": str(tmp_path / "mcp"), "PYTHONPATH": str(ROOT)})

    async def session(step):
        async with Client(server) as client:
            return await step(client)

    async def closed(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        result = await client.call_tool("status", {})
        return tools, result, client.instructions

    tools, result, instructions = pump(lambda: asyncio.run(session(closed)))
    assert result.is_error and "Open OpenRevu and turn on the AI connection" in result.content[0].text
    assert "never" in instructions and "set_scale" in instructions
    assert tools["render_page"].annotations.read_only_hint and tools["delete_markups"].annotations.destructive_hint
    assert not tools["measure_area"].annotations.destructive_hint
    assert not any("save" == n or n == "save_document" for n in tools) and len(tools) == 35
    assert "cutouts" in json.dumps(tools["measure_area"].input_schema)

    assert bridge.start()
    try:
        async def takeoff(client):
            async def tool(name, **args):
                r = await client.call_tool(name, args)
                assert not r.is_error, r.content[0].text
                return r.content

            await tool("open_document", path=str(path))
            image, text = await tool("render_page", page=1, max_px=500)
            areas = await tool("measure_area", page=1, items=[
                {"subject": "Carpet", "points": corners(x0, 162, x1, 396)} for x0, x1 in ROOMS])
            found = json.loads((await tool("find_symbols", page=3, box=[119, 240, 169, 264]))[0].text)
            bad = await client.call_tool("measure_area", {"page": 9, "items": [
                {"subject": "a", "points": corners(1, 1, 9, 9)}]})
            return image, json.loads(text.text), json.loads(areas[0].text), found, bad

        image, view, areas, found, bad = pump(lambda: asyncio.run(session(takeoff)))
        assert image.type == "image" and image.mime_type == "image/png" and "points_per_pixel" in view
        assert sum(r["value"] for r in areas["results"]) == 676 and found["count"] == 18
        assert bad.is_error and "page must be between" in bad.content[0].text
        assert len(win.doc.markups()) == 3
    finally:
        bridge.stop()


def test_scale_is_known_for_the_sample():
    assert Document(str(PLAN)).default_scale == Scale.from_ratio(.25, 1, "ft")


def test_quantities_units_and_symbols(win, bridge, tmp_path):
    """12 pt = 1 ft, so the rooms below are 10 ft x 10 ft."""
    d = Document()
    d.doc.new_page(width=612, height=792)
    d.set_scale(Scale("ft", 1 / 12))
    path = str(tmp_path / "quantities.pdf")
    d.save(path)
    win.open(path)
    out = call("measure_length", page=1, items=[{"subject": "Wall", "points": [[100, 100], [220, 100]], "height": 8,
                                                 "openings": 20, "wall_sides": 2, "total_as": "wall area"}])
    row = out["results"][0]
    assert (row["kind"], row["value"], row["unit"]) == ("wall area", 120.0, "ft²")     # (10 x 8 - 20) x 2
    assert row["quantities"]["length"] == {"value": 10.0, "unit": "ft"}
    out = call("measure_area", page=1, items=[{"subject": "Roof", "points": corners(100, 200, 220, 320),
                                              "slope": "9:12"}])
    roof = out["results"][0]
    assert roof["value"] == 125.0 and roof["quantities"]["plan area"]["value"] == 100.0
    changed = call("set_measurement", markup_id=roof["id"], depth=1, total_as="volume", volume_unit="CY")
    assert (changed["measure"], changed["unit"], changed["value"]) == ("volume", "yd³", round(100 / 27, 4))
    assert call("set_units", area="sy", estimator_names=True)["units"] == {"area": "yd", "names": True}
    groups = {g["subject"]: g for g in call("takeoff_summary")["groups"]}
    assert (groups["Wall"]["kind"], groups["Wall"]["quantity"], groups["Wall"]["unit"]) == \
        ("wall area", round(120 / 9, 4), "SY")
    refused("set_measurement", "larger than the wall", markup_id=out["results"][0]["id"], height=1, openings=1000)
    refused("measure_area", "slope", page=1,
            items=[{"subject": "x", "points": corners(1, 1, 50, 50), "depth": 1, "slope": "1:12"}])
    refused("set_units", "not an area unit", area="CY")
    refused("set_measurement", "not a volume unit", markup_id=roof["id"], volume_unit="SY")
    refused("set_assembly", "not an area unit", name="a", subject="Roof", kind="area", unit="CY", material=1)
    refused("set_measurement", "unit", markup_id=roof["id"], length_unit="cubits")
    refused("set_units", "unit", length="cubits")
    assert call("set_assembly", name="ea", subject="Lamp", kind="count", unit="ea", material=2)["assemblies"]
    assert call("set_assembly", name="bend", subject="x", kind="angle", unit="deg", material=2)["assemblies"]
    assert call("place_counts", page=1, points=[[300, 300]], group="Lamp", symbol="star", size=16)["placed"] == 1
    mark = call("list_markups", subject="Lamp")["markups"][0]
    assert mark["kind"] == "Polygon" and mark["measure"] == "count" and mark["value"] == 1
