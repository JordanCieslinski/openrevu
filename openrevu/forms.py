"""AcroForm fields: list, fill, create, edit and exchange data. Qt-free; rects are visual page coordinates.

Values are written at object level and appearances rebuilt one widget at a time, because
``Widget.update()`` rewrites the font, border and scripts of fields made by other programs.
JavaScript in a PDF is never run. Each public change is one undo step; an unchanged value is none.
"""
from __future__ import annotations

import csv
import io
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

import pymupdf as fitz  # PyMuPDF

from ._util import undo_step

_m = fitz.mupdf

KINDS = ("text", "checkbox", "radio", "combo", "list", "button", "signature")
LINKABLE = ("text", "checkbox", "combo", "list")
TOGGLES = ("checkbox", "radio")
TYPE_NAMES = dict(zip(KINDS, ("Text", "CheckBox", "RadioButton", "ComboBox", "ListBox", "Button", "Signature")))
FLAGS = {"readonly": 1, "required": 2, "multiline": 1 << 12, "password": 1 << 13, "editable": 1 << 18,
         "multiselect": 1 << 21, "comb": 1 << 24}
_NO_TOGGLE_OFF, _RADIO, _PUSH, _COMBO, _UNISON = 1 << 14, 1 << 15, 1 << 16, 1 << 17, 1 << 25
_UNSEEN = 2 | 32  # annotation flags Hidden and NoView
_TYPES = {"text": fitz.PDF_WIDGET_TYPE_TEXT, "checkbox": fitz.PDF_WIDGET_TYPE_CHECKBOX,
          "radio": fitz.PDF_WIDGET_TYPE_CHECKBOX, "combo": fitz.PDF_WIDGET_TYPE_COMBOBOX,
          "list": fitz.PDF_WIDGET_TYPE_LISTBOX, "button": fitz.PDF_WIDGET_TYPE_BUTTON,
          "signature": fitz.PDF_WIDGET_TYPE_SIGNATURE}
MAX_IMPORT_BYTES, MAX_IMPORT_FIELDS = 5 * 1024 * 1024, 10000
XFA_MESSAGE = ("This is a dynamic XFA form (made with Adobe LiveCycle). OpenRevu cannot fill or edit it; "
               "open it in Adobe Acrobat or Reader.")


class FormError(ValueError):
    """A form change that is not allowed."""


@dataclass(frozen=True)
class Field:
    """One widget of a form field. Widgets sharing a name are one field. `value` is a str (the state name
    for checkbox and radio), or a tuple for a multi-select list."""
    page: int
    xref: int          # changes on save: identify a widget by `key`
    name: str
    kind: str
    rect: tuple        # visual page coordinates
    value: object
    on_state: str | None
    choices: tuple     # ((label, export), ...)
    flags: int
    max_length: int    # 0 = no limit
    font_size: float   # 0 = automatic
    align: int         # 0 left, 1 centre, 2 right
    tooltip: str
    default: object
    tab: int           # position in the tab order of its page
    index: int         # position among the widgets with this name
    checked: bool = False  # this checkbox or radio widget is on
    hidden: bool = False   # not shown on screen: no click, highlight or tab stop

    @property
    def key(self):
        return self.name, self.page, self.index

    def __getattr__(self, attr):  # readonly, required, multiline, password, editable, multiselect, comb
        if attr in FLAGS:
            return bool(self.flags & FLAGS[attr])
        raise AttributeError(attr)


# ---- PDF object helpers ----
def _pdf(d):
    return fitz._as_pdf_document(d.doc)


def _ind(d, xref):
    return _m.pdf_new_indirect(_pdf(d), xref, 0)


def _get(o, path):
    return _m.pdf_dict_getp(o, path)


def _has(o):
    return bool(o.m_internal) and not _m.pdf_is_null(o)


def _py(o):
    """PDF object -> None, str (string or name), int, float, bool or list."""
    if not _has(o):
        return None
    if _m.pdf_is_string(o):
        return _m.pdf_to_text_string(o)
    if _m.pdf_is_name(o):
        return _m.pdf_to_name(o)
    if _m.pdf_is_int(o):
        return _m.pdf_to_int(o)
    if _m.pdf_is_real(o):
        return _m.pdf_to_real(o)
    if _m.pdf_is_bool(o):
        return bool(_m.pdf_to_bool(o))
    if _m.pdf_is_array(o):
        return [_py(_m.pdf_array_get(o, i)) for i in range(_m.pdf_array_len(o))]
    return o


class _Name(str):
    """Marks a string to be written as a PDF name."""


def _new(d, v):
    if isinstance(v, _Name):
        return _m.pdf_new_name(v)
    if isinstance(v, str):
        return _m.pdf_new_text_string(v)
    if isinstance(v, int):
        return _m.pdf_new_int(v)
    if isinstance(v, float):
        return _m.pdf_new_real(v)
    if isinstance(v, (list, tuple)):
        a = _m.pdf_new_array(_pdf(d), len(v))
        for x in v:
            _m.pdf_array_push(a, _new(d, x))
        return a
    return v


def _put(d, o, key, v):
    if v is None:
        _m.pdf_dict_dels(o, key)
    else:
        _m.pdf_dict_puts(o, key, _new(d, v))


def _chain(o):
    """The object and its parents (bounded, so a cyclic file cannot hang us)."""
    for _ in range(32):
        if not _has(o):
            return
        yield o
        o = _get(o, "Parent")


def _inh(o, key):
    for node in _chain(o):
        v = _get(node, key)
        if _has(v):
            return v
    return _get(o, key)


def _node(o):
    """The field dictionary of a widget: itself, or the nearest parent with a name."""
    return next((n for n in _chain(o) if _has(_get(n, "T"))), o)


def _full_name(o):
    return ".".join(reversed([_m.pdf_to_text_string(_get(n, "T")) for n in _chain(o) if _has(_get(n, "T"))]))


def _root(d):
    return _get(_m.pdf_trailer(_pdf(d)), "Root")


def _array(d, o, key):
    a = _get(o, key)
    if not _has(a):
        _m.pdf_dict_puts(o, key, _m.pdf_new_array(_pdf(d), 1))
        a = _get(o, key)
    return a


