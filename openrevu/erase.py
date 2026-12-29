"""Erase content: take what is inside a rectangle or polygon out of the page content. Qt-free.

Letters (those whose middle is inside) and picture pixels are removed by MuPDF's redaction. Vector lines are cut
here, in the content stream, because MuPDF can only drop whole paths: strokes are split at the edge of the area,
filled shapes are divided into the pieces around it. Markups, links and form fields are not page content.
"""
from __future__ import annotations

import pymupdf as fitz

from . import contentstream as cs, overlay
from ._util import undo_step
from .pdfobject import Name, Ref

MAX_CORNERS, MAX_STRIPS, MAX_RUNS, MAX_PIECES = 200, 600, 20_000, 400_000
_FILL, _STROKE = {"f", "F", "f*", "B", "B*", "b", "b*"}, {"S", "s", "B", "B*", "b", "b*"}
_PAINT = _FILL | _STROKE


# --- geometry ----------------------------------------------------------------------------------------------------------
def _inside(p, poly):
    x, y, found = p[0], p[1], False
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            found = not found
    return found


def _box(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _apart(a, b):
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def _crossing(a, b, c, d):
    """t on a-b where it crosses c-d, else None."""
    rx, ry, sx, sy = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return None
    t = ((c[0] - a[0]) * sy - (c[1] - a[1]) * sx) / den
    u = ((c[0] - a[0]) * ry - (c[1] - a[1]) * rx) / den
    return t if -1e-9 <= u <= 1 + 1e-9 and 0 < t < 1 else None


def _at(seg, t):
    s = 1 - t
    if len(seg) == 2:
        return tuple(s * seg[0][i] + t * seg[1][i] for i in (0, 1))
    return tuple(s ** 3 * seg[0][i] + 3 * s * s * t * seg[1][i] + 3 * s * t * t * seg[2][i] + t ** 3 * seg[3][i]
                 for i in (0, 1))


def _split(seg, t):
    """The two halves of a line or curve at t."""
    rows = [list(seg)]
    while len(rows[-1]) > 1:
        last = rows[-1]
        rows.append([tuple(a[i] + (b[i] - a[i]) * t for i in (0, 1)) for a, b in zip(last, last[1:])])
    return [r[0] for r in rows], [r[-1] for r in reversed(rows)]


def _cuts(seg, area):
    found = []
    for c, d in zip(area, area[1:] + area[:1]):
        if len(seg) == 2:
            t = _crossing(seg[0], seg[1], c, d)
            if t is not None:
                found.append(t)
            continue
        nx, ny = d[1] - c[1], c[0] - d[0]                # which side of the edge's line the curve is on
        side = lambda t: (_at(seg, t)[0] - c[0]) * nx + (_at(seg, t)[1] - c[1]) * ny
        steps = [side(i / 64) for i in range(65)]
        for i in range(64):
            if (steps[i] < 0) == (steps[i + 1] < 0):
                continue
            lo, hi = i / 64, (i + 1) / 64
            for _ in range(40):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if (side(mid) < 0) == (steps[i] < 0) else (lo, mid)
            p, ex, ey = _at(seg, lo), d[0] - c[0], d[1] - c[1]
            u = ((p[0] - c[0]) * ex + (p[1] - c[1]) * ey) / ((ex * ex + ey * ey) or 1)
            if 0 <= u <= 1 and 0 < lo < 1:
                found.append(lo)
    return sorted(set(found))


def _outside_parts(seg, area):
    """(parts of a segment outside the area, whether anything was taken away)."""
    pieces, rest, done = [], seg, 0.0
    for t in _cuts(seg, area):
        if t - done < 1e-9:
            continue
        head, rest = _split(rest, (t - done) / (1 - done))
        pieces.append((done, head))
        done = t
    pieces.append((done, rest))
    kept = [(t, p) for t, p in pieces if not _inside(_at(p, 0.5), area)]
    return kept, len(kept) != len(pieces)


def _length(seg):
    points = [_at(seg, i / 16) for i in range(17)] if len(seg) == 4 else seg
    return sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(points, points[1:]))


def _flat(segments, tolerance):
    """A subpath as polygon corners."""
    out = [segments[0][0]]

    def curve(s, depth):
        chord = (s[3][0] - s[0][0], s[3][1] - s[0][1])
        size = (chord[0] ** 2 + chord[1] ** 2) ** 0.5
        far = max(abs((p[0] - s[0][0]) * chord[1] - (p[1] - s[0][1]) * chord[0]) / size if size > 1e-9 else
                  ((p[0] - s[0][0]) ** 2 + (p[1] - s[0][1]) ** 2) ** 0.5 for p in s[1:3])
        if far <= tolerance or depth >= 10:
            out.append(s[3])
        else:
            for half in _split(s, 0.5):
                curve(half, depth + 1)

    for s in segments:
        if len(s) == 2:
            out.append(s[1])
        else:
            curve(s, 0)
    return out


