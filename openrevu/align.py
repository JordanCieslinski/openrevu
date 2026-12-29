"""Line one drawing up with another, by hand (three points) or automatically. Qt-free.

A result is a fitz.Matrix that takes visual points on the moving page to visual points on the fixed page."""
from __future__ import annotations

import math

import pymupdf as fitz

try:
    import numpy as np
except ImportError:
    np = None

NEED_NUMPY = "This needs NumPy: pip install openrevu[fill]"


def from_points(moving, fixed) -> fitz.Matrix:
    """The affine transform (move, rotate, scale) that takes three points to three others."""
    if len(moving) != 3 or len(fixed) != 3:
        raise ValueError("Click three points on each sheet.")
    for pts, name in ((moving, "first"), (fixed, "second")):
        (ax, ay), (bx, by), (cx, cy) = pts
        longest = max(math.dist(pts[0], pts[1]), math.dist(pts[1], pts[2]), math.dist(pts[0], pts[2]))
        area2 = abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax))
        if not longest or area2 / longest < 0.03 * longest:          # height of the triangle against its longest side
            raise ValueError(f"The three points on the {name} sheet are on one line. Pick a third point away from it.")
    (x1, y1), (x2, y2), (x3, y3) = moving
    det = x1 * (y2 - y3) - y1 * (x2 - x3) + (x2 * y3 - x3 * y2)

    def solve(v1, v2, v3):
        return ((v1 * (y2 - y3) - y1 * (v2 - v3) + (v2 * y3 - v3 * y2)) / det,
                (x1 * (v2 - v3) - v1 * (x2 - x3) + (x2 * v3 - x3 * v2)) / det,
                (x1 * (y2 * v3 - y3 * v2) - y1 * (x2 * v3 - x3 * v2) + v1 * (x2 * y3 - x3 * y2)) / det)

    a, c, e = solve(*(p[0] for p in fixed))
    b, d, f = solve(*(p[1] for p in fixed))
    if a * d - b * c <= 0:
        raise ValueError("The points do not match: click the same three places in the same order on both sheets.")
    return fitz.Matrix(a, b, c, d, e, f)


# ---- automatic ----
def _ink(page, scale):
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, annots=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width) < 190


