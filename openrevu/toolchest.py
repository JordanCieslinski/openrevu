"""Tool chest: reusable markup presets in named sets, saved as JSON.

Three files, so that an older version of OpenRevu still reads its tools and a busy one never rewrites the others:
toolchest.json (My Tools, as before), toolchest_sets.json (the other sets and the layout of the panel) and
toolchest_recent.json. A tool is the dictionary paste_markup reads, plus optional "mode": "draw"."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import uuid

import pymupdf as fitz

from . import markup_shapes as ms
from . import tool_look
from ._util import replace_file, undo_step
from .core import PARENT_KEY, Scale, _xget
from .markup_shapes import copy_markup, paste_markup
from .measurement_tools import describe
from .selection import GROUP_KEY

# kinds that paste_markup can make again
_COPYABLE_TOO = ("Highlight", "Underline", "StrikeOut", "Squiggly", "Stamp")

DEFAULT_PATH = os.path.join(os.path.expanduser("~"), ".config", "openrevu", "toolchest.json")
MY, RECENT = "my", "recent"
RECENT_LIMIT = 12
VERSION = 1
VIEWS = ("list", "grid")


def snapshot(markup) -> dict:
    """copy_markup for the clipboard and the tool chest. ValueError for a markup that could not be made again."""
    if any(_xget(markup.d.doc, markup.xref, key) for key in (PARENT_KEY, "IRT")):
        raise ValueError("a label or reply cannot be copied on its own")
    if markup.kind in _COPYABLE_TOO:
        return copy_markup(markup)
    if not markup.can_copy:
        describe(markup)            # refuses anything that is not a measurement it knows
    return copy_markup(markup)


def tool_snapshot(markup) -> dict:
    """snapshot, with what a tool keeps and the clipboard does not: custom fields, and a measurement's line style."""
    d = snapshot(markup)
    if "measurement" in d:
        a = markup.annot
        d["dashes"], d["ends"] = list(a.border.get("dashes") or ()), list(a.line_ends or (0, 0))
    else:
        custom = markup.custom()
        if custom:
            d["custom"] = custom
            d["column_types"] = {c["name"]: c["type"] for c in markup.d.columns if c["name"] in custom}
    return d


def group_snapshot(markups) -> dict:
    """One tool from several markups of a page. A Cloud+ counts as one markup."""
    markups = ms.without_parts(markups)
    if len(markups) == 1:
        return tool_snapshot(markups[0])
    if len({m.page_no for m in markups}) != 1:
        raise ValueError("select markups on one page")
    if sum(bool(ms.cloud_part(m, "cloudbox")) for m in markups) > 1:
        raise ValueError("two Cloud+ markups cannot be in one group")
    order = {m.xref: i for i, m in enumerate(markups[0].d.markups(page_no=markups[0].page_no))}
    parts = [tool_snapshot(m) for m in sorted(markups, key=lambda m: order.get(m.xref, 0))]
    box = fitz.Rect(parts[0]["rect"])
    for p in parts[1:]:
        box |= fitz.Rect(p["rect"])
    return {"kind": "Group", "subject": "Group", "comment": "", "rect": list(box), "parts": parts}


def _finish_paste(doc, m, data):
    """What paste_markup does not restore."""
    if "measurement" in data:
        a = m.annot
        if data.get("dashes"):
            a.set_border(style="D", dashes=data["dashes"])
        ends = data.get("ends")
        if a.type[1] in ("Line", "PolyLine") and ends and any(ends):
            a.set_line_ends(*ends)
        if data.get("dashes") or (ends and any(ends)):
            a.update()
        return
    for col in doc.columns:
        name = col["name"]
        value = data.get("custom", {}).get(name)
        if value is not None and data.get("column_types", {}).get(name) == col["type"] \
                and (col["type"] != "choice" or value in col["choices"]):
            m.set_custom(name, value)


def place_tool(doc, pno, at, data) -> list:
    """Make the tool's markups with the top left of the tool on `at`. One undo step. Returns the new markups."""
    parts = data.get("parts") or [data]
    offset = (at[0] - data["rect"][0], at[1] - data["rect"][1])
    with undo_step(doc):
        made = []
        for part in parts:
            m = paste_markup(doc, pno, part, offset)
            _finish_paste(doc, m, part)
            made.append(m.xref)
        if len(parts) > 1:
            group = f"({uuid.uuid4().hex})"
            page = doc._page(pno)
            for x in made:
                annot = page.load_annot(x)
                for y in {x, *(a.xref for a in ms._parts(page, annot).values())}:
                    doc.doc.xref_set_key(y, GROUP_KEY, group)
    found = {m.xref: m for m in doc.markups(page_no=pno)}
    return [found[x] for x in made]


