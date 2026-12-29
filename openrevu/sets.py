"""A set: several PDF files seen as one list of sheets. Qt-free.

The set file is small JSON with paths relative to it. It comes from others, so it is read with care, and a file
that is missing stays in the set."""
from __future__ import annotations

import datetime
import json
import os
import unicodedata
from dataclasses import dataclass, field

from . import page_clip
from ._util import replace_file
from .batch_files import temp_beside
from .core import Document
from .filesafety import PasswordRequired

EXTENSION = ".orset"
MAX_BYTES = 1_000_000
MAX_FILES = 2000


@dataclass
class Entry:
    path: str              # full path
    category: str = ""


@dataclass
class Set:
    path: str
    name: str = ""
    files: list = field(default_factory=list)

    def add(self, path, category="") -> bool:
        given = path
        path = os.path.normpath(os.path.abspath(path))
        if not path.lower().endswith(".pdf") or _elsewhere(given, self.path) or _elsewhere(path, self.path):
            raise ValueError("only PDF files on this computer can be in a set")
        if any(os.path.normcase(e.path) == os.path.normcase(path) for e in self.files):
            return False
        if len(self.files) >= MAX_FILES:
            raise ValueError(f"a set can hold {MAX_FILES} files")
        self.files.append(Entry(path, category))
        return True

    def remove(self, path):
        self.files = [e for e in self.files if os.path.normcase(e.path) != os.path.normcase(path)]


def _network(path: str) -> bool:
    return path.replace("\\", "/").startswith("//") or "://" in path


def _elsewhere(full: str, set_path: str) -> bool:
    """A network place other than the share the set itself is on."""
    def share(p):
        return os.path.normcase(os.path.splitdrive(os.path.normpath(p))[0])
    return _network(full) and not (_network(set_path) and share(full) and share(full) == share(set_path))


def _text(value, limit=200, what="a name"):
    if not isinstance(value, str) or len(value) > limit or any(unicodedata.category(c) in ("Cc", "Cs") for c in value):
        raise ValueError(f"the set file has {what} that cannot be used")
    return value


