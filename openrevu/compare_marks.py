"""Find what changed between two versions of a sheet and mark it on the new one as cloud markups. Qt-free.

The older compare.py (red and blue overlay PDF) is unchanged. Everything here works in the NEW page's visual points."""
from __future__ import annotations

import os
from uuid import uuid4

import pymupdf as fitz

from . import align
from ._util import undo_step
from .compare import diff_text

try:
    import numpy as np
except ImportError:
    np = None

KEY = "OR_Compare"            # on each cloud: "(run:number)", so it is found again after save and undo
# sensitivity: (how light a mark still counts as ink, how far a line may move in points before it counts)
SENSITIVITY = {"high": (235, 0.7), "normal": (200, 1.4), "low": (140, 2.4)}
DEFAULTS = dict(sensitivity="normal", speck=1.5, min_size=3.0, join=12.0, margin=0.0, ignore=(), annots=False,
                align="auto", dpi=110, max_pixels=24_000_000, max_changes=200)
WORDS = {"added": "Added", "removed": "Removed", "changed": "Changed"}


def parse_range(text: str, count: int) -> list[int]:
    from .pages import parse_pages
    return parse_pages(text, count) if text.strip() else list(range(count))


def labels(doc) -> list[str]:
    """What each page is called: its sheet number, else its page label, else ""."""
    out = []
    for i in range(doc.page_count):
        try:
            out.append(doc.sheet_info(i)["number"] or doc.page_label(i) or "")
        except (RuntimeError, ValueError, KeyError, IndexError):
            out.append("")
    return out


def pair_pages(old_pages, new_pages, old_labels, new_labels, by="number"):
    """[(old or None, new or None)] for the chosen pages: in the order of the new ones, then old pages left over."""
    if by == "order":
        n = max(len(old_pages), len(new_pages))
        return [(old_pages[k] if k < len(old_pages) else None, new_pages[k] if k < len(new_pages) else None)
                for k in range(n)]
    free = list(old_pages)
    pairs = []
    for j in new_pages:
        name = new_labels[j].strip().lower()
        i = next((i for i in free if name and old_labels[i].strip().lower() == name), None)
        if i is None and not name and j in free and not old_labels[j].strip():
            i = j
        if i is not None:
            free.remove(i)
        pairs.append((i, j))
    return pairs + [(i, None) for i in free]


# ---- words ----
def _words(page, matrix):
    """[(text without spaces, box)] of the words that can be seen, in visual points taken through `matrix`."""
    hidden = [fitz.Rect(t["bbox"]) for t in page.get_texttrace() if t["type"] == 3]     # the text layer of a scan
    out = []
    for x0, y0, x1, y1, word, *_ in page.get_text("words"):
        middle = fitz.Point((x0 + x1) / 2, (y0 + y1) / 2)
        if not any(middle in r for r in hidden):
            out.append((word, fitz.Rect(x0, y0, x1, y1) * page.rotation_matrix * matrix))
    return out