def _cells(area, bounds):
    """The part of `bounds` outside the area, as convex counter-clockwise polygons."""
    edges = list(zip(area, area[1:] + area[:1]))
    levels = {p[1] for p in area} | {bounds[1], bounds[3]}
    for i, (a, b) in enumerate(edges):
        for c, d in edges[i + 2:]:
            t = _crossing(a, b, c, d)
            if t is not None:
                levels.add(a[1] + t * (b[1] - a[1]))
    levels = sorted(y for y in levels if bounds[1] <= y <= bounds[3])
    for low, high in zip(levels, levels[1:]):
        if high - low < 1e-7:
            continue
        mid = (low + high) / 2
        at = lambda e, y: e[0][0] + (y - e[0][1]) * (e[1][0] - e[0][0]) / (e[1][1] - e[0][1])
        here = sorted((e for e in edges if min(e[0][1], e[1][1]) < mid < max(e[0][1], e[1][1])),
                      key=lambda e: at(e, mid))
        walls = [(bounds[0], bounds[0])] + [(at(e, low), at(e, high)) for e in here] + [(bounds[2], bounds[2])]
        for left, right in zip(walls[::2], walls[1::2]):
            if right[0] - left[0] > 1e-7 or right[1] - left[1] > 1e-7:
                yield [(left[0], low), (right[0], low), (right[1], high), (left[1], high)]


def _clip(subject, cell):
    """Sutherland-Hodgman: the part of a polygon inside a convex counter-clockwise one."""
    for a, b in zip(cell, cell[1:] + cell[:1]):
        ex, ey = b[0] - a[0], b[1] - a[1]
        if ex * ex + ey * ey < 1e-14:
            continue
        side = [ex * (p[1] - a[1]) - ey * (p[0] - a[0]) for p in subject]
        out = []
        for i, p in enumerate(subject):
            q, s, t = subject[i - 1], side[i], side[i - 1]
            if (s >= 0) != (t >= 0):
                out.append(tuple(q[k] + (p[k] - q[k]) * t / (t - s) for k in (0, 1)))
            if s >= 0:
                out.append(p)
        subject = out
        if not subject:
            break
    return subject


def _winding(p, polygons):
    total = 0
    for poly in polygons:
        for a, b in zip(poly, poly[1:] + poly[:1]):
            side = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
            if a[1] <= p[1] < b[1] and side > 0:
                total += 1
            elif b[1] <= p[1] < a[1] and side < 0:
                total -= 1
    return total


# --- paths -------------------------------------------------------------------------------------------------------------
def _subpaths(ops):
    """[(segments, closed)] of path construction operators."""
    out, segments, point, start = [], [], (0.0, 0.0), (0.0, 0.0)

    def end(closed):
        nonlocal segments
        if segments:
            out.append((segments, closed))
        segments = []

    for op in ops:
        a = op.args
        if not all(isinstance(v, float) and abs(v) < 1e7 for v in a):
            raise ValueError("a path in the page content is damaged")
        pairs = [(a[i], a[i + 1]) for i in range(0, len(a) - 1, 2)]
        if op.name == "m" and pairs:
            end(False)
            point = start = pairs[-1]
        elif op.name == "l" and pairs:
            segments.append([point, pairs[-1]])
            point = pairs[-1]
        elif op.name in ("c", "v", "y") and len(pairs) == (3 if op.name == "c" else 2):
            if op.name == "v":
                pairs = [point, *pairs]
            elif op.name == "y":
                pairs = [*pairs, pairs[-1]]
            segments.append([point, *pairs])
            point = pairs[-1]
        elif op.name == "h":
            if point != start:
                segments.append([point, start])
            end(True)
            point = start
        elif op.name == "re" and len(a) == 4:
            end(False)
            x, y, w, h = a
            corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
            out.append(([[p, q] for p, q in zip(corners, corners[1:])], True))
            point = start = (x, y)
    end(False)
    return out


def _emit(segments):
    out = [f"{cs.num(*segments[0][0])} m"]
    for s in segments:
        out.append(f"{cs.num(*s[1])} l" if len(s) == 2 else f"{cs.num(*s[1], *s[2], *s[3])} c")
    return out


