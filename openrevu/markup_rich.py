"""Formatting for parts of a text box or callout: runs of bold, italic, underline, strikeout, colour, size and font,
bulleted and numbered paragraphs, line spacing, vertical alignment and inner margin. Qt-free.

The words stay in /Contents. The formatting is kept in /OR_Rich (lengths and styles, with a checksum of the words
they belong to) and written as standard rich text in /RC and /DS. The appearance is drawn here. When the words were
changed some other way, the per-word formatting no longer applies and only the settings of the whole box remain.
"""
from __future__ import annotations

import base64
import json
import re
import zlib
from xml.sax.saxutils import escape

import pymupdf as fitz

from . import markup_shapes as ms
from ._util import undo_step

mupdf = fitz.mupdf
KEY = "OR_Rich"
LISTS = (0, 1, 2)                       # none, bullets, numbers
VALIGN = ("top", "middle", "bottom")
SPACING, MARGIN = 1.2, 2.0
MAX_CHARS, _MAX_RUNS, _MAX_PARAS, _MAX_LINES, _MAX_STORED = 20000, 4000, 500, 500, 400_000
_FAMILY = {"helvetica": "Helvetica", "times": "Times", "courier": "Courier"}
_NOT_XML = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def normal(text):
    return str(text).replace("\r\n", "\n").replace("\r", "\n")


def _style(v):
    """One run's overrides, from untrusted data."""
    out = {}
    if not isinstance(v, dict):
        return out
    for k in "bius":
        if isinstance(v.get(k), bool):
            out[k] = v[k]
    if "z" in v:
        z = ms._num(v["z"], 1, 288, 0)
        if z:
            out["z"] = z
    c = v.get("c")
    if isinstance(c, (list, tuple)) and len(c) == 3 and all(ms._num(n, -1, 2, -1) >= 0 for n in c):
        out["c"] = [round(min(float(n), 1.0), 4) for n in c]
    if v.get("f") in ms.FONTS:
        out["f"] = v["f"]
    return out


def clean(data, text):
    """Validated formatting for `text`, or None. Runs and lists made for other words are dropped."""
    if not isinstance(data, dict):
        return None
    text = normal(text)
    va = data.get("va")
    out = {"sp": ms._num(data.get("sp"), 0.8, 4, SPACING), "va": va if va in (0, 1, 2) else 0,
           "m": ms._num(data.get("m"), 0, 72, MARGIN), "r": [], "l": []}
    if data.get("c") != _crc(text) or len(text) > MAX_CHARS:
        return out
    runs, total = data.get("r"), 0
    if isinstance(runs, list) and len(runs) <= _MAX_RUNS:
        good = []
        for run in runs:
            if not (isinstance(run, list) and len(run) == 2 and type(run[0]) is int and 0 < run[0] <= MAX_CHARS):
                break
            good.append([run[0], _style(run[1])])
            total += run[0]
        else:
            if total == len(text):
                out["r"] = good
    lists = data.get("l")
    if isinstance(lists, list):
        out["l"] = [v if v in LISTS else 0 for v in lists[:_MAX_PARAS]]
    return out


def _crc(text):
    return zlib.crc32(text.encode("utf-8", "surrogatepass"))


def special(data):
    """Whether this formatting needs more than an ordinary text box."""
    return bool(data) and (any(s for _n, s in data.get("r", ())) or any(data.get("l", ()))
                           or (data.get("sp", SPACING), data.get("va", 0), data.get("m", MARGIN)) != (SPACING, 0, MARGIN))


def contents(doc, xref):
    kind, value = doc.xref_get_key(xref, "Contents")
    return normal(value) if kind == "string" else ""


def read(doc, xref):
    kind, value = doc.xref_get_key(xref, KEY)
    if kind != "string" or len(value) > _MAX_STORED:
        return None
    try:
        return clean(json.loads(base64.b64decode(value)), contents(doc, xref))
    except (ValueError, TypeError, RecursionError, OverflowError):
        return None


