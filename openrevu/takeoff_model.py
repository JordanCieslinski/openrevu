"""PDF-backed takeoff definitions and live projections. No Qt or stored calculated values."""
from __future__ import annotations

import ast
import base64
import csv
from dataclasses import dataclass
from math import dist
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP
from functools import lru_cache
import json
import math
import operator
import re

import pymupdf as fitz

from . import geometry, quantities
from ._util import mutates
from .core import BASE_COLUMNS, _xget, polygon_area


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.USub: operator.neg, ast.UAdd: operator.pos}
_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
            ast.Gt: operator.gt, ast.GtE: operator.ge}


def _round(rounding):
    def fn(value, places=0):
        if places != int(places) or not -12 <= places <= 12:
            raise ValueError('Round to between -12 and 12 places')
        # decimal text first: 2.675 rounds to 2.68, as in a spreadsheet
        step = Decimal(1).scaleb(-int(places))
        return float(Decimal(repr(value)).quantize(step, rounding=rounding))
    return fn


# name: (function, fewest arguments, most arguments)
_FUNCTIONS = {'round': (_round(ROUND_HALF_UP), 1, 2), 'roundup': (_round(ROUND_UP), 1, 2),
              'rounddown': (_round(ROUND_DOWN), 1, 2), 'min': (min, 1, 32), 'max': (max, 1, 32),
              'abs': (abs, 1, 1), 'if': (None, 3, 3)}


def _number(value):
    x = float(value)
    if not math.isfinite(x):
        raise ValueError('Expected a finite number')
    return x


@lru_cache(maxsize=256)
def _parse(expr):
    """Return a small arithmetic tree and its column references; never eval PDF data."""
    if not isinstance(expr, str) or not 0 < len(expr) <= 256 or '#' in expr:
        raise ValueError('Enter a formula of 1–256 characters')
    # Bracketed column names may include spaces. Resolve them before parsing.
    refs = {}

    def reference(m):
        name = f'__ref{len(refs)}'
        refs[name] = m[1]
        return name

    text = re.sub(r'\[([^\[\]]+)\]', reference, expr)
    # spreadsheet spelling: = and <> compare, and if( is a function although Python reserves the word
    text = re.sub(r'(?<![<>=!])=(?!=)', '==', text.replace('<>', '!='))
    text = re.sub(r'\bif\s*\(', '__if(', text, flags=re.IGNORECASE)
    try:
        tree = ast.parse(text, mode='eval').body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ValueError('Invalid formula syntax') from None
    names, calls = set(), set()
    for node in ast.walk(tree):         # parents come before their children
        if isinstance(node, ast.Call):
            fname = node.func.id.lower().replace('__if', 'if') if isinstance(node.func, ast.Name) else ''
            spec = _FUNCTIONS.get(fname)
            if not spec or node.keywords or not spec[1] <= len(node.args) <= spec[2] \
                    or any(isinstance(a, ast.Starred) for a in node.args):
                raise ValueError('Functions are round, roundup, rounddown, min, max, if and abs; '
                                 'check the number of values given')
            node.func.id = fname
            calls.add(id(node.func))
        elif isinstance(node, ast.Name):
            if id(node) not in calls:
                node.id = refs.get(node.id, node.id)
                names.add(node.id)
        elif isinstance(node, ast.Constant) and type(node.value) in (float, int):
            _number(node.value)
        elif isinstance(node, ast.Compare):
            if len(node.ops) != 1 or type(node.ops[0]) not in _COMPARE:
                raise ValueError('Compare two values at a time with = <> < <= > >=')
        elif type(node) not in (*_OPS, *_COMPARE, ast.Load, ast.BinOp, ast.UnaryOp):
            raise ValueError('Use numbers, column names, functions, comparisons and + − * / only')
    return tree, names


