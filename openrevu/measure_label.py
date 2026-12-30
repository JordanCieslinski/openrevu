"""How the label of one measurement looks: colour, font, size and the box behind it. No Qt.

The label is deleted and made again whenever the measurement changes, so the look is kept on the measurement.
A measurement without one is labelled by Document._label as it always was.
"""
from __future__ import annotations

import base64
import json
import math

import pymupdf as fitz

from . import markup_shapes, measure_extend
from ._util import undo_step
from .core import PARENT_KEY, Markup, _now, _xget

KEY = "OR_Label"
FONTS = tuple(markup_shapes.FONTS)                      # helvetica, times, courier
# color None: the colour of the line. fill []: no box.
LOOK = {"font": "helvetica", "bold": False, "size": 10.0, "color": None, "fill": []}


def _clean(data) -> dict:
    out = dict(LOOK)
    if data.get("font") in FONTS:
        out["font"] = data["font"]
    out["bold"] = data.get("bold") is True
    size = data.get("size")
    if type(size) in (int, float) and 4 <= size <= 288:
        out["size"] = float(size)
    for key in ("color", "fill"):
        v = data.get(key)
        if isinstance(v, (list, tuple)) and len(v) == 3 and all(type(c) in (int, float) and 0 <= c <= 1 for c in v):
            out[key] = [float(c) for c in v]
    return out


def look_at(doc, xref):
    """The stored look of the measurement annotation `xref`, or None."""
    value = _xget(doc, xref, KEY)
    if not value:
        return None
    try:
        data = json.loads(base64.b64decode(value).decode("utf-8"))
        return _clean(data) if isinstance(data, dict) else None
    except (ValueError, TypeError):
        return None


def look(m) -> dict:
    """The look of the label of `m`; one without a stored look is the engine's: size 10 in a white box."""
    return look_at(m.d.doc, m.xref) or {**LOOK, "fill": [1.0, 1.0, 1.0]}


def put(m, data):
    """Store a look (a partial one is filled from LOOK) without redrawing anything."""
    coded = base64.b64encode(json.dumps(_clean(data)).encode("utf-8")).decode("ascii")
    m.d.doc.xref_set_key(m.xref, KEY, f"({coded})")


def set_look(m, **changes) -> None:
    """Change the label of measurement `m`, as one undo step: font ('helvetica', 'times', 'courier'), bold,
    size (4 to 288), color ([r, g, b]; None follows the line) and fill ([r, g, b]; [] for no box)."""
    if not m.measurement():
        raise ValueError("this markup is not a measurement")
    unknown = set(changes) - set(LOOK)
    if unknown:
        raise ValueError(f"unknown label property {sorted(unknown)[0]}")
    m.check_unlocked()
    new = {**look(m), **changes}
    wrong = [k for k, v in changes.items() if v not in (None, [], ()) and _clean(new)[k] != (
        list(map(float, v)) if isinstance(v, (list, tuple)) else v)]
    if wrong:
        raise ValueError(f"{changes[wrong[0]]!r} is not a label {wrong[0]}")
    with undo_step(m.d):
        put(m, new)
        m._relabel(m.measurement()[0])


def _beside(m, centre, w, h):
    """A label without a box, moved off the line it belongs to so that the line does not strike it through."""
    pts = measure_extend.path(m)
    out = 0                                             # the side an extended line was pulled to
    if len(pts) == 4:
        out = measure_extend.extension(m)
        pts = pts[1:3]
    if len(pts) != 2:
        return centre
    (ax, ay), (bx, by) = pts
    long = math.hypot(bx - ax, by - ay)
    if not long:
        return centre
    nx, ny = (by - ay) / long, -(bx - ax) / long
    if out:
        if out < 0:                                     # beyond the line, not among the extension lines
            nx, ny = -nx, -ny
    elif ny > 1e-6 or (abs(ny) <= 1e-6 and nx > 0):     # above it, or left of an upright line
        nx, ny = -nx, -ny
    off = abs(nx) * w / 2 + abs(ny) * h / 2 + 1
    return centre[0] + nx * off, centre[1] + ny * off


def draw(d, pno, centre, text, colour, parent) -> bool:
    """Add the label of the measurement annotation `parent` in its stored look. False if it has none."""
    parent = getattr(parent, "annot", parent)          # a redraw passes the Markup, a new one the annotation
    wanted = look_at(d.doc, parent.xref)
    if wanted is None:
        return False
    face = {"f": wanted["font"], "b": wanted["bold"], "i": False}
    size, pad = wanted["size"], 2
    colour = tuple(wanted["color"] or colour)
    lines = text.split("\n")
    w = max(markup_shapes._measure(line, face, size) for line in lines) + 2 * pad + 1
    h = 2 * pad + len(lines) * 1.2 * size
    page = d._page(pno)
    m = Markup(parent, pno, page, d)
    measured = m.measurement()
    if not wanted["fill"] and measured and measured[0] == "length":
        centre = _beside(m, centre, w, h)
    r = fitz.Rect(centre[0] - w / 2, centre[1] - h / 2, centre[0] + w / 2, centre[1] + h / 2)
    a = page.add_freetext_annot(d._ru(pno, r), text, fontsize=size, text_color=colour)
    a.set_info(title=d.author, **_now(), subject="Label", content=text)
    x = a.xref
    d.doc.xref_set_key(x, PARENT_KEY, f"{parent.xref} 0 R")
    markup_shapes._set_da(d.doc, x, wanted["font"], size, colour)
    markup_shapes._set_colour(d.doc, x, "C", wanted["fill"])
    a.set_border(width=0)
    markup_shapes._write(d.doc, x, {"t": "box", "rot": page.rotation, "font": face, "size": size})
    a.update()
    if page.rotation:                                   # drawn turned already; say so for whoever edits it next
        d.doc.xref_set_key(x, "Rotate", str(page.rotation))
    return True
