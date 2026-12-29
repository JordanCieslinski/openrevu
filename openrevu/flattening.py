"""Flatten chosen markups and form fields into the pages, and restore markups flattened as recoverable. Qt-free.

One flattening of a page is a layer: a Form XObject that draws the appearances, put on the page by a content
stream of its own. A recoverable layer keeps the original annotation objects in its dictionary (OR_Annots), so
they follow the page wherever it is moved or copied."""
from __future__ import annotations

import re
import uuid

import pymupdf as fitz

from . import markup_shapes
from ._util import undo_step
from .core import PARENT_KEY, Markup
from .page_clip import _fresh_identity, _prune_fields
from .pages import _new_stream, _page_resources, _private, _refs, _resolved
from .selection import GROUP_KEY

KINDS = {"text": "Text boxes and callouts", "note": "Notes", "stamp": "Stamps and images", "shape": "Shapes and lines",
         "pen": "Pen and highlighter", "textmarkup": "Highlights and underlines", "measure": "Measurements",
         "other": "Other markups"}
_BY_TYPE = {"FreeText": "text", "Text": "note", "Stamp": "stamp", "Square": "shape", "Circle": "shape",
            "Line": "shape", "PolyLine": "shape", "Polygon": "shape", "Ink": "pen", "Highlight": "textmarkup",
            "Underline": "textmarkup", "StrikeOut": "textmarkup", "Squiggly": "textmarkup"}
_MARK = "OR_Flat"          # on the content streams and the XObject of a recoverable layer
_PREFIX = "ORFlat"
_HIDDEN, _NO_ROTATE, _NO_VIEW = 2, 16, 32


def _name(doc, xref, key):
    t, v = doc.xref_get_key(xref, key)
    return v.lstrip("/") if t == "name" else ""


def _ref(doc, xref, key):
    t, v = doc.xref_get_key(xref, key)
    return int(v.split()[0]) if t == "xref" else None


def _int(doc, xref, key):
    t, v = doc.xref_get_key(xref, key)
    return int(v) if t == "int" else 0


def _numbers(doc, xref, key):
    return [float(n) for n in re.findall(r"-?(?:\d+\.?\d*|\.\d+)", _resolved(doc, xref, key))]


def _annot_list(doc, pno):
    """The page's annotation references in drawing order."""
    src = _resolved(doc, doc.page_xref(pno), "Annots")
    refs = _refs(src)
    if " ".join(f"{x} 0 R" for x in refs) != " ".join(re.sub(r"\b(\d+) \d+ R\b", r"\1 0 R", src).strip().strip("[]").split()):
        raise ValueError(f"page {pno + 1} has an annotation list that cannot be changed safely")
    return refs


def _set_annots(doc, pno, refs):
    doc.xref_set_key(doc.page_xref(pno), "Annots", "[%s]" % " ".join(f"{x} 0 R" for x in refs))


def _parent_of(doc, xref):
    """The object a label, cut-out, reply or popup belongs to, or None."""
    for key in (PARENT_KEY, "IRT"):
        t, v = doc.xref_get_key(xref, key)
        if t == "xref" or (key == PARENT_KEY and t in ("int", "string") and v.isdigit()):
            return int(v.split()[0])
    return _ref(doc, xref, "Parent") if _name(doc, xref, "Subtype") == "Popup" else None


def _families(d, pno, refs):
    """[(top markup, {everything that belongs to it})]. A Cloud+ is one family."""
    doc, on_page = d.doc, set(refs)
    mine = [x for x in refs if _name(doc, x, "Subtype") not in ("Widget", "Link")]
    top = {}
    for x in mine:
        root, seen = x, set()
        while root not in seen:
            seen.add(root)
            parent = _parent_of(doc, root)
            if parent not in on_page:
                break
            root = parent
        top[x] = root
    groups = {}                                          # the parts of a Cloud+ follow the cloud
    clouds = {}
    for x in mine:
        spec = markup_shapes.read(doc, x)
        if spec and spec["t"] in ("cloudplus", "cloudbox", "leader"):
            group = doc.xref_get_key(x, GROUP_KEY)
            if group[0] == "string":
                groups[x] = group[1]
                if spec["t"] == "cloudplus":
                    clouds[group[1]] = x
    out = {}
    for x, root in top.items():
        root = clouds.get(groups.get(root), root)
        out.setdefault(root, set()).add(x)
    return list(out.items())


