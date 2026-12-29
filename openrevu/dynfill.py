"""The engine of Dynamic Fill: regions of a page bounded by its linework, extra boundaries, gap closing, leak
detection, edge offset and Encircle. No widgets. Page coordinates are visual points. Needs numpy and scipy."""
from __future__ import annotations

import math

import pymupdf as fitz

from . import geometry, quantities
from ._util import undo_step
from .core import UNITS, _xget
from .quantity_ui import add_run
from .scale_setup import is_calibrated

MAX_PX = 4000                  # long side of the whole-sheet picture: a 36 x 48 in sheet is 3000 x 4000
FINE_PX, FINE_ZOOM = 3000, 6.0      # the second, sharper look at just the filled part
THRESHOLD = 200
# Results of one fill, in the order they are made.
KINDS = ("Area", "Perimeter", "Polylength", "Volume", "Wall area", "Polygon", "Space")


class Leak(ValueError):
    """The fill runs out of the room. `at` is the opening in page points (or None), `width` its size in points.
    `sure` is False when the result may still be what was meant."""

    def __init__(self, message, at=None, width=0.0, sure=True):
        super().__init__(message)
        self.at, self.width, self.sure = at, width, sure


def _modules():
    try:
        import numpy as np
        from scipy import ndimage
    except ImportError as e:
        raise RuntimeError("region fill needs numpy and scipy: pip install openrevu[fill]") from e
    return np, ndimage


def check_available():
    _modules()


# ---------- scale ----------
def points_per_inch(doc, pno, at=None) -> float:
    """Page points in one real inch at the point."""
    sc = doc.scale_at(pno, [at]) if at else doc.scale_for(pno)
    return UNITS[sc.unit] / sc.unit_per_pt if sc.unit in UNITS else 72.0


def calibrated(doc, pno) -> bool:
    return is_calibrated(doc, pno)


# ---------- pictures ----------
def render(doc, pno, zoom, clip=None):
    """(free, x0, y0): True where the page is blank, and the pixel the array starts at."""
    np, _ = _modules()
    page = doc._page(pno)
    fitz.TOOLS.set_graphics_min_line_width(1.0)       # a hairline wall must not vanish from the picture
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, annots=False, clip=clip)
    finally:
        fitz.TOOLS.set_graphics_min_line_width(0)
    free = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width] > THRESHOLD
    return free, pix.x, pix.y


def burn(free, lines, zoom, x0=0, y0=0):
    """Draw boundaries (lists of page points) into the picture as one-pixel walls."""
    np, _ = _modules()
    h, w = free.shape
    for pts in lines:
        for a, b in zip(pts, pts[1:]):
            n = int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) * zoom * 2) + 2
            x = np.floor(np.linspace(a[0], b[0], n) * zoom).astype(int) - x0
            y = np.floor(np.linspace(a[1], b[1], n) * zoom).astype(int) - y0
            keep = (x >= 0) & (x < w) & (y >= 0) & (y < h)
            free[y[keep], x[keep]] = False


def markup_lines(doc, pno):
    """The outlines of the markups on a page, to use as boundaries."""
    from .takeoff_model import is_space
    hidden = doc.hidden.xrefs(pno) if doc.hidden else ()
    out = []
    for m in doc.markups(page_no=pno):
        if m.xref in hidden or is_space(m) or m.subject == "Label" or _xget(doc.doc, m.xref, "OR_Legend") \
                or _xget(doc.doc, m.xref, "OR_Table"):
            continue
        kind, measure = m.kind, m.measurement()
        if measure and measure[0] in ("count", "angle", "radius", "diameter"):
            continue
        if kind in ("Line", "PolyLine", "Polygon"):
            pts = m.points()
            if len(pts) > 1:
                out.append(pts + pts[:1] if kind == "Polygon" else pts)
        elif kind == "Ink":
            out.extend(m.points())
        elif kind in ("Square", "Circle"):
            r = m._inner()
            pts = geometry.ellipse_points(r, 72) if kind == "Circle" else [tuple(r.tl), tuple(r.tr),
                                                                          tuple(r.br), tuple(r.bl)]
            out.append(pts + pts[:1])
    return out


# ---------- masks ----------
def _dilate(mask, r):
    _, ndimage = _modules()
    return ndimage.maximum_filter(mask.view("uint8"), 2 * r + 1, mode="constant").view(bool)