class ToolChest:
    def __init__(self, path: str | None = None):
        if path is None and not os.environ.get("OPENREVU_NO_SETTINGS"):
            path = DEFAULT_PATH
        self.path = path                  # None: kept in memory only
        self.items: dict[str, dict] = {}  # My Tools
        self.problems: list[str] = []     # what to tell the user about damaged files
        self.sets: dict[str, dict] = {}
        self.order: list[str] = [RECENT, MY]
        self.active = MY
        self.recent_on = True
        self.note = ""                    # about the last placement
        self._locked: dict[str, str] = {}
        self._load()

    # ---------- files ----------
    def _file(self, suffix):
        root, ext = os.path.splitext(self.path)
        return f"{root}_{suffix}{ext or '.json'}"

    def _set_aside(self, path, why, *, copy=False):
        new, n = f"{path}.damaged-{time.strftime('%Y%m%d-%H%M%S')}", 2
        while os.path.exists(new):
            new, n = f"{new}-{n}", n + 1
        try:
            shutil.copy2(path, new) if copy else replace_file(path, new)
        except OSError:
            self._locked[path] = f"{path} is damaged and could not be set aside, so it will not be written."
            self.problems.append(self._locked[path])
        else:
            self.problems.append(f"{why} A copy of it is at {new}.")

    def _read(self, path):
        if not os.path.exists(path):
            return None
        try:
            with open(path, "rb") as f:
                data = json.loads(f.read().decode("utf-8-sig", "replace"))
            if not isinstance(data, dict):
                raise ValueError("not a dictionary")
        except OSError as e:
            self._locked[path] = f"{path} could not be read ({e.strerror}), so it will not be written."
            self.problems.append(self._locked[path])
            return None
        except (ValueError, RecursionError):
            self._set_aside(path, f"{os.path.basename(path)} was damaged.")
            return None
        if isinstance(data.get("version"), int) and data["version"] > VERSION:
            self._locked[path] = f"{path} was written by a newer OpenRevu, so it will not be changed."
            self.problems.append(self._locked[path])
        return data

    def _tools(self, raw, path) -> dict:
        if not isinstance(raw, dict):
            raw, bad = {}, raw is not None
        else:
            bad = False
        good = {str(k): v for k, v in raw.items() if _is_tool(v)}
        if bad or len(good) != len(raw):
            self._set_aside(path, f"Some tools in {os.path.basename(path)} were damaged.", copy=True)
        return good

    def _load(self):
        if not self.path:
            return
        main = self._read(self.path)
        if main is not None:
            self.items = self._tools(main, self.path)
        side_path = self._file("sets")
        side = self._read(side_path) or {}
        for sid, meta in (side.get("sets") if isinstance(side.get("sets"), dict) else {}).items():
            if not isinstance(meta, dict):
                continue
            clean = {k: meta[k] for k in ("collapsed", "hidden") if isinstance(meta.get(k), bool)}
            if isinstance(meta.get("name"), str):
                clean["name"] = meta["name"]
            if meta.get("view") in VIEWS:
                clean["view"] = meta["view"]
            scale = _scale(meta.get("scale"))
            if scale:
                clean["scale"] = scale
            if sid not in (MY, RECENT):
                clean["tools"] = self._tools(meta.get("tools"), side_path)
                clean.setdefault("name", "Tools")
            self.sets[sid] = clean
        order = [s for s in side.get("order", []) if isinstance(s, str)] if isinstance(side.get("order"), list) else []
        known = [s for s in order if s in self.sets or s in (MY, RECENT)]
        self.order = list(dict.fromkeys([*known, RECENT, MY, *self.sets]))
        if side.get("active") in self.order:
            self.active = side["active"]
        # before there were sets, My Tools was listed by name
        names = side.get("my_order") if isinstance(side.get("my_order"), list) else sorted(self.items)
        self.items = {n: self.items[n] for n in dict.fromkeys([*(n for n in names if n in self.items), *self.items])}
        recent = self._read(self._file("recent")) or {}
        self.recent_on = recent.get("on", True) is not False
        tools = self._tools(recent.get("tools", {}), self._file("recent"))
        names = recent.get("order") if isinstance(recent.get("order"), list) else list(tools)
        self._meta(RECENT)["tools"] = {n: tools[n] for n in names if n in tools}

    def _write(self, path, data):
        if path in self._locked:
            raise OSError(self._locked[path])
        folder = os.path.dirname(path) or "."
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".toolchest-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            replace_file(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def save(self) -> None:
        """Write My Tools and the sets."""
        if not self.path:
            return
        sets = {sid: {k: v for k, v in meta.items() if sid != RECENT or k != "tools"} for sid, meta in self.sets.items()}
        self._write(self.path, self.items)
        self._write(self._file("sets"), {"version": VERSION, "order": self.order, "active": self.active,
                                         "my_order": list(self.items), "sets": sets})

    def save_recent(self) -> None:
        if self.path:
            tools = self.tools(RECENT)
            self._write(self._file("recent"), {"version": VERSION, "on": self.recent_on, "order": list(tools),
                                               "tools": tools})

    # ---------- sets ----------
    def _meta(self, sid) -> dict:
        if sid not in self.sets:
            if sid not in (MY, RECENT):
                raise KeyError("there is no such tool set any more")
            self.sets[sid] = {"tools": {}} if sid == RECENT else {}
        return self.sets[sid]

    def tools(self, sid=MY) -> dict:
        return self.items if sid == MY else self._meta(sid).setdefault("tools", {})

    def set_name(self, sid) -> str:
        return self._meta(sid).get("name") or {MY: "My Tools", RECENT: "Recent Tools"}.get(sid, "Tools")

    def get(self, sid, key, default=None):
        return self._meta(sid).get(key, default)

    def set(self, sid, key, value) -> None:
        """Change "collapsed", "hidden", "view" or "scale" (a Scale or None) of a set."""
        meta = self._meta(sid)
        if key == "scale":
            value = value and value.to_dict()
        if value is None:
            meta.pop(key, None)
        else:
            meta[key] = value
        self.save()

    def set_active(self, sid) -> None:
        self._meta(sid)
        self.active = sid
        self.save()

    def user_sets(self) -> list:
        """Ids of the sets a tool can be put into, in order."""
        return [s for s in self.order if s != RECENT]

    def _set_title(self, name, skip=None) -> str:
        name = " ".join(str(name).split())[:80] or "Tools"
        taken = {self.set_name(s).casefold() for s in self.order if s != skip}
        final, n = name, 2
        while final.casefold() in taken:
            final, n = f"{name} ({n})", n + 1
        return final

    def new_set(self, name) -> str:
        sid = uuid.uuid4().hex[:12]
        self.sets[sid] = {"name": self._set_title(name), "tools": {}}
        self.order.append(sid)
        self.save()
        return sid

    def rename_set(self, sid, name) -> None:
        if sid == RECENT:
            raise ValueError("Recent Tools cannot be renamed")
        self._meta(sid)["name"] = self._set_title(name, skip=sid)
        self.save()

    def delete_set(self, sid) -> None:
        if sid in (MY, RECENT):
            raise ValueError(f"{self.set_name(sid)} cannot be deleted. It can be hidden.")
        del self.sets[sid]
        self.order.remove(sid)
        if self.active == sid:
            self.active = MY
        self.save()

    def move_set(self, sid, before=None) -> None:
        """Put a set before another one, or last."""
        if sid == before:
            return
        self.order.remove(sid)
        self.order.insert(self.order.index(before) if before in self.order else len(self.order), sid)
        self.save()

    # ---------- tools ----------
    def free_name(self, sid, name) -> str:
        name = " ".join(str(name).split())[:120] or "Tool"
        final, n = name, 2
        while final in self.tools(sid):
            final, n = f"{name} ({n})", n + 1
        return final

    def _insert(self, sid, name, data, before=None) -> None:
        tools = self.tools(sid)
        items = [(k, v) for k, v in tools.items() if k != name]
        at = next((i for i, (k, _) in enumerate(items) if k == before), len(items))
        items.insert(at, (name, data))
        tools.clear()
        tools.update(items)

    def add_tool(self, sid, name, data) -> str:
        name = self.free_name(sid, name)
        self.tools(sid)[name] = data
        self.save()
        return name

    @staticmethod
    def can_add(markup) -> bool:
        """Chest eligibility is deliberately independent of clipboard eligibility."""
        try:
            snapshot(markup)
        except (ValueError, TypeError, OverflowError, RuntimeError):
            return False
        return True

    def add(self, name: str, markup) -> None:
        self.items[name] = tool_snapshot(markup)
        self.save()

    def remove(self, name: str, sid: str = MY) -> None:
        del self.tools(sid)[name]
        self.save_recent() if sid == RECENT else self.save()

    def rename_tool(self, sid, old, new) -> str:
        if new == old:
            return old
        tools = self.tools(sid)
        data = tools[old]
        new = self.free_name(sid, new)
        items = [(new if k == old else k, v) for k, v in tools.items()]
        tools.clear()
        tools.update(items)
        tools[new] = data
        self.save_recent() if sid == RECENT else self.save()
        return new

    def transfer(self, src, name, dst, *, copy=False, before=None) -> str:
        """Move or copy a tool to the set `dst`, ahead of the tool `before` or at the end. Returns its name there."""
        if dst == RECENT and src != RECENT:
            raise ValueError("Recent Tools fills itself")
        data = self.tools(src)[name]
        if src == dst and not copy:
            if before != name:
                self._insert(dst, name, data, before)
                self.save_recent() if dst == RECENT else self.save()
            return name
        new = self.free_name(dst, name)
        self._insert(dst, new, json.loads(json.dumps(data)), before)
        self.save()                                     # the tool is safe before it leaves where it was
        if not copy:
            self.remove(name, src)
        return new

    def set_mode(self, sid, name, mode) -> None:
        """"draw": a new markup with the tool's look. "copy": the markup itself."""
        data = self.tools(sid)[name]
        if mode == "draw":
            if not tool_look.canvas_tool(data):
                raise ValueError("this tool can only place a copy")
            data["mode"] = "draw"
        else:
            data.pop("mode", None)
        self.save_recent() if sid == RECENT else self.save()

    # ---------- recent ----------
    def record(self, data) -> None:
        if not self.recent_on:
            return
        tools = self.tools(RECENT)
        look = tool_look.look_key(data)
        same = [n for n, d in tools.items() if tool_look.look_key(d) == look]
        data = dict(data)
        if same:
            name = same[0]
            if tools[name].get("mode") == "draw":
                data["mode"] = "draw"
            for n in same:
                del tools[n]
        else:
            name = self.free_name(RECENT, data.get("subject") or data.get("measurement") or data["kind"])
        items = [(name, data), *tools.items()][:RECENT_LIMIT]
        tools.clear()
        tools.update(items)
        self.save_recent()

    def set_recent_on(self, on) -> None:
        self.recent_on = bool(on)
        if not on:
            self.tools(RECENT).clear()
        self.save_recent()

    # ---------- placing ----------
    def place(self, doc, name: str, pno: int, at, sid: str = MY) -> object:
        """Place the saved markup so that its top-left lands on `at`, resized to the page's scale if the set has one."""
        data, self.note = self.tools(sid)[name], ""
        scale = _scale(self.get(sid, "scale"))
        if scale:
            factor = tool_look.scale_factor(doc, pno, at, Scale.from_dict(scale))
            if factor is None:
                self.note = "This page has no scale, so the tool was placed at its saved size."
            else:
                data = tool_look.scaled(data, factor)
        self.placed = json.loads(json.dumps(data))      # as it went on the page: what Recent Tools keeps
        return place_tool(doc, pno, at, data)[0].annot

    # ---------- files of other programs ----------
    def import_btx(self, path: str, *, new_set: bool = False):
        """Add the tools of a Bluebeam tool set (.btx), to My Tools or to a set of their own. Returns an ImportResult.
        See openrevu.btx for what is supported."""
        from .btx import ImportResult, read_btx
        title, tools, skipped = read_btx(path)
        res = ImportResult(title=title, skipped=skipped)
        sid = MY
        if new_set and tools:
            sid = self.new_set(title or os.path.splitext(os.path.basename(path))[0])
        for name, tool in tools:
            final = self.free_name(sid, name)
            self.tools(sid)[final] = tool
            res.imported.append(final)
        if res.imported:
            self.save()
        res.set_id = sid if res.imported else None
        return res


def _is_tool(v) -> bool:
    return (isinstance(v, dict) and isinstance(v.get("kind"), str) and isinstance(v.get("rect"), list)
            and len(v["rect"]) == 4)


def _scale(d):
    """A stored scale as a clean dictionary, or None."""
    try:
        s = Scale.from_dict(d)
        return s.to_dict() if 0 < s.unit_per_pt < 1e6 else None
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