def _category(d, pno, xref):
    """The kind of a top markup as listed in KINDS, or None for what is never flattened."""
    page = d._page(pno)
    kind = _name(d.doc, xref, "Subtype")
    if kind in ("Redact", "Popup", "FileAttachment"):      # flattening would throw the file away
        return None
    if kind != "Text" or d.doc.xref_get_key(xref, "IRT")[0] == "null":
        a = page.load_annot(xref)
        try:
            if Markup(a, pno, page, d).measurement():
                return "measure"
        except (ValueError, RuntimeError):
            pass
    return _BY_TYPE.get(kind, "other")


def _plan(d, pno, kinds, xrefs):
    """(annotations to flatten in drawing order, number of markups, number skipped because they are locked)."""
    doc = d.doc
    refs = _annot_list(doc, pno)
    take, count, locked = set(), 0, 0
    for root, family in _families(d, pno, refs):
        if xrefs is not None and not family & xrefs:
            continue
        kind = _category(d, pno, root)
        if kind is None or (kinds is not None and kind not in kinds):
            continue
        flags = _int(doc, root, "F")
        if flags & (_HIDDEN | _NO_VIEW):
            continue
        if any(_int(doc, x, "F") & markup_shapes.LOCK_FLAGS for x in family):
            locked += 1
            continue
        take |= family
        count += 1
    return [x for x in refs if x in take], count, locked


def _appearance(doc, xref):
    """The stream that draws this annotation now, or None."""
    ap = _ref(doc, xref, "AP/N")
    if ap is not None and doc.xref_is_stream(ap):
        return ap
    state = _name(doc, xref, "AS")
    states = _resolved(doc, xref, "AP")
    if ap is None:                                            # AP/N is a dictionary of states written in place
        t, v = doc.xref_get_key(xref, "AP/N")
        states = v if t == "dict" else ""
    else:
        states = doc.xref_object(ap, compressed=True)
    found = re.search(rf"/{re.escape(state)}\s+(\d+) \d+ R", states) if state else None
    return int(found[1]) if found and doc.xref_is_stream(int(found[1])) else None


def _placement(doc, xref, ap, rotation):
    """The cm matrix that puts appearance `ap` into the annotation's rectangle (ISO 32000 12.5.5)."""
    box = fitz.Rect(_numbers(doc, ap, "BBox") or (0, 0, 1, 1))
    matrix = _numbers(doc, ap, "Matrix")
    seen = (box * fitz.Matrix(*(matrix if len(matrix) == 6 else (1, 0, 0, 1, 0, 0)))).normalize()
    rect = fitz.Rect(_numbers(doc, xref, "Rect")).normalize()
    if not seen.width or not seen.height or not rect.width or not rect.height:
        return None
    sx, sy = rect.width / seen.width, rect.height / seen.height
    m = fitz.Matrix(sx, 0, 0, sy, rect.x0 - seen.x0 * sx, rect.y0 - seen.y0 * sy)
    if rotation and _int(doc, xref, "F") & _NO_ROTATE:        # it stays upright: turn about its top left corner
        x, y = rect.x0, rect.y1
        m = m * fitz.Matrix(1, 0, 0, 1, -x, -y) * fitz.Matrix(rotation) * fitz.Matrix(1, 0, 0, 1, x, y)
    return m