def _erode(mask, r):
    _, ndimage = _modules()
    return ndimage.minimum_filter(mask.view("uint8"), 2 * r + 1, mode="constant", cval=1).view(bool)


class Sheet:
    """One page as a picture, with the labelled open areas. Kept for the length of a fill session."""

    def __init__(self, doc, pno, walls=()):
        _, ndimage = _modules()
        self.doc, self.pno, self.walls = doc, pno, list(walls)
        rect = doc._page(pno).rect
        self.zoom = min(4.0, MAX_PX / max(rect.width, rect.height))
        self.free = render(doc, pno, self.zoom)[0].copy()
        burn(self.free, self.walls, self.zoom)
        self.labels = ndimage.label(self.free)[0]
        self.boxes = ndimage.find_objects(self.labels)
        self._cores, self._ink = {}, None

    def pixel(self, point):
        h, w = self.free.shape
        x, y = int(point[0] * self.zoom), int(point[1] * self.zoom)
        if not (0 <= x < w and 0 <= y < h) or not self.free[y, x]:
            raise ValueError("click inside an open (white) area, not on a line")
        return x, y

    def _core(self, r):
        """Where a square that does not fit through the gaps can stand."""
        if r not in self._cores:
            while len(self._cores) > 1:                      # they are as large as the picture
                self._cores.pop(next(iter(self._cores)))
            self._cores[r] = _erode(self.free | self._specks(min(2 * r, 24 * self.zoom)), r)
        return self._cores[r]

    def _specks(self, size):
        """Small loose marks, mostly lettering: they do not narrow a room when looking for its openings."""
        np, ndimage = _modules()
        if self._ink is None:
            names = ndimage.label(~self.free, structure=[[1, 1, 1]] * 3)[0]
            longest = [0] + [max(s[0].stop - s[0].start, s[1].stop - s[1].start) for s in ndimage.find_objects(names)]
            self._ink = names, np.array(longest)
        names, longest = self._ink
        return ((longest < size) & (longest > 0))[names]

    def region(self, point, gap=0.0):
        """(mask, x, y, excluded): the open area around the point as a crop starting at pixel (x, y). `gap` closes
        openings up to that many points. `excluded` marks what lies beyond the closed openings, or is None."""
        np, ndimage = _modules()
        x, y = self.pixel(point)
        k = self.labels[y, x]
        sl = self.boxes[k - 1]
        ys, xs = sl[0].start, sl[1].start
        comp = self.labels[sl] == k
        r = math.ceil(gap * self.zoom / 2) if gap > 0 else 0
        if not r:
            return comp, xs, ys, None
        core = self._core(r)[sl] & comp
        names = ndimage.label(core)[0]
        sx, sy = x - xs, y - ys
        mine = names[sy, sx]
        if not mine:                                     # clicked close to a wall: the nearest standing place
            x0, y0 = max(0, sx - r - 1), max(0, sy - r - 1)
            window = names[y0:sy + r + 2, x0:sx + r + 2]
            cy, cx = window.nonzero()
            if not len(cx):
                return comp, xs, ys, None                # narrower than the gap all over: nothing to close
            i = int(np.argmin((cx + x0 - sx) ** 2 + (cy + y0 - sy) ** 2))
            mine = window[cy[i], cx[i]]
        grown = _dilate(names == mine, r) & comp
        rest = ndimage.label(comp & ~grown)[0]
        others = np.unique(rest[core & (names != mine)])     # parts that lead on to another room
        beyond = np.isin(rest, others[others > 0])
        region = comp & ~beyond
        parts = ndimage.label(region)[0]
        seed = parts[sy, sx]
        if not seed:
            raise ValueError("that spot is narrower than the gap size; make Close gaps smaller")
        return parts == seed, xs, ys, beyond

    def box(self, mask, x, y):
        """The page rectangle of the pixels that are set in a crop."""
        ys, xs = mask.any(1).nonzero()[0], mask.any(0).nonzero()[0]
        return fitz.Rect(x + xs[0], y + ys[0], x + xs[-1] + 1, y + ys[-1] + 1) / self.zoom

    def escapes(self, mask, x, y) -> bool:
        """The area reaches the page edge, or spans the sheet like a drawing border."""
        r, page = self.box(mask, x, y), self.doc._page(self.pno).rect
        e = 1.5 / self.zoom
        return (r.x0 <= e or r.y0 <= e or r.x1 >= page.width - e or r.y1 >= page.height - e
                or r.width > .9 * page.width and r.height > .9 * page.height)

    def _mouth(self, mask, x, y, beyond):
        """(centre, width) in page points of the widest closed opening."""
        _, ndimage = _modules()
        parts, n = ndimage.label(_dilate(mask, 1) & beyond, structure=[[1, 1, 1]] * 3)
        if not n:
            return None, 0.0
        best = max(ndimage.find_objects(parts), key=lambda s: max(s[0].stop - s[0].start, s[1].stop - s[1].start))
        h, w = best[0].stop - best[0].start, best[1].stop - best[1].start
        centre = ((x + best[1].start + w / 2) / self.zoom, (y + best[0].start + h / 2) / self.zoom)
        return centre, max(h, w) / self.zoom

    def _probe(self, point, gap):
        try:
            return self.region(point, gap)
        except ValueError:
            return None

    def check_leak(self, point, gap, found):
        """Raise Leak if the area found at `point` runs out of its room. `note` is left as (centre, width) of an
        opening into a smaller part that the area also takes in, else None."""
        self.note = None
        mask, x, y, _ = found
        known = calibrated(self.doc, self.pno)
        per_inch = points_per_inch(self.doc, self.pno, point)
        sizes = [n * per_inch for n in (24, 42, 54, 78, 126, 198)] if known else [18, 30, 45, 60, 90, 140]
        door = 54 * per_inch if known else 60
        if not self.escapes(mask, x, y):
            if gap >= door:
                return
            probe = self._probe(point, door)
            if probe is None or probe[3] is None or probe[0].sum() >= .95 * mask.sum():
                return
            if probe[0].sum() >= .8 * mask.sum():
                at, width = self._mouth(*probe)
                self.note = (at, width) if at else None
                return
            inner, outer = self.box(*probe[:3]), self.box(mask, x, y)
            if max(inner.x0 - outer.x0, inner.y0 - outer.y0, outer.x1 - inner.x1, outer.y1 - inner.y1) <= door:
                return
            at, width = self._mouth(*probe)
            raise Leak("The fill runs out of the room through an opening", at, width, sure=False)
        for size in sizes:
            if size <= gap:
                continue
            probe = self._probe(point, size)
            if probe is not None and probe[3] is not None and not self.escapes(*probe[:3]):
                at, width = self._mouth(*probe)
                raise Leak("The fill leaks out of the room through an opening", at, width)
        raise Leak("That spot is not enclosed: the fill runs to the edge of the page")