def write(doc, xref, data):
    """Store formatting (or remove it, with its rich text, when nothing is special)."""
    text = contents(doc, xref)
    data = dict(data or {}, c=_crc(text))
    data = clean(data, text) and dict(clean(data, text), c=_crc(text))
    stored = base64.b64encode(json.dumps(data, separators=(",", ":")).encode()).decode() if special(data) else ""
    if len(stored) > _MAX_STORED:
        raise ValueError("That is too much formatting for one text box.")
    if stored:
        doc.xref_set_key(xref, KEY, f"({stored})")
    elif doc.xref_get_key(xref, KEY)[0] != "null":
        for key in (KEY, "RC", "DS"):
            doc.xref_set_key(xref, key, "null")


def foreign(doc, xref):
    """Rich text from another program: its formatting is not edited here."""
    return doc.xref_get_key(xref, "RC")[0] != "null" and doc.xref_get_key(xref, KEY)[0] == "null"


def drop(doc, xref, keys):
    """A setting applied to the whole box replaces what single words had of it."""
    data = read(doc, xref)
    if data:
        for _n, s in data["r"]:
            for k in keys:
                s.pop(k, None)
        write(doc, xref, data)


def gray(doc, xref, value):
    data = read(doc, xref)
    if data:
        for _n, s in data["r"]:
            if "c" in s:
                s["c"] = [round(value(s["c"]), 4)] * 3
        write(doc, xref, data)


# --- layout ----------------------------------------------------------------------------------------------------------
def _resolve(base, over):
    return {**base, **over}


def _face(s):
    return {"f": s["f"], "b": s["b"], "i": s["i"]}


def _width(text, s):
    return ms._measure(text, _face(s), s["z"]) if text else 0.0


def _paragraphs(text, data, base):
    """[(list kind, [(char, style), ...])]"""
    styles = []
    for n, over in data["r"]:
        styles += [_resolve(base, over)] * n
    if len(styles) != len(text):
        styles = [base] * len(text)
    out, at = [], 0
    for i, para in enumerate(text.split("\n")[:_MAX_PARAS]):
        kind = data["l"][i] if i < len(data["l"]) else 0
        first = styles[at] if at < len(styles) else base
        out.append((kind, first, list(zip(para, styles[at:at + len(para)]))))
        at += len(para) + 1
    return out


def _segments(chars):
    """Neighbouring characters with one style, joined."""
    out = []
    for ch, s in chars:
        if out and out[-1][1] is s:
            out[-1][0] += ch
        else:
            out.append([ch, s])
    return out


def _wide(chars):
    return sum(_width(t, s) for t, s in _segments(chars))


def _trim(chars):
    end = len(chars)
    while end and chars[end - 1][0].isspace():
        end -= 1
    return chars[:end]


def layout(text, data, base, width, height, pad):
    """Lines as (baseline from the top, [(x, text, style)]), and the height they take."""
    lines, y, number = [], None, 0
    for kind, first, chars in _paragraphs(normal(text)[:MAX_CHARS], data, base):
        number = number + 1 if kind == 2 else 0
        marker = "•" if kind == 1 else f"{number}." if kind == 2 else ""
        indent = max(first["z"] * 1.5, _width(marker, first) + first["z"] * 0.4) if marker else 0
        space = max(width - 2 * pad - indent, 1)
        words, word = [], []
        for c in chars:
            word.append(c)
            if c[0] == " ":
                words.append(word)
                word = []
        words.append(word)
        rows, row = [], []
        for word in words:
            if row and _wide(_trim(row + word)) > space:
                rows.append(row)
                row = []
            while not row and len(word) > 1 and _wide(_trim(word)) > space:      # a word wider than the box
                n, used = 0, 0.0
                while n < len(word) - 1 and (not n or used + _width(word[n][0], word[n][1]) <= space):
                    used += _width(word[n][0], word[n][1])
                    n += 1
                rows.append(word[:n])
                word = word[n:]
            row += word
        rows.append(row)
        for i, row in enumerate(rows):
            row = _trim(row)
            size = max((s["z"] for _c, s in row), default=first["z"])
            y = pad + size * 0.85 if y is None else y + size * data["sp"]
            spare = width - 2 * pad - indent - _wide(row)
            x = pad + indent + max(spare, 0) * (0, 0.5, 1)[base["q"]]
            segments = [(pad, marker, first)] if marker and not i else []
            for t, s in _segments(row):
                segments.append((x, t, s))
                x += _width(t, s)
            lines.append((y, size, segments))
            if len(lines) >= _MAX_LINES or y - size > height:
                break
        if len(lines) >= _MAX_LINES or (y or 0) - first["z"] > height:
            break
    used = lines[-1][0] + lines[-1][1] * 0.3 - pad if lines else 0
    shift = max(height - 2 * pad - used, 0) * (0, 0.5, 1)[data["va"]]
    return [(y + shift, segments) for y, _size, segments in lines], used


