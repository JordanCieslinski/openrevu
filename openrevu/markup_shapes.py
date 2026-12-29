"""Arc, dimension, clouds, highlighter, hatch fills and text formatting, plus eraser, format painter,
clipboard, order and lock operations. Qt-free.

A markup that needs a drawing MuPDF cannot make carries an OR_Draw key. Everything PDF can express stays in the
standard keys (C, IC, BS, CA, DA, Q, LE, vertices, contents), so the ordinary style setters keep working. Every
`Annot.update()` in the process is followed by `rebuild()`, which redraws such markups; without that, any caller of
update() would replace the drawing with MuPDF's own.
"""
from __future__ import annotations

import base64
import json
import math
import re
import uuid

import pymupdf as fitz

from . import flags, hatches, pictures, turn
from ._util import mutates, undo_step
from .selection import GROUP_KEY, group_id

mupdf = fitz.mupdf

DRAW_KEY = "OR_Draw"
TYPES = ("shape", "arc", "dimension", "cloud", "cloudplus", "cloudbox", "leader", "highlighter", "box")
HATCHES = ("diagonal", "reverse diagonal", "cross", "diagonal cross", "horizontal", "vertical", "brick", "dots")
# family -> (normal, bold, italic, bold italic) base-14 name, PDF name of each, and the /DA resource name
FONTS = {"helvetica": (("helv", "hebo", "heit", "hebi"),
                       ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique"), "Helv"),
         "times": (("tiro", "tibo", "tiit", "tibi"),
                   ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic"), "TiRo"),
         "courier": (("cour", "cobo", "coit", "cobi"),
                     ("Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique"), "Cour")}
ALIGN = ("left", "center", "right")
LOCK_FLAGS = fitz.PDF_ANNOT_IS_LOCKED | fitz.PDF_ANNOT_IS_LOCKED_CONTENTS
_TEXT_KINDS = ("Highlight", "Underline", "StrikeOut", "Squiggly")
_MAX_LINES, _MAX_DOTS = 1500, 4000


# --- stored parameters -------------------------------------------------------------------------------------------
def _num(v, low, high, default):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return min(max(float(v), low), high)
    return default


def _clean(spec):
    """Validate and bound parameters that came from a file or a clipboard. None if unusable."""
    if not isinstance(spec, dict) or spec.get("t") not in TYPES:
        return None
    out = {"t": spec["t"], "rot": spec.get("rot") if spec.get("rot") in (0, 90, 180, 270) else 0,
           "arc": _num(spec.get("arc"), 4, 200, 14.0), "size": _num(spec.get("size"), 1, 288, 10.0)}
    h = spec.get("hatch")
    if isinstance(h, dict) and (h.get("p") in HATCHES or (h.get("p") == "custom" and isinstance(h.get("n"), str))):
        out["hatch"] = {"p": h["p"], "s": _num(h.get("s"), 1, 500, 8.0), "w": _num(h.get("w"), 0.05, 20, 0.7),
                        "own": h.get("own") is True}
        if h["p"] == "custom":
            try:
                out["hatch"].update(n=h["n"][:hatches.MAX_NAME], f=hatches.clean(h.get("f")))
            except ValueError:
                del out["hatch"]
    f = spec.get("font")
    if isinstance(f, dict) and f.get("f") in FONTS:
        out["font"] = {"f": f["f"], "b": f.get("b") is True, "i": f.get("i") is True}
    at = spec.get("at")   # Cloud+: where the leader meets the cloud, as fractions of the outline's bounds
    if isinstance(at, list) and len(at) == 2:
        out["at"] = [_num(v, 0, 1, 0.5) for v in at]
    return out


def read(doc, xref):
    kind, value = doc.xref_get_key(xref, DRAW_KEY)
    if kind != "string" or len(value) > 4000:
        return None
    try:
        return _clean(json.loads(base64.b64decode(value)))
    except (ValueError, TypeError, RecursionError, OverflowError):
        return None


def _write(doc, xref, spec):
    doc.xref_set_key(xref, DRAW_KEY, "(%s)" % base64.b64encode(json.dumps(_clean(spec)).encode()).decode())


def _array(doc, xref, key):
    kind, value = doc.xref_get_key(xref, key)
    if kind != "array":
        return None
    try:
        return [float(v) for v in value.strip("[]").split()[:8]]
    except ValueError:
        return None


def _colour(doc, xref, key):
    """A colour array as RGB, or None."""
    v = _array(doc, xref, key)
    if not v or len(v) not in (1, 3, 4) or not all(0 <= c <= 1 for c in v):
        return None
    if len(v) == 1:
        return tuple(v * 3)
    return tuple(v) if len(v) == 3 else tuple((1 - c) * (1 - v[3]) for c in v[:3])


def _set_colour(doc, xref, key, col):
    doc.xref_set_key(xref, key, "[%s]" % " ".join(f"{c:g}" for c in col) if col else "null")


def _da(doc, xref):
    """(size, text colour) of a FreeText default appearance."""
    v = doc.xref_get_key(xref, "DA")[1]
    size = re.findall(r"([\d.]+)\s+Tf\b", v)
    rgb = re.findall(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg\b", v)
    grey = re.findall(r"([\d.]+)\s+g\b", v)
    col = tuple(map(float, rgb[-1])) if rgb else (float(grey[-1]),) * 3 if grey else (0.0, 0.0, 0.0)
    return float(size[-1]) if size else 12.0, col


def _set_da(doc, xref, font, size, col):
    doc.xref_set_key(xref, "DA", fitz.get_pdf_str("%g %g %g rg /%s %g Tf" % (*col, FONTS[font][2], size)))


# --- drawing (PDF user space, y up) ------------------------------------------------------------------------------
def _f(*v):
    return " ".join(f"{x:.4f}".rstrip("0").rstrip(".") for x in v)   # PDF numbers have no exponent form


def _bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return fitz.Rect(min(xs), min(ys), max(xs), max(ys))


def _turn(p, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return p[0] * c - p[1] * s, p[0] * s + p[1] * c


def _cm(deg, at=(0, 0)):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return _f(c, s, -s, c, *at) + " cm"


def _poly(pts, close):
    return f"{_f(*pts[0])} m " + " ".join(f"{_f(*p)} l" for p in pts[1:]) + (" h" if close else "")


def _curves(start, curves):
    return f"{_f(*start)} m " + " ".join(f"{_f(*a, *b, *c)} c" for a, b, c in curves)


def _ellipse(r):
    cx, cy, a, b, k = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, r.width / 2, r.height / 2, 0.5523
    return _curves((cx + a, cy), [((cx + a, cy + k * b), (cx + k * a, cy + b), (cx, cy + b)),
                                  ((cx - k * a, cy + b), (cx - a, cy + k * b), (cx - a, cy)),
                                  ((cx - a, cy - k * b), (cx - k * a, cy - b), (cx, cy - b)),
                                  ((cx + k * a, cy - b), (cx + a, cy - k * b), (cx + a, cy))]) + " h"


def _scallops(pts, arc):
    """(start, [bezier]) of outward bulges around a closed outline."""
    if len(pts) > 2 and math.dist(pts[0], pts[-1]) < 1e-3:
        pts = pts[:-1]
    edges = list(zip(pts, pts[1:] + pts[:1]))
    side = 1 if sum(a[0] * b[1] - b[0] * a[1] for a, b in edges) > 0 else -1
    arc = max(arc, sum(math.dist(*e) for e in edges) / 2000)   # bound the work for enormous outlines
    out = []
    for a, b in edges:
        length = math.dist(a, b)
        if length < 1e-6:
            continue
        n = max(1, round(length / arc))
        dx, dy = (b[0] - a[0]) / n, (b[1] - a[1]) / n
        h = 0.47                                     # peak = 0.75 h = 0.35 of a scallop, as cloud_points draws
        nx, ny = side * dy * h, -side * dx * h
        for i in range(n):
            p = (a[0] + dx * i, a[1] + dy * i)
            q = (p[0] + dx, p[1] + dy)
            out.append(((p[0] + nx, p[1] + ny), (q[0] + nx, q[1] + ny), q))
    return pts[0], out


def _bez(p0, c, t):
    u = 1 - t
    return tuple(u ** 3 * p0[i] + 3 * u * u * t * c[0][i] + 3 * u * t * t * c[1][i] + t ** 3 * c[2][i] for i in (0, 1))


def _sample(start, curves):
    pts = [start]
    for c in curves:
        p0 = pts[-1]
        pts += [_bez(p0, c, t) for t in (0.25, 0.5, 0.75, 1)]
    return pts


def _arc(a, b, c):
    """Beziers from a through b to c along their circle, or None if the points are in a line."""
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-6:
        return None
    sq = [p[0] ** 2 + p[1] ** 2 for p in (a, b, c)]
    ox = (sq[0] * (b[1] - c[1]) + sq[1] * (c[1] - a[1]) + sq[2] * (a[1] - b[1])) / d
    oy = (sq[0] * (c[0] - b[0]) + sq[1] * (a[0] - c[0]) + sq[2] * (b[0] - a[0])) / d
    r = math.dist((ox, oy), a)
    if r > 1e6:
        return None
    t0, t1, t2 = (math.atan2(p[1] - oy, p[0] - ox) for p in (a, b, c))
    sweep = (t2 - t0) % math.tau
    if (t1 - t0) % math.tau > sweep:          # b is on the other way round
        sweep -= math.tau
    n = max(1, math.ceil(abs(sweep) / (math.pi / 2)))
    step = sweep / n
    k = 4 / 3 * math.tan(step / 4) * r
    out = []
    for i in range(n):
        u, v = t0 + step * i, t0 + step * (i + 1)
        p, q = (ox + r * math.cos(u), oy + r * math.sin(u)), (ox + r * math.cos(v), oy + r * math.sin(v))
        out.append(((p[0] - k * math.sin(u), p[1] + k * math.cos(u)),
                    (q[0] + k * math.sin(v), q[1] - k * math.cos(v)), q))
    return out


def _hatch(box, clip, hatch, colour, rot):
    """Line work clipped to `clip`; directions are as seen on the page when it was applied."""
    p, spacing, width = hatch["p"], hatch["s"], hatch["w"]
    if p == "custom":
        return _custom_hatch(box, clip, hatch, colour, rot)
    angles = {"diagonal": (45,), "reverse diagonal": (-45,), "cross": (0, 90), "diagonal cross": (45, -45),
              "horizontal": (0,), "vertical": (90,), "brick": (0,), "dots": (0,)}[p]
    ops = [f"q {clip} W n {_f(*colour)} RG {_f(width)} w [] 0 d"]
    for angle in angles:
        turn = angle + rot
        local = _bbox([_turn(q, -turn) for q in (box.tl, box.tr, box.bl, box.br)])
        w, h, s = local.width, local.height, spacing
        if p == "dots":
            s = max(s, math.sqrt(w * h / _MAX_DOTS), w / _MAX_DOTS, h / _MAX_DOTS)
        elif p == "brick":
            s = max(s, math.sqrt(w * h / _MAX_DOTS), h / _MAX_LINES, w / _MAX_DOTS)
        else:
            s = max(s, h / _MAX_LINES)
        rows = range(math.floor(local.y0 / s), math.ceil(local.y1 / s) + 1)
        cols = lambda step: range(math.floor(local.x0 / step) - 1, math.ceil(local.x1 / step) + 1)  # noqa: E731
        ops.append("q " + _cm(turn))
        if p == "dots":
            ops.append(f"1 J {_f(max(width * 2, 1.2))} w")
            ops += [f"{_f(i * s, j * s)} m {_f(i * s, j * s)} l" for j in rows for i in cols(s)]
        else:
            ops += [f"{_f(local.x0, j * s)} m {_f(local.x1, j * s)} l" for j in rows]
            if p == "brick":
                ops += [f"{_f(x, j * s)} m {_f(x, (j + 1) * s)} l" for j in rows
                        for x in (i * 2 * s + (j % 2) * s for i in cols(2 * s))]
        ops.append("S Q")
    ops.append("Q")
    return "\n".join(ops)


def _custom_hatch(box, clip, hatch, colour, rot):
    def bounds(turn):
        local = _bbox([_turn(q, -turn) for q in (box.tl, box.tr, box.bl, box.br)])
        return local.x0, local.y0, local.x1, local.y1
    ops = [f"q {clip} W n {_f(*colour)} RG {_f(hatch['w'])} w [] 0 d"]
    budget = _MAX_DOTS
    for turn, dash, period, rows in hatches.lines(hatch["f"], hatch["s"], bounds, rot, _MAX_LINES):
        ops.append("q " + _cm(turn) + (f" 1 J" if dash else ""))
        for x0, x1, y, start in rows[:budget]:
            if dash:                                    # the dashes of every line keep their place
                ops.append(f"[{' '.join(_f(v) for v in dash)}] {_f((x0 - start) % period)} d")
            ops.append(f"{_f(x0, y)} m {_f(x1, y)} l S")
        budget = max(budget - len(rows), 0)
        ops.append("Q")
    ops.append("Q")
    return "\n".join(ops)


def _end(code, tip, back, size):
    """A line ending at `tip`; `back` is the next point of the line."""
    length = math.dist(tip, back) or 1
    ux, uy = (back[0] - tip[0]) / length, (back[1] - tip[1]) / length

    def at(along, across):
        return tip[0] + ux * along - uy * across, tip[1] + uy * along + ux * across

    s = size
    if code == fitz.PDF_ANNOT_LE_BUTT:
        pts, op = [at(0, s / 1.5), at(0, -s / 1.5)], "S"
    elif code == fitz.PDF_ANNOT_LE_SLASH:
        pts, op = [at(-s / 2, s / 2), at(s / 2, -s / 2)], "S"
    elif code in (fitz.PDF_ANNOT_LE_OPEN_ARROW, fitz.PDF_ANNOT_LE_CLOSED_ARROW,
                  fitz.PDF_ANNOT_LE_R_OPEN_ARROW, fitz.PDF_ANNOT_LE_R_CLOSED_ARROW):
        d = -s if code in (fitz.PDF_ANNOT_LE_R_OPEN_ARROW, fitz.PDF_ANNOT_LE_R_CLOSED_ARROW) else s
        pts = [at(d, s / 2.5), tip, at(d, -s / 2.5)]
        op = "b" if code in (fitz.PDF_ANNOT_LE_CLOSED_ARROW, fitz.PDF_ANNOT_LE_R_CLOSED_ARROW) else "S"
    elif code == fitz.PDF_ANNOT_LE_CIRCLE:
        return _ellipse(fitz.Rect(tip[0] - s / 3, tip[1] - s / 3, tip[0] + s / 3, tip[1] + s / 3)) + " b", [at(-s, s), at(s, -s)]
    elif code in (fitz.PDF_ANNOT_LE_SQUARE, fitz.PDF_ANNOT_LE_DIAMOND):
        q = s / 3
        pts = [at(q, q), at(-q, q), at(-q, -q), at(q, -q)] if code == fitz.PDF_ANNOT_LE_SQUARE \
            else [at(q * 1.4, 0), at(0, q * 1.4), at(-q * 1.4, 0), at(0, -q * 1.4)]
        op = "b"
    else:
        return "", []
    return f"{_poly(pts, op == 'b')} {op}", pts


def _face(font):
    return (font or {}).get("f", "helvetica"), (1 if (font or {}).get("b") else 0) + (2 if (font or {}).get("i") else 0)


def _measure(text, font, size):
    family, style = _face(font)
    name = FONTS[family][0][style]
    try:
        text.encode("cp1252")
    except UnicodeError:
        return fitz.Font(name).text_length(text, size)
    return fitz.get_text_length(text, name, size)


def _wrap(text, font, size, width):
    out = []
    for para in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")[:500]:
        line = ""
        for word in re.split(r"(?<= )", para):
            if line and _measure((line + word).rstrip(), font, size) > width:
                out.append(line.rstrip())
                line = ""
            while len(word) > 1 and not line and _measure(word.rstrip(), font, size) > width:   # a word wider than the box
                n = max(1, next((i for i in range(1, len(word)) if _measure(word[:i + 1], font, size) > width), len(word)))
                out.append(word[:n])
                word = word[n:]
            line += word
        out.append(line.rstrip())
    return out


def _text(doc, lines, font, size, colour, width, height):
    """Text in a box of width x height whose lower left corner is the origin. `lines` are (x, baseline from top, text).
    Returns (operators, font resources). Characters outside WinAnsi need embedded (and substituted) glyphs."""
    family, style = _face(font)
    name = FONTS[family][0][style]
    try:
        coded = [(x, y, t.encode("cp1252").hex()) for x, y, t in lines]
    except UnicodeError:
        with fitz.open() as scratch:
            page = scratch.new_page(width=max(width, 1), height=max(height, 1))
            writer = fitz.TextWriter(page.rect, color=colour)
            face = fitz.Font(name)
            for x, y, t in lines:
                if t:
                    writer.append((x, y), t, font=face, fontsize=size)
            writer.write_text(page)
            scratch.subset_fonts()
            page = scratch[0]
            src = fitz._as_pdf_document(scratch)
            res = mupdf.pdf_dict_gets(mupdf.pdf_lookup_page_obj(src, 0), "Resources")
            graft = mupdf.pdf_graft_object(fitz._as_pdf_document(doc), res)
            return page.read_contents().decode("latin-1"), graft
    base = FONTS[family][1][style]
    ops = [f"BT /F0 {_f(size)} Tf {_f(*colour)} rg"]
    ops += [f"1 0 0 1 {_f(x, height - y)} Tm <{t}> Tj" for x, y, t in coded]
    return "\n".join(ops + ["ET"]), f"<</Font<</F0 {_font(doc, base)} 0 R>>>>"


def _font(doc, base):
    """One indirect object per face and open document. It must be indirect: MuPDF caches fonts by object,
    and corrupts memory on an inline one when recolouring."""
    cache = doc.__dict__.setdefault("_openrevu_fonts", {})
    x = cache.get(base, 0)
    if not 0 < x < doc.xref_length() or doc.xref_get_key(x, "BaseFont")[1] != "/" + base:
        x = cache[base] = doc.get_new_xref()
        doc.update_object(x, f"<</Type/Font/Subtype/Type1/BaseFont/{base}/Encoding/WinAnsiEncoding>>")
    return x


def _install(doc, xref, ops, box, opacity, blend, resources=None):
    """Give the annotation a new appearance drawn in PDF user space within `box`."""
    old = doc.xref_get_key(xref, "AP/N")
    if old[0] == "xref":        # reuse MuPDF's stream (as it does itself), so edits leave no orphans behind
        n = int(old[1].split()[0])
    else:
        n = doc.get_new_xref()
    doc.update_object(n, "<</Type/XObject/Subtype/Form>>")
    doc.update_stream(n, ("q /H gs\n" + "\n".join(ops) + "\nQ\n").encode("latin-1"), new=1)
    doc.xref_set_key(n, "BBox", "[%s]" % _f(*box))
    state = f"<</H<</Type/ExtGState/CA {_f(opacity)}/ca {_f(opacity)}{'/BM/Multiply' if blend else ''}>>>>"
    if resources is None or isinstance(resources, str):
        doc.xref_set_key(n, "Resources", resources or "<<>>")
        doc.xref_set_key(n, "Resources/ExtGState", state)
    else:                                       # grafted from the scratch page that shaped the text
        if mupdf.pdf_is_indirect(resources):
            res = mupdf.pdf_to_num(resources)
        else:
            res = doc.get_new_xref()
            mupdf.pdf_update_object(fitz._as_pdf_document(doc), res, resources)
        doc.xref_set_key(res, "ExtGState", state)
        doc.xref_set_key(n, "Resources", f"{res} 0 R")
    doc.xref_set_key(xref, "AP", f"<</N {n} 0 R>>")


def _to_pdf(page):
    """(x, y) in annotation space -> PDF user space."""
    cb, top = page.cropbox, page.mediabox.y1
    return lambda p: (p[0] + cb.x0, top - cb.y0 - p[1])


def _points(annot, page):
    f = _to_pdf(page)
    return [f(p) for p in annot.vertices or []]


def _draw_box(doc, annot, spec):
    """A formatted text box: /C fill, /MK/BC border, /DA size and colour, /Q alignment."""
    x = annot.xref
    rect = fitz.Rect(_array(doc, x, "Rect")).normalize()
    size, colour = _da(doc, x)
    border = _colour(doc, x, "MK/BC")
    bw = max(annot.border.get("width") or 0, 0) if border else 0
    fill = _colour(doc, x, "C")
    ops = []
    if fill:
        ops.append(f"{_f(*fill)} rg {_f(*rect[:2], rect.width, rect.height)} re f")
    if bw:
        dashes = annot.border.get("dashes") or ()
        ops.append(f"{_f(*border)} RG {_f(bw)} w [{_f(*dashes) if dashes else ''}] 0 d "
                   f"{_f(rect.x0 + bw / 2, rect.y0 + bw / 2, rect.width - bw, rect.height - bw)} re S")
    rot = spec["rot"]
    w, h = (rect.height, rect.width) if rot % 180 else (rect.width, rect.height)
    corner = {0: (rect.x0, rect.y0), 90: (rect.x1, rect.y0), 180: (rect.x1, rect.y1), 270: (rect.x0, rect.y1)}[rot]
    font, pad = spec.get("font"), 2 + bw
    rich = markup_rich.read(doc, x)
    q = doc.xref_get_key(x, "Q")[1]
    align = int(q) if q in ("1", "2") else 0
    lines, y = [], pad + size * 0.85
    for line in _wrap(annot.info.get("content", ""), font, size, max(w - 2 * pad, 1)) if rich is None else ():
        if y - size > h or len(lines) >= 500:
            break
        spare = w - 2 * pad - _measure(line, font, size) if align else 0
        lines.append((pad + spare * (0.5 if align == 1 else 1 if align == 2 else 0), y, line))
        y += size * 1.2
    if rich is None:
        text, res = _text(doc, lines, font, size, colour, w, h)
    else:
        text, res = markup_rich.draw(doc, x, spec, rich, w, h, bw)
    ops.append(f"q {_f(*rect[:2], rect.width, rect.height)} re W n {_cm(rot, corner)}\n{text}\nQ")
    opacity = annot.opacity
    _install(doc, x, ops, rect, opacity if 0 <= opacity < 1 else 1, False, res)


def rebuild(annot):
    """Redraw an OpenRevu drawing after MuPDF regenerated the appearance. Does nothing to other annotations."""
    page = annot.parent
    if page is None:
        return
    doc = page.parent
    spec = read(doc, annot.xref)
    if spec is None:
        return
    t, x, kind = spec["t"], annot.xref, annot.type[1]
    if t in ("cloudplus", "cloudbox", "leader"):
        _attach_leader(page, annot)
    if t == "leader":
        return
    if kind == "FreeText":
        return _draw_box(doc, annot, spec)
    colours, border = annot.colors, annot.border
    stroke = tuple(colours.get("stroke") or ()) or None
    fill = tuple(colours.get("fill") or ()) or None
    width = max(border.get("width", 1), 0)
    dashes = border.get("dashes") or ()
    opacity = annot.opacity
    opacity = opacity if 0 <= opacity <= 1 else 1
    ends = tuple(annot.line_ends or (0, 0))
    pen = [f"{_f(*stroke or (0, 0, 0))} RG {_f(width)} w [{_f(*dashes) if dashes else ''}] 0 d"]
    pad = width / 2 + 1
    ops, res, hatch = [], None, spec.get("hatch")
    hatch_colour = hatch and ((hatch["own"] and _colour(doc, x, "MK/BG")) or stroke or (0, 0, 0))

    def area(path, box):
        if fill:
            ops.append(f"{_f(*fill)} rg {path} f")
        if hatch and not box.is_empty:
            ops.append(_hatch(box, path, hatch, hatch_colour, spec["rot"]))
        if stroke and width:
            ops.extend(pen + [f"{path} S"])

    def endings(tip0, back0, tip1, back1):
        extra = []
        for code, tip, back in ((ends[0], tip0, back0), (ends[1], tip1, back1)):
            op, pts = _end(code, tip, back, max(6, 4 * width))
            if op:
                ops.extend(pen + [f"{_f(*fill or stroke or (0, 0, 0))} rg [] 0 d {op}"])
                extra.extend(pts)
        return extra

    if t == "highlighter":
        f = _to_pdf(page)
        strokes = [[f(p) for p in st] for st in annot.vertices or []]
        if not strokes:
            return
        ops.extend(pen + ["1 J 1 j"] + [_poly(st if len(st) > 1 else st * 2, False) for st in strokes] + ["S"])
        box = _bbox([p for st in strokes for p in st])
    elif kind in ("Square", "Circle"):
        outer = fitz.Rect(_array(doc, x, "Rect")).normalize()
        rd = _array(doc, x, "RD") or [0, 0, 0, 0]
        inner = fitz.Rect(outer.x0 + rd[0], outer.y0 + rd[1], outer.x1 - rd[2], outer.y1 - rd[3])
        area(_ellipse(inner) if kind == "Circle" else f"{_f(*inner[:2], inner.width, inner.height)} re", inner)
        return _install(doc, x, ops, outer, opacity, False)
    elif kind in ("Polygon", "PolyLine", "Line"):
        pts = _points(annot, page)
        if len(pts) < 2:
            return
        if t in ("cloud", "cloudplus"):
            start, curves = _scallops(pts, spec["arc"])
            drawn = _sample(start, curves)
            area(_curves(start, curves) + " h", _bbox(drawn))
            box = _bbox(drawn)
        elif t == "arc":
            curves = _arc(*pts) if len(pts) == 3 else None
            drawn = _sample(pts[0], curves) if curves else pts
            path = _curves(pts[0], curves) if curves else _poly(pts, False)
            ops.extend(pen + [f"{path} S"])
            back0, back1 = (curves[0][0], curves[-1][1]) if curves else (pts[1], pts[-2])
            box = _bbox(drawn + endings(drawn[0], back0, drawn[-1], back1))
        elif t == "dimension":
            a, b = pts[0], pts[-1]
            ops.extend(pen + [f"{_poly([a, b], False)} S"])
            extra = endings(a, b, b, a)
            label = " ".join(annot.info.get("content", "").split())
            if label:
                size, font = spec["size"], spec.get("font")
                w, h = _measure(label, font, size) + 4, size * 1.25
                angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
                if not -90 < (angle - spec["rot"] + 180) % 360 - 180 <= 90:     # keep it readable on screen
                    angle += 180
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                corners = [(mid[0] + p[0], mid[1] + p[1]) for p in
                           (_turn((i * w / 2, j * h / 2), angle) for i in (-1, 1) for j in (-1, 1))]
                colour = _colour(doc, x, "MK/BC") or stroke or (0, 0, 0)
                text, res = _text(doc, [(2, size * 0.95, label)], font, size, colour, w, h)
                ops.append(f"q {_cm(angle, mid)} 1 0 0 1 {_f(-w / 2, -h / 2)} cm 1 g 0 0 {_f(w, h)} re f\n{text}\nQ")
                extra += corners
            box = _bbox(pts + extra)
        else:
            closed = kind == "Polygon" or (len(pts) > 2 and math.dist(pts[0], pts[-1]) < 1e-3)
            if closed:
                area(_poly(pts, True), _bbox(pts))
            else:
                ops.extend(pen + [f"{_poly(pts, False)} S"])
            box = _bbox(pts + (endings(pts[0], pts[1], pts[-1], pts[-2]) if not closed else []))
    else:
        return
    box = fitz.Rect(box.x0 - pad, box.y0 - pad, box.x1 + pad, box.y1 + pad)
    doc.xref_set_key(x, "Rect", "[%s]" % _f(*box))
    doc.xref_set_key(x, "RD", "null")
    _install(doc, x, ops, box, opacity, t == "highlighter", res)


if not getattr(fitz.Annot.update, "_openrevu", False):
    _mupdf_update = fitz.Annot.update

    def _update(self, *args, **kwargs):
        doc, xref = self.parent.parent, self.xref
        spin = turn.lift(doc, xref)             # a turned markup is drawn upright, then turned again
        held = pictures.hold(self)
        if not args and not kwargs and self.type[0] == fitz.PDF_ANNOT_POLY_LINE and any(self.line_ends or ()):
            # PyMuPDF 1.26.5 draws a second pair of polyline ends over MuPDF's own. Use MuPDF's appearance only.
            result = self._update_appearance(opacity=self.opacity, blend_mode=self.blendmode,
                                             fill_color=self.colors["fill"])
            if self.border["dashes"]:                    # the ends themselves are not dashed
                self._setAP(self._getAP().replace(b"\nS\n", b"\nS\n[] 0 d\n", 1))
        else:
            result = _mupdf_update(self, *args, **kwargs)
        pictures.put_back(self, held)
        rebuild(self)
        turn.lay(doc, xref, spin)
        return result

    _update._openrevu = True
    fitz.Annot.update = _update
else:
    _mupdf_update = fitz.Annot.update


# --- Cloud+: a cloud, a text box and a leader that share a group ---------------------------------------------------
def _parts(page, annot):
    """{type: annot} of the Cloud+ this annotation belongs to."""
    doc = page.parent
    kind, group = doc.xref_get_key(annot.xref, GROUP_KEY)
    found = {}
    if kind == "string":
        for x in [a[0] for a in page.annot_xrefs()]:     # wrap only the members: a page can hold thousands
            if doc.xref_get_key(x, GROUP_KEY) == (kind, group):
                spec = read(doc, x)
                if spec and spec["t"] in ("cloudplus", "cloudbox", "leader"):
                    found.setdefault(spec["t"], page.load_annot(x))
    return found


def _attach_leader(page, annot):
    """Run the leader from the text box to the cloud. After Ungroup it is an ordinary line and stays where it is."""
    parts = _parts(page, annot)
    if len(parts) < 3:
        return
    doc, cloud, leader = page.parent, parts["cloudplus"], parts["leader"]
    spec = read(doc, cloud.xref)
    pts = _points(cloud, page)
    box = fitz.Rect(_array(doc, parts["cloudbox"].xref, "Rect")).normalize()
    if len(pts) < 2:
        return
    edge = _sample(*_scallops(pts, spec["arc"]))
    if "at" in spec:
        b = _bbox(pts)
        want = (b.x0 + spec["at"][0] * b.width, b.y0 + spec["at"][1] * b.height)
    else:
        want = ((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
    tip = min(edge, key=lambda p: math.dist(p, want))
    start = (min(max(tip[0], box.x0), box.x1), min(max(tip[1], box.y0), box.y1))
    doc.xref_set_key(leader.xref, "L", "[%s]" % _f(*start, *tip))
    _mupdf_update(leader)


def _cloud_part(m, t):
    """The Markup of one part of a Cloud+, or None."""
    a = _parts(m._page, m.annot).get(t)
    if a is None:
        return None
    return type(m)(a, m.page_no, m._page, m.d)


def cloud_part(m, t):
    """The "cloudbox", "leader" or "cloudplus" Markup of the grouped Cloud+ that `m` belongs to, or None."""
    spec = read(m.d.doc, m.xref)
    if spec and spec["t"] in ("cloudplus", "cloudbox", "leader"):
        return _cloud_part(m, t)
    return None


def whole(m):
    """The markup that stands for `m`: the cloud of a grouped Cloud+, otherwise `m` itself."""
    return cloud_part(m, "cloudplus") or m


def without_parts(markups):
    """`markups` without the text box and leader of each Cloud+ whose cloud is among them: one entry per Cloud+."""
    found, clouds = [], set()
    for m in markups:
        spec = read(m.d.doc, m.xref)
        t = spec and spec["t"]
        key = (m.page_no, group_id(m)) if t in ("cloudplus", "cloudbox", "leader") else None
        if key and key[1] is None:
            key = None
        if key and t == "cloudplus":
            clouds.add(key)
        found.append((m, None if t == "cloudplus" else key))
    return [m for m, key in found if key is None or key not in clouds]


def near_dimension(m, point, tol=4):
    """False only for a dimension whose line is well away from `point`: a slanted one has a large empty box."""
    if m.kind != "Line":
        return True
    spec = read(m.d.doc, m.xref)
    if not spec or spec["t"] != "dimension":
        return True
    pts = m.points()
    return len(pts) < 2 or _near(point, [pts[0], pts[-1]], tol + spec["size"])


def sync_text(m):
    """A Cloud+ shows one text in its box and as the cloud's comment."""
    spec = read(m.d.doc, m.xref)
    if spec and spec["t"] in ("cloudplus", "cloudbox"):
        other = _cloud_part(m, "cloudbox" if spec["t"] == "cloudplus" else "cloudplus")
        if other:
            other.check_unlocked()
            other.annot.set_info(content=m.comment)
            other.annot.update()


def propagate(m, stroke=None, width=None, opacity=None):
    """Styling a Cloud+ cloud styles its leader and box too, and a radius measurement its radius line."""
    r = m.measurement()
    if r and r[0] == "radius":
        m._draw_radius()
    spec = read(m.d.doc, m.xref)
    if not spec or spec["t"] != "cloudplus":
        return
    for t in ("cloudbox", "leader"):
        part = _cloud_part(m, t)
        if not part:
            continue
        part.check_unlocked()
        a, doc = part.annot, m.d.doc
        if stroke is not None:
            if t == "leader":
                a.set_colors(stroke=stroke)
            else:
                size, _ = _da(doc, a.xref)
                _set_da(doc, a.xref, (read(doc, a.xref).get("font") or {}).get("f", "helvetica"), size, stroke)
                _set_colour(doc, a.xref, "MK/BC", stroke)
        if width is not None:
            a.set_border(width=width)
        if opacity is not None:
            a.set_opacity(opacity)
        a.update()


def _new_group(doc, xrefs):
    group = f"({uuid.uuid4().hex})"
    for x in xrefs:
        doc.xref_set_key(x, GROUP_KEY, group)


# --- creation ------------------------------------------------------------------------------------------------------
def _pts(pts, least):
    pts = [(float(p[0]), float(p[1])) for p in pts]
    if len(pts) < least or not all(math.isfinite(v) for p in pts for v in p):
        raise ValueError(f"give at least {least} points")
    return pts


class ShapeOps:
    """Document methods for the markups drawn here. Points are visual page coordinates."""

    def _shape(self, pno, a, spec, subject, color, width=1.5, fill=None, opacity=1.0, content="", ends=None):
        a.set_colors(stroke=color, fill=fill)
        a.set_border(width=width)
        a.set_opacity(opacity)
        stamp = fitz.get_pdf_now()
        a.set_info(title=self.author, subject=subject, content=content, creationDate=stamp, modDate=stamp)
        if ends:
            a.set_line_ends(*ends)
        _write(self.doc, a.xref, {"rot": self._page(pno).rotation, **spec})
        a.update()
        return a

    @mutates
    def add_arc(self, pno, start, through, end, color=(1, 0, 0), width=1.5):
        """The circular arc from `start` through `through` to `end`. Its three vertices stay editable."""
        a = self._page(pno).add_polyline_annot(self._tus(pno, _pts([start, through, end], 3)))
        return self._shape(pno, a, {"t": "arc"}, "Arc", color, width)

    @mutates
    def add_dimension(self, pno, p1, p2, text, color=(1, 0, 0), width=1.0, ends="tick", fontsize=10):
        """A labelled dimension line. The label is typed text, not a measurement. ends: 'tick' or 'arrow'."""
        if ends not in ("tick", "arrow"):
            raise ValueError("ends must be 'tick' or 'arrow'")
        code = fitz.PDF_ANNOT_LE_BUTT if ends == "tick" else fitz.PDF_ANNOT_LE_CLOSED_ARROW
        p1, p2 = _pts([p1, p2], 2)
        a = self._page(pno).add_line_annot(self._tu(pno, p1), self._tu(pno, p2))
        return self._shape(pno, a, {"t": "dimension", "size": fontsize}, "Dimension", color, width,
                           content=str(text), ends=(code, code))

    @mutates
    def add_cloud_polygon(self, pno, pts, color=(1, 0, 0), width=1.5, fill=None, opacity=1.0, arc=14):
        """A revision cloud around any polygon. Its vertices are the plain outline."""
        a = self._page(pno).add_polygon_annot(self._tus(pno, _pts(pts, 3)))
        self.doc.xref_set_key(a.xref, "BE", "<</S/C/I 1>>")
        self.doc.xref_set_key(a.xref, "IT", "/PolygonCloud")
        return self._shape(pno, a, {"t": "cloud", "arc": arc}, "Cloud", color, width, fill, opacity)

    @mutates
    def add_cloud_plus(self, pno, pts, text, rect, color=(1, 0, 0), width=1.5, fontsize=11, arc=14):
        """A cloud with a text box at `rect` and a leader between them, grouped. Returns the cloud."""
        cloud = self.add_cloud_polygon(pno, pts, color, width, arc=arc)
        cloud.set_info(subject="Cloud+", content=str(text), creationDate=fitz.get_pdf_now(), modDate=fitz.get_pdf_now())
        page, rot = self._page(pno), self._page(pno).rotation
        box = page.add_freetext_annot(self._ru(pno, rect), str(text), fontsize=fontsize, text_color=color,
                                      fill_color=(1, 1, 1))
        box.set_info(title=self.author, subject="Cloud+ text", content=str(text))
        _set_colour(self.doc, box.xref, "MK/BC", color)
        box.set_border(width=1)
        start = self._tus(pno, _pts(pts, 3))[0]
        leader = page.add_line_annot(start, self._ru(pno, rect).tl)
        leader.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
        leader.set_colors(stroke=color)
        leader.set_border(width=width)
        leader.set_info(title=self.author, subject="Cloud+ leader")
        _new_group(self.doc, [cloud.xref, box.xref, leader.xref])
        _write(self.doc, cloud.xref, {"t": "cloudplus", "arc": arc, "rot": rot})
        _write(self.doc, box.xref, {"t": "cloudbox", "rot": rot})
        _write(self.doc, leader.xref, {"t": "leader"})
        for a in (leader, box, cloud):
            a.update()
        return cloud

    @mutates
    def add_highlighter(self, pno, pts, color=(1, 0.9, 0), width=12, opacity=0.5):
        """Freehand highlighter: thick translucent ink in Multiply mode."""
        a = self._page(pno).add_ink_annot([self._tus(pno, _pts(pts, 2))])
        self.doc.xref_set_key(a.xref, "BM", "/Multiply")
        return self._shape(pno, a, {"t": "highlighter"}, "Highlighter", color, width, opacity=opacity)


def set_callout(cloud, rect=None, anchor=None):
    """Move a Cloud+ text box (rect) and/or the point of the cloud its leader touches (anchor), visual coordinates."""
    box = _cloud_part(cloud, "cloudbox")
    spec = read(cloud.d.doc, cloud.xref)
    if not box or not spec or spec["t"] != "cloudplus":
        raise ValueError("this is not a grouped Cloud+")
    cloud.check_unlocked()
    with undo_step(cloud.d):
        if anchor is not None:
            b = _bbox(_points(cloud.annot, cloud._page))
            p = _to_pdf(cloud._page)(cloud.d._tu(cloud.page_no, anchor))
            spec["at"] = [(p[0] - b.x0) / (b.width or 1), (p[1] - b.y0) / (b.height or 1)]
            _write(cloud.d.doc, cloud.xref, spec)
            cloud.annot.update()
        if rect is not None:
            box.resize(rect)


# --- fills and text ------------------------------------------------------------------------------------------------
def can_hatch(m):
    if m.kind in ("Square", "Circle", "Polygon"):
        return True
    if m.kind != "PolyLine":
        return False
    pts = m.points()
    return len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1e-3


def hatch_of(m):
    """{'pattern', 'color' (None: follows the outline), 'spacing', 'width'} or None."""
    h = (read(m.d.doc, m.xref) or {}).get("hatch")
    if not h:
        return None
    out = {"pattern": h.get("n", h["p"]), "color": _colour(m.d.doc, m.xref, "MK/BG") if h["own"] else None,
           "spacing": h["s"], "width": h["w"]}
    if h["p"] == "custom":
        out["families"] = h["f"]
    return out


def set_hatch(m, pattern, color=None, spacing=8, width=0.7, families=None):
    """Hatch a closed shape with one of HATCHES or a pattern of the user's (hatches.py, or `families` of one);
    pattern None removes it. color None follows the outline colour."""
    if pattern is not None and pattern not in HATCHES:
        families = families or hatches.load().get(pattern)
        if families is None:
            raise ValueError(f"the hatch must be one of {HATCHES} or a saved pattern")
    else:
        families = None
    if pattern is not None and not can_hatch(m):
        raise ValueError("only closed shapes can be hatched")
    m.check_unlocked()
    spec = read(m.d.doc, m.xref)
    if pattern is None and not (spec and "hatch" in spec):
        return
    spec = spec or {"t": "shape"}
    with undo_step(m.d):
        if pattern is None:
            spec.pop("hatch")
        else:
            spec["hatch"] = {"p": pattern, "s": spacing, "w": width, "own": color is not None}
            if families:
                spec["hatch"].update(p="custom", n=pattern, f=families)
            spec["rot"] = spec.get("rot", m._page.rotation)
        _set_colour(m.d.doc, m.xref, "MK/BG", color if pattern else None)
        if len(base64.b64encode(json.dumps(_clean(spec)).encode())) > 4000:
            raise ValueError("that pattern is too detailed to store in a markup")
        _write(m.d.doc, m.xref, spec)
        m.annot.update()
        if spec["t"] == "shape" and "hatch" not in spec:
            m.d.doc.xref_set_key(m.xref, DRAW_KEY, "null")
            m.annot.update()


def _text_target(m):
    spec = read(m.d.doc, m.xref)
    if spec and spec["t"] == "cloudplus":
        m = _cloud_part(m, "cloudbox") or m
    spec = read(m.d.doc, m.xref)
    if m.kind != "FreeText" and not (spec and spec["t"] == "dimension"):
        raise ValueError("this markup has no text to format")
    if m.subject == "Label" or markup_rich.foreign(m.d.doc, m.xref):
        raise ValueError("measurement labels and rich text cannot be edited here")
    return m, spec


def text_format(m):
    """{'font', 'bold', 'italic', 'size', 'color', 'align', 'border_color', 'border_width', 'fill'} of a text markup."""
    m, spec = _text_target(m)
    doc, x = m.d.doc, m.xref
    font = (spec or {}).get("font") or {}
    out = {"font": font.get("f", "helvetica"), "bold": font.get("b", False), "italic": font.get("i", False)}
    if m.kind != "FreeText":
        return {**out, "size": spec["size"],
                "color": _colour(doc, x, "MK/BC") or tuple(m.annot.colors.get("stroke") or (0, 0, 0))}
    size, colour = _da(doc, x)
    q = doc.xref_get_key(x, "Q")[1]
    border = _colour(doc, x, "MK/BC")
    return {**out, "size": size, "color": colour, "align": ALIGN[int(q) if q in ("1", "2") else 0],
            "border_color": border, "border_width": max(m.annot.border.get("width") or 0, 0) if border else 0,
            "fill": _colour(doc, x, "C")}


def format_text(m, *, font=None, bold=None, italic=None, size=None, color=None, align=None, border_color=None,
                border_width=None, fill=None):
    """Format a text box, callout, Cloud+ text or dimension label. None leaves a property alone;
    () removes border_color or fill. Dimensions take font, bold, italic, size and color."""
    if font is not None and font not in FONTS:
        raise ValueError(f"the font must be one of {tuple(FONTS)}")
    if align is not None and align not in ALIGN:
        raise ValueError(f"align must be one of {ALIGN}")
    if size is not None and not 1 <= size <= 288:
        raise ValueError("choose 1–288 pt")
    if border_width is not None and not 0 <= border_width <= 50:
        raise ValueError("choose a border of 0–50 pt")
    m, spec = _text_target(m)
    m.check_unlocked()
    doc, x = m.d.doc, m.xref
    old = text_format(m)
    with undo_step(m.d):
        if spec is None:
            r = doc.xref_get_key(x, "Rotate")[1]
            spec = {"t": "box", "rot": int(r) % 360 if r.isdigit() else 0}
        face = {"f": font or old["font"], "b": old["bold"] if bold is None else bool(bold),
                "i": old["italic"] if italic is None else bool(italic)}
        spec["font"] = face
        if size is not None:
            spec["size"] = size
        if m.kind == "FreeText":
            _set_da(doc, x, face["f"], size or old["size"], color if color is not None else old["color"])
            if align is not None:
                doc.xref_set_key(x, "Q", str(ALIGN.index(align)))
            if fill is not None:
                _set_colour(doc, x, "C", fill)
            if border_width and border_color is None and not old["border_color"]:
                border_color = old["color"] if color is None else color
            if border_color is not None:
                _set_colour(doc, x, "MK/BC", border_color)
                if border_width is None and border_color and not old["border_width"]:
                    border_width = 1
            if border_width is not None:
                m.annot.set_border(width=border_width)
        elif color is not None:
            _set_colour(doc, x, "MK/BC", color)
        _write(doc, x, spec)
        markup_rich.drop(doc, x, [k for given, keys in ((font, "f"), (bold, "b"), (italic, "i"), (size, "z"), (color, "c"))
                                  if given is not None for k in keys])
        m.annot.update()


def set_text(m, text):
    """Change the text of an existing text box, callout, Cloud+, note or dimension in place."""
    spec = read(m.d.doc, m.xref)
    if m.kind != "Text":
        _text_target(m)
    m.check_unlocked()
    if not str(text).strip() and not (spec and spec["t"] == "dimension"):
        raise ValueError("the text cannot be empty")
    with undo_step(m.d):
        m.set_comment(str(text))


# --- eraser --------------------------------------------------------------------------------------------------------
def _near(p, path, r):
    for a, b in zip(path, path[1:] or path):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy or 1)))
        if math.hypot(p[0] - a[0] - dx * t, p[1] - a[1] - dy * t) < r:
            return True
    return False


def _erase_stroke(pts, path, r):
    """The pieces of polyline `pts` farther than r from `path`, or None if nothing was touched."""
    reach = _bbox(path) + (-r, -r, r, r)
    pieces, run, hit = [], [], False

    def cut(a, b, outside, inside):                      # parameter where the stroke crosses the eraser edge
        for _ in range(20):
            t = (outside + inside) / 2
            if _near((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), path, r):
                inside = t
            else:
                outside = t
        return a[0] + (b[0] - a[0]) * outside, a[1] + (b[1] - a[1]) * outside

    def close():
        if len(run) > 1 and any(math.dist(run[0], p) > 0.2 for p in run):
            pieces.append(list(run))
        run.clear()

    if not _near(pts[0], path, r):
        run.append(pts[0])
    else:
        hit = True
    for a, b in zip(pts, pts[1:]):
        if (max(a[0], b[0]) < reach.x0 or min(a[0], b[0]) > reach.x1 or max(a[1], b[1]) < reach.y0
                or min(a[1], b[1]) > reach.y1):
            run.append(b)
            continue
        n = max(1, min(2000, math.ceil(math.dist(a, b) / max(r / 4, 0.25))))
        was, last = _near(a, path, r), 0.0
        for i in range(1, n + 1):
            t = i / n
            now = _near((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), path, r)
            if now != was:
                hit = True
                if now:
                    run.append(cut(a, b, last, t))
                    close()
                else:
                    run.append(cut(a, b, t, last))
            was, last = now, t
        if not was:
            run.append(b)
    close()
    return pieces if hit else None


def erase(doc, pno, path, radius):
    """Rub out the parts of pen and highlighter strokes under a circle of `radius` dragged along `path` (visual
    coordinates). One call is one undo step; call it once per drag. Locked strokes are left. Returns the number of
    markups changed or deleted."""
    path = _pts(path, 1)
    if not 0 < radius <= 1000:
        raise ValueError("choose an eraser radius of up to 1000 pt")
    changes = []
    unseen = doc.hidden.xrefs(pno) if doc.hidden else ()
    for m in doc.markups(page_no=pno):
        if m.kind != "Ink" or is_locked(m) or m.xref in unseen:
            continue
        r = radius + max(m.annot.border.get("width", 1), 0) / 2
        strokes, touched = [], False
        for st in m.points():
            pieces = _erase_stroke(st, path, r)
            touched = touched or pieces is not None
            strokes += [st] if pieces is None else pieces
        if touched:
            changes.append((m, strokes))
    if not changes:
        return 0
    with undo_step(doc):
        for m, strokes in changes:
            if not strokes:
                doc.delete(m)
                continue
            f = _to_pdf(m._page)
            doc.doc.xref_set_key(m.xref, "InkList", "[%s]" % "".join(
                "[%s]" % _f(*(v for p in st for v in f(doc._tu(pno, p)))) for st in strokes))
            m.annot.update()
    return len(changes)


# --- format painter ------------------------------------------------------------------------------------------------
def _style(m):
    """What the painter picks up. Properties the source does not have are absent."""
    a, kind = m.annot, m.kind
    out = {"opacity": a.opacity if 0 <= a.opacity <= 1 else 1.0}
    spec = read(m.d.doc, m.xref)
    rich = markup_rich.foreign(m.d.doc, m.xref)             # rich text keeps its own formatting
    if (kind == "FreeText" and not rich and m.subject != "Label") or (spec and spec["t"] == "dimension"):
        out["text"] = {k: v for k, v in text_format(m).items() if v is not None}
    if kind == "FreeText":
        out.update(stroke=out.get("text", {}).get("color") or _da(m.d.doc, m.xref)[1],
                   fill=_colour(m.d.doc, m.xref, "C"))
        return out
    if kind == "Stamp":
        return out
    out["stroke"] = tuple(a.colors.get("stroke") or ()) or None
    if kind in _TEXT_KINDS or kind == "Text":
        return out
    out.update(width=a.border.get("width", 1), dashes=list(a.border.get("dashes") or ()))
    if kind in ("Square", "Circle", "Polygon"):
        out["fill"] = tuple(a.colors.get("fill") or ()) or None
    if kind in ("Line", "PolyLine"):
        out["ends"] = tuple(a.line_ends)
    if can_hatch(m):
        out["hatch"] = hatch_of(m)
    return out


def _paint(m, style):
    a, kind = m.annot, m.kind
    a.set_opacity(style["opacity"])
    if kind in ("Stamp", "Text"):
        if kind == "Text" and style.get("stroke"):
            a.set_colors(stroke=style["stroke"])
        return a.update()
    if kind == "FreeText":
        a.update()
        text = dict(style.get("text") or {})
        if not text and style.get("stroke"):
            text = {"color": style["stroke"]}
        if "fill" in style:
            text["fill"] = style["fill"] or ()
        if "border_width" in text and not text["border_width"]:
            text["border_color"] = ()
        if text and not markup_rich.foreign(m.d.doc, m.xref) and m.subject != "Label":
            format_text(m, **text)
        return
    stroke = style.get("stroke")
    if stroke:
        a.set_colors(stroke=stroke)
    if kind not in _TEXT_KINDS:
        if "fill" in style and kind in ("Square", "Circle", "Polygon"):
            a.set_colors(fill=style["fill"] or [])
        if "width" in style:
            a.set_border(width=style["width"], style="D" if style["dashes"] else "S", dashes=style["dashes"])
        if "ends" in style and kind in ("Line", "PolyLine"):
            a.set_line_ends(*style["ends"])
    a.update()
    if "hatch" in style and can_hatch(m):
        h = style["hatch"]
        set_hatch(m, h and h["pattern"],
                  **({k: h[k] for k in ("color", "spacing", "width", "families") if k in h} if h else {}))
    spec = read(m.d.doc, m.xref)
    if spec and spec["t"] == "dimension" and style.get("text"):
        format_text(m, **{k: v for k, v in style["text"].items() if k in ("font", "bold", "italic", "size", "color")})
    r = m.measurement()
    if r and r[0] != "count" and stroke:
        m._relabel(r[0])
    propagate(m, stroke=stroke, width=style.get("width"), opacity=style["opacity"])


def paint_format(source, targets):
    """Copy the appearance of `source` onto each of `targets`, applying what each supports. One undo step."""
    style = _style(source)
    targets = [t for t in targets if t.xref != source.xref]
    for t in targets:
        t.check_unlocked()
    if targets:
        with undo_step(source.d):
            for t in targets:
                _paint(t, style)
    return len(targets)


# --- clipboard -----------------------------------------------------------------------------------------------------
def extras(m):
    """What Markup.to_dict needs beyond the common keys, or None for an ordinary markup."""
    doc, x = m.d.doc, m.xref
    spec = read(doc, x)
    if spec is None:
        return None
    a = m.annot
    out = {"draw": spec, "ends": list(a.line_ends or (0, 0)), "dashes": list(a.border.get("dashes") or ()),
           "bc": _colour(doc, x, "MK/BC"), "bg": _colour(doc, x, "MK/BG")}
    if m.kind == "FreeText":
        out["size"] = _da(doc, x)[0]
        q = doc.xref_get_key(x, "Q")[1]
        out["q"] = int(q) if q in ("1", "2") else 0
        rich = markup_rich.read(doc, x)
        if rich:
            out["rich"] = dict(rich, c=markup_rich._crc(markup_rich.contents(doc, x)))
    if m.kind in ("Square", "Circle"):
        out["inset"] = list(m._rd())
    if spec["t"] == "cloudplus":
        box = _cloud_part(m, "cloudbox")
        if box:
            out["box"] = {"rect": list(box.rect), "comment": box.comment, "extras": extras(box),
                          "stroke": _da(doc, box.xref)[1], "fill": _colour(doc, box.xref, "C"),
                          "width": box.annot.border.get("width", 1), "opacity": box.annot.opacity}
    return out


def _inset(a, inset, outer):
    """to_dict records a rectangle or ellipse with its border padding; give the copy the same inner size."""
    if a.type[1] in ("Square", "Circle") and isinstance(inset, list) and len(inset) == 4:
        l, t, r, b = (_num(v, 0, 1000, 0) for v in inset)
        inner = fitz.Rect(outer.x0 + l, outer.y0 + t, outer.x1 - r, outer.y1 - b)
        if not inner.is_empty:
            a.set_rect(inner)


def _text_extras(a, data):
    """Font size and opacity of a pasted text box; add_from_dict has neither."""
    opacity = _num(data.get("opacity"), -1, 1, -1)
    if 0 <= opacity < 1:
        a.set_opacity(opacity)
    a.update(fontsize=_num(data.get("size"), 1, 288, 12))


def restore(doc, pno, a, data, offset=(0, 0)):
    """Second half of add_from_dict for a markup with extras. `data` is untrusted."""
    d = data["shape"]
    spec = _clean(d.get("draw")) if isinstance(d, dict) else None
    if spec is None:
        return
    x, page = a.xref, doc._page(pno)
    spec["rot"] = page.rotation

    def rgb(v):
        ok = isinstance(v, (list, tuple)) and len(v) == 3 and all(0 <= _num(c, -1, 2, -1) <= 1 for c in v)
        return tuple(v) if ok else None

    def seq(v):
        return v[:8] if isinstance(v, list) else []

    if a.type[1] == "FreeText":
        size = _num(d.get("size"), 1, 288, 12)
        _set_da(doc.doc, x, (spec.get("font") or {}).get("f", "helvetica"), size, rgb(data.get("stroke")) or (0, 0, 0))
        _set_colour(doc.doc, x, "C", rgb(data.get("fill")))
        if d.get("q") in (1, 2):
            doc.doc.xref_set_key(x, "Q", str(d["q"]))
        a.set_border(width=_num(data.get("width"), 0, 50, 0))
        doc.doc.xref_set_key(x, "Rotate", str(page.rotation))
        opacity = _num(data.get("opacity"), -1, 1, -1)
        if 0 <= opacity < 1:
            a.set_opacity(opacity)
    else:
        _inset(a, d.get("inset"), doc._ru(pno, fitz.Rect(data["rect"]) + (*offset, *offset)))
        ends = seq(d.get("ends"))
        if a.type[1] in ("Line", "PolyLine") and len(ends) == 2 and all(e in range(10) for e in ends):
            a.set_line_ends(*ends)
        dashes = [_num(v, 0, 100, 0) for v in seq(d.get("dashes"))]
        if dashes:
            a.set_border(style="D", dashes=dashes)
    _set_colour(doc.doc, x, "MK/BC", rgb(d.get("bc")))
    _set_colour(doc.doc, x, "MK/BG", rgb(d.get("bg")))
    if spec["t"] == "highlighter":
        doc.doc.xref_set_key(x, "BM", "/Multiply")
    if spec["t"] in ("cloud", "cloudplus"):
        doc.doc.xref_set_key(x, "BE", "<</S/C/I 1>>")
        doc.doc.xref_set_key(x, "IT", "/PolygonCloud")
    _write(doc.doc, x, spec)
    if a.type[1] == "FreeText" and markup_rich.clean(d.get("rich"), markup_rich.contents(doc.doc, x)):
        markup_rich.write(doc.doc, x, d["rich"])
    a.update()


def restore_cloud_plus(doc, pno, cloud, data, offset):
    """Recreate the box and leader of a pasted Cloud+ and group the three."""
    box = data["shape"].get("box") if isinstance(data["shape"], dict) else None
    if not isinstance(box, dict):
        return
    text, dx, dy = str(box.get("comment", "")), *offset
    rect = fitz.Rect(box["rect"]) + (dx, dy, dx, dy)
    page = doc._page(pno)
    b = page.add_freetext_annot(doc._ru(pno, rect), text, fontsize=11, fill_color=(1, 1, 1))
    b.set_info(title=doc.author, subject="Cloud+ text", content=text)
    b.update()
    color = tuple(data.get("stroke") or (1, 0, 0))
    leader = page.add_line_annot(doc._ru(pno, rect).tl, doc._ru(pno, rect).br)
    leader.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
    leader.set_colors(stroke=color)
    leader.set_border(width=data.get("width", 1))
    leader.set_opacity(data.get("opacity", 1))
    leader.set_info(title=doc.author, subject="Cloud+ leader")
    _new_group(doc.doc, [cloud.xref, b.xref, leader.xref])
    _write(doc.doc, leader.xref, {"t": "leader"})
    restore(doc, pno, b, {"shape": box.get("extras"), "stroke": box.get("stroke"), "fill": box.get("fill"),
                          "width": box.get("width", 1), "opacity": box.get("opacity", -1)})
    leader.update()
    cloud.update()


def _slot(doc, xref):
    """The XObject holding a stamp's artwork (MuPDF's image slot), wrapping a foreign appearance if needed."""
    ap = doc.xref_get_key(xref, "AP/N")
    if ap[0] != "xref":
        raise ValueError("this stamp has no appearance to copy")
    ap = int(ap[1].split()[0])
    slot = doc.xref_get_key(ap, "Resources/XObject/I")
    plain = (_array(doc, ap, "BBox") in (None, [], [0, 0, 1, 1])
             and (_array(doc, ap, "Matrix") or [1, 0, 0, 1, 0, 0]) == [1, 0, 0, 1, 0, 0])
    if slot[0] == "xref" and plain:             # a cropped or turned picture is copied as it is seen
        return int(slot[1].split()[0])
    box = fitz.Rect(_array(doc, ap, "BBox") or [0, 0, 1, 1])
    m = _array(doc, ap, "Matrix") or [1, 0, 0, 1, 0, 0]
    seen = box * fitz.Matrix(*m)
    w, h = seen.width or 1, seen.height or 1
    return _form(doc, ap, (w, h), (1 / w, 0, 0, 1 / h, -seen.x0 / w, -seen.y0 / h), (seen.x0, seen.y0, seen.x1, seen.y1))


def _form(doc, art, size, matrix, box=(0, 0, 1, 1)):
    """A form drawing XObject `art`, shaped like an image so MuPDF keeps it in a stamp's image slot."""
    n = doc.get_new_xref()
    doc.update_object(n, "<</Type/XObject/Subtype/Form/BBox[%s]/Matrix[%s]/Width %d/Height %d/Resources<</XObject"
                         "<</Art %d 0 R>>>>>>" % (_f(*box), _f(*matrix), max(1, round(size[0] * 10)),
                                                  max(1, round(size[1] * 10)), art))
    doc.update_stream(n, b"/Art Do", new=1)
    return n


def _graft(src, xref, dst):
    pdf = fitz._as_pdf_document(dst)
    obj = mupdf.pdf_new_indirect(fitz._as_pdf_document(src), xref, 0)
    return mupdf.pdf_to_num(mupdf.pdf_graft_object(pdf, obj))


def copy_markup(m):
    """A JSON-serialisable description of any markup, for paste_markup. Works across documents. A turned markup is
    described as it is when upright, with its angle as "turn"."""
    with turn.peek(m) as by:
        d = _copy(m)
    by = by or turn.spin(m)
    if by:
        d["turn"] = by
    return d


def _copy(m):
    doc, a, kind = m.d.doc, m.annot, m.kind
    if kind == "FileAttachment":
        raise ValueError("a file attachment cannot be copied; attach the file again")
    group = group_id(m)
    if group and (read(doc, m.xref) or {}).get("t") in ("cloudbox", "leader"):
        m = _cloud_part(m, "cloudplus") or m
        a, kind = m.annot, m.kind
    if m.measurement():
        from .measurement_tools import describe
        return describe(m)
    base = {"kind": kind, "subject": m.subject, "comment": m.comment, "rect": list(m.rect), "opacity": a.opacity}
    if kind in _TEXT_KINDS:
        quads = [list(p) for p in m.points()]
        return {**base, "stroke": a.colors.get("stroke"), "quads": quads}
    if kind == "Stamp":
        with fitz.open() as art:
            page = art.new_page()
            n = _graft(doc, _slot(doc, m.xref), art)
            art.xref_set_key(page.xref, "Resources", f"<</XObject<</S {n} 0 R>>>>")
            data = art.tobytes(garbage=3, deflate=True)
        return {**base, "art": base64.b64encode(data).decode(), "rotation": m._page.rotation}
    d = m.to_dict()
    if kind == "FreeText":
        d["size"] = _da(doc, m.xref)[0]
        if flags.number(doc, m.xref):
            d["flag"] = True
    if kind in ("Square", "Circle"):
        d["inset"] = list(m._rd())
    if "shape" not in d and kind in ("Line", "PolyLine", "Polygon", "Ink", "Square", "Circle"):
        d["dashes"], d["ends"] = list(a.border.get("dashes") or ()), list(a.line_ends or (0, 0))
    return d


def paste_markup(doc, pno, data, offset=(0, 0)):
    """Recreate a copy_markup description on page `pno`, shifted by `offset`. Returns the new Markup."""
    xref = paste_xref(doc, pno, data, offset)
    return next(m for m in doc.markups(page_no=pno) if m.xref == xref)


def paste_xref(doc, pno, data, offset=(0, 0)):
    """paste_markup without reading the page back: returns the new annotation's xref."""
    dx, dy = offset
    with undo_step(doc):
        page = doc._page(pno)
        rect = fitz.Rect(data["rect"]) + (dx, dy, dx, dy)
        kind = data["kind"]
        if data.get("flag"):                                # a copied flag gets the next number
            return flags.add(doc, pno, rect.tl)
        if "measurement" in data:
            from .measurement_tools import place_measurement
            a = place_measurement(doc, pno, rect.tl, data)
            if "shape" in data:
                restore(doc, pno, a, data, offset)
        elif kind in _TEXT_KINDS:
            pts = [fitz.Point(p[0] + dx, p[1] + dy) * page.derotation_matrix for p in data["quads"]]
            quads = [fitz.Quad(*pts[i:i + 4]) for i in range(0, len(pts) - 3, 4)]
            if not quads:
                raise ValueError("this text markup has no area")
            name = {"StrikeOut": "strikeout"}.get(kind, kind.lower())
            a = getattr(page, f"add_{name}_annot")(quads=quads)
            if data.get("stroke"):
                a.set_colors(stroke=data["stroke"])
            a.set_opacity(data.get("opacity", -1))
            a.set_info(title=doc.author, subject=data["subject"], content=data["comment"], creationDate=fitz.get_pdf_now(),
                       modDate=fitz.get_pdf_now())
            a.update()
        elif kind == "Stamp":
            with fitz.open("pdf", base64.b64decode(data["art"])) as art:
                slot = art.xref_get_key(art[0].xref, "Resources/XObject/S")
                if slot[0] != "xref":
                    raise ValueError("the copied stamp has no artwork")
                n = _graft(art, int(slot[1].split()[0]), doc.doc)
            quarter = (page.rotation - data.get("rotation", 0)) % 360
            if quarter:
                matrix = {90: (0, 1, -1, 0, 1, 0), 180: (-1, 0, 0, -1, 1, 1), 270: (0, -1, 1, 0, 0, 1)}[quarter]
                size = (rect.height, rect.width) if quarter % 180 else (rect.width, rect.height)
                n = _form(doc.doc, n, size, matrix)
            ru = doc._ru(pno, rect)
            a = page.add_stamp_annot(ru, stamp=fitz.Pixmap(fitz.csRGB, (0, 0, 1, 1), True))
            a.set_rect(ru)
            ap = int(doc.doc.xref_get_key(a.xref, "AP/N")[1].split()[0])
            doc.doc.xref_set_key(ap, "Resources/XObject/I", f"{n} 0 R")
            a.set_info(title=doc.author, subject=data["subject"], content=data["comment"], creationDate=fitz.get_pdf_now(),
                       modDate=fitz.get_pdf_now())
            if 0 <= data.get("opacity", -1) < 1:
                a.set_opacity(data["opacity"])
            a.update()
        else:
            a = doc.add_from_dict(pno, data, offset)
            if "dashes" in data or "ends" in data or "inset" in data:
                _inset(a, data.get("inset"), doc._ru(pno, rect))
                if data.get("dashes"):
                    a.set_border(style="D", dashes=data["dashes"])
                if kind in ("Line", "PolyLine") and any(data.get("ends") or ()):
                    a.set_line_ends(*data["ends"])
                a.update()
            if kind == "FreeText" and "shape" not in data:
                _text_extras(a, data)
        xref = a.xref
        by = turn.clean(data.get("turn"))
        if by:
            if page.load_annot(xref).type[1] in turn.BOXED:
                turn.own_drawing(doc.doc, xref)
                turn.lay(doc.doc, xref, by)
            else:                                   # its points are turned already: only the angle is kept
                doc.doc.xref_set_key(xref, turn.SPIN, f"[{by} 0 0 0 0]")
    return xref


def duplicate(m, offset=(10, 10)):
    """Copy a markup (a whole Cloud+) beside itself on the same page. Returns the new Markup."""
    return paste_markup(m.d, m.page_no, copy_markup(m), offset)


# --- order and lock -------------------------------------------------------------------------------------------------
def _reorder(doc, markups, front):
    if not markups:
        return
    pages = {}
    for m in markups:
        block = pages.setdefault(m.page_no, set())
        group = [a.xref for a in _parts(m._page, m.annot).values()]
        block.update([m.xref, *group, *(c.xref for c in m._children())])
    with undo_step(doc):
        pdf = doc.doc
        for pno, block in pages.items():
            page = pdf.page_xref(pno)
            kind, value = pdf.xref_get_key(page, "Annots")
            if kind == "xref":
                holder = int(value.split()[0])
                value = pdf.xref_object(holder, compressed=True)
            refs = re.findall(r"(\d+) (\d+) R", value)
            if " ".join(f"{n} {g} R" for n, g in refs) != " ".join(value.strip().strip("[]").split()):
                raise ValueError(f"page {pno + 1} has an annotation list that cannot be reordered safely")
            order = [int(n) for n, _ in refs]
            generation = dict(refs)
            for x in order:                         # replies and popups travel with their markup
                for key in ("IRT", "Parent"):
                    ref = pdf.xref_get_key(x, key)
                    if ref[0] == "xref" and int(ref[1].split()[0]) in block:
                        block.add(x)
            moved = [x for x in order if x in block]
            rest = [x for x in order if x not in block]
            out = "[%s]" % " ".join(f"{x} {generation[str(x)]} R" for x in (rest + moved if front else moved + rest))
            if kind == "xref":
                pdf.update_object(holder, out)
            else:
                pdf.xref_set_key(page, "Annots", out)
        doc._reopen(doc._snapshot())          # loaded pages keep their own annotation order


def bring_to_front(doc, markups):
    """Draw these markups above the others. Every Markup handle is stale afterwards: fetch them again by xref."""
    _reorder(doc, list(markups), True)


def send_to_back(doc, markups):
    """Draw these markups below the others. Every Markup handle is stale afterwards: fetch them again by xref."""
    _reorder(doc, list(markups), False)


def is_locked(m):
    if m.d.doc.xref_get_key(m.xref, "OR_Parent")[0] != "null" and m.is_cutout:
        parent = m.parent()                      # a cut-out is part of its measurement
        if parent and is_locked(parent):
            return True
    return bool(m.annot.flags > 0 and m.annot.flags & LOCK_FLAGS)


def set_locked(m, locked=True):
    """Set or clear the standard Locked and LockedContents flags (the whole of a Cloud+)."""
    parts = [a.xref for a in _parts(m._page, m.annot).values()]
    changes = []
    for x in dict.fromkeys([m.xref, *parts]):
        kind, value = m.d.doc.xref_get_key(x, "F")
        old = int(value) if kind == "int" else 0
        new = old | LOCK_FLAGS if locked else old & ~LOCK_FLAGS
        if new != old:
            changes.append((x, new))
    if changes:
        with undo_step(m.d):
            for x, new in changes:
                m.d.doc.xref_set_key(x, "F", str(new))


from . import markup_rich   # noqa: E402 -- it builds on the drawing helpers above
