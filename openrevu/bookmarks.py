"""Bookmarks (the PDF outline): read, change and reorder them without losing what each one points at. No Qt.

The existing outline items are kept and only linked together again, so their views, colours and actions stay."""
from __future__ import annotations

import json
import math
import os

import pymupdf as fitz

from . import links
from ._util import undo_step

MAX_ITEMS = 5000
MAX_DEPTH = 10
MAX_TITLE = 500
MAX_FILE = 1024 * 1024
TAG = "openrevu_bookmarks"


def _ref(doc, xref, key):
    kind, value = doc.xref_get_key(xref, key)
    return int(value.split()[0]) if kind == "xref" else None


def read(doc) -> list:
    """[{"xref", "level", "title", "open"}] in the order they are shown."""
    pdf = doc.doc
    root = _ref(pdf, pdf.pdf_catalog(), "Outlines")
    out, seen = [], set()
    stack = [(_ref(pdf, root, "First") if root else None, 1)]
    while stack and len(out) < MAX_ITEMS * 4:
        xref, level = stack.pop()
        if not xref or xref in seen:
            continue
        seen.add(xref)
        kind, title = pdf.xref_get_key(xref, "Title")
        count = pdf.xref_get_key(xref, "Count")
        out.append({"xref": xref, "level": level, "title": title if kind == "string" else "",
                    "open": not (count[0] == "int" and int(count[1]) < 0)})
        stack.append((_ref(pdf, xref, "Next"), level))
        stack.append((_ref(pdf, xref, "First"), level + 1))
    return out


def _clamp(nodes):
    level = 0
    for n in nodes:
        n["level"] = level = max(1, min(n["level"], level + 1))


def _write(pdf, nodes):
    """Link the outline items in this order. A node without an xref gets a new item."""
    _clamp(nodes)
    catalog = pdf.pdf_catalog()
    root = _ref(pdf, catalog, "Outlines")
    if root is None:
        root = pdf.get_new_xref()
        pdf.update_object(root, "<</Type/Outlines>>")
        pdf.xref_set_key(catalog, "Outlines", f"{root} 0 R")
    for n in nodes:
        if not n.get("xref"):
            n["xref"] = pdf.get_new_xref()
            pdf.update_object(n["xref"], "<<>>")
    children: dict = {root: []}
    path = [root]
    for n in nodes:
        del path[n["level"]:]
        children[path[-1]].append(n)
        children[n["xref"]] = []
        path.append(n["xref"])

    def shown(xref):
        return sum(1 + (shown(c["xref"]) if c.get("open", True) else 0) for c in children[xref])

    for parent, items in children.items():
        for key, item in (("First", items[0] if items else None), ("Last", items[-1] if items else None)):
            pdf.xref_set_key(parent, key, f"{item['xref']} 0 R" if item else "null")
        for i, n in enumerate(items):
            x = n["xref"]
            pdf.xref_set_key(x, "Parent", f"{parent} 0 R")
            pdf.xref_set_key(x, "Prev", f"{items[i - 1]['xref']} 0 R" if i else "null")
            pdf.xref_set_key(x, "Next", f"{items[i + 1]['xref']} 0 R" if i + 1 < len(items) else "null")
            pdf.xref_set_key(x, "Title", fitz.get_pdf_str(n["title"]))
    for n in nodes:
        count = sum(1 + (shown(c["xref"]) if c.get("open", True) else 0) for c in children[n["xref"]])
        pdf.xref_set_key(n["xref"], "Count", str(count if n.get("open", True) else -count) if count else "null")
    pdf.xref_set_key(root, "Count", str(shown(root)) if nodes else "null")
    pdf.init_doc()                  # MuPDF keeps its own copy of the outline


def target(doc, xref) -> dict:
    return links.read_target(doc.doc, xref)


def _title(text):
    text = " ".join(str(text).split())[:MAX_TITLE]
    if not text:
        raise ValueError("a bookmark needs a title")
    return text