def _remove_ref(a, xref):
    if _has(a):
        for i in range(_m.pdf_array_len(a) - 1, -1, -1):
            if _m.pdf_to_num(_m.pdf_array_get(a, i)) == xref:
                _m.pdf_array_delete(a, i)


# ---- reading ----
def is_dynamic_xfa(d) -> bool:
    """True for an XFA form that only Adobe software can render."""
    form = _get(_root(d), "AcroForm")
    if not _has(_get(form, "XFA")):
        return False
    return _py(_get(_root(d), "NeedsRendering")) is True or not d.doc.is_form_pdf


def has_scripts(d) -> bool:
    """True if the PDF has form calculation or other scripts; OpenRevu keeps them but never runs them."""
    if _has(_get(_root(d), "Names/JavaScript")):
        return True
    co = _get(_root(d), "AcroForm/CO")
    if _has(co) and _m.pdf_array_len(co):
        return True
    return any(_has(_get(n, key)) for _, _, o in _raw(d) for n in _chain(o) for key in ("A/JS", "AA"))


def _raw(d):
    """(page, xref, object) of every widget, without loading pages."""
    if not d.doc.is_form_pdf:
        return
    for p in range(d.doc.page_count):
        annots = _get(_ind(d, d.doc.page_xref(p)), "Annots")
        if not _has(annots):
            continue
        found = []
        for i in range(_m.pdf_array_len(annots)):
            a = _m.pdf_array_get(annots, i)
            if _py(_get(a, "Subtype")) == "Widget" and _placed(a):
                found.append((p, _m.pdf_to_num(a), a))
        order = _py(_get(_ind(d, d.doc.page_xref(p)), "Tabs"))
        if order in ("R", "C"):  # row or column order, top left first

            to_rect = _rects(d, p, found[0]) if found else None

            def place(item):
                r = to_rect(item[2])
                return (round(r.y0 / 4), r.x0) if order == "R" else (round(r.x0 / 4), r.y0)

            found.sort(key=place)
        yield from found


def _placed(o):
    """False for a widget of a damaged file that has no usable rectangle; it is left out everywhere."""
    r = _py(_get(o, "Rect"))
    return isinstance(r, list) and len(r) == 4 and all(isinstance(v, (int, float)) for v in r)


def _pdf_rect(o):
    r = _py(_get(o, "Rect"))
    return min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3])


def _placement(d, pno, item):
    """(scale, X, Y, x, y): PDF point (X, Y) of this page is MuPDF's unrotated (x, y). Read from one widget,
    because loading each widget makes listing quadratic."""
    seen = d._page(pno).load_widget(item[1]).rect
    x0, _, x1, y1 = _pdf_rect(item[2])
    return (seen.width / (x1 - x0) if x1 > x0 else 1), x0, y1, seen.x0, seen.y0


def _rects(d, pno, item):
    """A function giving the visual rect of a widget object on this page."""
    s, ax, ay, x, y = _placement(d, pno, item)

    def rect(o):
        x0, y0, x1, y1 = _pdf_rect(o)
        r = fitz.Rect(x + (x0 - ax) * s, y + (ay - y1) * s, x + (x1 - ax) * s, y + (ay - y0) * s)
        return d._rv(pno, r).normalize()

    return rect


def _kind(o):
    ft, ff = _py(_inh(o, "FT")), _py(_inh(o, "Ff")) or 0
    if ft == "Btn":
        return "button" if ff & _PUSH else "radio" if ff & _RADIO else "checkbox"
    if ft == "Ch":
        return "combo" if ff & _COMBO else "list"
    return "signature" if ft == "Sig" else "text"


def _on_state(o):
    states = _get(o, "AP/N")
    if _has(states) and _m.pdf_is_dict(states):
        for i in range(_m.pdf_dict_len(states)):
            name = _m.pdf_to_name(_m.pdf_dict_get_key(states, i))
            if name != "Off":
                return name
    return "Yes"


def _choices(o):
    out = []
    for item in _py(_inh(o, "Opt")) or []:
        if isinstance(item, list) and len(item) == 2:
            out.append((str(item[1]), str(item[0])))
        else:
            out.append((str(item), str(item)))
    return tuple(out)


def _value(o, kind, key="V"):
    v = _py(_inh(o, key))
    if kind in TOGGLES:
        if v is None and key == "V":
            v = _py(_get(o, "AS"))
        return str(v) if v not in (None, "") else "Off"
    if kind == "signature":
        return "signed" if _has(_inh(o, "V")) else ""
    if kind == "list" and (_py(_inh(o, "Ff")) or 0) & FLAGS["multiselect"]:
        return tuple(str(x) for x in (v if isinstance(v, list) else [v] if v else []))
    if isinstance(v, list):
        v = v[0] if v else ""
    return v if isinstance(v, str) else ""


def _font_size(o):
    m = re.search(r"([\d.]+)\s+Tf", _py(_inh(o, "DA")) or "")
    return float(m[1]) if m else 0.0


def fields(d, page: int | None = None) -> list[Field]:
    """Every widget in document and tab order. Cheap for a document without a form."""
    if not d.doc.is_form_pdf or is_dynamic_xfa(d):
        return []
    out, seen, tabs, rects = [], {}, {}, {}
    for p, xref, o in _raw(d):
        name, kind = _full_name(o), _kind(o)
        index, tab = seen.get(name, 0), tabs.get(p, 0)
        seen[name], tabs[p] = index + 1, tab + 1
        if page is not None and p != page:
            continue
        if p not in rects:
            rects[p] = _rects(d, p, (p, xref, o))
        value, state = _value(o, kind), _on_state(o) if kind in TOGGLES else None
        out.append(Field(
            page=p, xref=xref, name=name, kind=kind, rect=tuple(rects[p](o)), value=value,
            on_state=state, checked=state is not None and (_py(_get(o, "AS")) or value) == state,
            hidden=bool((_py(_get(o, "F")) or 0) & _UNSEEN),
            choices=_choices(o) if kind in ("combo", "list") else (), flags=_py(_inh(o, "Ff")) or 0,
            max_length=_py(_inh(o, "MaxLen")) or 0, font_size=_font_size(o), align=_py(_inh(o, "Q")) or 0,
            tooltip=_py(_inh(o, "TU")) or "", default=_value(o, kind, "DV"), tab=tab, index=index))
    return out