def _calculate(node, lookup):
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return lookup(node.id)
    if isinstance(node, ast.Compare):
        left, right = _calculate(node.left, lookup), _calculate(node.comparators[0], lookup)
        return float(_COMPARE[type(node.ops[0])](left, right))
    if isinstance(node, ast.Call):
        if node.func.id == 'if':        # only the branch that is taken is evaluated
            return _calculate(node.args[1 if _calculate(node.args[0], lookup) else 2], lookup)
        return _number(_FUNCTIONS[node.func.id][0](*[_calculate(a, lookup) for a in node.args]))
    fn = _OPS[type(node.op)]
    if isinstance(node, ast.UnaryOp):
        return fn(_calculate(node.operand, lookup))
    return _number(fn(_calculate(node.left, lookup), _calculate(node.right, lookup)))


def set_formula(doc, name, expr):
    name, expr = name.strip(), expr.strip()
    if not name or name in BASE_COLUMNS or any(c in name for c in '[];#') or ';' in expr:
        raise ValueError('Choose a unique column name. Avoid [ ] # and semicolons in names.')
    columns = {c['name']: c for c in doc.columns}
    if name in columns and columns[name]['type'] != 'formula':
        raise ValueError('That column already exists')
    columns[name] = dict(name=name, type='formula', formula=expr, choices=[])
    done = {'Value'}

    def check(key, stack):
        if key in done:
            return
        if key in stack or len(stack) >= 32:
            raise ValueError('Circular or excessively deep formula')
        col = columns.get(key)
        if not col or not (col['type'] in ('formula', 'number', 'check') or col.get('values')):
            raise ValueError(f'{key}: use Value, a number or checkmark column, or choices with numbers')
        if col['type'] == 'formula':
            for ref in _parse(col['formula'])[1]:
                check(ref, stack | {key})
        done.add(key)

    check(name, set())
    doc.checkpoint()
    doc.columns = list(columns.values())


def values(markup, custom=None):
    """Markups List hook. Pass raw custom values if calling inside Markup.custom()."""
    data = dict(markup.custom() if custom is None else custom)
    columns = {c['name']: c for c in markup.d.columns}
    for name, col in columns.items():
        if 'default' in col:
            data.setdefault(name, col['default'])
    formulas = {n: c.get('formula', '') for n, c in columns.items() if c['type'] == 'formula'}
    if not formulas:
        return data
    measurement = quantities.reported(markup)
    pending = set()
    cache = {}

    def lookup(key):
        if key == 'Value':
            return _number(measurement[1] if measurement else None)
        if key not in formulas:
            col = columns.get(key, {})
            if col.get('type') == 'check':
                return float(data.get(key) == 'Yes')
            if col.get('type') == 'choice':
                return _number(col.get('values', {})[data[key]])
            return _number(data[key])
        if key in pending or len(pending) >= 32:
            raise ValueError('Circular formula')
        if key not in cache:
            pending.add(key)
            try:
                cache[key] = _calculate(_parse(formulas[key])[0], lookup)
            except (ArithmeticError, ValueError, KeyError, TypeError, RecursionError):
                cache[key] = '#ERR'
            finally:
                pending.remove(key)
        return _number(cache[key])

    for key in formulas:
        try:
            lookup(key)
        except ValueError:
            pass
    return {**data, **cache}


@mutates
def add_space(doc, page, rect, name):
    name = name.strip()
    r = fitz.Rect(rect).normalize()
    if not name or min(r.width, r.height) < 3:
        raise ValueError('Draw a rectangle and enter a space name')
    a = doc.add_rect(page, r, (0, .52, .52), 1)
    a.set_info(subject='Space', content=name)
    a.set_border(width=1, dashes=[5, 3])
    a.update()
    doc.doc.xref_set_key(a.xref, 'OR_Space', 'true')
    return a


def is_space(m):
    return m.kind in ('Square', 'Polygon') and _xget(m.d.doc, m.xref, 'OR_Space') == 'true'


def space_outline(m):
    """The corners of a space in visual coordinates."""
    if m.kind == 'Polygon':
        return m.points()
    # A Square annotation's bounds include the stroke outside the drawn box.
    r = m._inner()
    return [tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl)]


