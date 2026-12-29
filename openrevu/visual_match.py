"""Same-size symbol matching on rendered PDF content (no annotations), optionally turned or mirrored."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pymupdf as fitz

from ._util import undo_step
from .core import Markup

_TILE = 1024
_LIMIT = 3000


@dataclass(frozen=True)
class Match:
    page: int
    x: float
    y: float
    score: float
    angle: int = 0           # degrees the found symbol is turned, clockwise
    mirrored: bool = False


def box_size(match, rect):
    """Width and height of the found symbol."""
    return (rect.height, rect.width) if match.angle in (90, 270) else (rect.width, rect.height)


def _spacing(matches, rect):
    """Half sizes within which two finds are the same symbol."""
    if any(m.angle or m.mirrored for m in matches):
        side = min(rect.width, rect.height) / 2
        return side, side
    return rect.width / 2, rect.height / 2


def _variants(template, turns, mirror):
    """[(angle, mirrored, template)], without those that look the same as an earlier one."""
    out = []
    for mirrored in (False, True) if mirror else (False,):
        base = template[:, ::-1] if mirrored else template
        for quarter in range(4 if turns else 1):
            t = np.rot90(base, -quarter)
            if not any(t.shape == u.shape and np.abs(t - u).max() < .2 * np.abs(u).max() for _, _, u in out):
                out.append((90 * quarter, mirrored, t))
    return out


def _gray(display, scale, clip):
    pix = display.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, colorspace=fitz.csGRAY)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).astype(float)


def _sums(image, h, w):
    integral = np.pad(image, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return (integral[h:, w:] - integral[:-h, w:] - integral[h:, :-w] + integral[:-h, :-w])


def _peaks(image, template, threshold, spectrum=None):
    """Zero-mean normalized cross-correlation. Only valid offsets, so no FFT padding needed."""
    h, w = template.shape
    rows, cols = image.shape[0] - h + 1, image.shape[1] - w + 1
    if min(rows, cols) <= 0 or image.max() == image.min():
        return
    product = np.fft.rfft2(image) if spectrum is None else spectrum.copy()
    product *= np.fft.rfft2(template, s=image.shape, axes=(0, 1)).conj()
    scores = np.fft.irfft2(product, s=image.shape, axes=(0, 1))[:rows, :cols]
    variance = _sums(image ** 2, h, w) - _sums(image, h, w) ** 2 / template.size
    scores /= np.sqrt(np.maximum(variance, 1))
    mask = scores >= threshold
    for axis in (0, 1):
        a, b = scores.swapaxes(0, axis), mask.swapaxes(0, axis)
        b[1:] &= a[1:] > a[:-1]
        b[:-1] &= a[:-1] >= a[1:]
    for y, x in zip(*mask.nonzero()):
        yield int(x), int(y), min(1., float(scores[y, x]))


def _distinct(matches, dx, dy, existing=()):
    """Suppress nearby weaker peaks and already counted centers via a spatial grid."""
    grid = {}
    for m in existing:
        key = m.page, int(m.x // dx), int(m.y // dy)
        grid.setdefault(key, []).append(m)
    for m in sorted(matches, key=lambda m: -m.score):
        i, j = int(m.x // dx), int(m.y // dy)
        if any(abs(m.x - other.x) < dx and abs(m.y - other.y) < dy
               for x in range(i - 1, i + 2) for y in range(j - 1, j + 2)
               for other in grid.get((m.page, x, y), ())):
            continue
        grid.setdefault((m.page, i, j), []).append(m)
        yield m


def _check_size(n, limit=_LIMIT):
    if n > limit:
        raise ValueError('Too many candidates. Try fewer pages, lower sensitivity or a more distinctive symbol.')


def find_matches(pdf, source, rect, pages, sensitivity=50, progress=None, turns=False, mirror=False, region=None):
    """Return candidate centers in rotated page points, including the exemplar if in scope. `turns` also finds the
    symbol turned by 90, 180 and 270 degrees, `mirror` also its mirror image; `region` keeps only what is inside."""
    rect = fitz.Rect(rect).normalize() & pdf[source].rect
    if min(rect.width, rect.height) < 4:
        raise ValueError('Draw a larger box around the symbol.')
    scale = min(2., 320 / max(rect.width, rect.height))
    template = _gray(pdf[source].get_displaylist(annots=False), scale, rect)
    if min(template.shape) < 6 or template.std() < 3:
        raise ValueError('Select a distinct symbol with some surrounding background.')
    template -= template.mean()
    template /= np.linalg.norm(template)
    variants = _variants(template, turns, mirror)
    side = max(max(t.shape) for _, _, t in variants)
    short = min(template.shape)
    threshold = .98 - .004 * sensitivity
    area = None if region is None else fitz.Rect(region).normalize()
    found = []
    pages = list(dict.fromkeys(pages))
    for index, page_no in enumerate(pages):
        if progress:
            progress(index, len(pages))
        display = pdf[page_no].get_displaylist(annots=False)
        bounds = (display.rect * fitz.Matrix(scale, scale)).irect
        if area is not None:           # only what a symbol centred in the region can cover
            reach = side / 2 + 1
            bounds &= (area * fitz.Matrix(scale, scale) + (-reach, -reach, reach, reach)).irect
        peaks = []
        # Overlap by one template so symbols straddling tile edges are fully visible.
        for top in range(bounds.y0, bounds.y1 - short + 1, _TILE - side):
            for left in range(bounds.x0, bounds.x1 - short + 1, _TILE - side):
                clip = fitz.Rect(left, top, min(left + _TILE, bounds.x1),
                                 min(top + _TILE, bounds.y1)) / fitz.Matrix(scale, scale)
                image = _gray(display, scale, clip)
                spectrum = np.fft.rfft2(image)
                for angle, mirrored, variant in variants:
                    h, w = variant.shape
                    for x, y, score in _peaks(image, variant, threshold, spectrum):
                        m = Match(page_no, (left + x + w / 2) / scale, (top + y + h / 2) / scale, score,
                                  angle, mirrored)
                        if area is None or area.x0 <= m.x <= area.x1 and area.y0 <= m.y <= area.y1:
                            peaks.append(m)
                            _check_size(len(peaks), 8 * _LIMIT)
        dx, dy = (rect.width / 2, rect.height / 2) if len(variants) == 1 else (min(rect.width, rect.height) / 2,) * 2
        found.extend(_distinct(peaks, dx, dy))
        _check_size(len(found))
    return found


def uncounted(doc, matches, rect):
    existing = []
    # Avoid scanning an entire plan set on the GUI thread for a single-sheet search.
    for page_no in {m.page for m in matches}:
        page = doc.doc[page_no]
        for annot in page.annots(types=[fitz.PDF_ANNOT_CIRCLE, fitz.PDF_ANNOT_POLYGON]):
            markup = Markup(annot, page_no, page, doc)
            measurement = markup.measurement()
            if measurement and measurement[0] == 'count':
                r = markup.rect
                existing.append(Match(page_no, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, 1))
    return list(_distinct(matches, *_spacing(matches, rect), existing))


def add_counts(doc, matches, rect, group, **style):
    pending = uncounted(doc, matches, rect)
    if pending:
        with undo_step(doc):
            for m in pending:
                doc.add_count(m.page, (m.x, m.y), group=group.strip() or 'Count', **style)
    return len(pending)


def worker(sender, snapshot, password, options):
    with sender:
        def report(index, total):
            sender.send(('progress', (index, total)))

        try:
            with fitz.open('pdf', snapshot) as pdf:
                if pdf.needs_pass and not pdf.authenticate(password or ''):
                    raise PermissionError('Cannot unlock search snapshot.')
                sender.send(('result', find_matches(pdf, **options, progress=report)))
        except Exception as exc:
            sender.send(('error', str(exc)))