def field_at(d, pno: int, point):
    """The topmost visible field under a visual page point, or None."""
    hit = [f for f in fields(d, pno) if not f.hidden and fitz.Point(point) in fitz.Rect(f.rect)]
    return hit[-1] if hit else None


def resolve(d, field: Field) -> Field:
    """The current version of a Field, after undo, redo, save or other edits. KeyError if it is gone.
    Saving renumbers xrefs and reordering renumbers `index`, so the place on the page is tried first."""
    same = [f for f in fields(d, field.page) if f.name == field.name]
    for test in (lambda f: f.rect == field.rect and f.xref == field.xref, lambda f: f.rect == field.rect,
                 lambda f: f.xref == field.xref, lambda f: f.key == field.key):
        hit = next((f for f in same if test(f)), None)
        if hit:
            return hit
    raise KeyError(field.name)


def _require_form(d):
    if is_dynamic_xfa(d):
        raise FormError(XFA_MESSAGE)


# ---- appearances ----
def _resynth(w):
    _m.pdf_annot_request_resynthesis(w._annot.this)
    _m.pdf_update_annot(w._annot.this)


def _render(d, pno, xref):
    """Rebuild the appearance of a text, choice or push button widget so every viewer shows the value.

    MuPDF draws the stored value, so a password, a choice label or a scrolled list is drawn by storing
    what must be seen for the length of the call.
    """
    o = _ind(d, xref)
    kind, node = _kind(o), _node(o)
    if kind == "signature":
        return
    w = d._page(pno).load_widget(xref)
    keep, value = {}, _value(o, kind)

    def swap(key, shown):
        old = _get(node, key)
        keep[key] = old if _has(old) else None
        _put(d, node, key, shown)

    selected, top, size = [], 0, _font_size(o) or 12
    if kind == "text" and (_py(_inh(o, "Ff")) or 0) & FLAGS["password"]:
        swap("V", "*" * len(value))
    elif kind == "combo":
        label = next((lb for lb, ex in _choices(o) if ex == value), None)
        if label is not None and label != value:
            swap("V", label)
    elif kind == "list":
        chosen = value if isinstance(value, tuple) else (value,)
        opts = _choices(o)
        selected = [i for i, (_, ex) in enumerate(opts) if ex in chosen]
        height = min(w.rect.width, w.rect.height) if _py(_get(o, "MK/R")) in (90, 270) else w.rect.height
        if selected and selected[-1] >= int(height / (size * 1.116)):
            top = selected[0]
            swap("Opt", [[ex, lb] for lb, ex in opts[top:]])
    try:
        _resynth(w)
    finally:
        for key, old in keep.items():
            _put(d, node, key, old)
    if kind == "list":
        _put(d, node, "TI", top or None)
    if selected:
        _highlight(d, o, [i - top for i in selected], size)


def _highlight(d, o, rows, size):
    """Shade the selected rows of a list box; MuPDF draws only the text."""
    ap = _m.pdf_to_num(_get(o, "AP/N"))
    stream = d.doc.xref_stream(ap) if ap else None
    box = re.search(rb"0 0 ([\d.]+) ([\d.]+) re", stream or b"")
    if not box or b"BT\n" not in stream:
        return
    width, height, lh = float(box[1]), float(box[2]), size * 1.116
    marks = "".join(f"q 0.8 g 0 {height - (i + 1) * lh - size * 0.2:g} {width:g} {lh:g} re f Q\n" for i in rows)
    d.doc.update_stream(ap, stream.replace(b"BT\n", marks.encode() + b"BT\n", 1))


def _ellipse(cx, cy, r):
    k = r * 0.5523
    return (f"{cx + r:g} {cy:g} m {cx + r:g} {cy + k:g} {cx + k:g} {cy + r:g} {cx:g} {cy + r:g} c "
            f"{cx - k:g} {cy + r:g} {cx - r:g} {cy + k:g} {cx - r:g} {cy:g} c "
            f"{cx - r:g} {cy - k:g} {cx - k:g} {cy - r:g} {cx:g} {cy - r:g} c "
            f"{cx + k:g} {cy - r:g} {cx + r:g} {cy - k:g} {cx + r:g} {cy:g} c h")


def _radio_appearance(d, o, state, w, h):
    r = max(min(w, h) / 2 - 1, 1)
    ring = f"q 1 g 0 G 1 w {_ellipse(w / 2, h / 2, r)} B Q\n"
    refs = []
    for body in (ring, ring + f"q 0 g {_ellipse(w / 2, h / 2, r * 0.5)} f Q\n"):
        x = d.doc.get_new_xref()
        d.doc.update_object(x, f"<</Type/XObject/Subtype/Form/BBox[0 0 {w:g} {h:g}]/Resources<<>>>>")
        d.doc.update_stream(x, body.encode())
        refs.append(x)
    states = _m.pdf_new_dict(_pdf(d), 2)
    _m.pdf_dict_puts(states, "Off", _ind(d, refs[0]))
    _m.pdf_dict_puts(states, state, _ind(d, refs[1]))
    ap = _m.pdf_new_dict(_pdf(d), 1)
    _m.pdf_dict_puts(ap, "N", states)
    _m.pdf_dict_puts(o, "AP", ap)


# ---- values ----
def _named(d, name, all_=None):
    found = [f for f in (fields(d) if all_ is None else all_) if f.name == name]
    if not found:
        raise KeyError(name)
    return found