def interior_point(shape):
    """The centre of a markup (or outline), or a point inside it when the centre of an L or ring shape is not."""
    if isinstance(shape, list):
        pts = shape
        r = fitz.Rect(min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
    else:
        r = shape.rect
        pts = shape.points() if shape.kind in ('Polygon', 'PolyLine') else []
        if pts and shape.kind == 'PolyLine' and dist(pts[0], pts[-1]) > 1:
            pts = []                                # an open run goes by the centre of its bounds
    centre = ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    if len(pts) < 3 or geometry.on_or_inside(centre, pts) >= 0:
        return centre
    y = centre[1] + .013                       # not through a corner
    xs = sorted(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
                for a, b in zip(pts, pts[1:] + pts[:1]) if (a[1] > y) != (b[1] > y))
    if len(xs) < 2:
        return centre
    a, b = max(zip(xs[::2], xs[1::2]), key=lambda s: s[1] - s[0])
    return (a + b) / 2, y


def spaces(doc, markups=None):
    """Page index for a single refresh: {page: [(outline, title, area, xref)]}, smallest first, so that the smallest
    of nested spaces takes precedence."""
    index = {}
    for m in doc.markups() if markups is None else markups:
        if is_space(m):
            outline = space_outline(m)
            title = f"{_xget(m.d.doc, m.xref, 'OR_Number') or ''} {m.comment}".strip()
            index.setdefault(m.page_no, []).append((outline, title, polygon_area(outline), m.xref))
    for entries in index.values():
        entries.sort(key=lambda item: item[2])
    return index


def space_for(m, index=None):
    """The smallest space that contains the markup (for a space, the one around it)."""
    if index is None:
        index = spaces(m.d)
    entries = index.get(m.page_no)
    if not entries:
        return ''
    at = interior_point(m)
    own = next((area for _, _, area, xref in entries if xref == m.xref), 0)
    return next((name for outline, name, area, xref in entries
                 if xref != m.xref and area > own and geometry.on_or_inside(at, outline) >= 0), '')


@dataclass(frozen=True)
class Assembly:
    name: str
    subject: str
    kind: str
    unit: str
    material: float
    labor: float
    waste_pct: float = 0

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError('Enter an assembly name')
        if not all(isinstance(s, str) for s in (self.subject, self.kind, self.unit)):
            raise ValueError('Invalid assembly target')
        for rate in (self.material, self.labor):
            if type(rate) not in (int, float) or _number(rate) < 0:
                raise ValueError('Use nonnegative rates')
        if type(self.waste_pct) not in (float, int) or _number(self.waste_pct) < 0:
            raise ValueError('Use a nonnegative waste percentage')

    @property
    def adjusted_material(self):
        """Material rate including waste. Labor always uses measured quantity."""
        return Decimal(str(self.material)) * (1 + Decimal(str(self.waste_pct)) / 100)

    @property
    def target(self):
        return self.subject, self.kind, self.unit


def assemblies(doc):
    value = _xget(doc.doc, doc.doc.pdf_catalog(), 'OR_Assemblies')
    if not value:
        return []
    try:
        return [Assembly(**item) for item in json.loads(base64.b64decode(value))]
    except (ValueError, TypeError, OverflowError, RecursionError):
        return []


def set_assembly(doc, assembly=None, *, remove=None):
    """Upsert by name. Multiple matching assemblies stack, never across units."""
    name = remove if assembly is None else assembly.name
    items = [a for a in assemblies(doc) if a.name != name]
    if assembly is not None:
        items.append(assembly)
    encoded = base64.b64encode(json.dumps([vars(a) for a in items]).encode()).decode()
    doc.checkpoint()
    doc.doc.xref_set_key(doc.doc.pdf_catalog(), 'OR_Assemblies', f'({encoded})')


HEADERS = ['Page', 'Space', 'Subject', 'Kind', 'Unit', 'Value', 'Assembly', 'Material', 'Labor', 'Total']


def unit_text(kind, unit, doc=None):
    return quantities.unit_text(kind, unit, doc is not None and quantities.names(doc))


def _rates_for(rates, m, shown, natural):
    """[(target, quantity in its unit, factor from the shown quantity, assemblies)] that price this measurement.
    An assembly matches the unit of the drawing scale or the unit shown. After a unit choice, assemblies in one
    other unit of the same kind of quantity are converted."""
    kind, qty, unit = shown
    found = rates.get((m.subject, kind), {})
    if not found:
        return []
    dim = quantities.DIMS.get(kind)
    exact = [u for u in dict.fromkeys((unit, natural)) if u in found]
    if not exact and dim and len(found) == 1 and (quantities.document_units(m.d).get(quantities.DIMENSION_NAMES[dim])
                                                  or quantities.props(m).get('units')):
        other = next(iter(found))
        if other == 'acre' and dim == 2 or other in quantities.UNITS:
            exact = [other]
    out = []
    for u in exact:
        if u == unit:
            out.append(((m.subject, kind, u), qty, 1.0, found[u]))
        else:
            factor = quantities.convert(1.0, unit, u, dim)
            out.append(((m.subject, kind, u), quantities.convert(qty, unit, u, dim), factor, found[u]))
    return out


def _priced_rows(doc, markups=None):
    """Keep the rate groups that priced each CSV-compatible detail row."""
    items = doc.markups() if markups is None else list(markups)
    index = spaces(doc, items)
    rates = {}
    for a in assemblies(doc):
        rates.setdefault(a.target[:2], {}).setdefault(a.unit, []).append(a)
    for m in items:
        shown = quantities.reported(m)
        if not shown:
            continue
        kind, qty, unit = shown
        links = _rates_for(rates, m, shown, m.measurement()[2])
        names, material, labor = [], Decimal(0), Decimal(0)
        for _, amount, factor, group in links:
            # no float noise from a conversion and back
            amount = Decimal(str(amount if factor == 1 else float(f'{amount:.12g}')))
            names += [a.name for a in group]
            material += amount * sum(a.adjusted_material for a in group)
            labor += amount * sum(Decimal(str(a.labor)) for a in group)
        # Match Excel ROUND: round each extended component once, after stacking.
        material, labor = (int((v * 100).to_integral_value(rounding=ROUND_HALF_UP)) for v in (material, labor))
        data = values(m)
        yield ([(target, factor) for target, _, factor, _ in links] or [((m.subject, kind, unit), 1.0)],
               [m.page_no + 1, space_for(m, index), m.subject, kind, unit_text(kind, unit, doc), qty,
                ' + '.join(names), material / 100, labor / 100, (material + labor) / 100,
                *(data.get(c['name'], '') for c in doc.columns)])


def rows(doc, markups=None):
    for _, row in _priced_rows(doc, markups):
        yield row


SUMMARY_HEADERS = ['Items', 'Unpriced', 'Material', 'Labor', 'Total']


def cost_summary(data, by):
    """Roll up costs, not quantities: a space or subject can contain mixed units."""
    column = {'Space': 1, 'Subject': 2}[by]
    groups = {}
    for row in data:
        totals = groups.setdefault(row[column], [0, 0, 0, 0])
        totals[0] += 1
        totals[1] += not row[6]
        totals[2] += round(row[7] * 100)
        totals[3] += round(row[8] * 100)
    return [[key, n, unpriced, mat / 100, labor / 100, (mat + labor) / 100]
            for key, (n, unpriced, mat, labor) in sorted(groups.items())]


def _with_extra(doc, priced):
    """Append the other quantities of each measurement as columns: (columns, priced rows)."""
    items = [m for m in doc.markups() if m.measurement()]
    extra, found = quantities.extra_columns(items, doc)
    for (_, row), m in zip(priced, items):
        more = found.get((m.page_no, m.xref), {})
        row.extend(more.get(h, '') for h in extra)
    return doc.columns + [dict(name=h, type='quantity') for h in extra], priced


def export_xlsx(doc, path):
    from .estimate_xlsx import write_estimate
    columns, priced = _with_extra(doc, list(_priced_rows(doc)))
    write_estimate(path, assemblies(doc), columns, priced, quantities.names(doc))


def export_csv(doc, path):
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        columns, priced = _with_extra(doc, list(_priced_rows(doc)))
        for row in [HEADERS + [c['name'] for c in columns], *(row for _, row in priced)]:
            writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v
                             for v in row])