def _points(mask, limit):
    y, x = mask.nonzero()
    step = max(1, len(x) // limit)
    return np.column_stack((x[::step], y[::step])).astype(np.float64) + 0.5


def _skew(pts):
    """The angle (degrees) at which the drawing's lines are most nearly level."""
    def sharp(deg):
        t = math.radians(deg)
        v = pts[:, 1] * math.cos(t) - pts[:, 0] * math.sin(t)
        h = np.bincount((v - v.min()).astype(np.int64))
        return float((h.astype(np.float64) ** 2).sum())
    best = max(np.arange(-6, 6.01, 0.25), key=sharp)
    return float(max(np.arange(best - 0.25, best + 0.26, 0.05), key=sharp))


def _blur(mask, r):
    """Box blur, twice: a smooth field to slide points over."""
    out = mask.astype(np.float32)
    for _ in range(2):
        for axis in (0, 1):
            pad = [(r + 1, r) if a == axis else (0, 0) for a in (0, 1)]
            c = np.cumsum(np.pad(out, pad), axis=axis, dtype=np.float32)
            n = out.shape[axis]
            hi, lo = [slice(None)] * 2, [slice(None)] * 2
            hi[axis], lo[axis] = slice(2 * r + 1, 2 * r + 1 + n), slice(0, n)
            out = (c[tuple(hi)] - c[tuple(lo)]) / (2 * r + 1)
    return out


def _sample(field, x, y):
    h, w = field.shape
    x, y = x - 0.5, y - 0.5
    ok = (x >= 0) & (x < w - 1) & (y >= 0) & (y < h - 1)
    x, y = x[ok], y[ok]
    i, j = x.astype(np.int64), y.astype(np.int64)
    fx, fy = (x - i).astype(np.float32), (y - j).astype(np.float32)
    return (field[j, i] * (1 - fx) * (1 - fy) + field[j, i + 1] * fx * (1 - fy)
            + field[j + 1, i] * (1 - fx) * fy + field[j + 1, i + 1] * fx * fy)


def _apply(p, pts, centre):
    """p = (angle, scale x, scale y, shift x, shift y) about `centre`."""
    angle, sx, sy, tx, ty = p
    c, s = math.cos(angle), math.sin(angle)
    x, y = (pts[:, 0] - centre[0]) * sx, (pts[:, 1] - centre[1]) * sy
    return x * c - y * s + centre[0] + tx, x * s + y * c + centre[1] + ty


def _shifts(fixed, pts, centre, starts, cells):
    """For each (angle, scale x, scale y): how well the best whole-sheet shift puts the points on the fixed ink, by FFT
    correlation on a grid of about `cells`, and that shift. Best first: [(score, [angle, sx, sy, tx, ty])]."""
    cell = max(1, max(fixed.shape) // cells)
    moved = [_apply((*s, 0.0, 0.0), pts, centre) for s in starts]
    h = int(max([fixed.shape[0]] + [np.ptp(y) + 1 for _x, y in moved])) // cell + 2
    w = int(max([fixed.shape[1]] + [np.ptp(x) + 1 for x, _y in moved])) // cell + 2
    n, m = 1 << (2 * h - 1).bit_length(), 1 << (2 * w - 1).bit_length()

    def grid(x, y):
        g = np.zeros((n, m), np.float32)
        g[(y // cell).astype(np.int64), (x // cell).astype(np.int64)] = 1
        return g

    fy, fx = fixed.nonzero()
    there = np.fft.rfft2(grid(fx, fy))
    out = []
    for s, (x, y) in zip(starts, moved):
        x0, y0 = x.min(), y.min()
        g = grid(x - x0, y - y0)
        corr = np.fft.irfft2(there * np.fft.rfft2(g).conj(), (n, m))
        j, i = np.unravel_index(int(np.argmax(corr)), corr.shape)
        out.append((float(corr[j, i]) / math.sqrt(float(g.sum())),
                    [*s, (i - m if i > m // 2 else i) * cell - x0, (j - n if j > n // 2 else j) * cell - y0]))
    return sorted(out, key=lambda t: -t[0])


def _edges(pts, angle, centre):
    """The box of the ink once it is turned by `angle`."""
    x, y = _apply((angle, 1.0, 1.0, 0.0, 0.0), pts, centre)
    return x.min(), y.min(), x.max(), y.max()


def _climb(field, pts, centre, p, steps):
    """Pattern search: move one parameter at a time while the overlap improves, then halve the steps."""
    def score(q):
        return float(_sample(field, *_apply(q, pts, centre)).sum())
    best = score(p)
    steps = list(steps)
    for _ in range(6):
        for _ in range(40):
            moved = False
            for k, step in enumerate(steps):
                for sign in (1, -1):
                    q = list(p)
                    q[k] += sign * step
                    if k in (1, 2) and not 0.8 < q[k] / max(p[k], 1e-9) < 1.25:
                        continue
                    value = score(q)
                    if value > best * (1 + 1e-6):
                        p, best, moved = q, value, True
                        break
            if not moved:
                break
        steps = [s / 2 for s in steps]
    return p


def _overlap(near_fixed, x, y):
    h, w = near_fixed.shape
    ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    hit = np.zeros(len(x), bool)
    hit[ok] = near_fixed[y[ok].astype(np.int64), x[ok].astype(np.int64)]
    return hit


def _near(mask, r=2):
    out = mask.copy()
    for d in range(1, r + 1):
        out[:, d:] |= mask[:, :-d]
        out[:, :-d] |= mask[:, d:]
    tall = out.copy()
    for d in range(1, r + 1):
        tall[d:] |= out[:-d]
        tall[:-d] |= out[d:]
    return tall


def auto(moving, fixed, long_side=3500):
    """Matrix that lines `moving` up with `fixed` (both pymupdf pages), or None when that cannot be done reliably."""
    if np is None:
        raise ValueError(NEED_NUMPY)
    scale = min(long_side / max(fixed.rect.width, fixed.rect.height), 3.0)
    other = min(scale, 1.5 * long_side / max(moving.rect.width, moving.rect.height))
    a, b = _ink(fixed, scale), _ink(moving, other)
    if a.sum() < 40 or b.sum() < 40:
        return fitz.Matrix(1, 1)                       # nothing to line up with
    pa, pb = _points(a, 30000), _points(b, 30000)
    pb = pb * (scale / other)
    centre = (moving.rect.width * scale / 2, moving.rect.height * scale / 2)
    near_a = _near(a)

    def agreement(p):
        """Share of the ink of each sheet that lies on ink of the other, and where those points are."""
        x, y = _apply(p, pb, centre)
        hit = _overlap(near_a, x, y)
        there = np.zeros(a.shape, bool)
        ok = (x >= 0) & (x < a.shape[1] - 1) & (y >= 0) & (y < a.shape[0] - 1)
        there[y[ok].astype(np.int64), x[ok].astype(np.int64)] = True
        back = _overlap(_near(there, 3), pa[:, 0], pa[:, 1])
        return float(hit.mean()), float(back.mean()), x[hit], y[hit]

    start = [0.0, 1.0, 1.0, 0.0, 0.0]
    if a.shape == b.shape and int((a & b).sum()) >= .995 * max(int(a.sum()), int(b.sum())):
        return fitz.Matrix(1, 1)                       # the same ink on the same pixels
    plain = agreement(start)

    ratio = math.sqrt(fixed.rect.width * fixed.rect.height / (moving.rect.width * moving.rect.height))
    turn = math.radians(_skew(pa) - _skew(pb))
    field = _blur(a, 4)
    sample = pb[::max(1, len(pb) // 8000)]
    def fit(q):
        return float(_sample(field, *_apply(q, sample, centre)).sum())

    turns = {0.0, turn} if abs(turn) > .002 else {0.0}
    # the same size, the size of the page, a print that was fitted to the paper, and the size of the drawing's outline
    sizes = {1.0, ratio} | {base * (1 + k / 100) for base in {1.0, round(ratio, 3)} for k in range(-10, 11, 2)}
    starts = [(angle, k, k) for angle in turns for k in sorted(sizes)]
    outlines = []
    ax0, ay0, ax1, ay1 = _edges(pa, 0.0, centre)
    for angle in turns:
        x0, y0, x1, y1 = _edges(pb, angle, centre)
        if min(x1 - x0, y1 - y0, ax1 - ax0, ay1 - ay0) < 20:
            continue
        kx, ky = (ax1 - ax0) / (x1 - x0), (ay1 - ay0) / (y1 - y0)
        if .2 < kx < 5 and abs(kx / ky - 1) < .02:
            k = math.sqrt(kx * ky)
            bx, by = _apply((angle, k, k, 0.0, 0.0), pb, centre)
            outlines.append([angle, k, k, (ax0 + ax1 - bx.min() - bx.max()) / 2, (ay0 + ay1 - by.min() - by.max()) / 2])
            starts.append((angle, k, k))
    rough = [s[:3] for _score, s in _shifts(a, pb, centre, starts, 250)[:5]]
    candidates = [start, *outlines, *(p for _score, p in _shifts(a, pb, centre, rough, 500))]
    candidates = sorted(candidates, key=fit, reverse=True)[:4]
    fine = _blur(a, 1)
    final = pb[::max(1, len(pb) // 15000)]
    # Judge by the ink of both sheets: the points of a sheet drawn far too small lie on almost anything.
    tried = [_climb(field, sample, centre, p, (.008, .006, .006, 6, 6)) for p in candidates]
    p = max(tried, key=lambda q: sum(agreement(q)[:2]))
    p = _climb(fine, final, centre, p, (.0015, .0015, .0015, 1.5, 1.5))

    there, back, x, y = agreement(p)
    best = max(there, back)
    spread = len(x) > 30 and np.ptp(x) > .25 * np.ptp(pa[:, 0]) and np.ptp(y) > .25 * np.ptp(pa[:, 1])
    # Already in place, unless moving clearly helps: a shift of a couple of points is small on a large sheet, so it
    # is judged on the sharp field, not on whether ink is merely near other ink.
    corners = np.array([(0, 0), (2 * centre[0], 0), (0, 2 * centre[1]), (2 * centre[0], 2 * centre[1])], np.float64)
    x1, y1 = _apply(p, corners, centre)
    tiny = float(np.hypot(x1 - corners[:, 0], y1 - corners[:, 1]).max()) < .5 * scale
    gain = float(_sample(fine, *_apply(p, final, centre)).sum())
    if max(plain[:2]) >= .6 and (tiny or float(_sample(fine, *_apply(start, final, centre)).sum()) >= .97 * gain):
        return fitz.Matrix(1, 1)
    if not (spread and best >= .65 and min(there, back) >= .4):
        return None
    angle, sx, sy, tx, ty = p
    c, s = math.cos(angle), math.sin(angle)
    cx, cy = centre
    linear = fitz.Matrix(sx * c, sx * s, -sy * s, sy * c, 0, 0)
    shift = fitz.Point(cx + tx, cy + ty) - fitz.Point(cx, cy) * linear
    m = fitz.Matrix(linear.a, linear.b, linear.c, linear.d, shift.x / scale, shift.y / scale)
    return m