def _check_value(group, value, on_state=None):
    """Validate a new value for the field that owns these widgets and return it in stored form."""
    f = group[0]
    if f.kind in ("button", "signature"):
        raise FormError(f"{f.name!r} is a {f.kind} field and has no value to set")
    if f.kind in TOGGLES:
        states = list(dict.fromkeys(w.on_state for w in group))
        if value is True:
            if on_state is None and len(states) > 1:
                raise FormError(f"say which button of {f.name!r} to select: {states}")
            return on_state or states[0]
        if value in (False, None, "", "Off"):
            return "Off"
        if str(value) not in states:
            raise FormError(f"{value!r} is not a state of {f.name!r}: {states + ['Off']}")
        return str(value)
    if f.kind == "text":
        text = "" if value is None else str(value).replace("\r\n", "\n").replace("\r", "\n")
        if not f.multiline:
            text = text.replace("\n", " ")
        if f.max_length and len(text) > f.max_length:
            raise FormError(f"{f.name!r} takes at most {f.max_length} characters")
        return text
    exports = {ex: ex for _, ex in f.choices}
    exports.update({lb: ex for lb, ex in f.choices if lb not in exports})
    if f.kind == "list" and f.multiselect:
        items = [] if value in (None, "") else [value] if isinstance(value, str) else list(value)
    elif isinstance(value, (list, tuple)):
        if len(value) > 1:
            raise FormError(f"{f.name!r} takes one choice")
        items = list(value)
    else:
        items = [] if value in (None, "") else [str(value)]
    custom = f.kind == "combo" and f.editable
    bad = [v for v in items if v not in exports and not custom]
    if bad:
        raise FormError(f"{bad[0]!r} is not a choice of {f.name!r}")
    items = [exports.get(v, str(v)) for v in items]
    if f.kind == "list" and f.multiselect:
        order = [ex for _, ex in f.choices]
        return tuple(sorted(dict.fromkeys(items), key=order.index))
    return items[0] if items else ""


def _write(d, group, value, only=None):
    """Store a checked value on every widget of a field and redraw it. Caller owns the undo step.
    `only` is the one button to turn on, for radios that share a state without acting in unison."""
    form = _get(_root(d), "AcroForm")
    if _py(_get(form, "NeedAppearances")):  # viewers would redraw from the value, showing passwords
        for w in fields(d):
            if w.kind in ("text", "combo", "list") and w.name != group[0].name:
                _render(d, w.page, w.xref)
        _put(d, form, "NeedAppearances", None)
    for f in group:
        o = _ind(d, f.xref)
        node = _node(o)
        if o is not node:
            _put(d, o, "V", None)
        if f.kind in TOGGLES:
            on = f.on_state == value and only in (None, f.xref)
            if o is not node or on or only is None:
                _put(d, node, "V", _Name(value))
            else:
                _put(d, node, "V", _Name("Off"))  # a separate field of the same name that stays off
            _put(d, o, "AS", _Name(value if on else "Off"))
            if not _has(_get(o, "AP/N")):
                _resynth(d._page(f.page).load_widget(f.xref))
        else:
            _put(d, node, "V", list(value) if isinstance(value, tuple) else value)
            if f.kind == "list":
                order = [ex for _, ex in f.choices]
                chosen = value if isinstance(value, tuple) else (value,)
                _put(d, node, "I", [order.index(v) for v in chosen if v in order] or None)
    for f in group:
        if f.kind not in TOGGLES:
            _render(d, f.page, f.xref)


def set_value(d, target, value) -> int:
    """Set a field by name or Field. True/False check and clear; for a radio, pass the Field or the state.
    Returns the number of widgets of the field. FormError if the field or the value does not allow it."""
    _require_form(d)
    on_state = clicked = None
    if isinstance(target, Field):
        clicked = resolve(d, target)
        on_state, target = clicked.on_state, clicked.name
    group = _named(d, target)
    new = _check_value(group, value, on_state)
    if group[0].readonly:
        raise FormError(f"{target!r} is read-only")
    only, changed = None, any(f.value != new for f in group)
    states = [f.on_state for f in group]
    if group[0].kind == "radio" and states.count(new) > 1 and not group[0].flags & _UNISON:
        pick = clicked if clicked and clicked.on_state == new else next(f for f in group if f.on_state == new)
        only = pick.xref
        changed = changed or any(f.checked != (f.xref == only) for f in group)
    if changed:
        with undo_step(d):
            _write(d, group, new, only)
    return len(group)


def toggle(d, field: Field) -> int:
    """What a click on a checkbox or radio button does."""
    f = resolve(d, field)
    if f.kind not in TOGGLES:
        raise FormError(f"{f.name!r} is not a checkbox or radio button")
    if f.checked:
        if f.kind == "radio" and f.flags & _NO_TOGGLE_OFF:
            return len(_named(d, f.name))
        return set_value(d, f, False)
    return set_value(d, f, True)


def reset_form(d, names=None) -> int:
    """Put fields back to their default value (read-only ones stay). Returns how many changed."""
    _require_form(d)
    groups = {}
    for f in fields(d):
        if f.kind not in ("button", "signature") and not f.readonly and (names is None or f.name in names):
            groups.setdefault(f.name, []).append(f)
    plan = [(g, g[0].default) for g in groups.values() if any(f.value != g[0].default for f in g)]
    if plan:
        with undo_step(d):
            for group, value in plan:
                _write(d, group, value)
    return len(plan)


# ---- creating and editing ----
def unique_name(d, base: str) -> str:
    used = {f.name for f in fields(d)}
    base = base.replace(".", "_")
    name, n = base, 2
    while name in used:
        name, n = f"{base}_{n}", n + 1
    return name


def _check_name(all_, name):
    if not name or "." in name:
        raise FormError(f"a field name must not be empty or contain a period: {name!r}")
    if any(f.name.startswith(name + ".") for f in all_):
        raise FormError(f"{name!r} is already the name of a group of fields")


def _ensure_form(d):
    """Default resources, so other viewers can edit the fields we create."""
    form = _get(_root(d), "AcroForm")
    for tag, base in (("Helv", "Helvetica"), ("ZaDb", "ZapfDingbats")):
        if _has(_get(form, f"DR/Font/{tag}")):
            continue
        x = d.doc.get_new_xref()
        d.doc.update_object(x, f"<</Type/Font/Subtype/Type1/BaseFont/{base}>>")
        _m.pdf_dict_putp(form, f"DR/Font/{tag}", _ind(d, x))
    if not _has(_get(form, "DA")):
        _put(d, form, "DA", "0 g /Helv 0 Tf")


_FIELD_KEYS = ("FT", "T", "V", "DV", "Ff", "DA", "Q", "MaxLen", "Opt", "TU", "TI", "I")


