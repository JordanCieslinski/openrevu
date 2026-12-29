"""Legend tables drawn on the page. No widgets.

A legend is one Stamp annotation, so it moves, resizes, copies and deletes like any markup. Its choices are JSON in
OR_Table; the appearance is redrawn when what it lists, its size or the page rotation changes."""
from __future__ import annotations

import hashlib
import json

import pymupdf as fitz

from . import count_art, counting, markup_shapes, quantities, stamp_library
from ._util import undo_step
from .core import _xget
from .pages import parse_pages

KEY, BOX_KEY = "OR_Table", "OR_TableBox"
SCOPES = ("page", "pages", "document")
COLUMNS = {"symbol": "Symbol", "subject": "Subject", "count": "Count", "quantity": "Quantity"}
DEFAULTS = {"scope": "page", "pages": "", "subjects": [], "columns": list(COLUMNS), "title": "Legend", "size": 10}
INK, RULE = (.08, .1, .13), (.6, .63, .68)
MAX_ROWS = 200


def is_legend(m) -> bool:
    return m.kind == "Stamp" and bool(_xget(m.d.doc, m.xref, KEY))


def read(m) -> dict:
    try:
        return {**DEFAULTS, **json.loads(_xget(m.d.doc, m.xref, KEY))}
    except (TypeError, ValueError):
        return dict(DEFAULTS)


def check(doc, spec) -> dict:
    spec = {**DEFAULTS, **spec}
    if spec["scope"] not in SCOPES:
        raise ValueError(f"the scope is one of {SCOPES}")
    if spec["scope"] == "pages":
        parse_pages(spec["pages"], doc.page_count)
    spec["columns"] = [c for c in COLUMNS if c in spec["columns"]]
    if not spec["columns"]:
        raise ValueError("choose at least one column")
    if not 5 <= float(spec["size"]) <= 48:
        raise ValueError("the font size is 5 to 48 points")
    return spec


def _listed(markups):
    for m in markup_shapes.without_parts(markups):
        if m.kind in ("Link", "Popup", "Widget") or m.subject == "Label" or m.is_cutout:
            continue
        if any(_xget(m.d.doc, m.xref, k) for k in (KEY, "OR_Legend", "OR_Space")):
            continue
        if not (m.annot.flags > 0 and m.annot.flags & (fitz.PDF_ANNOT_IS_HIDDEN | fitz.PDF_ANNOT_IS_NO_VIEW)):
            yield m


def subjects_in(doc) -> list:
    return sorted({m.subject or m.kind for m in _listed(list(doc.markups()))}, key=str.casefold)


def _symbol(m) -> tuple:
    """(shape, stroke, fill) that stands for a markup."""
    colors = m.annot.colors
    stroke = tuple(colors.get("stroke") or ())
    fill = tuple(colors.get("fill") or ())
    stroke = stroke if len(stroke) == 3 else INK
    fill = fill if len(fill) == 3 else ()
    r = m.measurement()
    if r and r[0] == "count":
        symbol = counting.spec(m)["symbol"]
        if symbol == counting.STAMP:
            try:
                return symbol, count_art.ident_of(m), ()
            except ValueError:
                return "square", stroke, ()
        return symbol, stroke, () if symbol == "number" else stroke
    if m.kind in ("Line", "PolyLine", "Ink"):
        return "line", stroke, ()
    if m.kind == "Circle":
        return "circle", stroke, fill
    if r and r[0] in ("area", "volume"):
        return "square", stroke, fill or tuple(.65 + .35 * c for c in stroke)
    return "square", stroke, fill


def rows(doc, spec, page, markups=None) -> list:
    """[{symbol, subject, count, quantity}] by subject. Quantities in different units are listed side by side,
    never added together."""
    scope = spec["scope"]
    pages = None if scope == "document" else {page} if scope == "page" else \
        set(parse_pages(spec["pages"], doc.page_count))
    wanted = set(spec["subjects"])
    groups: dict = {}
    for m in _listed(list(doc.markups() if markups is None else markups)):
        subject = m.subject or m.kind
        if pages is not None and m.page_no not in pages or wanted and subject not in wanted:
            continue
        group = groups.setdefault(subject, {"symbol": _symbol(m), "count": 0, "sums": {}})
        group["count"] += 1
        shown = quantities.reported(m)
        if shown and shown[0] != "count":
            kind, value, unit = shown
            group["sums"][kind, unit] = group["sums"].get((kind, unit), 0) + value
    return [{"symbol": g["symbol"], "subject": subject, "count": str(g["count"]),
             "quantity": ", ".join(quantities.fmt(doc, k, v, u) for (k, u), v in sorted(g["sums"].items()))}
            for subject, g in sorted(groups.items(), key=lambda item: item[0].casefold())]