def _trace(mask):
    """The outlines of a mask along the pixel edges: (corners, signed area) with the region on the right, so the
    outer outline has a positive area and holes a negative one."""
    np, _ = _modules()
    m = np.pad(mask, 1)
    h, w = m.shape
    wide = w + 1
    out = {}
    # (where the edge is, start corner, step, direction: 0 east, 1 south, 2 west, 3 north)
    for edge, dx, dy, step, d in ((m[1:] & ~m[:-1], 0, 1, 1, 0), (m[:, :-1] & ~m[:, 1:], 1, 0, wide, 1),
                                  (m[:-1] & ~m[1:], 1, 1, -1, 2), (m[:, 1:] & ~m[:, :-1], 1, 1, -wide, 3)):
        ys, xs = edge.nonzero()
        for start in ((ys + dy) * wide + xs + dx).tolist():
            out.setdefault(start, {})[d] = start + step
    loops = []
    while out:
        start = next(iter(out))
        at, d = start, next(iter(out[start]))
        corners, area, last = [], 0, None
        while True:
            ways = out.get(at)
            if not ways:
                break
            # turn right before going straight or left: pixels that only touch at a corner stay apart
            d = next(k for k in ((d + 1) % 4, d, (d + 3) % 4) if k in ways) if last is not None else d
            to = ways.pop(d)
            if not ways:
                del out[at]
            y, x = divmod(at, wide)
            ty, tx = divmod(to, wide)
            area += x * ty - tx * y
            if d != last:
                corners.append((x - 1, y - 1))
            last, at = d, to
            if at == start:
                break
        loops.append((corners, area / 2))
    return loops