def _split_field(d, xref):
    """Turn a merged field/widget into a parent field with this widget as its kid. Returns the parent xref."""
    o = _ind(d, xref)
    node = _node(o)
    if _m.pdf_to_num(node) != xref:
        return _m.pdf_to_num(node)
    parent = d.doc.get_new_xref()
    d.doc.update_object(parent, "<</Kids[]>>")
    p = _ind(d, parent)
    for key in _FIELD_KEYS:
        v = _get(o, key)
        if _has(v):
            _m.pdf_dict_puts(p, key, v)
            _m.pdf_dict_dels(o, key)
    actions = _get(o, "AA")
    for key in ("K", "F", "V", "C"):  # field actions; the others belong to the widget
        v = _get(actions, key)
        if _has(v):
            _m.pdf_dict_putp(p, f"AA/{key}", v)
            _m.pdf_dict_dels(actions, key)
    up = _get(o, "Parent")
    siblings = _get(up, "Kids") if _has(up) else _get(_root(d), "AcroForm/Fields")
    if _has(up):
        _m.pdf_dict_puts(p, "Parent", up)
    _remove_ref(siblings, xref)
    _m.pdf_array_push(siblings, _ind(d, parent))
    co = _get(_root(d), "AcroForm/CO")
    if _has(co):
        for i in range(_m.pdf_array_len(co)):
            if _m.pdf_to_num(_m.pdf_array_get(co, i)) == xref:
                _m.pdf_array_put(co, i, _ind(d, parent))
    _m.pdf_array_push(_get(p, "Kids"), _ind(d, xref))
    _m.pdf_dict_puts(o, "Parent", _ind(d, parent))
    return parent


def _adopt(d, parent, xref):
    """Make a freshly added top-level widget a kid of a field."""
    o = _ind(d, xref)
    _remove_ref(_get(_root(d), "AcroForm/Fields"), xref)
    for key in _FIELD_KEYS:
        if key != "DA":
            _m.pdf_dict_dels(o, key)
    _m.pdf_dict_puts(o, "Parent", _ind(d, parent))
    _m.pdf_array_push(_array(d, _ind(d, parent), "Kids"), _ind(d, xref))


def _add_widget(d, pno, rect, kind, name, caption=""):
    page = d._page(pno)
    signing = _py(_get(_root(d), "AcroForm/SigFlags"))
    w = fitz.Widget()
    w.field_name, w.field_type = name, _TYPES[kind]
    w.rect = d._ru(pno, rect)
    if kind == "button":
        w.button_caption = caption
    if kind != "signature":
        w.border_color, w.fill_color, w.border_width = (0, 0, 0), (0.95, 0.95, 1), 1
    xref = page.add_widget(w).xref
    if page.rotation:  # so the content reads upright on the rotated page
        o = _ind(d, xref)
        _m.pdf_dict_putp(o, "MK/R", _m.pdf_new_int(page.rotation))
    if kind == "signature":  # an empty signature field must not mark the file as append-only
        _put(d, _get(_root(d), "AcroForm"), "SigFlags", signing or 1)
    return xref


def add_field(d, pno: int, rect, name: str, kind: str = "text", value=None, *, choices=(), export=None,
              link: bool = True, **props) -> Field:
    """Create a field at a visual rect. A name already used by the same kind of text, checkbox, combo or
    list adds a linked widget; for radio it adds a button to the group (`export` is its distinct value).
    `choices` are strings or (label, export) pairs. `props` are those of update_field."""
    _require_form(d)
    if kind not in KINDS:
        raise FormError(f"unknown field kind {kind!r}")
    all_ = fields(d)
    _check_name(all_, name)
    group = [f for f in all_ if f.name == name]
    if group and (not link or kind != group[0].kind or kind not in LINKABLE + ("radio",)):
        raise FormError(f"field name {name!r} is already used")
    if fitz.Rect(rect).normalize().is_empty:
        raise FormError("the field rectangle is empty")
    pairs = [(c, c) if isinstance(c, str) else (str(c[0]), str(c[1])) for c in choices]
    if kind in ("combo", "list") and not group and not pairs:
        raise FormError("combo/list fields need choices")
    if any(not lb or not ex for lb, ex in pairs):
        raise FormError("a choice must not be empty")
    state = None
    if kind == "radio":
        used = {f.on_state for f in group}
        state = str(export) if export not in (None, "") else str(next(
            i for i in range(1, len(used) + 2) if str(i) not in used))
        if state == "Off" or state in used:
            raise FormError(f"each button of {name!r} needs its own value; {state!r} is taken")
    elif kind == "checkbox":
        state = group[0].on_state if group and export is None else str(export or "Yes")
    bad = set(props) - set(_PROPS)
    if bad:
        raise FormError(f"unknown field properties: {sorted(bad)}")
    _check_props(kind, group[0] if group else None, props)
    probe = Field(pno, 0, name, kind, (), "Off" if kind in TOGGLES else "", state,
                  tuple(pairs) or (group[0].choices if group else ()),
                  _flags(group[0].flags if group else 0, props),
                  props.get("max_length", group[0].max_length if group else 0), 0, 0, "", "", 0, 0)
    new = None
    if value not in (None, "") and kind not in ("button", "signature"):
        new = _check_value(group + [probe], value, state if kind in TOGGLES else None)
    with undo_step(d):
        if not group:
            xref = _add_widget(d, pno, rect, kind, name, str(value or name))
        else:
            xref = _add_widget(d, pno, rect, kind, unique_name(d, name + "_linked"))
            parent = _split_field(d, group[0].xref)
            _adopt(d, parent, xref)
        _ensure_form(d)
        o = _ind(d, xref)
        node = _node(o)
        if kind == "radio":
            if not group:
                parent = _split_field(d, xref)
                node = _ind(d, parent)
                _put(d, node, "Ff", _RADIO | _NO_TOGGLE_OFF)
                _put(d, node, "V", _Name("Off"))
            box = d._page(pno).load_widget(xref).rect
            _put(d, o, "Ff", None)
            _radio_appearance(d, o, state, box.width, box.height)
            _put(d, o, "AS", _Name("Off"))
        elif kind == "checkbox":
            if state != _on_state(o):
                states = _get(o, "AP/N")
                _m.pdf_dict_puts(states, state, _get(states, _on_state(o)))
                _m.pdf_dict_dels(states, "Yes")
            if not group:
                _put(d, node, "V", _Name("Off"))
            _put(d, o, "AS", _Name("Off"))
        if pairs:
            _put(d, node, "Opt", [lb if lb == ex else [ex, lb] for lb, ex in pairs])
        if kind == "combo":
            _put(d, node, "Ff", (_py(_get(node, "Ff")) or 0) | _COMBO)
        _set_props(d, [xref], props)
        widgets = [f for f in fields(d) if f.name == name]
        if new is not None:
            _write(d, widgets, new)
        elif group:
            _write(d, widgets, group[0].value)
        elif kind not in TOGGLES:
            _render(d, pno, xref)
    return next(f for f in fields(d, pno) if f.xref == xref)


