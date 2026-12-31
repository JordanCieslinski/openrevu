"""Bluebeam's fields in a stamp: &[Date], &[Time] and &[User] become today's date, the time and the person's name.
Bluebeam keeps them as text in the stamp file. The text is changed where it stands, so its font, colour and size stay,
and a centred line stays centred. No Qt."""
from __future__ import annotations

import getpass
import re
from datetime import datetime

import pymupdf as fitz

FIELD = re.compile(r"&\[(Date|Time|User)\]", re.IGNORECASE)
_STRING = rb"\((?:[^()\\]|\\.)*\)"
_PIECES = re.compile(rb"/(?P<font>[^\s/<>\[\]()]+)\s+(?P<size>[\d.]+)\s+Tf"
                     rb"|1 0 0 1 (?P<x>-?[\d.]+) (?P<y>-?[\d.]+) Tm\s*(?P<moved>" + _STRING + rb")\s*Tj"
                     rb"|" + _STRING, re.DOTALL)
_ESCAPE = re.compile(rb"\\([0-7]{1,3}|\r\n|.)", re.DOTALL)
_ESCAPED = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"\n": b"", b"\r": b"", b"\r\n": b""}


def person(doc=None) -> str:
    """The author's name of the drawing if one was set, else the full name of the person signed in to the computer."""
    login = getpass.getuser()
    if doc is not None and doc.author and doc.author != login:
        return doc.author
    try:
        import pwd
        full = pwd.getpwnam(login).pw_gecos.split(",")[0].strip()
    except (ImportError, KeyError):                         # Windows has no such list
        full = ""
    return full or login


def values(doc=None, now=None) -> dict:
    now = now or datetime.now()
    return {"date": f"{now.month}/{now.day}/{now.year}", "user": person(doc),
            "time": f"{now.hour % 12 or 12}:{now.minute:02} {'AM' if now.hour < 12 else 'PM'}"}


def fill(data: bytes, doc=None, now=None) -> bytes:
    """The PDF with the fields on its first page filled in; the same bytes if it has none."""
    try:
        with fitz.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass or not pdf.page_count:
                return data
            found = [a.xref for a in pdf[0].annots(types=(fitz.PDF_ANNOT_FREE_TEXT,))
                     if FIELD.search(a.info.get("content") or "")]
            words = values(doc, now) if found else {}
            changed = [_fill_one(pdf, xref, words) for xref in found]
            return pdf.tobytes() if any(changed) else data
    except (RuntimeError, ValueError, IndexError):          # damaged: whoever reads it next says so
        return data


def _fill_one(pdf, xref, words) -> bool:
    form = int(pdf.xref_get_key(xref, "AP/N")[1].split()[0])
    old = pdf.xref_stream(form)
    style = pdf.xref_get_key(xref, "DS")[1]
    align = re.search(r"text-align:\s*(\w+)", style)
    align = align.group(1) if align else "left"
    box = [float(v) for v in pdf.xref_get_key(form, "BBox")[1].strip("[] ").split()]
    font, size, fonts = "", 0.0, {}

    def one(piece):
        nonlocal font, size
        if piece["font"]:
            font, size = piece["font"].decode("latin1"), float(piece["size"])
            return piece[0]
        if not piece["moved"]:
            return piece[0]
        text = _plain(piece["moved"])
        new = FIELD.sub(lambda m: words[m[1].lower()], text)
        if new == text or not size:
            return piece[0]
        if font not in fonts:
            fonts[font] = _font(pdf, form, font)
        face, x = fonts[font], float(piece["x"])
        if any(not face.has_glyph(ord(c)) for c in new):
            return piece[0]
        before, after = face.text_length(text, size), face.text_length(new, size)
        left, right = box[0] + 1, box[2] - 1
        middle, end = x + before / 2, x + before
        room = {"center": 2 * min(middle - left, right - middle), "right": end - left}.get(align, right - x)
        scale = min(1.0, max(room, 1) / after)              # a long name is made smaller, never cut off
        after *= scale
        x = {"center": middle - after / 2, "right": end - after}.get(align, x)
        name = font.encode("latin1")
        smaller, back = ((b"/%s %.4f Tf " % (name, size * scale), b" /%s %.4f Tf" % (name, size))
                         if scale < 1 else (b"", b""))
        return b"%s1 0 0 1 %.4f %s Tm %s Tj%s" % (smaller, x, piece["y"], _quoted(new), back)

    new = _PIECES.sub(one, old)
    if new == old:
        return False
    pdf.update_stream(form, new)
    return True


def _font(pdf, form, name):
    ref = int(pdf.xref_get_key(form, f"Resources/Font/{name}")[1].split()[0])
    base, _, _, buffer = pdf.extract_font(ref)
    if buffer:
        return fitz.Font(fontbuffer=buffer)
    base = base.lower()
    family = "ti" if "times" in base else "co" if "courier" in base else "he"
    bold, italic = "bold" in base, "italic" in base or "oblique" in base
    return fitz.Font({"he": ("helv", "hebo", "heit", "hebi"), "ti": ("tiro", "tibo", "tiit", "tibi"),
                      "co": ("cour", "cobo", "coit", "cobi")}[family][bold + 2 * italic])


def _plain(string: bytes) -> str:
    def one(m):
        code = m[1]
        return bytes([int(code, 8) & 255]) if code[:1].isdigit() else _ESCAPED.get(code, code)
    return _ESCAPE.sub(one, string[1:-1]).decode("cp1252", "replace")


def _quoted(text: str) -> bytes:
    return b"(" + re.sub(rb"([()\\])", rb"\\\1", text.encode("cp1252", "replace")) + b")"