def _draw(d, pno, annots):
    """(operators, XObject resource entries) that draw these annotations."""
    doc, page = d.doc, d._page(pno)
    ops, names = [], []
    for x in annots:
        if _name(doc, x, "Subtype") == "Popup":
            continue
        ap = _appearance(doc, x)
        if ap is None and _name(doc, x, "Subtype") != "Widget":
            page.load_annot(x).update()                        # viewers make one up: make the same one
            ap = _appearance(doc, x)
        if ap is None or _int(doc, x, "F") & (_HIDDEN | _NO_VIEW):
            continue
        m = _placement(doc, x, ap, page.rotation)
        if m is None:
            continue
        if _name(doc, ap, "Subtype") != "Form":
            doc.xref_set_key(ap, "Subtype", "/Form")
        oc = _ref(doc, x, "OC")
        if oc is not None:                  # it stays on its layer: a form around the appearance carries /OC
            wrap = _new_stream(doc, b"/A Do")
            doc.xref_set_key(wrap, "Type", "/XObject")
            doc.xref_set_key(wrap, "Subtype", "/Form")
            doc.xref_set_key(wrap, "BBox", "[-32767 -32767 32767 32767]")
            doc.xref_set_key(wrap, "OC", f"{oc} 0 R")
            doc.xref_set_key(wrap, "Resources", f"<</XObject<</A {ap} 0 R>>>>")
            ap = wrap
        ops.append("q %s cm /A%d Do Q" % (" ".join(f"{v:.8f}" for v in m), len(names)))     # never an exponent
        names.append(f"/A{len(names)} {ap} 0 R")
    return "\n".join(ops), "".join(names)


def _add_xobject(doc, pno, name, xref):
    """Name an XObject in resources that only this page uses."""
    page = doc.page_xref(pno)
    res = doc.get_new_xref()
    doc.update_object(res, _page_resources(doc, page))
    have = _resolved(doc, res, "XObject") or "<<>>"
    doc.xref_set_key(res, "XObject", f"{have[:have.rindex('>>')]}/{name} {xref} 0 R>>")
    doc.xref_set_key(page, "Resources", doc.xref_object(res, compressed=True))


def _lay(d, pno, annots, at, count, recoverable):
    """Draw `annots` into page content and take them off the page."""
    doc = d.doc
    ops, names = _draw(d, pno, annots)
    mark = uuid.uuid4().hex
    name = _PREFIX + mark
    box = d._page(pno).mediabox
    form = _new_stream(doc, ops.encode())
    doc.xref_set_key(form, "Type", "/XObject")
    doc.xref_set_key(form, "Subtype", "/Form")
    reach = max(abs(v) for v in box) * 2 + 1000                # markups may stick out of the page box
    doc.xref_set_key(form, "BBox", f"[{-reach:g} {-reach:g} {reach:g} {reach:g}]")
    doc.xref_set_key(form, "Resources", f"<</XObject<<{names}>>>>")
    pg = d._page(pno)
    push, pop = pg._count_q_balance()
    old = pg.get_contents()
    head = _new_stream(doc, b"q\n" * (push + 1))
    tail = _new_stream(doc, b"\nQ" * (pop + 1) + b"\n")
    draw = _new_stream(doc, f"q /{name} Do Q\n".encode())
    _add_xobject(doc, pno, name, form)
    doc.xref_set_key(doc.page_xref(pno), "Contents", "[%s]" % " ".join(f"{x} 0 R" for x in [head, *old, tail, draw]))
    if not recoverable:
        return
    for x in (form, head, tail, draw):
        doc.xref_set_key(x, _MARK, f"({mark})")
    for x in annots:
        doc.xref_set_key(x, "OR_Seq", f"({uuid.uuid4().hex})")      # garbage collection must not merge two
        doc.xref_set_key(x, "P", "null")                            # or copying a page would take this one along
        doc.xref_set_key(x, "Dest", "null")
        parent = doc.xref_get_key(x, PARENT_KEY)
        if parent[0] in ("int", "string") and parent[1].isdigit():
            doc.xref_set_key(x, PARENT_KEY, f"{parent[1]} 0 R")
    doc.xref_set_key(form, "OR_Annots", "[%s]" % " ".join(f"{x} 0 R" for x in annots))
    doc.xref_set_key(form, "OR_At", "[%s]" % " ".join(map(str, at)))
    doc.xref_set_key(form, "OR_Count", str(count))