_PROPS = tuple(FLAGS) + ("max_length", "font_size", "align", "tooltip", "default", "choices")


def _flags(flags, props):
    for key, bit in FLAGS.items():
        if key in props:
            flags = flags | bit if props[key] else flags & ~bit
    return flags


def _check_props(kind, old, props):
    """Refuse impossible combinations; `old` is the existing field or None."""
    def now(key):
        return props.get(key, getattr(old, key) if old else 0)

    if now("max_length") < 0 or now("font_size") < 0:
        raise FormError("length and size must not be negative")
    if kind == "text" and now("comb") and props.keys() & {"comb", "max_length", "multiline", "password"}:
        if not now("max_length") or now("multiline") or now("password"):
            raise FormError("a comb field needs a maximum length and cannot be multiline or a password")


def _set_props(d, xrefs, props):
    """Write properties to the field of each widget. Values are checked by the caller."""
    for xref in xrefs:
        o = _ind(d, xref)
        node = _node(o)
        targets = [node] if node is o else [node, o]
        flags = _py(_inh(o, "Ff")) or 0
        if _flags(flags, props) != flags:
            _put(d, node, "Ff", _flags(flags, props))
        for t in targets:
            if "max_length" in props:
                _put(d, t, "MaxLen", int(props["max_length"]) or None if t is node else None)
            if "align" in props:
                _put(d, t, "Q", int(props["align"]))
            if "tooltip" in props:
                _put(d, t, "TU", str(props["tooltip"]) or None)
        if "font_size" in props:
            da = _py(_inh(o, "DA")) or "0 g /Helv 0 Tf"
            da = re.sub(r"[\d.]+(\s+Tf)", lambda m: f"{float(props['font_size']):g}{m[1]}", da)
            for t in targets:
                _put(d, t, "DA", da)
        if "choices" in props:
            pairs = [(c, c) if isinstance(c, str) else c for c in props["choices"]]
            _put(d, node, "Opt", [lb if lb == ex else [ex, lb] for lb, ex in pairs])
            _put(d, node, "I", None)
        if "default" in props:
            v = props["default"]
            kind = _kind(o)
            empty = v in (None, "", ()) or (kind in TOGGLES and v in (False, "Off"))
            _put(d, node, "DV", None if empty else _Name(v) if kind in TOGGLES
                 else list(v) if isinstance(v, (list, tuple)) else str(v))


def update_field(d, field: Field, *, name=None, rect=None, caption=None, **props) -> Field:
    """Edit a field as one undo step. Properties (readonly, required, multiline, password, comb, editable,
    multiselect, max_length, font_size, align, tooltip, default, choices) apply to every widget of the
    field; rect and caption to this one. Only real changes are written."""
    _require_form(d)
    f = resolve(d, field)
    all_ = fields(d)
    group = _named(d, f.name, all_)
    bad = set(props) - set(_PROPS)
    if bad:
        raise FormError(f"unknown field properties: {sorted(bad)}")
    if "choices" in props:
        props["choices"] = tuple((c, c) if isinstance(c, str) else (str(c[0]), str(c[1])) for c in props["choices"])
        if f.kind not in ("combo", "list") or not props["choices"] or any(not a or not b for a, b in props["choices"]):
            raise FormError("a combo or list needs choices that are not empty")
    current = {**{k: getattr(f, k) for k in FLAGS}, "max_length": f.max_length, "font_size": f.font_size,
               "align": f.align, "tooltip": f.tooltip, "default": f.default, "choices": f.choices}
    if "default" in props:
        if props["default"] in (None, "", False, ()):
            props["default"] = "Off" if f.kind in TOGGLES else () if isinstance(f.value, tuple) else ""
        elif f.kind in TOGGLES + ("list",):
            props["default"] = _check_value(group, props["default"], f.on_state)
    props = {k: v for k, v in props.items() if v != current[k]}
    _check_props(f.kind, f, props)
    new_name = None
    if name is not None and name != f.name:
        prefix = f.name.rpartition(".")[0]
        new_name = name[len(prefix) + 1:] if prefix and name.startswith(prefix + ".") else name
        full = f"{prefix}.{new_name}" if prefix else new_name
        if full != f.name:
            _check_name([g for g in all_ if g.name != f.name], new_name)
            if any(g.name == full for g in all_):
                raise FormError(f"field name {full!r} is already used")
    if rect is not None:
        rect = fitz.Rect(rect).normalize()
        if rect.is_empty:
            raise FormError("the field rectangle is empty")
        if max(abs(a - b) for a, b in zip(rect, f.rect)) < 0.01:
            rect = None
    if not (props or rect is not None or caption is not None or (new_name and new_name != f.name)):
        return f
    with undo_step(d):
        if props:
            _set_props(d, [g.xref for g in group], props)
            now = [g for g in fields(d) if g.name == f.name]
            if props.keys() & {"choices", "multiselect", "editable", "max_length"}:
                _write(d, now, _fit(now[0]))
            elif f.kind not in TOGGLES:
                for g in now:
                    if g.kind != "button":
                        _render(d, g.page, g.xref)
        if rect is not None:
            _move(d, f.page, f.xref, rect)
        if caption is not None:
            _m.pdf_dict_putp(_ind(d, f.xref), "MK/CA", _m.pdf_new_text_string(str(caption)))
            _resynth(d._page(f.page).load_widget(f.xref))
        if new_name:
            done = set()
            for g in group:  # separate same-named fields are all renamed
                node = _node(_ind(d, g.xref))
                if _m.pdf_to_num(node) not in done:
                    done.add(_m.pdf_to_num(node))
                    _put(d, node, "T", new_name)
    name_now = f.name if not new_name else (f.name.rpartition(".")[0] + "." + new_name).lstrip(".")
    return next(g for g in fields(d, f.page) if g.xref == f.xref and g.name == name_now)


