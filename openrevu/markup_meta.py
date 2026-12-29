"""Per-markup fields and per-document review lists that Qt-free code shares: statuses, label, checkmark,
colour, layer, replies, whole selections and hidden markups."""
from __future__ import annotations

import json
import re
from contextlib import contextmanager

import pymupdf as fitz

from . import markup_shapes
from ._util import undo_step
from .selection import group_id

LABEL_KEY = "OR_Label"
CHECK_KEY = "OR_Check"
# the built-in statuses and their colours; a document that changes the list stores its own
DEFAULT_STATUSES = [("Accepted", "#2e7d32"), ("Rejected", "#c62828"), ("Cancelled", "#757575"),
                    ("Completed", "#1565c0"), ("Reviewed", "#6a1b9a")]
_RESERVED = {"(none)", "(mixed)", "any status"}


def page_annots(page):
    """The annotations of a page in order. Page.annots() looks each one up again, which is slow with thousands."""
    a = page.first_annot
    while a:
        yield a
        a = a.next


def get_string(doc, xref, key) -> str:
    kind, value = doc.xref_get_key(xref, key)
    return value if kind == "string" else ""


def set_string(doc, xref, key, value: str):
    doc.xref_set_key(xref, key, fitz.get_pdf_str(value) if value else "null")


# --- statuses -------------------------------------------------------------------------------------------------------
def _colour(value) -> str:
    return value.lower() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else "#757575"


def read_statuses(pdf, tag="OpenRevu") -> list | None:
    """The status list stored in the file as [(name, colour)], or None when the file has the standard one."""
    for part in ((pdf.metadata or {}).get("keywords") or "").split(";"):
        if part.startswith(tag + "-scales="):
            try:
                items = json.loads(part.split("=", 1)[1]).get("statuses")
                if items is None:
                    continue
                return [(str(n)[:60], _colour(c)) for n, c in items][:100]
            except (ValueError, TypeError, AttributeError):
                continue
    return None


def statuses(doc) -> list:
    return list(DEFAULT_STATUSES if doc.status_list is None else doc.status_list)


def status_names(doc) -> list[str]:
    """"" (no status) followed by the document's statuses."""
    return [""] + [n for n, _ in statuses(doc)]


def status_colour(doc, name) -> str | None:
    return next((c for n, c in statuses(doc) if n == name), None)


def _check_name(doc, name, ignore=None) -> str:
    name = " ".join(str(name).split())
    if not name or len(name) > 60:
        raise ValueError("a status needs a name of up to 60 characters")
    if name.lower() in _RESERVED or any(n.lower() == name.lower() and n != ignore for n, _ in statuses(doc)):
        raise ValueError(f"a status named {name!r} already exists or is reserved")
    return name


def _store(doc, items):
    doc.status_list = None if items == DEFAULT_STATUSES else items


def add_status(doc, name, colour="#757575"):
    name = _check_name(doc, name)
    with undo_step(doc):
        _store(doc, statuses(doc) + [(name, _colour(colour))])


def recolour_status(doc, name, colour):
    with undo_step(doc):
        _store(doc, [(n, _colour(colour) if n == name else c) for n, c in statuses(doc)])


def move_status(doc, name, delta):
    items = statuses(doc)
    i = [n for n, _ in items].index(name)
    j = max(0, min(len(items) - 1, i + delta))
    if i != j:
        items.insert(j, items.pop(i))
        with undo_step(doc):
            _store(doc, items)


def rename_status(doc, old, new) -> int:
    """Rename a status and every markup that has it. Returns the number of markups changed."""
    new = _check_name(doc, new, ignore=old)
    with undo_step(doc):
        _store(doc, [(new if n == old else n, c) for n, c in statuses(doc)])
        items = [m for m in doc.markups() if m.status == old]
        for m in items:
            set_string(doc.doc, m.xref, "OR_Status", new)
    return len(items)


def remove_status(doc, name) -> int:
    """Take a status off the list. Markups that have it keep it; returns how many."""
    with undo_step(doc):
        _store(doc, [(n, c) for n, c in statuses(doc) if n != name])
    return sum(m.status == name for m in doc.markups())


# --- per-markup fields ----------------------------------------------------------------------------------------------
def label(m) -> str:
    return get_string(m.d.doc, m.xref, LABEL_KEY)


def set_label(m, text):
    m.check_unlocked()
    with undo_step(m.d):
        set_string(m.d.doc, m.xref, LABEL_KEY, str(text))


def checked(m) -> bool:
    return m.d.doc.xref_get_key(m.xref, CHECK_KEY)[1] == "true"


def set_checked(m, on):
    """The checkmark is review state, like status: a locked markup can still be ticked."""
    with undo_step(m.d):
        m.d.doc.xref_set_key(m.xref, CHECK_KEY, "true" if on else "null")