def artwork(spec, data, pdf=None) -> fitz.Document:
    """A one-page PDF of the table at its natural size. `pdf` holds the drawings of stamp count symbols."""
    size = float(spec["size"])
    regular, bold = fitz.Font("helv"), fitz.Font("hebo")
    columns, pad, line = spec["columns"], size * .55, size * 1.7
    if len(data) > MAX_ROWS:
        data = data[:MAX_ROWS] + [{"symbol": None, "subject": f"{len(data) - MAX_ROWS} more subjects",
                                   "count": "", "quantity": ""}]
    widths = [max([bold.text_length(COLUMNS[c], size)] +
                  ([size * (3 if any(r["symbol"] and r["symbol"][0] == counting.STAMP for r in data) else 1.3)]
                   if c == "symbol" else [regular.text_length(r[c], size) for r in data])) + 2 * pad
              for c in columns]
    title = spec["title"].strip()
    if title:
        extra = bold.text_length(title, size * 1.2) + 2 * pad - sum(widths)
        if extra > 0:
            widths[columns.index("subject") if "subject" in columns else -1] += extra
    width = sum(widths)
    top = line * 1.2 if title else 0
    height = top + line * (1 + max(1, len(data)))
    art = fitz.open()
    page = art.new_page(width=width, height=height)
    page.draw_rect(page.rect, color=None, fill=(1, 1, 1))
    text = fitz.TextWriter(page.rect, color=INK)

    def write(x, y, s, font=regular, fs=size):
        text.append((x, y + line / 2 + fs * .36), s, font=font, fontsize=fs)

    if title:
        write(pad, (top - line) / 2, title, bold, size * 1.2)
    x = 0
    for c, w in zip(columns, widths):
        write(x + pad, top, COLUMNS[c], bold)
        x += w
    for i, row in enumerate(data):
        y, x = top + line * (i + 1), 0
        for c, w in zip(columns, widths):
            if c == "symbol" and row["symbol"] and row["symbol"][0] == counting.STAMP:
                _draw_art(page, pdf, row["symbol"][1], (x + w / 2, y + line / 2), size * .7)
            elif c == "symbol":
                _draw_symbol(page, row["symbol"], (x + w / 2, y + line / 2), size * .55)
            elif c in ("count", "quantity"):
                write(x + w - pad - regular.text_length(row[c], size), y, row[c])
            else:
                write(x + pad, y, row[c])
            x += w
    if not data:
        write(pad, top + line, "No markups")
    for y in [top + line * i for i in range(int(round((height - top) / line)))]:
        if y:
            page.draw_line((0, y), (width, y), color=RULE, width=.5)
    page.draw_rect(page.rect + (.5, .5, -.5, -.5), color=INK, width=1)
    text.write_text(page)
    return art


def _draw_art(page, pdf, ident, at, h):
    art = None if pdf is None else count_art.of_id(pdf, ident)
    if art is None:
        return
    with art:
        page.show_pdf_page(fitz.Rect(at[0] - h * 2.2, at[1] - h, at[0] + h * 2.2, at[1] + h), art, 0)


def _draw_symbol(page, symbol, at, h):
    if symbol is None:
        return
    shape, stroke, fill = symbol
    x, y = at
    kw = dict(color=stroke, fill=fill or None, width=max(1, h * .25))
    if shape == "line":
        page.draw_line((x - h * 1.2, y), (x + h * 1.2, y), color=stroke, width=max(1.5, h * .4))
    elif shape in ("circle", "number"):
        page.draw_circle((x, y), h, **kw)
    elif shape in counting.SHAPES and shape != "square":
        page.draw_polyline([(x + h * px, y + h * py) for px, py in counting.SHAPES[shape]], closePath=True, **kw)
    else:
        page.draw_rect(fitz.Rect(x - h, y - h, x + h, y + h), **kw)