def _fit(f):
    """The current value of a field, cut down to what its new properties allow."""
    if f.kind == "text":
        return f.value[:f.max_length] if f.max_length else f.value
    if f.kind in TOGGLES:
        return f.value
    exports = [ex for _, ex in f.choices]
    chosen = f.value if isinstance(f.value, tuple) else (f.value,) if f.value else ()
    if not (f.kind == "combo" and f.editable):
        chosen = tuple(v for v in chosen if v in exports)
    return chosen if f.kind == "list" and f.multiselect else chosen[0] if chosen else ""


def _move(d, pno, xref, rect):
    """Set the visual rect. PDF y points up; the offset from MuPDF's space is taken from the old rect."""
    o = _ind(d, xref)
    s, ax, ay, x, y = _placement(d, pno, (pno, xref, o))
    new = d._ru(pno, rect)
    _put(d, o, "Rect", [float(ax + (new.x0 - x) / s), float(ay - (new.y1 - y) / s),
                        float(ax + (new.x1 - x) / s), float(ay - (new.y0 - y) / s)])
    if _kind(o) in ("text", "combo", "list", "button"):
        _render(d, pno, xref)


def move_field(d, field: Field, rect) -> Field:
    """Move or resize one widget to a visual rect."""
    return update_field(d, field, rect=rect)


def rename_field(d, field: Field, name: str) -> Field:
    return update_field(d, field, name=name)


def delete_field(d, field: Field) -> None:
    """Delete one widget; a field goes with its last widget."""
    _require_form(d)
    f = resolve(d, field)
    with undo_step(d):
        o = _ind(d, f.xref)
        gone, parent = f.xref, _get(o, "Parent")
        node = _m.pdf_to_num(parent)
        # through the live page: it may be held elsewhere (a selected markup) and would still draw the widget
        page = d._page(f.page)
        page.delete_widget(page.load_widget(f.xref))
        fields_ = _get(_root(d), "AcroForm/Fields")
        co = _get(_root(d), "AcroForm/CO")
        for _ in range(32):
            _remove_ref(fields_, gone)
            _remove_ref(co, gone)
            if not _has(parent):
                break
            _remove_ref(_get(parent, "Kids"), gone)
            kids = _get(parent, "Kids")
            if _has(kids) and _m.pdf_array_len(kids):
                break
            gone, parent = _m.pdf_to_num(parent), _get(parent, "Parent")
        _remove_ref(_get(_ind(d, d.doc.page_xref(f.page)), "Annots"), f.xref)
        rest = [g for g in fields(d) if g.name == f.name]
        if f.kind in TOGGLES and node and rest and rest[0].value not in [g.on_state for g in rest]:
            _put(d, _ind(d, node), "V", _Name("Off"))  # the selected button is the one removed


def duplicate_field(d, field: Field, rect=None, page: int | None = None, *, link: bool = False) -> Field:
    """Copy a widget (offset a little if no rect). The copy is a new field unless `link`; a radio button
    is added to its group."""
    f = resolve(d, field)
    if rect is None:
        rect = fitz.Rect(f.rect) + (12, 12, 12, 12)
    radio = f.kind == "radio"
    name = f.name if link or radio else unique_name(d, f.name)
    if "." in name:
        raise FormError("fields inside a group cannot be linked or added to")
    props = {k: getattr(f, k) for k in FLAGS}
    props.update(max_length=f.max_length, font_size=f.font_size, align=f.align, tooltip=f.tooltip)
    if not radio:
        props["default"] = f.default
    caption = _py(_get(_ind(d, f.xref), "MK/CA")) if f.kind == "button" else None
    with undo_step(d):
        new = add_field(d, f.page if page is None else page, rect, name, f.kind, caption, choices=f.choices,
                        export=None if radio else f.on_state, **props)
        if not link and not radio and f.kind not in ("button", "signature") and f.value != new.value:
            _write(d, [new], f.value)
    return resolve(d, new)


def set_tab_order(d, pno: int, order) -> None:
    """Reorder the widgets of a page; `order` lists all of them as Field objects or xrefs."""
    _require_form(d)
    wanted = [x.xref if isinstance(x, Field) else x for x in order]
    have = [f.xref for f in fields(d, pno)]
    if sorted(wanted) != sorted(have):
        raise FormError("the tab order must list every field on the page once")
    if wanted == have:
        return
    with undo_step(d):
        page = _ind(d, d.doc.page_xref(pno))
        annots = _get(page, "Annots")
        refs = iter(wanted)
        for i in range(_m.pdf_array_len(annots)):  # only the widget slots, so markups keep their stacking
            if _py(_get(_m.pdf_array_get(annots, i), "Subtype")) == "Widget":
                _m.pdf_array_put(annots, i, _ind(d, next(refs)))
        _put(d, page, "Tabs", None)


# ---- data exchange ----
def field_data(d) -> dict:
    """{name: value} of the fillable fields; passwords, buttons and signatures are left out."""
    out = {}
    for f in fields(d):
        if f.kind not in ("button", "signature") and not (f.kind == "text" and f.password):
            out.setdefault(f.name, f.value)
    return out


def _is_formula(s):
    """Text a spreadsheet would run (also when already quoted, so quoting round-trips)."""
    s = s.lstrip("'")
    return s[:1] in ("=", "@", "\t", "\r") or s[:1] in ("+", "-") and not re.fullmatch(r"[+-]\d+(\.\d+)?", s)


def _format(path, fmt):
    fmt = (fmt or os.path.splitext(path)[1].lstrip(".")).lower()
    if fmt not in ("fdf", "xfdf", "csv"):
        raise FormError(f"form data can be FDF, XFDF or CSV, not {fmt!r}")
    return fmt