def _simplify(ring, tol):
    """Douglas-Peucker for a closed ring, without recursion."""
    np, _ = _modules()
    if len(ring) < 4:
        return list(ring)
    p = np.array(ring, float)
    far = int(((p - p[0]) ** 2).sum(1).argmax())
    p = np.vstack([p, p[:1]])
    keep = {0, far}
    todo = [(0, far), (far, len(ring))]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        a, b = p[i], p[j]
        d = b - a
        rel = p[i + 1:j] - a
        n = math.hypot(*d)
        dist = np.abs(d[1] * rel[:, 0] - d[0] * rel[:, 1]) / n if n else np.hypot(rel[:, 0], rel[:, 1])
        k = int(dist.argmax())
        if dist[k] > tol:
            k += i + 1
            keep.add(k)
            todo += [(i, k), (k, j)]
    return [tuple(map(float, p[k])) for k in sorted(keep) if k < len(ring)]


def _polygons(mask, x, y, zoom, min_hole):
    """(outer, holes) in page points from a crop. min_hole is an area in points²."""
    loops = _trace(mask)
    if not loops:
        raise ValueError("region too small")
    outer = max(loops, key=lambda loop: loop[1])[0]
    conv = lambda ring: [((x + px) / zoom, (y + py) / zoom) for px, py in _simplify(ring, 1.0)]  # noqa: E731
    holes = [conv(ring) for ring, area in loops if area < 0 and -area >= max(4.0, min_hole * zoom ** 2)]
    outer = conv(outer)
    if len(outer) < 3:
        raise ValueError("region too small")
    return outer, [h for h in holes if len(h) >= 3]


def signed_area(ring) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) / 2


def offset_polygon(ring, d):
    """Move every edge of a ring d away from the region on its right, with mitred corners."""
    out = []
    n = len(ring)
    for i in range(n):
        p, c, q = ring[i - 1], ring[i], ring[(i + 1) % n]
        normals = []
        for a, b in ((p, c), (c, q)):
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = math.hypot(dx, dy) or 1.0
            normals.append((dy / length, -dx / length))
        (ax, ay), (bx, by) = normals
        dot = 1 + ax * bx + ay * by
        if dot < .2:                                    # a spike: two corners instead of a far mitre
            out += [(c[0] + ax * d, c[1] + ay * d), (c[0] + bx * d, c[1] + by * d)]
        else:
            out.append((c[0] + (ax + bx) * d / dot, c[1] + (ay + by) * d / dot))
    return out


def _offset(outer, holes, d):
    """The mitred offset, or None where the simple geometry would be wrong."""
    rings = [outer, *holes]
    if sum(map(len, rings)) > 800:
        return None
    moved = [offset_polygon(r, d) for r in rings]
    for before, after in zip(rings, moved):
        if signed_area(before) * signed_area(after) <= 0 or geometry.self_crossing(after):
            return None
    try:
        geometry.check_cutouts(moved[0], moved[1:])
    except ValueError:
        return None
    return moved[0], moved[1:]


def _offset_mask(mask, x, y, zoom, d):
    """The offset made on the picture, for shapes too ragged for the geometry. Returns (mask, x, y)."""
    np, ndimage = _modules()
    n = abs(d) * zoom
    pad = int(n) + 2
    big = np.pad(mask, pad)
    if d > 0:
        big = ndimage.distance_transform_edt(~big) <= n
    else:
        big = ndimage.distance_transform_edt(big) > n
    parts, count = ndimage.label(big)
    if not count:
        raise ValueError("the edge offset leaves nothing of this area")
    if count > 1:
        big = parts == 1 + int(np.bincount(parts.ravel())[1:].argmax())
    return big, x - pad, y - pad


def finish(mask, x, y, zoom, offset=0.0, min_island=0.0):
    """(outer, holes) of a region, with the edge offset (points) applied and small islands dropped."""
    outer, holes = _polygons(mask, x, y, zoom, min_island)
    if offset:
        moved = _offset(outer, holes, offset)
        if moved:
            return moved
        mask, x, y = _offset_mask(mask, x, y, zoom, offset)
        return _polygons(mask, x, y, zoom, min_island)
    return outer, holes