def add(doc, title, where, level=1, after=None) -> int:
    """Add a bookmark at the end, or after the entry `after` and its children at the same level. Returns its place."""
    title = _title(title)
    with undo_step(doc):
        nodes = read(doc)
        at = len(nodes)
        if after is not None and 0 <= after < len(nodes):
            level, at = nodes[after]["level"], _end(nodes, after)
        nodes.insert(at, {"title": title, "level": level, "open": True})
        _write(doc.doc, nodes)
        if where is not None:
            links.write_target(doc.doc, nodes[at]["xref"], where)
            doc.doc.init_doc()
        return at


def add_pages(doc, entries) -> int:
    """[(title, page)]: one top-level bookmark each after the present ones, leaving out those that are there."""
    with undo_step(doc):
        nodes = read(doc)
        pages = links.page_xrefs(doc.doc)
        have = set()
        for n in nodes:
            where = links.read_target(doc.doc, n["xref"], pages)
            have.add((n["title"], where.get("page") if where["kind"] == "page" else None))
        new = [({"title": _title(t), "level": 1, "open": True}, p) for t, p in entries if (t, p) not in have]
        if len(nodes) + len(new) > MAX_ITEMS:
            raise ValueError(f"that would be more than {MAX_ITEMS} bookmarks")
        _write(doc.doc, nodes + [n for n, _ in new])
        for node, page in new:
            links.write_target(doc.doc, node["xref"], {"kind": "page", "page": page})
        doc.doc.init_doc()
        return len(new)


def _end(nodes, i):
    """One past the last child of entry i."""
    end = i + 1
    while end < len(nodes) and nodes[end]["level"] > nodes[i]["level"]:
        end += 1
    return end


def rename(doc, i, title):
    title = _title(title)
    with undo_step(doc):
        doc.doc.xref_set_key(read(doc)[i]["xref"], "Title", fitz.get_pdf_str(title))
        doc.doc.init_doc()


def set_target(doc, i, where):
    with undo_step(doc):
        links.write_target(doc.doc, read(doc)[i]["xref"], where)
        doc.doc.init_doc()


def delete(doc, i):
    """Delete an entry and everything under it."""
    with undo_step(doc):
        nodes = read(doc)
        del nodes[i:_end(nodes, i)]
        _write(doc.doc, nodes)


def arrange(doc, order):
    """order: [(present place, new level)] naming every entry once."""
    with undo_step(doc):
        nodes = read(doc)
        if sorted(i for i, _ in order) != list(range(len(nodes))):
            raise ValueError("the bookmarks have changed; try again")
        _write(doc.doc, [{**nodes[i], "level": level} for i, level in order])


def shift(doc, i, step) -> int:
    """Move an entry, with its children, before or after its neighbour at the same level. Returns its new place."""
    nodes = read(doc)
    end, level = _end(nodes, i), nodes[i]["level"]
    if step < 0:
        j = next((k for k in range(i - 1, -1, -1) if nodes[k]["level"] <= level), None)
        if j is None or nodes[j]["level"] < level:
            return i
        order, new = [*range(j), *range(i, end), *range(j, i), *range(end, len(nodes))], j
    else:
        if end >= len(nodes) or nodes[end]["level"] != level:
            return i
        other = _end(nodes, end)
        order, new = [*range(i), *range(end, other), *range(i, end), *range(other, len(nodes))], i + other - end
    arrange(doc, [(k, nodes[k]["level"]) for k in order])
    return new


