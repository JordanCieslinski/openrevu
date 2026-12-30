"""Setting the drawing scale of a page, of all pages, or of a detail window, and saying how many measurements
a change would reach. No Qt.

`what` is "page" (scale, pno), "all" (scale), "window" (scale, pno, rect: a new detail window), "change"
(scale, index of a window) or "delete" (index of a window). Each is one undo step.
"""
from __future__ import annotations

import pymupdf as fitz

from . import turn
from .core import RESIZABLE_MEASURES
from .scale_setup import describe, is_calibrated, set_viewport_scale


def scale_name(scale) -> str:
    return describe(scale).split(" · ", 1)[-1]


def windows(doc, pno=None):
    """[(index, page, rectangle, scale)] of the detail windows, of one page or of all."""
    return [(i, p, fitz.Rect(r), sc) for i, (p, r, sc) in enumerate(doc.viewports) if pno is None or p == pno]


def calibrated_at(doc, pno, pts) -> bool:
    """Whether a measurement through `pts` has a scale: the page's, or a window's around it."""
    centre = fitz.Point(doc._centroid(list(pts)))
    return is_calibrated(doc, pno) or any(p == pno and r.contains(centre) for p, r, _ in doc.viewports)


def _after(doc, what, scale, pno, rect, index):
    """(default scale, page scales, windows) as the change would leave them, and the pages it reaches."""
    default, pages, views = doc.default_scale, dict(doc.page_scales), list(doc.viewports)
    reached = range(doc.page_count)
    if what == "page":
        pages[pno] = scale
        reached = [pno]
    elif what == "all":
        default, pages = scale, {}
    elif what == "window":
        views.append((pno, fitz.Rect(rect).normalize(), scale))
        reached = [pno]
    elif what == "change":
        reached = [views[index][0]]
        views[index] = (views[index][0], views[index][1], scale)
    elif what == "delete":
        reached = [views.pop(index)[0]]
    else:
        raise ValueError(f"unknown change of scale {what!r}")
    return default, pages, views, reached


def affected(doc, what, *, scale=None, pno=None, rect=None, index=None) -> int:
    """How many measurements would get another value if they were updated to the change."""
    default, pages, views, reached = _after(doc, what, scale, pno, rect, index)
    before = doc.default_scale, doc.page_scales, doc.viewports
    count = 0
    for m, _ in doc._measurements_with_children(reached):
        measured = m.measurement()
        if not measured or measured[0] not in RESIZABLE_MEASURES or measured[0] == "angle":
            continue
        pts = [turn.box(m).tl, turn.box(m).br] if m.kind == "Circle" else m.points()
        if measured[0] == "radius" and m.kind != "Circle":
            pts = pts[1:2]
        centre = fitz.Point(doc._centroid(pts))
        count += doc._scale_at(m.page_no, centre, *before) != doc._scale_at(m.page_no, centre, default, pages, views)
    return count


def apply(doc, what, *, scale=None, pno=None, rect=None, index=None, recalculate=False) -> None:
    """Make the change. With `recalculate`, measurements it reaches are worked out again."""
    if what == "page":
        doc.set_scale(scale, page=pno, recalculate=recalculate)
    elif what == "all":
        doc.set_scale(scale, reset_pages=True, recalculate=recalculate)
    elif what == "window":
        doc.add_viewport(pno, rect, scale, recalculate=recalculate)
    elif what == "change":
        set_viewport_scale(doc, index, scale, recalculate=recalculate)
    elif what == "delete":
        doc.remove_viewport(index, recalculate=recalculate)
    else:
        raise ValueError(f"unknown change of scale {what!r}")