def _legend_text(data, page):
    totals = {}
    for p, space, subject, kind, unit, qty, _, _, _, cost, *_ in data:
        if page is None or p == page + 1:
            key = space, subject, kind, unit
            q, c = totals.get(key, (0, 0))
            totals[key] = q + qty, c + cost
    lines = ['TAKEOFF  /  ' + ('Document' if page is None else f'Page {page + 1}')]
    for (space, subject, kind, unit), (qty, cost) in sorted(totals.items()):
        label = f'{space} / {subject}' if space else subject
        lines.append(f'{label} ({kind})   {qty:,.2f} {unit}   ${cost:,.2f}')
    lines.append(f'TOTAL   ${sum(c for q, c in totals.values()):,.2f}')
    return '\n'.join(lines)


def _font_size(rect, text):
    lines = text.splitlines()
    width = max(fitz.get_text_length(s, fontsize=1) for s in lines)
    return max(1, min(11, (rect.width - 6) / width, (rect.height - 6) / (1.5 * len(lines))))


@mutates
def add_legend(doc, page, rect, whole_document=False):
    r = fitz.Rect(rect).normalize()
    if r.width < 90 or r.height < 36:
        raise ValueError('Draw a larger legend box (at least 90 × 36 points)')
    text = _legend_text(rows(doc), None if whole_document else page)
    a = doc.add_text(page, r, text, (.04, .21, .29), _font_size(r, text), (.92, .98, .98))
    a.set_info(subject='Takeoff legend')
    rotation = doc._page(page).rotation
    a.update(rotate=rotation)
    doc.doc.xref_set_key(a.xref, 'OR_LegendBox', _box_signature(r, rotation))
    doc.doc.xref_set_key(a.xref, 'OR_Legend', '/Document' if whole_document else '/Page')
    return a