def _cut_path(paint, subpaths, area, dash, budget):
    """New operators for one painted path, or None when the area does not touch it."""
    points = [p for segments, _c in subpaths for s in segments for p in s]
    if not points or _apart(_box(points), _box(area)):
        return None
    out, changed = [], False
    fill, stroke = paint in _FILL, paint in _STROKE
    if fill:
        tolerance = max(max(_box(points)[2] - _box(points)[0], _box(points)[3] - _box(points)[1]) / 4000, 1e-4)
        polygons = [_flat(segments, tolerance) for segments, _c in subpaths]
        touched = any(_inside(p, area) for poly in polygons for p in poly) or _winding(area[0], polygons) or any(
            _crossing(a, b, c, d) is not None for poly in polygons for a, b in zip(poly, poly[1:] + poly[:1])
            for c, d in zip(area, area[1:] + area[:1]))
        rule = "f*" if paint in ("f*", "B*", "b*") else "f"
        if touched:
            changed = True
            box = _box(points + area)
            cells = list(_cells(area, (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)))
            pieces = []
            for poly in polygons:
                for cell in cells:
                    part = _clip(poly, cell)
                    budget[0] -= len(part) + 1
                    if budget[0] < 0:
                        raise ValueError("the area crosses too many shapes: erase a smaller one")
                    if len(part) > 2:
                        pieces.append([f"{cs.num(*part[0])} m", *(f"{cs.num(*p)} l" for p in part[1:]), "h"])
            if pieces:
                out += [line for piece in pieces for line in piece] + [rule]
        else:
            for segments, closed in subpaths:
                out += _emit(segments) + (["h"] if closed else [])
            out.append(rule)
    if stroke:
        lines, dashed, cut = [], bool(dash[0]), False
        for segments, closed in subpaths:
            if paint in ("s", "b", "b*") and not closed:
                closed = True
                segments = segments + [[segments[-1][-1], segments[0][0]]]
            chains, chain, travelled, whole = [], None, 0.0, True
            for segment in segments:
                kept, removed = _outside_parts(segment, area)
                budget[0] -= len(kept) + 1
                if budget[0] < 0:
                    raise ValueError("the area crosses too many lines: erase a smaller one")
                whole &= not removed
                for t, part in kept:
                    if chain and chain[1][-1][-1] == part[0]:
                        chain[1].append(part)
                    else:
                        chain = [travelled + (_length(_split(segment, t)[0]) if dashed and t else 0.0), [part]]
                        chains.append(chain)
                if not kept:
                    chain = None
                travelled += _length(segment) if dashed else 0.0
            if not whole:
                cut = True
                if closed and len(chains) > 1 and not dashed and chains[-1][1][-1][-1] == chains[0][1][0][0]:
                    chains[0][1][:0] = chains.pop()[1]                # keep the join at the start corner
            for offset, chain_segments in chains:
                if dashed:
                    lines.append(f"[{cs.num(*dash[0])}] {cs.num(dash[1] + offset)} d")
                lines += _emit(chain_segments) + (["h"] if closed and whole else []) + (["S"] if dashed else [])
        changed |= cut
        if lines:
            out += lines + ([f"[{cs.num(*dash[0])}] {cs.num(dash[1])} d"] if dashed else ["S"])
    return "\n".join(out).encode() if changed else None