# --- drawing ---------------------------------------------------------------------------------------------------------
def _name(s):
    return ms.FONTS[s["f"]][0][(1 if s["b"] else 0) + (2 if s["i"] else 0)]


def _pdf_name(s):
    return ms.FONTS[s["f"]][1][(1 if s["b"] else 0) + (2 if s["i"] else 0)]


def _ink(doc, lines, width, height):
    """(operators, resources) for laid out text in a box whose lower left corner is the origin."""
    f = ms._f
    try:
        for _y, segments in lines:
            for _x, t, _s in segments:
                t.encode("cp1252")
        plain = True
    except UnicodeError:
        plain = False
    rules = []
    for y, segments in lines:
        for x, t, s in segments:
            w, z = _width(t, s), s["z"]
            for on, lift in ((s["u"], -0.12), (s["s"], 0.28)):
                if on and w:
                    rules.append(f"{f(*s['c'])} rg {f(x, height - y + z * lift, w, z * 0.06)} re f")
    if plain:
        names, ops = [], []
        for y, segments in lines:
            for x, t, s in segments:
                base = _pdf_name(s)
                if base not in names:
                    names.append(base)
                ops.append(f"BT /F{names.index(base)} {f(s['z'])} Tf {f(*s['c'])} rg 1 0 0 1 {f(x, height - y)} Tm "
                           f"<{t.encode('cp1252').hex()}> Tj ET")
        res = "".join(f"/F{i} {ms._font(doc, base)} 0 R" for i, base in enumerate(names))
        return "\n".join(ops + rules), f"<</Font<<{res}>>>>"
    with fitz.open() as scratch:                  # embedded subsets, with substitutes for missing letters
        page = scratch.new_page(width=max(width, 1), height=max(height, 1))
        writers, faces = {}, {}
        for y, segments in lines:
            for x, t, s in segments:
                if not t:
                    continue
                colour = tuple(s["c"])
                if colour not in writers:
                    writers[colour] = fitz.TextWriter(page.rect, color=colour)
                name = _name(s)
                faces.setdefault(name, fitz.Font(name))
                writers[colour].append((x, y), t, font=faces[name], fontsize=s["z"])
        for writer in writers.values():
            writer.write_text(page)
        scratch.subset_fonts()
        page = scratch[0]
        src = fitz._as_pdf_document(scratch)
        res = mupdf.pdf_dict_gets(mupdf.pdf_lookup_page_obj(src, 0), "Resources")
        graft = mupdf.pdf_graft_object(fitz._as_pdf_document(doc), res)
        return "\n".join(["q", page.read_contents().decode("latin-1"), "Q"] + rules), graft


def base_style(doc, xref, spec):
    """The settings of the whole box, which runs override."""
    size, colour = ms._da(doc, xref)
    font = spec.get("font") or {}
    q = doc.xref_get_key(xref, "Q")[1]
    return {"f": font.get("f", "helvetica"), "b": font.get("b", False), "i": font.get("i", False), "u": False,
            "s": False, "z": size, "c": list(colour), "q": int(q) if q in ("1", "2") else 0}


