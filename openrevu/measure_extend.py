"""A length with its line pulled away from the two points it measures, thin extension lines back to them. No Qt.

PDF's own leader lines: /L stays on the measured points, so the value never changes, and /LL (with /LLE, /LLO)
says how far off the line is drawn. Distances are in points; positive is to the left of the way from the first
point to the second as seen on the page.
"""
from __future__ import annotations

import math

from ._util import undo_step

OFFSET, OVER = 2.0, 4.0                 # the gap at the measured point, and how far extension lines run past


def can_extend(m) -> bool:
    """A length between two points."""
    measured = m.measurement()
    return bool(measured) and measured[0] == "length" and m.kind == "Line"


def _number(m, key):
    kind, value = m.d.doc.xref_get_key(m.xref, key)
    try:
        number = float(value) if kind in ("int", "float", "real") else 0.0
    except ValueError:
        return 0.0
    return number if math.isfinite(number) else 0.0


def extension(m) -> float:
    """How far from the measured points the line is drawn; 0 when it runs through them."""
    length = _number(m, "LL") if m.kind == "Line" else 0.0
    return length + math.copysign(_number(m, "LLO"), length) if length else 0.0


def normal(points):
    """The unit direction of a positive extension, or None where the two points are one."""
    (ax, ay), (bx, by) = points[0], points[-1]
    long = math.hypot(bx - ax, by - ay)
    return ((by - ay) / long, -(bx - ax) / long) if long else None


def shifted(points, distance):
    """[first point, the two ends of the drawn line, second point], in visual coordinates."""
    n = normal(points)
    if not n or not distance:
        return [tuple(p) for p in points]
    a, b = tuple(points[0]), tuple(points[-1])
    return [a, (a[0] + n[0] * distance, a[1] + n[1] * distance), (b[0] + n[0] * distance, b[1] + n[1] * distance), b]


def path(m):
    """The points the markup's line runs through as drawn."""
    points = m.points()
    return shifted(points, extension(m)) if len(points) == 2 else points


def put(m, distance):
    """Store the extension without redrawing the label. Closer than the gap itself, the line goes back."""
    doc, x = m.d.doc, m.xref
    far = abs(distance) >= OFFSET + 1
    for key, value in (("LL", math.copysign(abs(distance) - OFFSET, distance)), ("LLE", OVER), ("LLO", OFFSET)):
        doc.xref_set_key(x, key, f"{value:.4f}" if far else "null")
    m.annot.update()


def set_extension(m, distance: float) -> None:
    """Draw the line of length measurement `m` `distance` points away from what it measures (0 puts it back), as
    one undo step."""
    if not can_extend(m):
        raise ValueError("only a length between two points can be extended")
    if not math.isfinite(distance):
        raise ValueError("the distance must be a number")
    m.check_unlocked()
    with undo_step(m.d):
        put(m, float(distance))
        m._relabel("length")
