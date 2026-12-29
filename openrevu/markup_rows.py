"""The data behind the Markups List and the summary report: one row per markup, with column filters,
sorting, grouping and totals. No Qt."""
from __future__ import annotations

from . import markup_meta as meta, quantities
from .markup_shapes import is_locked, without_parts
from .takeoff_model import space_for, spaces, values

# id, title, sort/filter kind
BASE = [("page", "Page", "number"), ("subject", "Subject", "text"), ("type", "Type", "text"),
        ("author", "Author", "text"), ("status", "Status", "text"), ("comment", "Comment", "text"),
        ("value", "Value", "number")]
# shown only when the user asks for them
EXTRA = [("date", "Date", "date"), ("colour", "Colour", "text"), ("layer", "Layer", "text"),
         ("label", "Label", "text"), ("lock", "Lock", "text"), ("check", "Checkmark", "check")]
HIDDEN_BY_DEFAULT = {c[0] for c in EXTRA}


def custom_text(v) -> str:
    """A custom column value as text that reads back to the same value (1234567 is not shown as 1.23457e+06)."""
    if v is None or v == "":
        return ""
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
    return str(v)


def columns(doc, with_space=False, rows=()) -> list[tuple]:
    """Every column of this document as (id, title, kind). Custom columns have ids "c:<name>", the other
    quantities of the measurements in `rows` have ids "q:<heading>"."""
    kinds = {"number": "number", "formula": "number", "date": "date", "check": "check"}
    custom = [("c:" + c["name"], c["name"], kinds.get(c["type"], "text")) for c in doc.columns] if doc else []
    more = list(dict.fromkeys(k for r in rows for k in r.cells if k.startswith("q:")))
    more = [(k, k[2:], "number") for k in sorted(more, key=quantities.heading_order)]
    return BASE + custom + more + ([("space", "Space", "text")] if with_space else []) + EXTRA


class Row:
    __slots__ = ("m", "key", "cells", "measure", "locked")

    def __init__(self, m, cells, measure, locked):
        self.m, self.key, self.cells, self.measure, self.locked = m, (m.page_no, m.xref), cells, measure, locked

    def text(self, cid) -> str:
        v = self.cells.get(cid, "")
        if cid.startswith("q:"):
            return quantities.column_text(v)
        return v if isinstance(v, str) else custom_text(v)

    def number(self, cid):
        if cid == "value":
            return self.measure[1] if self.measure else None
        v = self.cells.get(cid)
        return float(v) if isinstance(v, (int, float)) else None


def build(doc, markups=None):
    """(rows in document order, whether the document has spaces). Each Cloud+ is one row."""
    every = list(doc.markups())
    markups = every if markups is None else markups
    index = spaces(doc, every)                  # a room counts even when it is not among the listed ones
    layers = meta.layer_names(doc)
    custom = [c["name"] for c in doc.columns]
    rows, markups = [], without_parts(markups)
    _headings, extra = quantities.extra_columns(markups, doc)
    for m in markups:
        info, measure = m.annot.info, quantities.reported(m)
        locked = is_locked(m)
        cells = {"page": m.page_no + 1, "subject": info.get("subject", ""), "type": m.kind,
                 "author": info.get("title", ""), "status": m.status, "comment": info.get("content", ""),
                 "value": quantities.text(m),
                 "date": meta.date_text(info.get("modDate", "") or info.get("creationDate", "")),
                 "colour": meta.colour_hex(m), "layer": meta.layer_of(m, layers), "label": meta.label(m),
                 "lock": "Locked" if locked else "", "check": "Yes" if meta.checked(m) else ""}
        if custom:
            data = values(m)
            for name in custom:
                cells["c:" + name] = data.get(name, "")
        cells.update(("q:" + name, value) for name, value in extra.get((m.page_no, m.xref), {}).items())
        if index:
            cells["space"] = space_for(m, index)
        rows.append(Row(m, cells, measure, locked))
    return rows, bool(index)


def search_text(row) -> str:
    """What the filter box looks through."""
    ids = [c[0] for c in BASE] + [k for k in row.cells if k.startswith("c:")] + ["space", "label"]
    return " ".join(row.text(i) for i in ids).lower()


def matches(row, filters=None, q="", status=None) -> bool:
    """`filters` is {column id: {"values": [...], "contains": str, "min": x, "max": y}}; all must hold.
    `status` is None for any status."""
    if status is not None and row.text("status") != status:
        return False
    for cid, f in (filters or {}).items():
        text = row.text(cid)
        if "values" in f and text not in f["values"]:
            return False
        if f.get("contains") and f["contains"].lower() not in text.lower():
            return False
        low, high = f.get("min"), f.get("max")
        if low is None and high is None:
            continue
        if isinstance(low, str) or isinstance(high, str):        # a date range, compared as YYYY-MM-DD
            v = text[:10]
            if not v:
                return False
        else:
            v = row.number(cid)
            if v is None:
                return False
        if (low is not None and v < low) or (high is not None and v > high):
            return False
    return not q or q.lower() in search_text(row)


def sort_rows(rows, cid, kind, descending=False) -> list:
    """Sorted by the stored value, not by the text shown. Rows without a value come last."""
    if kind == "number":
        def key(r):
            unit = r.measure[::2] if cid == "value" and r.measure else ()
            return unit, r.number(cid)
        missing = lambda r: r.number(cid) is None  # noqa: E731
    else:
        key = lambda r: r.text(cid).casefold()  # noqa: E731
        missing = lambda r: not r.text(cid)  # noqa: E731
    present = sorted((r for r in rows if not missing(r)), key=key, reverse=descending)
    return present + [r for r in rows if missing(r)]


def group_rows(rows, cid, kind) -> list:
    """[(title, rows)] in the order of the group values; rows keep their order inside each group."""
    groups: dict = {}
    for r in rows:
        groups.setdefault(r.text(cid), []).append(r)
    heads = sort_rows([g[0] for g in groups.values()], cid, kind)
    return [(h.text(cid), groups[h.text(cid)]) for h in heads]


def measure_totals(rows) -> dict:
    """{(kind, unit): total}"""
    totals: dict = {}
    for r in rows:
        if r.measure:
            kind, value, unit = r.measure
            totals[kind, unit] = totals.get((kind, unit), 0) + value
    return totals


def totals(doc, rows, cols) -> dict:
    """{column id: text} for the number columns among `cols` that have anything to add up."""
    out = {}
    for cid, _title, kind in cols:
        if kind != "number" or cid == "page":
            continue
        if cid == "value":
            sums = measure_totals(rows)
            if sums:
                out[cid] = "; ".join(f"{k.title()} {doc.fmt(k, v, u)}" for (k, u), v in sorted(sums.items()))
        else:
            numbers = [n for n in (r.number(cid) for r in rows) if n is not None]
            if numbers:
                out[cid] = quantities.column_text(sum(numbers)) if cid.startswith("q:") else \
                    custom_text(round(sum(numbers), 6))
    return out