def _sharpen(sheet, mask, x, y, point):
    """Look again at just the filled part, larger, for a truer edge. Returns (mask, x, y, zoom)."""
    np, ndimage = _modules()
    box = sheet.box(mask, x, y)
    zoom = min(FINE_ZOOM, FINE_PX / max(box.width, box.height))
    if zoom < sheet.zoom * 1.3:
        return mask, x, y, sheet.zoom
    pad = 3 / sheet.zoom
    clip = (box + (-pad, -pad, pad, pad)) & sheet.doc._page(sheet.pno).rect
    free, fx, fy = render(sheet.doc, sheet.pno, zoom, clip)
    free = free.copy()
    burn(free, sheet.walls, zoom, fx, fy)
    # it may grow into what was wall in the first look, never past a closed gap
    cells = np.pad(mask, 2)
    wall = ~sheet.free[max(0, y - 2):y + mask.shape[0] + 2, max(0, x - 2):x + mask.shape[1] + 2]
    around = np.zeros_like(cells)
    around[max(0, 2 - y):max(0, 2 - y) + wall.shape[0], max(0, 2 - x):max(0, 2 - x) + wall.shape[1]] = wall
    allowed = cells | (_dilate(cells, 1) & around)
    ix = np.clip(((np.arange(free.shape[1]) + fx + .5) / zoom * sheet.zoom).astype(int) - x + 2, 0, cells.shape[1] - 1)
    iy = np.clip(((np.arange(free.shape[0]) + fy + .5) / zoom * sheet.zoom).astype(int) - y + 2, 0, cells.shape[0] - 1)
    free &= allowed[iy[:, None], ix[None, :]]
    parts, n = ndimage.label(free)
    px, py = int(point[0] * zoom) - fx, int(point[1] * zoom) - fy
    seed = parts[py, px] if 0 <= py < parts.shape[0] and 0 <= px < parts.shape[1] else 0
    if not seed and n:
        seed = 1 + int(np.bincount(parts.ravel())[1:].argmax())
    if not seed:
        return mask, x, y, sheet.zoom
    fine = parts == seed
    ratio = fine.sum() / zoom ** 2 / (mask.sum() / sheet.zoom ** 2)
    if not .85 < ratio < 1.2:
        return mask, x, y, sheet.zoom
    return fine, fx, fy, zoom


def fill(sheet, point, *, gap=0.0, offset=0.0, min_island=0.0, force=False):
    """(outer, holes) in page points of the room around `point`. Sizes are page points. Raises Leak when the area
    runs out of the room, unless `force` accepts an uncertain one."""
    found = sheet.region(point, gap)
    try:
        sheet.check_leak(point, gap, found)
    except Leak as e:
        if e.sure or not force:
            raise
    mask, x, y, zoom = _sharpen(sheet, *found[:3], point)
    return finish(mask, x, y, zoom, offset, min_island)


def encircle(doc, pno, lasso, walls=(), *, gap=0.0, offset=0.0, min_island=0.0):
    """[(outer, holes)] of what the rough outline `lasso` (page points) encloses, shrunk onto it."""
    np, ndimage = _modules()
    if len(lasso) < 3 or geometry.visual_area(lasso) < 16:
        raise ValueError("draw a rough outline around the object")
    page = doc._page(pno).rect
    box = fitz.Rect(min(p[0] for p in lasso), min(p[1] for p in lasso),
                    max(p[0] for p in lasso), max(p[1] for p in lasso)) & page
    if box.is_empty:
        raise ValueError("draw the outline on the page")
    zoom = min(FINE_ZOOM, FINE_PX / max(box.width, box.height))
    free, x0, y0 = render(doc, pno, zoom, box)
    free = free.copy()
    burn(free, walls, zoom, x0, y0)
    inside = _inside(lasso, free.shape, zoom, x0, y0)
    ink = ~free & inside
    r = math.ceil(gap * zoom / 2) if gap > 0 else 0
    if r:
        pad = np.pad(ink, r + 1)
        ink = _erode(_dilate(pad, r), r)[r + 1:-r - 1, r + 1:-r - 1] & inside
    open_ = np.pad(~ink, 1, constant_values=True)
    parts = ndimage.label(open_)[0]
    objects = ndimage.binary_fill_holes(open_ & (parts != parts[0, 0]) | ~open_)[1:-1, 1:-1]
    parts, n = ndimage.label(objects, structure=[[1, 1, 1]] * 3)
    if n:                                            # linework that runs out of the outline is not the object
        cut = np.unique(parts[_dilate(~inside, 2) & objects])
        parts[np.isin(parts, cut[cut > 0])] = 0
    sizes = np.bincount(parts.ravel(), minlength=n + 1)[1:]
    out = []
    if n and sizes.max() >= 16:
        least = max(16, .05 * sizes.max(), min_island * zoom ** 2)
        for i in np.nonzero(sizes >= least)[0] + 1:
            out.append(finish(parts == i, x0, y0, zoom, offset, min_island))
    if not out:
        raise ValueError("nothing closed is inside that outline; draw around the whole object")
    return out