class _Cutter:
    def __init__(self, pdf, area):
        self.pdf, self.area = pdf, area            # area in PDF page coordinates
        self.paths, self.shading = 0, False
        self.budget = [MAX_PIECES]

    def stream(self, data, ctm, res, depth):
        """(new data or None, {new form name: reference}, names of the forms that were replaced)."""
        ops = cs.operations(data)
        changes, added, stack, dash, old = {}, {}, [], ([], 0.0), set()
        forms = cs.category(self.pdf, res, "XObject")
        path, between, clip = [], [], None          # some writers set colours between a path and its painting
        for op in ops:
            name, a = op.name, op.args
            if name in cs.PATH:
                path.append(op)
            elif name in ("W", "W*"):
                clip = name
            elif path and name not in _PAINT and name != "n":
                between.append(data[op.start:op.end])
                if name == "d" and len(a) == 2 and isinstance(a[0], list) and isinstance(a[1], float):
                    dash = ([v for v in a[0] if isinstance(v, float)], a[1])
            elif name in _PAINT or name == "n":
                if path and name != "n":
                    inverse = fitz.Matrix(ctm)
                    if not inverse.invert():
                        local = [tuple(fitz.Point(p) * inverse) for p in self.area]
                        new = _cut_path(name, _subpaths(path), local, dash, self.budget)
                        if new is not None:
                            self.paths += 1
                            if clip:                          # paint what is left, then clip to the whole path
                                whole = [data[p.start:p.end] for p in path]
                                new += b"\n" + b" ".join(whole) + f" {clip} n".encode()
                            new = b"\n".join([*between, new])
                            changes[path[0].start, op.end] = new
                path, between, clip = [], [], None
            elif name == "q":
                stack.append((ctm, dash))
            elif name == "Q" and stack:
                ctm, dash = stack.pop()
            elif name == "cm" and len(a) == 6 and all(isinstance(v, float) for v in a):
                ctm = fitz.Matrix(*a) * ctm
            elif name == "d" and len(a) == 2 and isinstance(a[0], list) and isinstance(a[1], float):
                dash = ([v for v in a[0] if isinstance(v, float)], a[1])
            elif name == "sh":
                self.shading = True
            elif name == "Do" and a and isinstance(a[-1], Name) and depth < 12:
                ref = forms.get(str(a[-1]))
                if isinstance(ref, Ref) and self.pdf.xref_get_key(ref.num, "Subtype")[1] == "/Form":
                    new = self.form(ref.num, ctm, res, depth)
                    if new:
                        fresh = f"OREr{new}"
                        added[fresh] = Ref(new)
                        changes[op.start, op.end] = f"/{fresh} Do".encode()
                        old.add(str(a[-1]))
        return (cs.splice(data, changes) if changes else None), added, old

    def form(self, x, ctm, outer, depth):
        """A cut private copy of a form XObject, or None when the area does not change it."""
        pdf = self.pdf
        numbers = lambda key: cs.parse(cs.resolved(pdf, x, key), [])
        matrix, bbox = numbers("Matrix"), numbers("BBox")
        ctm = (fitz.Matrix(*matrix) if len(matrix) == 6 else fitz.Matrix(1, 1)) * ctm
        if len(bbox) == 4:
            corners = [tuple(fitz.Point(bbox[i], bbox[j]) * ctm) for i, j in ((0, 1), (2, 1), (2, 3), (0, 3))]
            if _apart(_box(corners), _box(self.area)):
                return None
        own = cs.resolved(pdf, x, "Resources")
        res = cs.parse(own, {}) if own else outer
        data, added, old = self.stream(pdf.xref_stream(x) or b"", ctm, res, depth + 1)
        if data is None:
            return None
        new = pdf.get_new_xref()
        pdf.update_object(new, pdf.xref_object(x, compressed=True))
        pdf.update_stream(new, data or b" ", new=1)
        if added:
            res = dict(res, XObject={**cs.category(pdf, res, "XObject"), **added})
            pdf.xref_set_key(new, "Resources", cs.source(cs.prune(pdf, res, data, old)))
        return new


# --- letters and pictures ------------------------------------------------------------------------------------------------
def _letters(page, area):
    """Thin boxes through the middles of the letters inside the area (one box per straight run), and their number."""
    flags = fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE
    boxes, count = [], 0
    for block in page.get_text("rawdict", flags=flags, clip=fitz.INFINITE_RECT())["blocks"]:
        for line in block.get("lines", ()):
            run = None
            for char in (c for span in line["spans"] for c in span["chars"]):
                r = fitz.Rect(char["bbox"])
                x, y = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
                if not _inside((x, y), area):
                    run = None
                    continue
                count += not char["c"].isspace()
                if run and abs(run[1] - y) < 0.05:
                    run[2] = x
                else:
                    run = [x, y, x]
                    boxes.append(run)
    return [fitz.Rect(min(a, b) - 0.05, y - 0.05, max(a, b) + 0.05, y + 0.05) for a, y, b in boxes], count


