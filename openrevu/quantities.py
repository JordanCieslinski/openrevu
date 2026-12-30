"""Display units, measurement properties and the quantities worked out from them. No Qt.

A measurement keeps its plan value in the unit of its scale (Markup.measurement). Nothing here changes that
value except a new depth on a volume. Properties and display units are stored beside it, and every other
quantity is worked out from the value and the outline when it is asked for.

    true length  = plan length * sqrt(1 + slope²) + rise + drop
    true area    = plan area * sqrt(1 + slope²)
    wall area    = (plan length or perimeter * height - openings) * sides
    volume       = plan area * depth
"""
from __future__ import annotations

import base64
import json
import math
import re

from ._util import undo_step
from .core import DEPTH_KEY, UNITS, _xget, format_value, polygon_area

KEY, UNITS_KEY = "OR_Qty", "OR_Units"

DIMS = {"length": 1, "plan length": 1, "perimeter": 1, "diameter": 1, "radius": 1,
        "area": 2, "plan area": 2, "wall area": 2, "volume": 3}
DIMENSION_NAMES = {1: "length", 2: "area", 3: "volume"}
CHOICES = {"length": ("in", "ft", "yd", "mm", "cm", "m"),
           "area": ("in", "ft", "yd", "acre", "mm", "cm", "m"),
           "volume": ("in", "ft", "yd", "mm", "cm", "m")}
NAMES = {("ft", 2): "SF", ("yd", 2): "SY", ("ft", 3): "CF", ("yd", 3): "CY"}
ACRE_SQ_IN = 43560 * 144
EDITABLE = {"length", "perimeter", "area", "volume"}      # these have depth, slope and so on
MAX_PRECISION = 6


def per_inch(unit: str, dim: int) -> float:
    """How many of `unit` (squared, cubed) one inch (square inch, cubic inch) is."""
    if unit == "acre" and dim == 2:
        return 1 / ACRE_SQ_IN
    return UNITS[unit] ** dim


def convert(value: float, unit: str, to: str, dim: int) -> float:
    return value if unit == to else value / per_inch(unit, dim) * per_inch(to, dim)


def unit_text(kind: str, unit: str, names: bool = False) -> str:
    """'ft²' for an area in feet, or 'SF' with estimator names."""
    if kind == "angle":
        return "°"
    dim = DIMS.get(kind, 1)
    if dim == 1:
        return unit
    if unit == "acre":
        return "acres"
    if names and (unit, dim) in NAMES:
        return NAMES[unit, dim]
    return unit + ("²" if dim == 2 else "³")


def normalize_unit(text: str, dim: int | None = None) -> str:
    """'SF', 'CY', 'ft²', 'sq ft' and so on as the plain unit name. With `dim`, a name that says another kind
    of quantity (CY for an area) is refused."""
    t = str(text).strip().lower()
    said = (2 if re.search(r"²|^(sq|square|sf\b|sy\b|ac)", t) else
            3 if re.search(r"³|^(cu|cubic|cf\b|cy\b)", t) else None)
    if dim and said and said != dim:
        raise ValueError(f"{text!r} is not {({1: 'a length', 2: 'an area', 3: 'a volume'})[dim]} unit")
    t = t.replace("²", "").replace("³", "")
    t = re.sub(r"^(sq|cu|square|cubic)\.?\s*", "", t)
    return {"sf": "ft", "cf": "ft", "sy": "yd", "cy": "yd", "acres": "acre", "ac": "acre"}.get(t, t)