def _digest(spec, data) -> str:
    return hashlib.md5(json.dumps([spec, data], sort_keys=True).encode()).hexdigest()


def _stored(doc, m):
    """(width, height, natural width, natural height, rotation, digest) as last drawn."""
    try:
        w, h, nw, nh, rotation, digest = _xget(doc.doc, m.xref, BOX_KEY).split()
        return float(w), float(h), float(nw), float(nh), int(rotation), digest
    except (AttributeError, ValueError):
        return None


def _remember(doc, xref, rect, natural, rotation, digest):
    doc.doc.xref_set_key(xref, BOX_KEY, fitz.get_pdf_str(
        f"{rect.width:.2f} {rect.height:.2f} {natural.width:.2f} {natural.height:.2f} {rotation} {digest}"))


def add_legend(doc, pno, point, spec=None):
    """A legend with its top left corner at `point`. One undo step."""
    spec = check(doc, spec or {})
    data = rows(doc, spec, pno)
    art = artwork(spec, data, doc.doc)
    natural = art[0].rect
    page = doc._page(pno)
    seen = page.rect
    scale = min(1, seen.width / natural.width, seen.height / natural.height)
    w, h = natural.width * scale, natural.height * scale
    x = max(0, min(point[0], seen.width - w))
    y = max(0, min(point[1], seen.height - h))
    rect = fitz.Rect(x, y, x + w, y + h)
    with undo_step(doc):
        a = stamp_library._add_annot(doc.doc, page, doc._ru(pno, rect), art, 1)
        a.set_info(subject="Legend", title=doc.author, content=spec["title"])
        a.update()
        xref = a.xref
        doc.doc.xref_set_key(xref, KEY, fitz.get_pdf_str(json.dumps(spec)))
        _remember(doc, xref, rect, natural, page.rotation, _digest(spec, data))
    return next(m for m in doc.markups(page_no=pno) if m.xref == xref)


def change(m, spec):
    """New choices for a legend. One undo step."""
    m.check_unlocked()
    doc = m.d
    spec = check(doc, spec)
    with undo_step(doc):
        doc.doc.xref_set_key(m.xref, KEY, fitz.get_pdf_str(json.dumps(spec)))
        _redraw(doc, m, spec, rows(doc, spec, m.page_no), force=True)


def _redraw(doc, m, spec, data, force=False) -> bool:
    page = doc._page(m.page_no)
    rect, stored, digest = m.rect, _stored(doc, m), _digest(spec, data)
    resized = not stored or abs(rect.width - stored[0]) > .5 or abs(rect.height - stored[1]) > .5
    if not (force or resized or stored[4] != page.rotation or stored[5] != digest):
        return False
    art = artwork(spec, data, doc.doc)
    natural = art[0].rect
    if stored:
        # the size the user gave it, as a scale of the table: by the side they changed
        by_height = resized and abs(rect.width - stored[0]) <= .5
        scale = rect.height / stored[3] if by_height else rect.width / stored[2]
        if stored[4] != page.rotation:
            scale = stored[0] / stored[2]
    else:
        scale = 1
    new = fitz.Rect(rect.x0, rect.y0, rect.x0 + natural.width * scale, rect.y0 + natural.height * scale)
    stamp_library._set_art(doc.doc, page, m.annot, doc._ru(m.page_no, new), art)
    _remember(doc, m.xref, new, natural, page.rotation, digest)
    return True


def render(doc, markups=None) -> set:
    """Bring every legend up to date, without an undo step (as the text legends are). Returns the pages changed.
    Locked legends are left as they are."""
    items = list(doc.markups() if markups is None else markups)
    dirty = set()
    for m in items:
        if not is_legend(m) or markup_shapes.is_locked(m):
            continue
        spec = read(m)
        try:
            data = rows(doc, spec, m.page_no, items)
        except ValueError:
            continue                                  # its pages are gone
        if _redraw(doc, m, spec, data):
            dirty.add(m.page_no)
    return dirty