def _blank(doc, xrefs):
    """Empty objects that left their pages, so nothing of them stays in the file."""
    live = {x for p in range(len(doc)) for x in _refs(_resolved(doc, doc.page_xref(p), "Annots"))}
    for x in set(xrefs) - live:
        doc.update_object(x, "<<>>")


def layers(d, pno):
    """The recoverable layers on a page: [(name, form xref, mark, stored annotation xrefs)]."""
    doc = d.doc
    res = _page_resources(doc, doc.page_xref(pno))
    holder = re.search(r"/XObject\s+(\d+) \d+ R", res)
    if holder:
        res = doc.xref_object(int(holder[1]), compressed=True)
    out = []
    for name, x in re.findall(r"/([^\s/<>\[\]()]+)\s+(\d+) \d+ R", res):
        x = int(x)
        t, mark = doc.xref_get_key(x, _MARK)
        if t == "string" and doc.xref_get_key(x, "OR_Annots")[0] != "null":
            out.append((name, x, mark, _refs(_resolved(doc, x, "OR_Annots"))))
    return out


def stored(d, pno):
    """Every annotation kept for unflattening on this page."""
    return [x for layer in layers(d, pno) for x in layer[3]]


def matching(d, pno, needle):
    """Rectangles (as Annot.rect) of kept annotations whose comment or subject contains `needle`."""
    doc, to_api = d.doc, d._page(pno).transformation_matrix
    return [fitz.Rect(_numbers(doc, x, "Rect")).normalize() * to_api for x in stored(d, pno)
            if needle in (doc.xref_get_key(x, "Contents")[1] + doc.xref_get_key(x, "Subj")[1]).lower()]


def forget(d, pnos):
    """Make the recoverable layers on these pages permanent. Returns how many markups that was."""
    doc, gone, count = d.doc, [], 0
    for pno in pnos:
        for _name_, form, _mark, annots in layers(d, pno):
            count += _int(doc, form, "OR_Count")
            gone += annots
            for key in ("OR_Annots", "OR_At", "OR_Count", _MARK):
                doc.xref_set_key(form, key, "null")
    _blank(doc, gone)
    return count


def flatten(d, pages=None, kinds=None, xrefs=None, widgets=False, recoverable=False, forget_earlier=False):
    """Flatten markups (of `kinds`, or just `xrefs` and what belongs to them) on `pages` (all if None), and form
    fields if `widgets`. Locked markups are left alone. One undo step.
    Returns {"markups": flattened, "locked": skipped, "fields": flattened, "forgotten": made permanent}."""
    pnos = list(range(d.page_count)) if pages is None else list(dict.fromkeys(pages))
    d._check(pnos)
    xrefs = None if xrefs is None else set(xrefs)
    result = {"markups": 0, "locked": 0, "fields": 0, "forgotten": 0}
    with undo_step(d):
        d._invalidate_pages()
        doc, gone, dead_fields = d.doc, [], []
        if forget_earlier:
            result["forgotten"] = forget(d, pnos)
        for pno in pnos:
            annots, count, locked = _plan(d, pno, kinds, xrefs)
            refs = _annot_list(doc, pno)
            fields = [x for x in refs if _name(doc, x, "Subtype") == "Widget"] if widgets else []
            result["locked"] += locked
            result["markups"] += count
            result["fields"] += len(fields)
            if fields:                  # a field cannot be restored: a layer of its own, never recoverable
                for w in d._page(pno).widgets():
                    if w.xref in fields and _appearance(doc, w.xref) is None:
                        w.update()
                _lay(d, pno, fields, [], 0, False)
                refs = [x for x in refs if x not in set(fields)]
                _set_annots(doc, pno, refs)
                dead_fields += fields
            if annots:
                _lay(d, pno, annots, [refs.index(x) for x in annots], count, recoverable)
                _set_annots(doc, pno, [x for x in refs if x not in set(annots)])
                if not recoverable:
                    gone += annots
        if not (result["markups"] or result["fields"] or result["forgotten"]):
            raise ValueError("there is nothing to flatten with those choices." + (
                f" {result['locked']} locked markup(s) were left alone; unlock them first." if result["locked"] else ""))
        if dead_fields:
            _prune_fields(doc)
        _blank(doc, gone + dead_fields)
        # Markup objects still held (a selection) make MuPDF draw translucent content twice. Reload to drop them.
        d._reopen(d._snapshot())
    return result


