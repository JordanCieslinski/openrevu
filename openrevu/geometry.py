"""Visual-page geometry for the canvas. Snap tolerance is supplied in page units."""
from collections import defaultdict
from itertools import combinations
from math import cos, dist, floor, hypot, isfinite, pi, sin, sqrt, tau



def project(pt, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / (dx * dx + dy * dy or 1)
    t = max(0, min(1, t))
    return a[0] + t * dx, a[1] + t * dy


def constrain(origin, pt):
    """Project onto the closest horizontal, vertical or diagonal axis."""
    x, y = pt[0] - origin[0], pt[1] - origin[1]
    if abs(y) <= abs(x) * (sqrt(2) - 1):
        return pt[0], origin[1]
    if abs(x) <= abs(y) * (sqrt(2) - 1):
        return origin[0], pt[1]
    s = 1 if x * y > 0 else -1
    d = (x + s * y) / 2
    return origin[0] + d, origin[1] + s * d


def intersection(ab, cd):
    (x, y), b = ab
    (u, v), d = cd
    dx, dy = b[0] - x, b[1] - y
    du, dv = d[0] - u, d[1] - v
    det = dx * dv - dy * du
    if not det:
        return None
    t = ((u - x) * dv - (v - y) * du) / det
    s = ((u - x) * dy - (v - y) * dx) / det
    if 0 <= t <= 1 and 0 <= s <= 1:
        return x + t * dx, y + t * dy


def visual_area(pts) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))) / 2


def on_or_inside(p, poly, tolerance=.5) -> int:
    """1 if p is inside the polygon, 0 if on its edge (within the tolerance), -1 if outside."""
    x, y = p
    inside = False
    for a, b in zip(poly, poly[1:] + poly[:1]):
        if dist(p, project(p, a, b)) <= tolerance:
            return 0
        if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]):
            inside = not inside
    return 1 if inside else -1


def crosses(a, b, tolerance=.5) -> bool:
    """Do the outlines cross each other (touching and running along an edge do not count)?"""
    def side(p, q, r):
        d = ((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])) / (dist(p, q) or 1)
        return 0 if abs(d) <= tolerance else (1 if d > 0 else -1)

    edges = list(zip(b, b[1:] + b[:1]))
    return any(side(p, q, r) * side(p, q, s) < 0 and side(r, s, p) * side(r, s, q) < 0
               for p, q in zip(a, a[1:] + a[:1]) for r, s in edges)


def self_crossing(pts) -> bool:
    edges = list(zip(pts, pts[1:] + pts[:1]))
    return any(intersection(ab, edges[j]) is not None
               for i, ab in enumerate(edges) for j in range(i + 2, len(edges) - (i == 0)))


def check_cutout(area, hole, others=()):
    """A hole outside its area, or over another hole, would silently give a wrong quantity."""
    def samples(poly):   # corners, edge middles and the centre: the centre catches two identical holes
        mids = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(poly, poly[1:] + poly[:1])]
        return poly + mids + [(sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly))]

    if any(on_or_inside(p, area) < 0 for p in samples(hole)[:-1]) or crosses(hole, area):
        raise ValueError("a cutout reaches outside its area")
    for other in others:
        if (crosses(hole, other) or any(on_or_inside(p, other) > 0 for p in samples(hole))
                or any(on_or_inside(p, hole) > 0 for p in samples(other))):
            raise ValueError("two cutouts overlap; they would be subtracted twice")


def check_cutouts(area, holes):
    for i, hole in enumerate(holes):
        check_cutout(area, hole, holes[:i])


def ellipse_points(rect, n=144):
    """A polygon for the ellipse in rect (x0, y0, x1, y1), made a shade larger so its area is the true area."""
    x0, y0, x1, y1 = rect
    grow = sqrt(tau / n / sin(tau / n))
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 * grow, (y1 - y0) / 2 * grow
    return [(cx + rx * cos(tau * i / n), cy + ry * sin(tau * i / n)) for i in range(n)]


def circle_through(a, b, c):
    """(centre, radius) of the circle through three points. ValueError if they are in a line."""
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    # twice the triangle's area, against its longest side: how far one point is off the line through the others
    longest = max(dist(a, b), dist(b, c), dist(a, c))
    if not longest or abs(d) / 2 / longest < .05:
        raise ValueError("the three points are in a line; click points that follow the curve")
    sq = [p[0] ** 2 + p[1] ** 2 for p in (a, b, c)]
    o = ((sq[0] * (b[1] - c[1]) + sq[1] * (c[1] - a[1]) + sq[2] * (a[1] - b[1])) / d,
         (sq[0] * (c[0] - b[0]) + sq[1] * (a[0] - c[0]) + sq[2] * (b[0] - a[0])) / d)
    r = dist(o, a)
    if r > 1e6:
        raise ValueError("the three points are in a line; click points that follow the curve")
    return o, r