def export_data(d, path: str, fmt: str | None = None) -> int:
    """Write field values as FDF, XFDF or CSV (chosen by extension). Returns the number of fields."""
    _require_form(d)
    fmt = _format(path, fmt)
    data = field_data(d)
    toggles = {f.name for f in fields(d) if f.kind in TOGGLES}
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\r\n")
        w.writerow(["name", "value"])
        for name, value in data.items():
            for v in (value if isinstance(value, tuple) and value else [value or ""]):
                w.writerow([("'" + s) if _is_formula(s) else s for s in (name, str(v))])
        blob = buf.getvalue().encode("utf-8-sig")
    elif fmt == "xfdf":
        rows = []
        for name, value in data.items():
            values = value if isinstance(value, tuple) else (value,)
            body = "".join(f"<value>{escape(_xml_safe(v))}</value>" for v in values)
            rows.append(f"<field name={quoteattr(_xml_safe(name))}>{body}</field>")
        blob = ('<?xml version="1.0" encoding="UTF-8"?>\n<xfdf xmlns="http://ns.adobe.com/xfdf/">\n<fields>\n'
                + "\n".join(rows) + "\n</fields>\n</xfdf>\n").encode("utf-8")
    else:
        def text(s):
            return fitz.get_pdf_str(s)

        def name_(s):
            return "/" + "".join(c if c.isalnum() and c.isascii() else
                                 "".join(f"#{b:02x}" for b in c.encode()) for c in s)

        rows = []
        for name, value in data.items():
            v = (name_(value) if name in toggles else
                 "[" + "".join(map(text, value)) + "]" if isinstance(value, tuple) else text(value))
            rows.append(f"<</T{text(name)}/V{v}>>")
        blob = ("%FDF-1.2\n1 0 obj\n<</FDF<</Fields[\n" + "\n".join(rows)
                + "\n]>>>>\nendobj\ntrailer\n<</Root 1 0 R>>\n%%EOF\n").encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(blob)
    return len(data)


def _xml_safe(s):
    return re.sub("[^\t\n\r -\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(s))


def _collect(out, name, values):
    if len(out) >= MAX_IMPORT_FIELDS and name not in out:
        raise FormError("the data file has too many fields")
    out.setdefault(name, []).extend(values)


def _read_csv(data):
    out = {}
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    for i, row in enumerate(rows):
        if not row or (i == 0 and [c.lower() for c in row[:2]] == ["name", "value"]):
            continue
        cells = [c[1:] if c.startswith("'") and _is_formula(c[1:]) else c for c in (row + [""])[:2]]
        _collect(out, cells[0], [cells[1]])
    return out


def _read_xfdf(data):
    def refuse(*_):
        raise FormError("XFDF with a document type declaration is refused")

    check = expat.ParserCreate()
    check.StartDoctypeDeclHandler = refuse
    check.Parse(data, True)
    out = {}
    todo = [(e, "") for e in ET.fromstring(data) if e.tag.rpartition("}")[2] == "fields"]
    while todo:
        node, prefix = todo.pop(0)
        for child in node:
            if child.tag.rpartition("}")[2] != "field":
                continue
            name = prefix + child.get("name", "")
            values = [v.text or "" for v in child if v.tag.rpartition("}")[2] == "value"]
            if values:
                _collect(out, name, values)
            if len(name) < 2000:
                todo.append((child, name + "."))
    return out


def _read_fdf(data):
    if not data.lstrip().startswith(b"%FDF"):
        raise FormError("not an FDF file")
    with fitz.open("pdf", b"%PDF-1.7\n" + data) as doc:
        pdf = fitz._as_pdf_document(doc)
        top = _get(_m.pdf_trailer(pdf), "Root/FDF/Fields")
        if not _has(top):
            raise FormError("the FDF file has no fields")
        out, todo, seen = {}, [(top, "")], 0
        while todo:
            array, prefix = todo.pop(0)
            for i in range(_m.pdf_array_len(array)):
                item = _m.pdf_array_get(array, i)
                seen += 1
                if seen > MAX_IMPORT_FIELDS:
                    raise FormError("the data file has too many fields")
                t = _py(_get(item, "T"))
                name = prefix + t if isinstance(t, str) else prefix.rstrip(".")
                if len(name) > 2000:
                    raise FormError("a field name in the data file is too long")
                v = _py(_get(item, "V"))
                if v is not None:
                    _collect(out, name, [str(x) for x in (v if isinstance(v, list) else [v])])
                if _has(_get(item, "Kids")):
                    todo.append((_get(item, "Kids"), name + "."))
    return out


def import_data(d, path: str, fmt: str | None = None) -> dict:
    """Fill the form from an FDF, XFDF or CSV file, treated as untrusted. One undo step.
    Returns {"applied": [...], "unchanged": [...], "unknown": [...], "rejected": {name: reason}}."""
    _require_form(d)
    fmt = _format(path, fmt)
    with open(path, "rb") as fh:
        data = fh.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise FormError("the data file is too large")
    try:
        values = {"csv": _read_csv, "xfdf": _read_xfdf, "fdf": _read_fdf}[fmt](data)
    except FormError:
        raise
    except Exception as e:
        raise FormError(f"cannot read the {fmt.upper()} file: {e}") from None
    groups = {}
    for f in fields(d):
        groups.setdefault(f.name, []).append(f)
    result = {"applied": [], "unchanged": [], "unknown": [], "rejected": {}}
    plan = []
    for name, vals in values.items():
        group = groups.get(name)
        if not group:
            result["unknown"].append(name)
            continue
        f = group[0]
        try:
            if f.readonly:
                raise FormError("read-only")
            multi = f.kind == "list" and f.multiselect
            if not multi and len(vals) > 1:
                raise FormError("more than one value")
            new = _check_value(group, [v for v in vals if v] if multi else vals[0] if vals else "")
        except FormError as e:
            result["rejected"][name] = str(e)
            continue
        if all(g.value == new for g in group):
            result["unchanged"].append(name)
        else:
            plan.append((group, new))
            result["applied"].append(name)
    if plan:
        with undo_step(d):
            for group, new in plan:
                _write(d, group, new)
    return result
