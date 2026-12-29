"""The user's own hatch patterns: families of parallel lines, as in .pat files. Qt-free.

A family is [angle, x, y, dx, dy, dash, ...]: lines at `angle` through (x, y), each next one `dy` further across
and `dx` further along; a positive dash is drawn, a negative one is a gap, 0 is a dot. A stored pattern is measured
so that its closest lines are 1 apart: the hatch spacing is its size in points. Files are untrusted."""
from __future__ import annotations

import json
import math
import os

MAX_FILE, MAX_PATTERNS, MAX_FAMILIES, MAX_DASHES, MAX_NAME, LIMIT = 64 * 1024, 100, 16, 6, 60, 10_000.0
_memory: dict | None = None


def _number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > LIMIT:
        raise ValueError("a pattern holds a number that cannot be used")
    return round(float(v), 5)


def clean(families):
    """Checked families, measured so that the closest lines are 1 apart."""
    if not isinstance(families, list) or not 1 <= len(families) <= MAX_FAMILIES:
        raise ValueError(f"a pattern needs 1 to {MAX_FAMILIES} line families")
    out = []
    for family in families:
        if not isinstance(family, list) or not 5 <= len(family) <= 5 + MAX_DASHES:
            raise ValueError(f"a line family is: angle, x, y, dx, dy and up to {MAX_DASHES} dashes")
        out.append([_number(v) for v in family])
    step = min(abs(f[4]) for f in out)
    if step < 1e-4:
        raise ValueError("the lines of a family must be some distance apart (dy)")
    return [[f[0], *(_number(v / step) for v in f[1:])] for f in out]


def _name(text):
    name = " ".join("".join(c for c in str(text) if c.isprintable()).split())[:MAX_NAME]
    if not name:
        raise ValueError("a pattern needs a name")
    return name


def parse(text):
    """{name: families} from the text of a .pat file."""
    if len(text) > MAX_FILE:
        raise ValueError("that pattern file is too large")
    found, name = {}, None
    for number, line in enumerate(text.splitlines(), 1):
        line = line.split(";", 1)[0].strip()
        if not line:
            continue
        if line.startswith("*"):
            name = _name(line[1:].split(",", 1)[0])
            if name in found or len(found) >= MAX_PATTERNS:
                raise ValueError(f"line {number}: too many patterns, or the same name twice")
            found[name] = []
            continue
        if name is None:
            raise ValueError(f"line {number}: a pattern starts with *NAME")
        try:
            values = [float(v) for v in line.split(",") if v.strip()]
        except ValueError:
            raise ValueError(f"line {number}: only numbers separated by commas") from None
        found[name].append(values)
    if not found:
        raise ValueError("no patterns in that file")
    return {name: clean(families) for name, families in found.items()}


def text_of(families):
    return "\n".join(", ".join(f"{v:g}" for v in family) for family in families)


def path():
    if os.environ.get("OPENREVU_NO_SETTINGS"):
        return None
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "OpenRevu", "hatches.json")


def load():
    """{name: families} of the user. A damaged file or pattern is left out."""
    global _memory
    if _memory is None:
        _memory = {}
        try:
            with open(path(), encoding="utf-8") as f:
                data = json.loads(f.read(MAX_PATTERNS * 4096))
            for name, families in list(data.items())[:MAX_PATTERNS]:
                try:
                    _memory[_name(name)] = clean(families)
                except ValueError:
                    continue
        except (OSError, TypeError, ValueError, AttributeError, RecursionError):
            pass
    return dict(_memory)


def save(patterns):
    global _memory
    if len(patterns) > MAX_PATTERNS:
        raise ValueError(f"at most {MAX_PATTERNS} patterns can be kept")
    _memory = {_name(k): clean(v) for k, v in patterns.items()}
    target = path()
    if target:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target + ".new", "w", encoding="utf-8") as f:
            json.dump(_memory, f)
        os.replace(target + ".new", target)


def import_file(filename):
    """Add the patterns of a .pat file to the user's. Returns their names."""
    if os.path.getsize(filename) > MAX_FILE:
        raise ValueError("that pattern file is too large")
    with open(filename, "rb") as f:
        found = parse(f.read(MAX_FILE + 1).decode("utf-8", "replace"))
    save({**load(), **found})
    return list(found)


def lines(families, spacing, bounds, angle_turn, max_rows):
    """PDF operators, one rotated block per family, over `bounds`(angle) -> (x0, y0, x1, y1) in the turned frame."""
    for angle, x, y, dx, dy, *dashes in families:
        turn = angle + angle_turn
        x0, y0, x1, y1 = bounds(turn)
        # the pattern's origin, seen in the frame where this family's lines are horizontal
        c, s = math.cos(math.radians(-turn)), math.sin(math.radians(-turn))
        ox, oy = x * spacing, y * spacing
        ox, oy = ox * c - oy * s, ox * s + oy * c
        ox, oy = math.cos(math.radians(angle_turn)) * ox - math.sin(math.radians(angle_turn)) * oy, \
            math.sin(math.radians(angle_turn)) * ox + math.cos(math.radians(angle_turn)) * oy
        step, shift = dy * spacing, dx * spacing
        if step < 0:
            step, shift = -step, -shift
        step_used = max(step, (y1 - y0) / max_rows)
        pieces = [d * spacing for d in dashes]
        period = sum(abs(d) for d in pieces)
        dash, lead = [], 0.0
        if pieces and period >= 0.5 and (x1 - x0) / period <= 2000:
            while pieces and pieces[0] < 0:                    # a dash array starts with ink
                lead -= pieces[0]
                pieces = pieces[1:] + [pieces[0]]
                if all(d < 0 for d in pieces):
                    break
            for d in pieces:
                on = d >= 0
                if len(dash) % 2 == (0 if on else 1):
                    dash.append(max(abs(d), 0.01 if on else 0))
                elif dash:
                    dash[-1] += abs(d)
            if len(dash) % 2:
                dash.append(0.0)
        first, last = math.floor((y0 - oy) / step_used), math.ceil((y1 - oy) / step_used)
        yield turn, dash, period, [(x0, x1, oy + row * step_used, ox + lead + row * shift) for row in
                                   range(first, min(last, first + max_rows) + 1)]