def _box_signature(r, rotation):
    return f'/{r.width:.1f}_{r.height:.1f}_{rotation}'


def _has_legend(pdf, key):
    return any(_xget(pdf, x, name) for p in range(len(pdf)) for x, kind, _ in pdf.page_annot_xrefs(p)
               for name in {fitz.PDF_ANNOT_FREE_TEXT: ('OR_Legend',), fitz.PDF_ANNOT_STAMP: (key,)}.get(kind, ()))


def render_legends(doc, markups=None):
    """Refresh derived PDF appearances in place, without a new undo step. Return dirty pages."""
    from . import legends
    if markups is None and not _has_legend(doc.doc, legends.KEY):
        return set()                                 # most files: do not read every markup after each edit
    items = list(doc.markups() if markups is None else markups)
    dirty = legends.render(doc, items)
    data = None
    for m in items:
        if m.kind != 'FreeText':
            continue
        scope = _xget(doc.doc, m.xref, 'OR_Legend')
        if scope not in ('/Page', '/Document'):
            continue
        if data is None:
            data = list(rows(doc, items))
        text = _legend_text(data, None if scope == '/Document' else m.page_no)
        box = _box_signature(m.rect, m._page.rotation)
        if m.comment != text or _xget(doc.doc, m.xref, 'OR_LegendBox') != box:
            m.annot.set_info(content=text)
            m.annot.update(fontsize=_font_size(m.rect, text), rotate=m._page.rotation)
            doc.doc.xref_set_key(m.xref, 'OR_LegendBox', box)
            dirty.add(m.page_no)
    return dirty
