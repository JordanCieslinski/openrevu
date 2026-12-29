"""Export and import tool sets as OpenRevu tool set files (.ortools, JSON).

A file from somebody else is untrusted: its size is limited, only known keys are kept, every value is checked, and
each tool is tried on a blank page before it is accepted. Nothing in a file is ever run."""
from __future__ import annotations

import json
import math
import os
import tempfile

from . import tool_look
from ._util import replace_file
from .btx import ImportResult
from .core import Scale

FORMAT = "openrevu-tool-set"
VERSION = 1
SUFFIX = ".ortools"
FILTER = f"OpenRevu tool sets (*{SUFFIX});;All files (*)"
MAX_FILE = 20_000_000
MAX_TOOLS = 1000
MAX_TEXT = 20_000
MAX_ART = 6_000_000          # base64 text of a stamp's artwork
MAX_LIST = 50_000
MAX_DEPTH = 10
MAX_NUMBER = 1_000_000.0
MAX_SIDE = 14_400.0          # the largest PDF page, in points
KINDS = {"Square", "Circle", "Line", "PolyLine", "Polygon", "Ink", "FreeText", "Text", "Highlight", "Underline",
         "StrikeOut", "Squiggly", "Stamp", "Group"}
KEYS = {"kind", "subject", "comment", "rect", "opacity", "stroke", "fill", "width", "vertices", "arrow", "shape",
        "quads", "art", "rotation", "size", "inset", "dashes", "ends", "measurement", "label", "cutouts", "custom",
        "column_types", "depth", "unit", "edge", "mode", "parts", "symbol", "number", "qty", "turn"}


def export_set(path: str, name: str, tools: dict, scale: dict | None = None) -> None:
    data = {"format": FORMAT, "version": VERSION, "name": name, "scale": scale,
            "tools": [{"name": n, "tool": t} for n, t in tools.items()]}
    fd, tmp = tempfile.mkstemp(prefix=".toolset-", suffix=".tmp", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        replace_file(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _no_constant(name):
    raise ValueError(f"{name} is not a number")


def _check(value, depth=0, limit=MAX_TEXT):
    if depth > MAX_DEPTH:
        raise ValueError("the data is nested too deeply")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or abs(value) > MAX_NUMBER:
            raise ValueError("a number is out of range")
    elif isinstance(value, str):
        if len(value) > limit:
            raise ValueError("a text is too long")
    elif isinstance(value, list):
        if len(value) > MAX_LIST:
            raise ValueError("a list is too long")
        for v in value:
            _check(v, depth + 1)
    elif isinstance(value, dict):
        if len(value) > 100:
            raise ValueError("a dictionary is too large")
        for k, v in value.items():
            _check(k)
            _check(v, depth + 1, MAX_ART if k == "art" else MAX_TEXT)
    else:
        raise ValueError("a value of an unknown type")


def _numbers(v, *sizes):
    return isinstance(v, list) and len(v) in sizes and all(type(x) in (int, float) for x in v)


def clean_tool(tool, *, part=False) -> dict:
    """The tool with only the keys OpenRevu knows. ValueError if it is not usable."""
    if not isinstance(tool, dict):
        raise ValueError("this is not a tool")
    _check(tool)
    d = {k: v for k, v in tool.items() if k in KEYS}
    if d.get("kind") not in KINDS:
        raise ValueError("this kind of markup is not known")
    r = d.get("rect")
    if not _numbers(r, 4) or abs(r[2] - r[0]) > MAX_SIDE or abs(r[3] - r[1]) > MAX_SIDE:
        raise ValueError("the size of the tool is not usable")
    for key in ("subject", "comment"):
        if not isinstance(d.setdefault(key, ""), str):
            raise ValueError(f"the {key} is not a text")
    for key in ("stroke", "fill"):
        v = d.get(key)
        if v not in (None, []) and not (_numbers(v, 1, 3, 4) and all(0 <= c <= 1 for c in v)):
            raise ValueError("a colour is not usable")
    if d.pop("mode", None) == "draw":
        d["mode"] = "draw"
    if d["kind"] == "Group":
        parts = d.get("parts")
        if part or not isinstance(parts, list) or not 1 <= len(parts) <= 200:
            raise ValueError("the group is not usable")
        d["parts"] = [clean_tool(p, part=True) for p in parts]
    else:
        d.pop("parts", None)
    return d


def _trial(data):
    """Make the tool on a blank page: what cannot be made now could never be placed."""
    d, _made = tool_look._scratch(data)
    d.render(0, 0.2)


def import_tools(path: str) -> tuple:
    """(set name, scale dictionary or None, {name: tool}, ImportResult). ValueError if the file is not usable."""
    if os.path.getsize(path) > MAX_FILE:
        raise ValueError("this file is far larger than a tool set")
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(MAX_FILE + 1).decode("utf-8-sig"), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise ValueError("this is not a readable tool set file") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("tools"), list):
        raise ValueError("this is not an OpenRevu tool set file")
    if data.get("version") != VERSION:
        raise ValueError("this tool set was made by a different version of OpenRevu and cannot be read")
    if len(data["tools"]) > MAX_TOOLS:
        raise ValueError(f"a tool set can hold at most {MAX_TOOLS} tools")
    name = data.get("name")
    name = name[:80] if isinstance(name, str) and name.strip() else os.path.splitext(os.path.basename(path))[0]
    try:
        scale = Scale.from_dict(data["scale"]).to_dict() if data.get("scale") else None
    except (ValueError, TypeError, KeyError):
        scale = None
    tools, res = {}, ImportResult(title=name)
    for i, entry in enumerate(data["tools"], 1):
        label = f"Tool {i}"
        try:
            if not isinstance(entry, dict):
                raise ValueError("this is not a tool")
            given = entry.get("name")
            label = given[:120] if isinstance(given, str) and given.strip() else label
            tool = clean_tool(entry.get("tool"))
            _trial(tool)
        except ValueError as e:
            res.skipped.append((label, str(e)))
        except Exception:  # noqa: BLE001 - a hostile file can fail in many ways; it must only lose that tool
            res.skipped.append((label, "OpenRevu could not make this markup"))
        else:
            final, n = label, 2
            while final in tools:
                final, n = f"{label} ({n})", n + 1
            tools[final] = tool
            res.imported.append(final)
    return name, scale, tools, res