def _inside(poly, shape, zoom, x0, y0):
    np, _ = _modules()
    pts = np.array(poly, float) * zoom - (x0, y0)
    out = np.zeros(shape, bool)
    a, b = pts, np.roll(pts, -1, 0)
    for row in range(shape[0]):
        y = row + .5
        hit = (a[:, 1] > y) != (b[:, 1] > y)
        if not hit.any():
            continue
        xs = np.sort(a[hit, 0] + (y - a[hit, 1]) / (b[hit, 1] - a[hit, 1]) * (b[hit, 0] - a[hit, 0]))
        for i in range(0, len(xs) - 1, 2):
            out[row, max(0, int(xs[i] + .5)):max(0, int(xs[i + 1] + .5))] = True
    return out


def contains(region, point) -> bool:
    outer, holes = region
    return geometry.on_or_inside(point, outer) > 0 and not any(geometry.on_or_inside(point, h) > 0 for h in holes)


def area_of(doc, pno, region):
    """(value, unit) of a region at its own scale."""
    outer, holes = region
    sc = doc.scale_at(pno, outer)
    return sc.area(outer) - sum(sc.area(h) for h in holes), sc.unit


def area_text(doc, items) -> str:
    """The total of [(page, region)] as the document shows areas."""
    totals: dict = {}
    chosen = quantities.document_units(doc).get("area")
    for pno, region in items:
        value, unit = area_of(doc, pno, region)
        if chosen and unit in UNITS:
            value, unit = quantities.convert(value, unit, chosen, 2), chosen
        totals[unit] = totals.get(unit, 0.0) + value
    return " + ".join(quantities.fmt(doc, "area", v, u) for u, v in totals.items())


# ---------- results ----------
def make_results(doc, regions, kinds, *, color=(0, .6, .2), subject="", height_in=None, space_name="", look=None):
    """Make the chosen results from [(page, (outer, holes))] as one undo step. Returns {page: [xrefs]} of the new
    markups. `height_in` is the depth of a volume and the height of a wall, in inches."""
    from . import spaces, tool_look
    kinds = [k for k in KINDS if k in kinds]
    if not regions:
        raise ValueError("fill an area first")
    if not kinds:
        raise ValueError("choose what to make")
    if not height_in and ({"Volume", "Wall area"} & set(kinds)):
        raise ValueError("type the depth or height first")
    made: dict = {}
    with undo_step(doc):
        for pno, (outer, holes) in regions:
            sc = doc.scale_at(pno, outer)
            height = height_in * UNITS[sc.unit] if height_in and sc.unit in UNITS else height_in
            ring = outer + outer[:1]
            new = []
            for kind in kinds:
                if kind == "Area":
                    a = doc.add_area(pno, outer, color, subject=subject or "Fill Area", cutouts=holes)[0]
                elif kind == "Volume":
                    a = doc.add_area(pno, outer, color, subject=subject or "Fill Volume", cutouts=holes,
                                     depth=height)[0]
                elif kind == "Perimeter":
                    a = doc.add_perimeter(pno, outer, color, subject=subject or "Fill Perimeter")[0]
                elif kind in ("Polylength", "Wall area"):
                    tool = "WallArea" if kind == "Wall area" else kind
                    a = add_run(doc, tool, pno, ring, height)
                    a.set_subject(subject or "Fill " + kind.lower())
                    a.set_colors(stroke=color)
                    a = a.annot
                elif kind == "Polygon":
                    a = doc.add_polygon(pno, outer, color, 1.5)
                    if subject:
                        a.set_info(subject=subject)
                        a.update()
                else:
                    continue
                new.append(a.xref)
            if look and new:
                tool_look.apply(doc, pno, new, look)
            if "Space" in kinds:                       # after the look: a room outline keeps its own style
                name, number = spaces.name_from_text(doc, pno, outer)
                new.append(spaces.add_space_polygon(doc, pno, outer, space_name or name or spaces.next_name(doc),
                                                    "" if space_name else number).xref)
            made.setdefault(pno, []).extend(new)
    return made