def _unmatched(words, others, reach=4):
    """The words that do not appear at about the same place among the others."""
    cells = {}
    for text, box in others:
        for c in range(int(box.x0 - reach) // 64, int(box.x1 + reach) // 64 + 1):
            for r in range(int(box.y0 - reach) // 64, int(box.y1 + reach) // 64 + 1):
                cells.setdefault((c, r), []).append((text, box))
    out = []
    for text, box in words:
        wide = box + (-reach, -reach, reach, reach)
        near = {(t, tuple(b)): (t, b) for c in range(int(wide.x0) // 64, int(wide.x1) // 64 + 1)
                for r in range(int(wide.y0) // 64, int(wide.y1) // 64 + 1) for t, b in cells.get((c, r), ())}
        near = [(t, b) for t, b in near.values() if wide.intersects(b)]
        middle = (box.tl + box.br) / 2
        same = any(t == text and abs((b.tl + b.br) / 2 - middle) <= reach for t, b in near)
        # the same words cut up differently by another program are not a change
        line = "".join(t for t, b in sorted(near, key=lambda x: x[1].x0) if abs((b.y0 + b.y1) / 2 - middle.y) <= reach)
        if not same and not (text in line and not any(t == text for t, _ in near)):
            out.append(box)
    return out


def _text_regions(old, new, matrix, regions, s):
    """Changed words that the pixels did not show (a 3 that became an 8), as more regions."""
    a, b = _words(old, matrix), _words(new, fitz.Matrix(1, 1))
    margin = s["margin"]
    keep = fitz.Rect(margin, margin, new.rect.width - margin, new.rect.height - margin)
    ignored = [fitz.Rect(r).normalize() for r in s["ignore"]]
    marked = [fitz.Rect(r) + (-1, -1, 1, 1) for r, _kind in regions]
    gone, came = _unmatched(a, b), _unmatched(b, a)
    for k, box in enumerate(marked):                            # a 3 that became an 8 only adds ink, yet it is a change
        if any(box.intersects(g) and any(g.intersects(c) and box.intersects(c) for c in came) for g in gone):
            regions[k] = (regions[k][0], "changed")
    found = []                                                  # [box, old seen, new seen]
    for boxes, side in ((gone, 1), (came, 2)):
        for box in boxes:
            middle = (box.tl + box.br) / 2
            if middle not in keep or any(middle in r for r in ignored) or any(box.intersects(r) for r in marked):
                continue
            item = [fitz.Rect(box), side == 1, side == 2]
            gap = s["join"] / 2
            for other in [f for f in found if (f[0] + (-gap, -gap, gap, gap)).intersects(item[0])]:
                item = [item[0] | other[0], item[1] or other[1], item[2] or other[2]]
                found.remove(other)
            found.append(item)
    return [(tuple(box), "changed" if was and now else "removed" if was else "added") for box, was, now in found]


# ---- pixels ----
def _dilate(mask, t):
    out = mask.copy()
    for d in range(1, t + 1):
        out[:, d:] |= mask[:, :-d]
        out[:, :-d] |= mask[:, d:]
    tall = out.copy()
    for d in range(1, t + 1):
        tall[d:] |= out[:-d]
        tall[:-d] |= out[d:]
    return tall


def _render(page, matrix, size, annots):
    """The page through `matrix` into a white RGB grid of `size`, and whether ink fell outside the grid."""
    w, h = size
    out = np.full((h, w, 3), 255, np.uint8)
    whole = (page.rect * matrix).irect
    clip = whole & fitz.IRect(0, 0, w, h)
    outside = False
    if not clip.is_empty:
        inverse = ~matrix
        area = fitz.Rect(clip) * inverse
        pix = page.get_pixmap(matrix=matrix, clip=area & page.rect, colorspace=fitz.csRGB, annots=annots)
        src = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
        x0, y0 = max(pix.x, 0), max(pix.y, 0)
        x1, y1 = min(pix.x + pix.width, w), min(pix.y + pix.height, h)
        if x1 > x0 and y1 > y0:
            out[y0:y1, x0:x1] = src[y0 - pix.y:y1 - pix.y, x0 - pix.x:x1 - pix.x]
    if whole.x0 < -2 or whole.y0 < -2 or whole.x1 > w + 2 or whole.y1 > h + 2:
        low = page.get_pixmap(dpi=36, colorspace=fitz.csGRAY, annots=annots)
        ys, xs = (np.frombuffer(low.samples, np.uint8).reshape(low.height, low.width) < 190).nonzero()
        if len(xs):
            m = fitz.Matrix(2, 2) * matrix                 # a pixel at 36 dpi is two points
            px, py = xs * m.a + ys * m.c + m.e, xs * m.b + ys * m.d + m.f
            outside = bool(((px < -4) | (py < -4) | (px > w + 4) | (py > h + 4)).any())
    return out, outside


def components(mask):
    """8-connected groups of set pixels: [(x0, y0, x1, y1, pixels, runs)], where a run is (y, x0, x1)."""
    edges = np.diff(np.pad(mask, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    ys, starts = (edges == 1).nonzero()
    _, ends = (edges == -1).nonzero()
    ys, starts, ends = ys.tolist(), starts.tolist(), ends.tolist()
    parent = list(range(len(ys)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    above, row, at, k = [], [], -2, 0
    for i, y in enumerate(ys):
        if y != at:
            above, row, k = (row if y == at + 1 else []), [], 0
            at = y
        row.append(i)
        while k < len(above) and ends[above[k]] < starts[i]:
            k += 1
        j = k
        while j < len(above) and starts[above[j]] <= ends[i]:
            a, b = root(above[j]), root(i)
            if a != b:
                parent[a] = b
            j += 1
    groups = {}
    for i in range(len(ys)):
        groups.setdefault(root(i), []).append(i)
    return [(min(starts[i] for i in g), ys[g[0]], max(ends[i] for i in g), ys[g[-1]] + 1,
             sum(ends[i] - starts[i] for i in g), [(ys[i], starts[i], ends[i]) for i in g]) for g in groups.values()]


def _group(mask, old, new, join):
    """Boxes of nearby changed pixels: [(x0, y0, x1, y1, old pixels, new pixels)]."""
    cell = max(1, join // 4)
    coarse = np.logical_or.reduceat(np.logical_or.reduceat(mask, np.arange(0, mask.shape[0], cell), axis=0),
                                    np.arange(0, mask.shape[1], cell), axis=1)
    grown = _dilate(coarse, max(0, (join + 2 * cell - 1) // (2 * cell)))
    out = []
    for *_box, _n, runs in components(grown):
        x0 = y0 = 10 ** 9
        x1 = y1 = gone = came = 0
        for cy, a, b in runs:
            v, u = cy * cell, a * cell
            part = mask[v:v + cell, u:b * cell]
            ys, xs = part.nonzero()
            if not len(xs):
                continue
            x0, y0 = min(x0, u + int(xs.min())), min(y0, v + int(ys.min()))
            x1, y1 = max(x1, u + int(xs.max()) + 1), max(y1, v + int(ys.max()) + 1)
            gone += int((old[v:v + cell, u:b * cell] & part).sum())
            came += int((new[v:v + cell, u:b * cell] & part).sum())
        if x1:
            out.append((x0, y0, x1, y1, gone, came))
    return out


def compare_page(old, new, matrix, settings):
    """What differs between two pages. `matrix` takes old visual points to new ones. Returns
    {"regions": [(rect, kind)], "specks", "small", "outside", "joined"}: rectangles are in new visual points."""
    if np is None:
        raise ValueError(align.NEED_NUMPY)
    s = {**DEFAULTS, **settings}
    threshold, moved = SENSITIVITY[s["sensitivity"]]
    w, h = new.rect.width, new.rect.height
    z = min(s["dpi"] / 72, (s["max_pixels"] / (w * h)) ** 0.5)
    size = (max(1, round(w * z)), max(1, round(h * z)))
    tol = max(1, round(moved * z))

    def layers(page, m):
        rgb, outside = _render(page, m, size, s["annots"])
        low = rgb.min(axis=2)
        tint = rgb - low[:, :, None]                    # how much each of red, green and blue stands out
        return low < threshold, _dilate(low < min(250, threshold + 40), tol), tint, outside

    a, near_a, tint_a, outside = layers(old, matrix * fitz.Matrix(z, z))
    b, near_b, tint_b, _ = layers(new, fitz.Matrix(z, z))
    removed, added = a & ~near_b, b & ~near_a
    # the same line in another colour: one that clearly stands out on one sheet and hardly on the other
    recoloured = np.zeros_like(a)
    for c in range(3):
        for one, other in ((tint_a, tint_b), (tint_b, tint_a)):
            clear = one[:, :, c] > 110
            if clear.any():
                recoloured |= clear & ~_dilate(other[:, :, c] > 60, tol)
    recoloured &= a & b
    removed |= recoloured
    added |= recoloured
    del a, b, near_a, near_b, tint_a, tint_b, recoloured
    diff = removed | added

    margin = round(s["margin"] * z)
    if margin:
        keep = np.zeros_like(diff)
        keep[margin:-margin, margin:-margin] = True
        diff &= keep
    for rect in s["ignore"]:
        r = (fitz.Rect(rect).normalize() * fitz.Matrix(z, z)).irect
        diff[max(r.y0, 0):max(r.y1, 0), max(r.x0, 0):max(r.x1, 0)] = False

    dots = []                                  # where the ignored specks were
    limit = (s["speck"] * z) ** 2
    if limit > 1 and diff.any():
        for *_box, n, runs in components(diff):
            if n < limit:
                dots.append((_box[0], _box[1]))
                for y, x0, x1 in runs:
                    diff[y, x0:x1] = False

    join, joined = max(1, round(s["join"] * z)), False
    while True:
        boxes = _group(diff, removed, added, join) if diff.any() else []
        if len(boxes) <= s["max_changes"]:
            break
        join, joined = join * 2, True

    regions, small = [], 0
    for x0, y0, x1, y1, gone, came in boxes:
        if max(x1 - x0, y1 - y0) / z < s["min_size"]:
            small += 1
            continue
        kind = "added" if gone <= .04 * came else "removed" if came <= .04 * gone else "changed"
        regions.append(((x0 / z, y0 / z, x1 / z, y1 / z), kind))
    words = _text_regions(old, new, matrix, regions, s)
    regions += words[:max(0, s["max_changes"] - len(regions))]
    joined = joined or len(words) > s["max_changes"]
    regions.sort(key=lambda r: (round(r[0][1] / 72), r[0][0]))
    # a dot that belongs to a change (the colon of a moved note) is not something that was left out
    reach = s["join"]
    near = [fitz.Rect(r) + (-reach, -reach, reach, reach) for r, _kind in regions]
    specks = sum(not any(fitz.Point(x / z, y / z) in r for r in near) for x, y in dots)
    return {"regions": regions, "specks": specks, "small": small, "outside": outside, "joined": joined}


def compare(old_doc, new_doc, pairs, settings=None, progress=None):
    """Compare pairs of pages of two pymupdf documents. A pair is (old or None, new or None[, old-to-new matrix]).
    Every pair gets an entry, also one that could not be compared.
    Pass copies: clouds of an earlier run are deleted from both documents before they are drawn."""
    s = {**DEFAULTS, **(settings or {})}
    if s["sensitivity"] not in SENSITIVITY or s["align"] not in ("auto", "none"):
        raise ValueError("unknown setting")
    for doc in (old_doc, new_doc):              # results of an earlier run are not part of the drawing
        for page in doc:
            for annot in [a for a in page.annots() or [] if doc.xref_get_key(a.xref, KEY)[0] != "null"]:
                page.delete_annot(annot)
    results = []
    for k, (i, j, *extra) in enumerate(pairs):
        if progress:
            progress(k, len(pairs))
        r = {"old": i, "new": j, "status": "", "regions": [], "note": "", "matrix": None, "specks": 0, "small": 0}
        results.append(r)
        if i is None or j is None:
            r["status"] = "added" if i is None else "removed"
            continue
        try:
            a, b = old_doc[i], new_doc[j]
            matrix = fitz.Matrix(*extra[0]) if extra and extra[0] else None
            if matrix is None:
                matrix = align.auto(a, b) if s["align"] == "auto" else fitz.Matrix(1, 1)
            if matrix is None:
                r["status"], r["note"] = "unaligned", "Could not line the sheets up. Use three points."
                continue
            found = compare_page(a, b, matrix, s)
            r.update(matrix=tuple(matrix), regions=found["regions"], specks=found["specks"], small=found["small"])
            r["status"] = "changed" if found["regions"] else "unchanged"
            notes = []
            added, gone, text = diff_text(a, b, limit=3)
            if (added or gone) and not found["regions"]:
                notes.append("The text differs, but no visible change was marked.")
            elif text:
                notes.append("; ".join(text))
            if found["outside"]:
                notes.append("Part of the old sheet lies outside the new one and was not compared.")
                r["outside"] = True
            if found["joined"]:
                notes.append("Very many differences: nearby ones were joined.")
            r["note"] = " ".join(notes)
        except Exception as exc:          # one bad page must not lose the others
            r["status"], r["note"] = "failed", str(exc) or type(exc).__name__
    if progress:
        progress(len(pairs), len(pairs))
    return results


def summary(results) -> str:
    """One or two plain sentences. "No differences" only when every pair was compared and nothing was left out."""
    count = lambda status: sum(r["status"] == status for r in results)  # noqa: E731
    changes = sum(len(r["regions"]) for r in results)
    parts = []
    if changes:
        parts.append(f"{changes} change(s) on {count('changed')} sheet(s).")
    for status, text in (("added", "sheet(s) only in the new set"), ("removed", "sheet(s) only in the old set"),
                         ("unaligned", "sheet(s) could not be lined up and were not compared"),
                         ("failed", "sheet(s) could not be compared")):
        if count(status):
            parts.append(f"{count(status)} {text}.")
    left_out = []
    if specks := sum(r["specks"] for r in results):
        left_out.append(f"{specks} small speck(s)")
    if small := sum(r["small"] for r in results):
        left_out.append(f"{small} change(s) below the minimum size")
    if any(r.get("outside") for r in results):
        left_out.append("parts of old sheets outside the new page")
    if not parts:
        if not results:
            return "Nothing was compared."
        parts.append("No changes marked." if left_out or any(r["note"] for r in results) else "No differences found.")
    if left_out:
        parts.append(f"Ignored: {', '.join(left_out)}.")
    return " ".join(parts)


# ---- the markups ----
def tagged(doc, page=None):
    """[(page, number within its run, Markup)] of every change cloud in the document, in reading order."""
    out = []
    for m in doc.markups(page_no=page):
        kind, value = doc.doc.xref_get_key(m.xref, KEY)
        if kind == "string":
            out.append((m.page_no, int(value.rsplit(":", 1)[-1] or 0), m))
    return sorted(out, key=lambda t: t[:2])


def apply(doc, results, *, color=(0.85, 0, 0.45), subject="Change", replace=True, old_name=""):
    """Add one cloud per change to `doc` (the new version) as one undo step.
    With `replace`, the clouds of earlier comparisons are removed first from the pages compared this time;
    locked ones are kept.
    Returns {"added": n, "removed": n, "locked": n}."""
    from .core import cloud_points
    compared = {r["new"] for r in results if r["status"] in ("changed", "unchanged")}
    old = [m for p, _n, m in tagged(doc) if p in compared] if replace else []
    locked = []
    for m in old:
        try:
            m.check_unlocked()
        except Exception:
            locked.append(m.xref)
    old = [m for m in old if m.xref not in locked]
    done = {"added": 0, "removed": len(old), "locked": len(locked)}
    if not old and not any(r["regions"] for r in results):
        return done
    run = uuid4().hex[:12]
    xrefs = [(m.page_no, m.xref) for m in old]
    with undo_step(doc):
        for page, xref in xrefs:
            m = next((m for m in doc.markups(page_no=page) if m.xref == xref), None)
            if m is not None:
                doc.delete(m)
        for r in results:
            j = r["new"]
            for rect, kind in r["regions"]:
                done["added"] += 1
                box = fitz.Rect(rect) + (-4, -4, 4, 4)
                page = doc._page(j)
                annot = page.add_polyline_annot(doc._tus(j, cloud_points(box)))
                doc._finish(annot, color, 1.5, subject, content=WORDS[kind] + (f" (compared with {old_name})" if old_name else ""))
                doc.doc.xref_set_key(annot.xref, KEY, f"({run}:{done['added']})")
    return done


# ---- the worker process ----
def worker(sender, old, new, pairs, settings):
    """old and new are (PDF bytes, password or None)."""
    def open_(data, password):
        pdf = fitz.open("pdf", data)
        if (pdf.needs_pass or password) and not pdf.authenticate(password or ""):
            raise PermissionError("Cannot unlock the document.")
        return pdf

    with sender:
        try:
            with open_(*old) as a, open_(*new) as b:
                result = compare(a, b, pairs, settings, lambda i, n: sender.send(("progress", (i, n))))
            sender.send(("result", result))
        except Exception as exc:
            sender.send(("error", str(exc)))


def snapshot(doc):
    """(bytes, password) of a core.Document as it is now, unsaved edits included."""
    return doc._snapshot(), doc._owner_pw or doc._password


def name_of(doc) -> str:
    path = doc.path or getattr(doc, "suggested_path", None)
    return os.path.basename(path) if path else "Untitled"