class SnapIndex:
    """Bucket page vectors once, intersect only segments near the cursor."""
    def __init__(self, page):
        self.cells = defaultdict(list)
        self.long = []
        matrix = page.rotation_matrix

        def add(a, b):
            a, b = tuple(a * matrix), tuple(b * matrix)
            if not all(map(isfinite, a + b)):
                return
            xs, ys = self._cells(a, b)
            if (xs.stop - xs.start) * (ys.stop - ys.start) > 128:
                self.long.append((a, b))
                return
            for x in xs:
                for y in ys:
                    self.cells[x, y].append((a, b))

        for path in page.get_drawings():
            first = last = None
            for op, *args in path['items']:
                if op in ('re', 'qu'):
                    q = args[0].quad if op == 're' else args[0]      # a Quad names its corners differently
                    for a, b in ((q.ul, q.ur), (q.ur, q.lr), (q.lr, q.ll), (q.ll, q.ul)):
                        add(a, b)
                    first = last = None
                elif op in ('l', 'c'):
                    if last != args[0]:
                        first = args[0]
                    last = args[-1]
                    if op == 'l':
                        add(args[0], last)
                    else:  # endpoints only, never snap to a Bezier's control polygon
                        add(args[0], args[0])
                        add(last, last)
            if first is not None and path.get('closePath'):
                add(first, last)

    @staticmethod
    def _cells(a, b):
        return tuple(range(floor(min(p, q) / 48), floor(max(p, q) / 48) + 1) for p, q in zip(a, b))

    def nearest(self, pt, radius):
        x, y = pt
        xs, ys = self._cells((x - radius, y - radius), (x + radius, y + radius))
        segments = set(self.long)
        for i in xs:
            for j in ys:
                segments.update(self.cells.get((i, j), ()))
        near = []
        best, kind = pt, None
        for a, b in segments:
            if dist(pt, project(pt, a, b)) > radius:
                continue
            near.append((a, b))
            for p in (a, b):
                if dist(pt, p) <= radius:
                    radius, best, kind = dist(pt, p), p, 'Endpoint'
        # Bound work for dense hatch patterns and scanned drawings traced as paths.
        if len(near) > 96:
            near = sorted(near, key=lambda s: dist(pt, project(pt, *s)))[:96]
        for a, b in combinations(near, 2):
            p = intersection(a, b)
            if p is not None and dist(pt, p) < radius:
                radius, best, kind = dist(pt, p), p, 'Intersection'
        return best, kind


def vertices(m):
    if m.kind not in ('Line', 'PolyLine', 'Polygon') or m.is_cutout:
        return []                                # a cut-out is only deleted and drawn again
    if m.kind == 'Polygon' and (m.measurement() or ('',))[0] == 'count':
        return []                                # the outline of a count symbol is not a shape to edit
    return m.points()


def vertex_action(m, pt, radius):
    """Return the local edit (remove handle or split edge), if allowed."""
    pts = vertices(m)
    measurement = m.measurement()
    if not pts or m.kind == 'Line' or (measurement and measurement[0] == 'angle'):
        return
    from . import markup_shapes            # it imports this module
    if (markup_shapes.read(m.d.doc, m.xref) or {}).get('t') == 'arc':
        return                                   # an arc is exactly three points
    closed = m.kind == 'Polygon'
    i = min(range(len(pts)), key=lambda i: dist(pt, pts[i]))
    if dist(pt, pts[i]) <= radius:
        if len(pts) > (3 if closed else 2):
            return 'Remove vertex', i, None
        return
    edges = zip(pts, pts[1:] + (pts[:1] if closed else []))
    d, i, p = min((dist(pt, project(pt, a, b)), i, project(pt, a, b)) for i, (a, b) in enumerate(edges))
    if d <= radius:
        return 'Insert vertex', i + 1, p


def write_vertices(m, points):
    """Replace geometry in-place within an undo_step, preserving metadata and links."""
    measured = m.measurement()
    kind = measured[0] if measured else None
    closed = m.kind == 'Polygon'
    if not vertices(m) or len(points) < (3 if closed else 2) or (m.kind == 'Line' and len(points) != 2):
        raise ValueError('Invalid number of vertices')
    if not all(isfinite(v) for p in points for v in p):
        raise ValueError('Coordinates must be finite')
    if kind and kind not in ('angle', 'length', 'area', 'perimeter', 'volume', 'radius'):
        raise ValueError('This measurement does not support vertex editing')
    if kind == 'angle' and len(points) != 3:
        raise ValueError('Angles require three points')
    if any(dist(a, b) < 1e-5 for a, b in zip(points, points[1:] + (points[:1] if closed else []))):
        raise ValueError('Adjacent vertices must be distinct')
    if closed and m.d.scale_at(m.page_no, points).area(points) <= 0:
        raise ValueError('Polygon has no area')
    holes = m.cutouts() if kind in ('area', 'volume') else []
    try:
        check_cutouts(vertices(m), [h.points() for h in holes])
        valid = True
    except ValueError:
        valid = False                            # a filled region's holes may already touch its edge
    page = m._page
    crop, height = page.cropbox, page.mediabox.height
    raw = ' '.join(f'{x + crop.x0:.8f} {height - y - crop.y0:.8f}' for x, y in m.d._tus(m.page_no, points))
    m.d.doc.xref_set_key(m.xref, 'L' if m.kind == 'Line' else 'Vertices', f'[{raw}]')
    m.annot.update()
    if kind:
        m._remeasure(kind)
        if kind in ('area', 'volume') and m.measurement()[1] <= 0:
            raise ValueError('Cutouts must be smaller than the area')
    if holes and valid:
        check_cutouts(list(points), [h.points() for h in holes])
