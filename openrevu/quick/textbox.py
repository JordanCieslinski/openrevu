"""Text boxes and callouts: how big their text is, and fitting the box to it. No Qt.

A box that has been made or changed here is drawn by the engine's own text layout (markup_shapes), so the sizes
worked out here are the ones it wraps and clips by. A callout is a text box grouped with its leader line.
"""
from __future__ import annotations

import math

from openrevu import markup_rich, markup_shapes
from openrevu.selection import group_id

SIZES = (8, 9, 10, 11, 12, 14, 16, 18, 24, 36, 48, 72)
SMALLEST, LARGEST = 4, 288
SMALL = 8                     # text that is made to fill an area gets no smaller; the box grows instead
LINE = 1.2                    # line height, in font sizes, as markup_shapes draws it
LINE_WIDTH = 30               # font sizes, about 60 letters: where a line that is typed on starts to wrap
CORNERS = (0, 2, 4, 6)        # of editor.HANDLES


def is_box(m) -> bool:
    return m.kind == "FreeText" and m.subject != "Label" and not markup_rich.foreign(m.d.doc, m.xref)


def centre(m):
    r = m.rect
    return (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2


def anchor(box, tip):
    """Where the leader leaves the box: the middle of the side that faces its tip, so it never crosses the text."""
    r, (cx, cy) = box.rect, centre(box)
    dx, dy = tip[0] - cx, tip[1] - cy
    if r.x0 <= tip[0] <= r.x1 and r.y0 <= tip[1] <= r.y1:
        return cx, cy
    if abs(dx) * r.height > abs(dy) * r.width:
        return (r.x1 if dx > 0 else r.x0), cy
    return cx, (r.y1 if dy > 0 else r.y0)


def is_leader(line, box) -> bool:
    """Whether `line` is the leader of `box`: grouped with it and starting at the box. Ones made by the classic
    application start at its middle."""
    group = group_id(box)
    if line.kind != "Line" or not group or group_id(line) != group:
        return False
    (x, y), r = line.points()[0], box.rect
    return r.x0 - 2 <= x <= r.x1 + 2 and r.y0 - 2 <= y <= r.y1 + 2


def one_box(items):
    """(box, leader or None) when the markups are a single text box or callout, else None."""
    boxes = [m for m in items if is_box(m)]
    if len(boxes) != 1:
        return None
    others = [m for m in items if m.xref != boxes[0].xref]
    if not others:
        return boxes[0], None
    if len(others) == 1 and is_leader(others[0], boxes[0]):
        return boxes[0], others[0]
    return None


def style(m):
    """(font size, padding, font) of a text box."""
    doc, x = m.d.doc, m.xref
    border = markup_shapes._colour(doc, x, "MK/BC")
    width = max(m.annot.border.get("width") or 0, 0) if border else 0
    return markup_shapes._da(doc, x)[0], 2 + width, (markup_shapes.read(doc, x) or {}).get("font")


def sideways(m) -> bool:
    """Whether the text of the box runs up or down the page as it is shown."""
    spec = markup_shapes.read(m.d.doc, m.xref)
    turned = m.d.doc.xref_get_key(m.xref, "Rotate")[1]
    rot = spec["rot"] if spec else int(turned) % 360 if turned.isdigit() else 0
    return (rot - m.d.doc[m.page_no].rotation) % 180 != 0


def needed(text, font, size, pad, width):
    """(width, height) of the smallest box at least `width` wide that shows all the text, words unbroken."""
    widest = max((markup_shapes._measure(word, font, size) for word in text.split()), default=size)
    width = max(width, math.ceil(widest + 2 * pad + 0.5))
    lines = len(markup_shapes._wrap(text, font, size, max(width - 2 * pad, 1)))
    return width, 2 * pad + lines * LINE * size


def paragraphs(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def snug(text, font, size, pad, limit):
    """(width, height) of the box that just holds the text, its lines wrapped at `limit`."""
    widest = max((markup_shapes._measure(line.rstrip(), font, size) for line in paragraphs(text)), default=0)
    return needed(text, font, size, pad, min(limit, math.ceil(widest + 2 * pad + 0.5)))


def filling(text, font, pad, width, height):
    """The largest font size at which the text fits an area; SMALL if even that is too large."""
    low, high = SMALL, LARGEST
    while low < high:
        size = (low + high + 1) // 2
        across, down = snug(text, font, size, pad, width - 1)      # a little room: the screen's letters may be wider
        if across <= width - 1 and down <= height:
            low = size
        else:
            high = size - 1
    return low


def limit(m, new_size=None):
    """How wide the box may grow when its words or their size change. None if it does not sit snugly round its text:
    it was given its size by hand, or by another program, and keeps it."""
    size, pad, font = style(m)
    turned = sideways(m)
    across, down = (m.rect.height, m.rect.width) if turned else (m.rect.width, m.rect.height)
    width, height = snug(m.comment, font, size, pad, across)
    if across - width > 2 + size / 4 or abs(down - height) > 1.5:
        return None
    if len(markup_shapes._wrap(m.comment, font, size, max(across - 2 * pad, 1))) > len(paragraphs(m.comment)):
        return across                                   # it wraps: that width was chosen
    page = m.d.doc[m.page_no].rect
    return max(across, min(LINE_WIDTH * (new_size or size), page.y1 - m.rect.y0 if turned else page.x1 - m.rect.x0))


def hug(m, limit):
    """Make the box just as big as its text, its upper left corner staying."""
    size, pad, font = style(m)
    across, down = snug(m.comment, font, size, pad, limit)
    rect = placed(tuple(m.rect), *((down, across) if sideways(m) else (across, down)), 1, 1)
    if any(abs(a - b) > 0.01 for a, b in zip(rect, m.rect)):
        m.resize(rect)


def placed(rect, width, height, hx, hy):
    """A rectangle of the given size; the edges opposite the handle (hx, hy) of `rect` stay."""
    x0 = rect[2] - width if hx == 0 else rect[0]
    y0 = rect[3] - height if hy == 0 else rect[1]
    return x0, y0, x0 + width, y0 + height


def drag(rect, handle, hx, hy, dx, dy, size, pad, font, text, turned=False):
    """(rectangle, font size) for dragging a handle of a text box by (dx, dy), in visual coordinates.

    A corner scales the box and its text together. A side changes the width or height and the text wraps again;
    the box is never smaller than its text."""
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    out_x, out_y = (1 if hx == 1 else -1 if hx == 0 else 0), (1 if hy == 1 else -1 if hy == 0 else 0)
    if handle in CORNERS:
        factor = 1 + (dx * out_x * w + dy * out_y * h) / max(w * w + h * h, 1)
        new = min(LARGEST, max(SMALLEST, round(size * factor)))
        factor = new / size
        size = new
        width, height = max(w - 2 * pad, 1) * factor + 2 * pad, max(h - 2 * pad, 1) * factor + 2 * pad
    else:
        width, height = max(w + dx * out_x, 2 * pad + size), max(h + dy * out_y, 2 * pad + size)
    across, down = (height, width) if turned else (width, height)
    across, least = needed(text, font, size, pad, across)
    down = max(down, least)
    width, height = (down, across) if turned else (across, down)
    return placed(rect, width, height, hx, hy), size


def adopt(m):
    """Let the engine's text layout draw this box from now on."""
    doc, x = m.d.doc, m.xref
    if markup_shapes.read(doc, x) is None:
        turned = doc.xref_get_key(x, "Rotate")[1]
        markup_shapes._write(doc, x, {"t": "box", "rot": int(turned) % 360 if turned.isdigit() else 0})
        m.annot.update()


def fit(m, want=None, handle=(1, 1)):
    """Give the box the rectangle `want` (else its own), made larger where the text needs it."""
    rect = tuple(want or m.rect)
    size, pad, font = style(m)
    turned = sideways(m)
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    across, down = (h, w) if turned else (w, h)
    across, least = needed(m.comment, font, size, pad, across)
    down = max(down, least)
    rect = placed(rect, *((down, across) if turned else (across, down)), *handle)
    if any(abs(a - b) > 0.01 for a, b in zip(rect, m.rect)):
        m.resize(rect)


def attach(box, leader):
    """Run the leader from the side of its box that faces the tip."""
    start, tip = leader.points()[0], leader.points()[-1]
    if math.dist(start, anchor(box, tip)) > 0.01:
        leader.reshape([anchor(box, tip), tip])