def _strips(area):
    """Rectangles that cover a polygon (in page coordinates)."""
    x0, y0, x1, y1 = _box(area)
    if len(area) == 4 and all(p[0] in (x0, x1) and p[1] in (y0, y1) for p in area):
        return [fitz.Rect(x0, y0, x1, y1)]
    step = max((y1 - y0) / MAX_STRIPS, 0.5)
    out, y = [], y0
    while y < y1:
        low = min(y + step, y1)
        mid = (y + low) / 2
        walls = sorted(a[0] + (mid - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                       for a, b in zip(area, area[1:] + area[:1]) if (a[1] > mid) != (b[1] > mid))
        out += [fitz.Rect(a, y, b, low) for a, b in zip(walls[::2], walls[1::2]) if b - a > 0.05]
        y = low
    return out


def _pictures(page, area):
    """How many pictures the area overlaps."""
    box = _box(area)
    return sum(not _apart(tuple(info["bbox"]), box) for info in page.get_image_info())


def _inherited(pdf, xref, key):
    seen = set()
    while xref not in seen:
        seen.add(xref)
        kind, value = pdf.xref_get_key(xref, key)
        if kind != "null":
            return value
        kind, parent = pdf.xref_get_key(xref, "Parent")
        if kind != "xref":
            break
        xref = cs.refs(parent)[0]
    return "null"


def _scratch(pdf, page_xref):
    """A temporary last page with the same content and none of the annotations, so that redaction touches nothing
    else: not the markups, the links, the fields or redactions that are still pending."""
    pdf.new_page(-1)
    scratch = pdf.page_xref(len(pdf) - 1)
    for key in ("MediaBox", "CropBox", "Rotate", "UserUnit"):
        pdf.xref_set_key(scratch, key, _inherited(pdf, page_xref, key))
    pdf.xref_set_key(scratch, "Resources", cs.page_resources(pdf, page_xref))
    pdf.xref_set_key(scratch, "Contents", f"{cs.new_stream(pdf, cs.read_contents(pdf, page_xref))} 0 R")
    return scratch


def _show_all(d):
    """Take the layers away for the moment, so that hidden content is found and erased too. Returns what brings
    them back. MuPDF reads them when it opens a document, so the document is opened again."""
    pdf = d.doc
    kind, value = pdf.xref_get_key(pdf.pdf_catalog(), "OCProperties")
    if kind == "null":
        return None
    pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties", "null")
    d._reopen(d._snapshot())
    return value


def erase(d, pno, points, *, force=False):
    """Erase inside a polygon (or the rectangle of two corners), given as the page is seen. One undo step.
    Returns {"letters", "pictures", "lines", "notes"}."""
    cs.check_signed(d, force)
    d._check([pno])
    points = [fitz.Point(p) for p in points]
    if len(points) == 2:
        a, b = points
        points = [a, fitz.Point(b.x, a.y), b, fitz.Point(a.x, b.y)]
    if not 3 <= len(points) <= MAX_CORNERS:
        raise ValueError(f"The area needs 3 to {MAX_CORNERS} corners.")
    area = [tuple(round(v, 4) for v in d._tu(pno, p)) for p in points]
    box = _box(area)
    if box[2] - box[0] < 0.5 or box[3] - box[1] < 0.5:
        raise ValueError("The area is too small.")
    with undo_step(d, label="Erase content"):
        layer_state = _show_all(d)
        pdf = d.doc
        cs.operations(cs.read_contents(pdf, pdf.page_xref(pno)))         # refuse a damaged page before anything
        page_xref = pdf.page_xref(pno)
        scratch = _scratch(pdf, page_xref)
        d._invalidate_pages()
        page = pdf[len(pdf) - 1]
        boxes, letters = _letters(page, area)
        if len(boxes) > MAX_RUNS:
            raise ValueError("There is too much text in that area: erase a smaller one.")
        if boxes:
            for r in boxes:
                page.add_redact_annot(r, fill=False, cross_out=False)
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                  text=fitz.PDF_REDACT_TEXT_REMOVE)
        pictures = _pictures(page, area)
        if pictures:
            for r in _strips(area):
                page.add_redact_annot(r, fill=False, cross_out=False)
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                  text=fitz.PDF_REDACT_TEXT_NONE)
        inverse = cs.pdf_matrix(page)
        cutter = _Cutter(pdf, [tuple(fitz.Point(p) * inverse) for p in area])
        res = cs.parse(cs.page_resources(pdf, scratch), {})
        data, added, old = cutter.stream(cs.read_contents(pdf, scratch), fitz.Matrix(1, 1), res, 0)
        if data is not None:
            cs.set_contents(pdf, scratch, [cs.new_stream(pdf, data)])
            if added:
                res = cs.own_resources(pdf, scratch, XObject=added)
                pdf.xref_set_key(scratch, "Resources", cs.source(cs.prune(pdf, res, data, old)))
        if not (letters or pictures or cutter.paths):
            raise ValueError("There is no page content in that area.")
        for key in ("Contents", "Resources"):
            kind, value = pdf.xref_get_key(scratch, key)
            pdf.xref_set_key(page_xref, key, value if kind != "null" else "null")
        page = None
        pdf.delete_page(len(pdf) - 1)
        if layer_state:
            pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties", layer_state)
            overlay.reload(d)
    d._invalidate_pages()
    notes = ["This page has gradient fills, which cannot be cut. Any inside the area are still there."] if cutter.shading else []
    return {"letters": letters, "pictures": pictures, "lines": cutter.paths, "notes": notes}