# ---------- files ----------
def export_file(doc, path) -> int:
    """Write what import_file accepts: a title or target of another program that it would refuse is made to fit."""
    pages = links.page_xrefs(doc.doc)
    nodes = read(doc)
    if len(nodes) > MAX_ITEMS:
        raise ValueError(f"a bookmark file holds at most {MAX_ITEMS} bookmarks")
    out, level = [], 0
    for n in nodes:
        level = min(n["level"], level + 1, MAX_DEPTH)
        where = links.read_target(doc.doc, n["xref"], pages)
        try:
            where = None if where["kind"] == "other" else _check_target(where, doc.page_count)
        except ValueError:
            where = None
        title = " ".join(n["title"].encode("utf-8", "replace").decode().split())[:MAX_TITLE]
        out.append({"title": title or "Untitled", "level": level, "target": where})
    data = json.dumps({TAG: 1, "bookmarks": out}, indent=1).encode("utf-8")
    if len(data) > MAX_FILE:
        raise ValueError(f"the file would be larger than {MAX_FILE // 1024} KB")
    with open(path, "wb") as f:
        f.write(data)
    return len(out)


def _number(v, low, high):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not low <= v <= high:
        raise ValueError("a number is out of range")
    return v


def _integer(v, low, high):
    if type(v) is not int:
        raise ValueError("a whole number is expected")
    return _number(v, low, high)


def _exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"expected exactly: {', '.join(sorted(keys))}")
    return value


def _check_target(t, pages):
    if t is None:
        return None
    kind = t.get("kind") if isinstance(t, dict) else None
    if kind == "page":
        _exact(t, ("kind", "page", "x", "y", "zoom"))
        _integer(t["page"], 0, pages - 1)
        if (t["x"] is None) != (t["y"] is None):
            raise ValueError("x and y go together")
        if t["x"] is not None:
            _number(t["x"], -1e6, 1e6)
            _number(t["y"], -1e6, 1e6)
        _number(t["zoom"], 0, 64)
    elif kind == "uri":
        _exact(t, ("kind", "uri"))
        if not isinstance(t["uri"], str):
            raise ValueError("an address must be text")
        t = {"kind": kind, "uri": links.safe_address(t["uri"])}
    elif kind == "file":
        _exact(t, ("kind", "path", "page"))
        path = t["path"]
        if not (isinstance(path, str) and len(path) <= 1000 and path.lower().endswith(".pdf") and path.isprintable()
                and not links._network(path)):
            raise ValueError("a link to a file must name a PDF, not a network address")
        _integer(t["page"], 0, 100000)
    else:
        raise ValueError("unknown kind of target")
    return t


def parse(data: bytes, pages: int) -> list:
    """The bookmarks of a file, completely checked: anything wrong refuses the whole file."""
    try:
        value = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ValueError("this is not a bookmark file") from None
    _exact(value, (TAG, "bookmarks"))
    items = value["bookmarks"]
    if value[TAG] != 1 or not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError(f"a bookmark file holds at most {MAX_ITEMS} bookmarks")
    out, level = [], 0
    for i, item in enumerate(items, 1):
        try:
            _exact(item, ("title", "level", "target"))
            title = item["title"]
            if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
                raise ValueError("a title is missing or too long")
            level = _integer(item["level"], 1, min(MAX_DEPTH, level + 1))
            out.append({"title": _title(title), "level": level, "target": _check_target(item["target"], pages)})
        except (ValueError, UnicodeError) as e:
            raise ValueError(f"bookmark {i}: {e}") from None
    return out


def import_file(doc, path, *, replace=False) -> int:
    if os.path.getsize(path) > MAX_FILE:
        raise ValueError(f"the file is larger than {MAX_FILE // 1024} KB")
    with open(path, "rb") as f:
        items = parse(f.read(MAX_FILE + 1), doc.page_count)
    with undo_step(doc):
        kept = [] if replace else read(doc)
        if len(kept) + len(items) > MAX_ITEMS:
            raise ValueError(f"that would be more than {MAX_ITEMS} bookmarks")
        new = [{"title": n["title"], "level": n["level"], "open": True} for n in items]
        _write(doc.doc, kept + new)
        for node, item in zip(new, items):
            if item["target"] is not None:
                links.write_target(doc.doc, node["xref"], item["target"])
        doc.doc.init_doc()
    return len(items)
