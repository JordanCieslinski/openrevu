"""How one measurement is written out: 36' 6", 36.50', 11.13 m. Display only; the value and its unit stay. No Qt.

A style is "unit:places" ("ft:2", "yd:1", "mm:0") or, for feet and inches, "ftin:denominator" (1 is whole inches).
It is kept on the markup, so that labels redrawn later, here or in the classic application, keep it.
"""
from __future__ import annotations

from . import quantities as q
from ._util import undo_step
from .core import UNITS, _xget, feet_inches

KEY = "OR_Format"
LENGTH = ("ftin:16", "ftin:8", "ftin:4", "ftin:2", "ftin:1", "ft:2", "in:1", "yd:2", "m:2", "mm:0")
AREA = ("ft:2", "ft:0", "yd:2", "in:0", "m:2", "mm:0", "acre:4")
VOLUME = ("ft:2", "ft:0", "yd:2", "yd:0", "in:0", "m:2")
CHOICES = {1: LENGTH, 2: AREA, 3: VOLUME}
DEFAULT_LENGTH = "ftin:16"                  # new lengths on a drawing scaled in feet or inches


def _parse(style, dim):
    unit, _, n = str(style).partition(":")
    if not n.isdigit():
        return None
    n = int(n)
    if unit == "ftin":
        return (unit, n) if dim == 1 and n in (1, 2, 4, 8, 16, 32, 64) else None
    return (unit, n) if unit in q.CHOICES[q.DIMENSION_NAMES[dim]] and n <= q.MAX_PRECISION else None


def text(kind, value, unit, style):
    """The quantity written in `style`, or None where the style does not fit it."""
    dim = q.DIMS.get(kind)
    parsed = dim and unit in UNITS and _parse(style, dim)
    if not parsed:
        return None
    to, n = parsed
    if to == "ftin":
        inches = q.convert(value, unit, "in", 1)
        return feet_inches(round(inches), 2) if n == 1 else feet_inches(inches, n)
    number = f"{q.convert(value, unit, to, dim):.{n}f}"
    if dim == 1 and to in ("ft", "in"):
        return number + ("'" if to == "ft" else '"')
    return f"{number} {q.unit_text(kind, to)}"


def stored(m) -> str:
    return _xget(m.d.doc, m.xref, KEY) or ""


def apply(m, kind, value, unit):
    """The text of one quantity of `m` in the markup's own style, or None to write it as before."""
    style = stored(m)
    reported = style and q.reported(m)
    if not reported or q.DIMS.get(reported[0]) != q.DIMS.get(kind):
        return None
    return text(kind, value, unit, style)


def put(m, style):
    """Store the style without redrawing anything."""
    m.d.doc.xref_set_key(m.xref, KEY, f"({style})" if style else "null")


def set_style(m, style: str) -> None:
    """Write measurement `m` in `style` ('' goes back to the document's way), as one undo step."""
    reported = q.reported(m)
    dim = reported and q.DIMS.get(reported[0])
    if not dim:
        raise ValueError("this markup is not a length, area or volume measurement")
    if style and not _parse(style, dim):
        raise ValueError(f"{style!r} is not a way to write a {q.DIMENSION_NAMES[dim]}")
    m.check_unlocked()
    with undo_step(m.d):
        put(m, style)
        m._relabel(m.measurement()[0])


def current(m) -> str:
    """The style the measurement is shown in now."""
    reported = q.reported(m)
    if stored(m):
        return stored(m)
    dim = reported and q.DIMS.get(reported[0])
    if not dim:
        return ""
    if dim == 1 and m.d.unit_style == "feet-inches" and reported[2] in ("ft", "in"):
        return f"ftin:{m.d.fraction}"
    return f"{reported[2]}:{q.precision(m, reported[2])}"


def choices(m) -> list:
    """[(style, the measurement written that way)] for a list to pick from."""
    reported = q.reported(m)
    dim = reported and q.DIMS.get(reported[0])
    if not dim or reported[2] not in UNITS:
        return []
    return [(s, text(reported[0], reported[1], reported[2], s)) for s in CHOICES[dim]]