def restorable(d, pages=None):
    """{page: number of markups that were flattened there and can be restored}."""
    out = {}
    for pno in range(d.page_count) if pages is None else pages:
        n = sum(_int(d.doc, form, "OR_Count") for _n, form, _m, _a in layers(d, pno))
        if n:
            out[pno] = n
    return out


def _streams(d, pno):
    """{layer mark: its content streams}."""
    found = {}
    for x in d._page(pno).get_contents():
        t, mark = d.doc.xref_get_key(x, _MARK)
        if t == "string":
            found.setdefault(mark, []).append(x)
    return found


def unflatten(d, pages=None):
    """Restore the markups flattened as recoverable on `pages` (all if None). All or nothing, one undo step.
    Returns the number of markups restored."""
    pnos = list(range(d.page_count)) if pages is None else list(dict.fromkeys(pages))
    d._check(pnos)
    plan = []
    for pno in pnos:                                             # check every page before changing any
        found = layers(d, pno)
        if not found:
            continue
        streams = _streams(d, pno)
        if any(len(streams.get(mark, ())) != 3 for _n, _f, mark, _a in found):
            raise ValueError(f"page {pno + 1} was rewritten after it was flattened (for example by grayscale or an "
                             "optimizer), so its markups cannot be restored. Nothing was changed.")
        order = d._page(pno).get_contents()
        found.sort(key=lambda layer: min(order.index(x) for x in streams[layer[2]]))
        plan.append((pno, found, streams))
    if not plan:
        raise ValueError("there is nothing to unflatten on those pages. Only markups flattened with "
                         "“Allow unflatten” can be restored.")
    total = 0
    with undo_step(d):
        d._invalidate_pages()
        doc = d.doc
        names = {doc.xref_get_key(x, "NM")[1] for p in range(len(doc)) for x in _annot_list(doc, p)}
        groups = {}
        for pno, found, streams in plan:
            page = doc.page_xref(pno)
            refs = _annot_list(doc, pno)
            gone = set()
            for name, form, mark, annots in reversed(found):            # the last layer comes off first
                at = [int(v) for v in _numbers(doc, form, "OR_At")]
                copies = _refs(_private(doc, " ".join(f"{x} 0 R" for x in annots), {}))
                for x, i in sorted(zip(copies, at), key=lambda pair: pair[1]):
                    doc.xref_set_key(x, "P", f"{page} 0 R")
                    doc.xref_set_key(x, "OR_Seq", "null")
                    if doc.xref_get_key(x, "NM")[1] in names:         # a copy of this page restored it already
                        _fresh_identity(doc, x, groups)
                    names.add(doc.xref_get_key(x, "NM")[1])
                    refs.insert(min(i, len(refs)), x)
                total += _int(doc, form, "OR_Count")
                gone |= set(streams[mark])
                doc.xref_set_key(page, f"Resources/XObject/{name}", "null")
            _set_annots(doc, pno, refs)
            keep = [x for x in d.doc[pno].get_contents() if x not in gone]
            doc.xref_set_key(page, "Contents", "[%s]" % " ".join(f"{x} 0 R" for x in keep))
        d._reopen(d._snapshot())
    return total