def draw(doc, xref, spec, data, width, height, border):
    """Text of a box for markup_shapes._draw_box, which also writes the rich text strings."""
    text, base = contents(doc, xref), base_style(doc, xref, spec)
    lines, _used = layout(text, data, base, width, height, data["m"] + border)
    rich, style = rich_text(text, data, base)
    doc.xref_set_key(xref, "RC", fitz.get_pdf_str(rich))
    doc.xref_set_key(xref, "DS", fitz.get_pdf_str(style))
    return _ink(doc, lines, width, height)


def _hex(c):
    return "#" + "".join(f"{round(v * 255):02X}" for v in c)


def _css(s):
    deco = " ".join(n for on, n in ((s["u"], "underline"), (s["s"], "line-through")) if on)
    return (f"font-family:{_FAMILY[s['f']]};font-size:{s['z']:g}pt;color:{_hex(s['c'])};"
            f"font-weight:{'bold' if s['b'] else 'normal'};font-style:{'italic' if s['i'] else 'normal'}"
            + (f";text-decoration:{deco}" if deco else ""))


def rich_text(text, data, base):
    """(/RC, /DS). Markers of lists are written as text: PDF rich text has no list elements."""
    paragraphs, number = [], 0
    align = ms.ALIGN[base["q"]]
    for kind, _first, chars in _paragraphs(normal(text)[:MAX_CHARS], data, base):
        number = number + 1 if kind == 2 else 0
        marker = "• " if kind == 1 else f"{number}. " if kind == 2 else ""
        spans = "".join(f'<span style="{_css(s)}">{escape(_NOT_XML.sub("", t))}</span>' for t, s in _segments(chars))
        paragraphs.append(f'<p style="text-align:{align}">{marker}{spans}</p>')
    body = ('<?xml version="1.0"?><body xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:xfa="http://www.xfa.org/schema/xfa-data/1.0/" xfa:APIVersion="Acrobat:11.0.0" xfa:spec="2.0.2" '
            f'style="{_css(base)};line-height:{data["sp"] * base["z"]:g}pt">' + "".join(paragraphs) + "</body>")
    style = f"font: {_FAMILY[base['f']]},sans-serif {base['z']:g}pt; text-align:{align}; color:{_hex(base['c'])}"
    return body, style


# --- the markup ------------------------------------------------------------------------------------------------------
def box_of(m):
    """(the text box of a markup, its spec or None). ValueError for one without editable text."""
    box, spec = ms._text_target(m)
    if box.kind != "FreeText":
        raise ValueError("this markup is not a text box")
    return box, spec


def state(m):
    """What the in-place editor needs: the words, the formatting and the box settings."""
    box, spec = box_of(m)
    doc, x = box.d.doc, box.xref
    data = read(doc, x) or {"r": [], "l": [], "sp": SPACING, "va": 0, "m": MARGIN}
    return {"text": contents(doc, x), **{k: data[k] for k in ("r", "l", "sp", "va", "m")},
            "base": base_style(doc, x, spec or {})}


def apply(m, text, runs=(), lists=(), spacing=SPACING, valign=0, margin=MARGIN, align=None):
    """Set the words and formatting of a text box, callout or Cloud+ text as one undo step."""
    text = normal(text)
    if not text.strip():
        raise ValueError("the text cannot be empty")
    if len(text) > MAX_CHARS:
        raise ValueError(f"a text box holds at most {MAX_CHARS} characters")
    box, _spec = box_of(m)
    m.check_unlocked()
    box.check_unlocked()
    data = {"c": _crc(text), "r": [list(r) for r in runs], "l": list(lists), "sp": spacing, "va": valign, "m": margin}
    with undo_step(m.d):
        if text != normal(m.comment) or text != contents(box.d.doc, box.xref):
            m.set_comment(text)
        if align is not None:
            ms.format_text(m, align=align)
        box, spec = box_of(m)
        doc, x = box.d.doc, box.xref
        had = read(doc, x) is not None
        if not special(data) and not had:
            return
        if spec is None:
            r = doc.xref_get_key(x, "Rotate")[1]
            ms._write(doc, x, {"t": "box", "rot": int(r) % 360 if r.isdigit() else 0})
        write(doc, x, data)
        box.annot.update()