def read(path: str) -> Set:
    with open(path, "rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("that is too large for a set file")
    try:
        raw = json.loads(data.decode("utf-8"))
        if not isinstance(raw, dict) or raw.get("openrevu_set") != 1 or not isinstance(raw.get("files"), list):
            raise ValueError
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ValueError("that is not an OpenRevu set file") from None
    if len(raw["files"]) > MAX_FILES:
        raise ValueError(f"the set lists more than {MAX_FILES} files")
    result = Set(os.path.abspath(path), _text(raw.get("name", "")))
    folder = os.path.dirname(result.path)
    for item in raw["files"]:
        if not isinstance(item, dict):
            raise ValueError("that is not an OpenRevu set file")
        name = _text(item.get("path"), 1000, "a file name")
        if not name or _network(name):                 # refused before anything looks for it
            raise ValueError("the set names a network address, which is not opened")
        full = os.path.normpath(os.path.join(folder, name))
        if _elsewhere(full, result.path) or not full.lower().endswith(".pdf"):
            raise ValueError("a set can only name PDF files on this computer")
        if all(os.path.normcase(e.path) != os.path.normcase(full) for e in result.files):
            result.files.append(Entry(full, _text(item.get("category", ""))))
    return result


def stored_path(target: str, set_path: str) -> str:
    try:
        return os.path.relpath(target, os.path.dirname(os.path.abspath(set_path))).replace("\\", "/")
    except ValueError:                                  # another drive
        return target.replace("\\", "/")


def write(value: Set) -> None:
    data = {"openrevu_set": 1, "name": value.name,
            "files": [{"path": stored_path(e.path, value.path), **({"category": e.category} if e.category else {})}
                      for e in value.files]}
    temp = temp_beside(value.path)
    try:
        with open(temp, "x", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
        replace_file(temp, value.path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


@dataclass
class Sheet:
    path: str
    page: int | None          # None: the file could not be read
    number: str = ""
    title: str = ""
    category: str = ""
    revision: str = ""
    date: str = ""
    state: str = ""
    order: int = 0            # place of the file in the set
    older: list = field(default_factory=list)


def _read_file(path):
    """[(number, title, discipline, revision, date)] or a reason."""
    try:
        doc = Document(path)
    except PasswordRequired:
        return "Locked"
    except Exception:
        return "Cannot be opened"
    try:
        out = []
        for i in range(doc.page_count):
            info = doc.sheet_info(i)
            revs = info["revisions"]
            last = revs[-1] if revs and isinstance(revs[-1], dict) else {}
            title = info["title"] or (info["number"] and doc._detect(i)[1])     # a stored number alone has no title
            out.append((info["number"], title, info["discipline"], str(last.get("rev", "")),
                        str(last.get("date", ""))))
        return out
    except Exception:
        return "Cannot be opened"
    finally:
        doc.doc.close()


def sheets(value: Set, cache: dict | None = None, progress=None) -> list:
    """Every sheet of every file, in the order of the set. A missing or unreadable file is one row."""
    cache = {} if cache is None else cache
    out = []
    for order, entry in enumerate(value.files):
        if progress:
            progress(order, len(value.files))
        name = os.path.splitext(os.path.basename(entry.path))[0]
        try:
            stat = os.stat(entry.path)
        except OSError:
            out.append(Sheet(entry.path, None, title=name, category=entry.category, state="Missing", order=order))
            continue
        key = (entry.path, stat.st_mtime_ns, stat.st_size)
        if key not in cache:
            cache[key] = _read_file(entry.path)
        rows = cache[key]
        if isinstance(rows, str):
            out.append(Sheet(entry.path, None, title=name, category=entry.category, state=rows, order=order))
            continue
        for page, (number, title, discipline, revision, date) in enumerate(rows):
            out.append(Sheet(entry.path, page, number, title, discipline or entry.category, revision, date,
                             order=order))
    return out


def _date(text):
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def stack(rows: list) -> list:
    """Sheets that share a number, as one: the latest, with the others in `older`. The latest is the one with the
    newest revision date if every one of them has a date, else the one from the file further down the set."""
    groups: dict = {}
    for i, sheet in enumerate(rows):
        key = sheet.number.strip().upper() if sheet.page is not None else ""
        groups.setdefault(key or ("", i), []).append(sheet)
    out = []
    for members in groups.values():
        dates = [_date(s.date) for s in members]
        dated = all(dates)
        members = sorted(members, key=lambda s: (_date(s.date) if dated else 0, s.order, s.page or 0), reverse=True)
        top = members[0]
        top.older = members[1:]
        out.append(top)
    return out


def _natural(text):
    import re
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", text) if t]


def arrange(rows: list, *, group="category", sort="order", text="") -> list:
    """[(group name, [latest sheets])] as the list shows them."""
    needle = text.strip().lower()
    found = []
    for sheet in stack(rows):
        hay = " ".join([sheet.number, sheet.title, sheet.category, sheet.revision, os.path.basename(sheet.path),
                        sheet.state]).lower()
        if needle in hay:
            found.append(sheet)
    keys = {"order": lambda s: (s.order, s.page or 0), "number": lambda s: (not s.number, _natural(s.number)),
            "title": lambda s: _natural(s.title), "revision": lambda s: (s.date, s.revision)}
    found.sort(key=keys[sort])
    groups: dict = {}
    for sheet in found:
        name = os.path.basename(sheet.path) if group == "file" else sheet.category or "No category"
        groups.setdefault((sheet.path if group == "file" else name), (name, []))[1].append(sheet)
    values = list(groups.values())
    if group != "file":
        values.sort(key=lambda g: (g[0] == "No category", _natural(g[0])))
    return values


def flat(groups: list) -> list:
    """The sheets that can be opened, in the order shown."""
    return [s for _name, members in groups for s in members if s.page is not None]


def combined(rows: list) -> tuple:
    """(a new Document of these sheets, what was left out). The files are not changed."""
    out, left, docs, toc = None, [], {}, []
    try:
        runs: list = []                          # pages that follow each other in one file go over together
        for sheet in rows:
            if runs and runs[-1][0] == sheet.path and runs[-1][1][-1] == sheet.page - 1:
                runs[-1][1].append(sheet.page)
                runs[-1][2].append(sheet)
            else:
                runs.append((sheet.path, [sheet.page], [sheet]))
        for path, pages, members in runs:
            try:
                if path not in docs:
                    docs[path] = Document(path)
                doc = docs[path]
                if doc._permissions is not None:
                    raise ValueError("protected by its author")
                clip = page_clip._build(doc, pages)
                if out is None:
                    out, at = Document(), 0
                    out.doc = clip.open()
                    out.default_scale, out.page_scales = out._load_scales()
                else:
                    at = out.page_count
                    page_clip.paste(out, at, clip)
                toc += [[1, " ".join(x for x in (s.number, s.title) if x) or f"Page {at + k + 1}", at + k + 1]
                        for k, s in enumerate(members)]
            except Exception as e:
                left.append(f"{os.path.basename(path)}: {e}")
        if out is None:
            raise ValueError("none of the sheets could be used" + (f": {left[0]}" if left else ""))
        out.doc.set_toc(toc)
        out.clear_history()
    finally:
        for doc in docs.values():
            doc.doc.close()
    return out, sorted(set(left))