# ---------- storage ----------
def _decode(value) -> dict:
    if not value:
        return {}
    try:
        data = json.loads(base64.b64decode(value).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _encode(data: dict) -> str:
    return "(" + base64.b64encode(json.dumps(data).encode("utf-8")).decode("ascii") + ")" if data else "null"


def props(m) -> dict:
    """The properties set on this measurement: depth_in, slope, slope_as, rise_in, drop_in, sides,
    openings_sq_in, main, show, units, precision."""
    return clean(_decode(_xget(m.d.doc, m.xref, KEY)))


def clean(data) -> dict:
    """Only well-formed values: a PDF or a saved tool can hold anything."""
    out = {}
    if not isinstance(data, dict):
        return out
    for k in ("depth_in", "slope", "rise_in", "drop_in", "openings_sq_in"):
        v = data.get(k)
        if type(v) in (int, float) and math.isfinite(v) and 0 < v < 1e15:
            out[k] = float(v)
    if data.get("slope_as") in ("x12", "pct", "deg"):
        out["slope_as"] = data["slope_as"]
    if data.get("sides") == 2:
        out["sides"] = 2
    if data.get("main") in DIMS:
        out["main"] = data["main"]
    show = [n for n in data.get("show") or () if isinstance(n, str) and n in DIMS] \
        if isinstance(data.get("show"), list) else []
    if show:
        out["show"] = show
    units = data.get("units")
    if isinstance(units, dict):
        units = {k: v for k, v in units.items() if k in CHOICES and v in CHOICES[k]}
        if units:
            out["units"] = units
    p = data.get("precision")
    if type(p) is int and 0 <= p <= MAX_PRECISION:
        out["precision"] = p
    return out


def document_units(d) -> dict:
    """The document's defaults: length, area, volume, precision, names (SF/CY) and columns."""
    data = _decode(_xget(d.doc, d.doc.pdf_catalog(), UNITS_KEY))
    out = {k: data[k] for k in CHOICES if data.get(k) in CHOICES[k]}
    if type(data.get("precision")) is int and 0 <= data["precision"] <= MAX_PRECISION:
        out["precision"] = data["precision"]
    out.update({k: True for k in ("names", "columns") if data.get(k) is True})
    return out


def copy_document_units(source, target):
    """For a new file made from some of the pages."""
    value = _xget(source, source.pdf_catalog(), UNITS_KEY)
    if value:
        target.xref_set_key(target.pdf_catalog(), UNITS_KEY, f"({value})")


def names(d) -> bool:
    return bool(document_units(d).get("names"))


# ---------- slope ----------
def parse_slope(text: str):
    """(rise over run, how it was typed) from '6:12', '25%' or '30°'. None for blank or flat."""
    t = str(text).strip().lower()
    if not t:
        return None
    error = ValueError("type a slope as rise:run (6:12), a percentage (25%) or degrees (30°)")
    m = re.fullmatch(r"(\d*\.?\d+)\s*(:|/|in\s*12|%|°|deg|degrees)\s*(\d*\.?\d*)", t)
    if not m:
        raise error
    first, mark, second = float(m[1]), m[2], m[3]
    if mark in (":", "/"):
        if not second or not float(second):
            raise error
        ratio, how = first / float(second), "x12"
    elif mark.startswith("in"):
        ratio, how = first / 12, "x12"
    elif second:
        raise error
    elif mark == "%":
        ratio, how = first / 100, "pct"
    else:
        if first >= 90:
            raise ValueError("a slope is less than 90 degrees")
        ratio, how = math.tan(math.radians(first)), "deg"
    if not ratio <= 100:
        raise ValueError("that slope is too steep; check it")
    return (ratio, how) if ratio else None


def slope_text(p: dict) -> str:
    s = p.get("slope")
    if not s:
        return ""
    how = p.get("slope_as", "x12")
    if how == "pct":
        return f"{s * 100:g}%"
    if how == "deg":
        return f"{math.degrees(math.atan(s)):g}°"
    return f"{s * 12:g}:12"


def slope_factor(p: dict) -> float:
    return math.hypot(1, p.get("slope", 0))


# ---------- quantities ----------
def _length(pts) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def _ellipse_length(w, h) -> float:
    a, b = w / 2, h / 2                                        # Ramanujan; exact for a circle
    k = ((a - b) / (a + b)) ** 2
    return math.pi * (a + b) * (1 + 3 * k / (10 + math.sqrt(4 - 3 * k)))


def volume_depth(m) -> float:
    """The depth of a volume measurement, in the unit of its value."""
    try:
        depth = float(_xget(m.d.doc, m.xref, DEPTH_KEY) or 0)
    except ValueError:
        return 0.0
    return depth if math.isfinite(depth) and depth > 0 else 0.0


def compute(m, p: dict, measured=None, depth=None):
    """({name: value}, unit, warning) for measurement markup `m` with properties `p`, in the unit of its value.
    `depth` replaces the stored depth of a volume (its value follows)."""
    measured = measured or m.measurement()
    kind, val, unit = measured
    if kind not in EDITABLE or unit not in UNITS:
        return {kind: val}, unit, ""
    inch = UNITS[unit]                                         # value units in one inch
    factor = slope_factor(p)
    sides = p.get("sides", 1)
    openings = p.get("openings_sq_in", 0) * inch ** 2
    height = p.get("depth_in", 0) * inch
    warning, out = "", {}
    run = area = None                                          # plan length that walls stand on; plan area
    if kind == "length":
        run = val
        extra = (p.get("rise_in", 0) + p.get("drop_in", 0)) * inch
        out["length"] = val * factor + extra
        if factor != 1 or extra:
            out["plan length"] = val
    elif kind == "perimeter":
        run = val
        out["perimeter"] = val
        pts = m.points()
        paper = _length(pts + pts[:1])
        if paper:
            area = polygon_area(pts) * (val / paper) ** 2
    else:
        if kind == "volume":
            stored = volume_depth(m)
            if not stored:
                return {kind: val}, unit, ""
            area = val / stored
            height = stored if depth is None else depth
            out["volume"] = area * height
        else:
            area = val
        net = m.net_area()
        if net > 0:
            per = math.sqrt(area / net)                        # the scale the value was taken at
            if m.kind == "Circle":
                r = m._inner()
                outline = _ellipse_length(r.width, r.height)
            else:
                pts = m.points()
                outline = _length(pts + pts[:1])
            run = outline * per
    if area is not None:
        out["area"] = area * factor
        if factor != 1:
            out["plan area"] = area
    if run is not None and kind in ("area", "volume"):
        out["perimeter"] = run
    if height and run is not None:
        wall = run * height - openings
        if wall < 0:
            warning = "the openings are larger than the wall"
        else:
            out["wall area"] = wall * sides
    if height and area is not None and kind != "volume":
        out["volume"] = area * height
    return out, unit, warning


def quantities(m) -> dict:
    """{name: (value, unit)} in display units, the reported one first."""
    r = m.measurement()
    if not r:
        return {}
    kind, val, unit = r
    if kind not in DIMS:
        return {kind: (val, unit)}
    p, defaults = props(m), document_units(m.d)
    values, unit, _ = compute(m, p, r)
    main = p.get("main") if p.get("main") in values else kind
    out = {}
    for name in [main] + [n for n in values if n != main]:
        out[name] = _shown(values[name], unit, name, p, defaults)
    return out


def _shown(value, unit, name, p, defaults):
    dim = DIMS[name]
    key = DIMENSION_NAMES[dim]
    to = p.get("units", {}).get(key) or defaults.get(key) or unit
    if unit not in UNITS:
        return value, unit
    return convert(value, unit, to, dim), to


def reported(m):
    """(kind, value, unit) as shown and totalled, or None. The measurement itself when nothing has been set."""
    r = m.measurement()
    if not r or r[0] not in DIMS:
        return r
    p = props(m)
    if not p:
        defaults = document_units(m.d)
        return (r[0], *_shown(r[1], r[2], r[0], p, defaults))
    name, (value, unit) = next(iter(quantities(m).items()))
    return name, value, unit


def precision(m, unit=None) -> int:
    p = props(m).get("precision")
    if p is None:
        p = document_units(m.d).get("precision")
    return (4 if unit == "acre" else 2) if p is None else p


def fmt(d, kind, val, unit, decimals=None) -> str:
    """A quantity with its unit, in the document's style."""
    if kind in ("angle", "count") or (d.unit_style == "feet-inches" and DIMS.get(kind) == 1 and unit in ("ft", "in")):
        return format_value(kind, val, unit, d.unit_style, d.fraction)
    defaults = document_units(d)
    if decimals is None:
        decimals = defaults.get("precision", 4 if unit == "acre" else 2)
    return f"{val:.{decimals}f} {unit_text(kind, unit, defaults.get('names', False))}"


def number(d, kind, val, unit) -> str:
    """The quantity alone, for a table with a unit column."""
    text = fmt(d, kind, val, unit)
    tail = " ea" if kind == "count" else "°" if kind == "angle" else " " + unit_text(kind, unit, names(d))
    return text.removesuffix(tail)


def text(m) -> str:
    """The reported quantity of a measurement, formatted; '' if it is not one."""
    r = reported(m)
    return written(m, *r) if r else ""


def written(m, name, value, unit) -> str:
    """One quantity of measurement `m` as text: in the markup's own style if it has one."""
    from .measure_style import apply
    return apply(m, name, value, unit) or fmt(m.d, name, value, unit, precision(m, unit))


def label_text(m) -> str:
    r = m.measurement()
    if not r:
        return ""
    kind = r[0]
    p = props(m)
    prefix = {"diameter": "Ø ", "radius": "R "}.get(kind, "")
    if not p:
        return prefix + text(m)
    values = quantities(m)
    shown = [n for n in p.get("show", ()) if n in values] or [next(iter(values))]
    lines = [written(m, n, *values[n]) for n in shown]
    if shown != [kind]:
        lines = [f"{n.capitalize()}: {t}" for n, t in zip(shown, lines)]
    warning = compute(m, p, r)[2]
    if warning:
        lines.append("Check: " + warning)
    return prefix + "\n".join(lines)


def extra_columns(markups, d=None):
    """(headings, {(page, xref): {heading: value}}) for the quantities beside the reported one. Only measurements
    with properties have them, unless the document asks for all."""
    markups = list(markups)
    if not markups:
        return [], {}
    d = d or markups[0].d
    every = document_units(d).get("columns")
    label = names(d)
    found, seen = {}, {}
    for m in markups:
        r = m.measurement()
        if not r or r[0] not in EDITABLE or not (every or props(m)):
            continue
        row = {}
        for i, (name, (value, unit)) in enumerate(quantities(m).items()):
            if i:
                heading = f"{name.capitalize()} ({unit_text(name, unit, label)})"
                row[heading] = value
                seen[heading] = name, unit
        found[m.page_no, m.xref] = row
    order = list(DIMS)
    return sorted(seen, key=lambda h: (order.index(seen[h][0]), h)), found


def heading_order(cid) -> tuple:
    """Sorts column ids of extra_columns headings ("q:Wall area (ft²)") in the order of DIMS."""
    name = cid[2:].rsplit(" (", 1)[0].lower()
    return (list(DIMS).index(name) if name in DIMS else len(DIMS), cid)


def column_text(value) -> str:
    return "" if value in (None, "") else f"{value:.2f}"


# ---------- editing ----------
_UNSET = object()


def set_properties(m, *, depth_in=_UNSET, slope=_UNSET, rise_in=_UNSET, drop_in=_UNSET, sides=_UNSET,
                   openings_sq_in=_UNSET, main=_UNSET, show=_UNSET, units=_UNSET, precision=_UNSET,
                   label=None) -> None:
    """Change properties of a measurement as one undo step. None (or '') removes one; anything left out stays.
    depth_in, rise_in, drop_in are inches and openings_sq_in square inches; slope is text like '6:12';
    units is {'length'|'area'|'volume': unit or None}."""
    r = m.measurement()
    if not r:
        raise ValueError("this markup is not a measurement")
    m.check_unlocked()
    kind = r[0]
    d, doc = m.d, m.d.doc
    p = props(m)
    if kind not in EDITABLE and any(v is not _UNSET for v in (depth_in, slope, rise_in, drop_in, sides,
                                                                openings_sq_in, main, show)):
        raise ValueError(f"a {kind} measurement has no depth, slope or wall quantities")
    depth = None
    if depth_in is not _UNSET:
        if depth_in is not None and not (math.isfinite(depth_in) and depth_in > 0):
            raise ValueError("a depth or height must be more than zero")
        if kind == "volume":
            if depth_in is None:
                raise ValueError("a volume needs a depth")
            depth = depth_in * UNITS[r[2]]
        else:
            _put(p, "depth_in", depth_in)
    if slope is not _UNSET:
        parsed = parse_slope(slope or "")
        if parsed and kind == "volume":
            raise ValueError("a volume is plan area times depth; slope does not apply")
        _put(p, "slope", parsed and parsed[0])
        _put(p, "slope_as", parsed and parsed[1])
    for key, value in (("rise_in", rise_in), ("drop_in", drop_in)):
        if value is not _UNSET:
            if value and kind != "length":
                raise ValueError("rise and drop are added to a length measurement only")
            _put(p, key, value)
    if sides is not _UNSET:
        if sides not in (None, 1, 2):
            raise ValueError("a wall has one or two sides")
        _put(p, "sides", 2 if sides == 2 else None)
    if openings_sq_in is not _UNSET:
        _put(p, "openings_sq_in", openings_sq_in)
    if units is not _UNSET:
        chosen = dict(p.get("units", {}))
        for key, value in (units or {}).items():
            if key not in CHOICES or value not in (None, "") + CHOICES[key]:
                raise ValueError(f"{value!r} is not a unit of {key}")
            _put(chosen, key, value)
        _put(p, "units", chosen if units is not None else None)
    if precision is not _UNSET:
        if precision is not None and not (type(precision) is int and 0 <= precision <= MAX_PRECISION):
            raise ValueError(f"precision is 0 to {MAX_PRECISION} decimals")
        if precision is None:
            p.pop("precision", None)
        else:
            p["precision"] = precision
    values, _, warning = compute(m, p, r, depth)
    if warning and (openings_sq_in not in (_UNSET, None) or depth_in is not _UNSET):
        raise ValueError(warning)
    if main is not _UNSET:
        if main not in (None, "", kind) and main not in values:
            raise ValueError(f"this measurement has no {main}" +
                             ("; give it a height first" if main in ("wall area", "volume") else ""))
        _put(p, "main", None if main == kind else main)
    if show is not _UNSET:
        wanted = list(show or ())
        missing = [n for n in wanted if n not in values]
        if missing:
            raise ValueError(f"this measurement has no {missing[0]}")
        _put(p, "show", None if wanted == [p.get("main", kind)] else wanted)
    with undo_step(d):
        p = clean(p)
        doc.xref_set_key(m.xref, KEY, _encode(p))
        if depth is not None:
            stored = volume_depth(m)
            if not stored:
                raise ValueError("this volume has no valid depth")
            doc.xref_set_key(m.xref, "OR_Measure", f"(volume:{r[1] * depth / stored:.10g}:{r[2]})")
            doc.xref_set_key(m.xref, DEPTH_KEY, repr(float(depth)))
        labelled = any(c.subject == "Label" for c in m._children_markups())
        if label is False:
            _remove_label(m)
        elif labelled:
            m._relabel(kind)
        elif label:
            add_label(m)


def _put(p, key, value):
    if value in (None, "", 0, {}, []):
        p.pop(key, None)
    else:
        p[key] = value


def _remove_label(m):
    for c in m._children_markups():
        if c.subject == "Label":
            m._page.delete_annot(c.annot)


def add_label(m):
    """Give a measurement a label (it has none)."""
    kind = m.measurement()[0]
    color = tuple(m.annot.colors.get("stroke") or (0, 0.4, 1))
    m.d._label(m.page_no, m._label_center(kind), label_text(m), color, m)


def set_document_units(d, *, length=_UNSET, area=_UNSET, volume=_UNSET, precision=_UNSET, names=_UNSET,
                       columns=_UNSET) -> int:
    """The display units of the document, as one undo step. None leaves the unit of each drawing scale. Labels are
    redrawn; no quantity changes. Returns the number of labels redrawn."""
    data = document_units(d)
    for key, value in (("length", length), ("area", area), ("volume", volume)):
        if value is not _UNSET:
            if value not in (None, "") + CHOICES[key]:
                raise ValueError(f"{value!r} is not a unit of {key}")
            _put(data, key, value)
    if precision is not _UNSET:
        if precision is not None and not (type(precision) is int and 0 <= precision <= MAX_PRECISION):
            raise ValueError(f"precision is 0 to {MAX_PRECISION} decimals")
        if precision is None:
            data.pop("precision", None)
        else:
            data["precision"] = precision
    for key, value in (("names", names), ("columns", columns)):
        if value is not _UNSET:
            _put(data, key, True if value else None)
    with undo_step(d):
        d.doc.xref_set_key(d.doc.pdf_catalog(), UNITS_KEY, _encode(data))
        n = 0
        for m in d.markups():
            r = m.measurement()
            if r and r[0] != "count" and any(c.info.get("subject") == "Label" for c in m._children()):
                m._relabel(r[0])
                n += 1
    return n