def colour_hex(m) -> str:
    """The colour a person sees as the markup's own: its line or text colour, else its fill."""
    c = m.annot.colors
    if m.kind == "FreeText":
        rgb = markup_shapes._da(m.d.doc, m.xref)[1]
    else:
        rgb = c.get("stroke") or c.get("fill")
    if not rgb:
        return ""
    if len(rgb) == 1:
        rgb = rgb * 3
    elif len(rgb) == 4:
        rgb = [(1 - v) * (1 - rgb[3]) for v in rgb[:3]]
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v * 255))) for v in rgb[:3])


def layer_names(doc) -> dict:
    return {x: g.get("name", "") for x, g in (doc.doc.get_ocgs() or {}).items()}


def layer_of(m, names) -> str:
    return names.get(m.annot.get_oc(), "") if names else ""


def date_text(raw: str) -> str:
    """'D:20260101093000…' as '2026-01-01 09:30'."""
    r = re.match(r"D:(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?", raw or "")
    if not r:
        return ""
    y, mo, d, h, mi = r.groups()
    return f"{y}-{mo}-{d}" + (f" {h}:{mi or '00'}" if h else "")


def reply_index(doc, pnos=None) -> dict:
    """{(page, parent xref): [(author, text)]}, read once per page."""
    out: dict = {}
    for pno in range(doc.page_count) if pnos is None else pnos:
        for a in page_annots(doc._page(pno)):
            kind, value = doc.doc.xref_get_key(a.xref, "IRT")
            if kind == "xref":
                info = a.info
                out.setdefault((pno, int(value.split()[0])), []).append((info.get("title", ""), info.get("content", "")))
    return out


def expand(doc, keys) -> list:
    """The markups for (page, xref) keys, each with the rest of its group or Cloud+, in page order."""
    wanted: dict = {}
    for pno, xref in keys:
        wanted.setdefault(pno, set()).add(xref)
    out = []
    for pno in sorted(wanted):
        items = doc.markups(page_no=pno)
        groups = {group_id(m) for m in items if m.xref in wanted[pno]} - {None}
        out += [m for m in items if m.xref in wanted[pno] or group_id(m) in groups]
    return out


# --- hidden markups -------------------------------------------------------------------------------------------------
class HideView:
    """Markups left off the screen. A view setting only: nothing of it is saved or printed.
    `visible(doc)` returns the (page, xref) keys that stay; with None every markup is hidden."""

    def __init__(self, doc, visible=None):
        self.doc, self.visible = doc, visible
        self._state = None
        self._pages: dict = {}
        self._keys = None

    def xrefs(self, pno) -> set:
        """The annotations of this page that are not drawn or picked."""
        doc = self.doc
        state = doc.generation, doc.revision
        if state != self._state:
            self._state, self._pages, self._keys = state, {}, None
        if pno not in self._pages:
            annots = [a for a in page_annots(doc._page(pno)) if a.type[1] not in ("Link", "Widget")]
            if self.visible is None:
                self._pages[pno] = {a.xref for a in annots}
            else:
                if self._keys is None:
                    self._keys = self.visible(doc)
                markups = doc.markups(page_no=pno)
                shown = {m.xref for m in markups if (pno, m.xref) in self._keys}
                # the parts of a Cloud+ follow their cloud
                groups = {group_id(m): m.xref in shown for m in markups
                          if (markup_shapes.read(doc.doc, m.xref) or {}).get("t") == "cloudplus"}
                hidden = set()
                for m in markups:
                    spec = markup_shapes.read(doc.doc, m.xref)
                    part = spec and spec["t"] in ("cloudbox", "leader") and group_id(m) in groups
                    if not (groups[group_id(m)] if part else m.xref in shown):
                        hidden.add(m.xref)
                for a in annots:        # labels and replies follow their markup
                    for key in ("OR_Parent", "IRT"):
                        kind, value = doc.doc.xref_get_key(a.xref, key)
                        if kind == "xref" and int(value.split()[0]) in hidden:
                            hidden.add(a.xref)
                self._pages[pno] = hidden
        return self._pages[pno]

    @contextmanager
    def applied(self, pno):
        """Set the PDF Hidden flag for the length of one drawing, then put back exactly what was there."""
        pdf, old = self.doc.doc, []
        try:
            for x in self.xrefs(pno):
                kind, value = pdf.xref_get_key(x, "F")
                old.append((x, value if kind == "int" else "null"))
                pdf.xref_set_key(x, "F", str((int(value) if kind == "int" else 0) | fitz.PDF_ANNOT_IS_HIDDEN))
            yield
        finally:
            for x, value in old:
                pdf.xref_set_key(x, "F", value)


