"""Markups moved between PDFs: the OpenRevu format (everything) and XFDF (interchange with other programs).

Imported files are not trusted: they are size-limited, checked, and added as one undo step or not at all."""
from __future__ import annotations

import json
import math
import re
from uuid import uuid4
from xml.etree import ElementTree as ET
from xml.parsers import expat

import pymupdf as fitz

from . import markup_meta as meta
from . import markup_shapes as ms
from . import turn
from ._util import undo_step
from .selection import GROUP_KEY, group_id
from .takeoff_model import set_formula

FORMAT = "openrevu-markups"
MAX_BYTES = 40 * 1024 * 1024
MAX_MARKUPS = 20000
MAX_TEXT = 100_000
XFDF_NS = "http://ns.adobe.com/xfdf/"
XFDF_LOSES = ("XFDF keeps shapes, text, colours, comments, replies and status. It does not keep measurement data, "
              "custom column values, labels, checkmarks, layers, groups, Cloud+ and hatch data, or stamp artwork.")
_KINDS = {"Square": "square", "Circle": "circle", "Line": "line", "PolyLine": "polyline", "Polygon": "polygon",
          "Ink": "ink", "FreeText": "freetext", "Text": "text", "Highlight": "highlight", "Underline": "underline",
          "StrikeOut": "strikeout", "Squiggly": "squiggly", "Stamp": "stamp"}
_TAGS = {v: k for k, v in _KINDS.items()}
_TEXT = ("Highlight", "Underline", "StrikeOut", "Squiggly")
_ARROWS = {"None": 0, "Square": 1, "Circle": 2, "Diamond": 3, "OpenArrow": 4, "ClosedArrow": 5, "Butt": 6,
           "ROpenArrow": 7, "RClosedArrow": 8, "Slash": 9}


class BadFile(ValueError):
    pass


def _items(doc, markups):
    """One entry per markup to export: every annotation is given, parts of a Cloud+ are dropped."""
    return ms.without_parts(markups)


def _replies(doc, pnos):
    out: dict = {}
    for pno in pnos:
        for a in meta.page_annots(doc._page(pno)):
            kind, value = doc.doc.xref_get_key(a.xref, "IRT")
            if kind == "xref":
                info = a.info
                out.setdefault((pno, int(value.split()[0])), []).append(
                    {"author": info.get("title", ""), "text": info.get("content", ""),
                     "created": info.get("creationDate", ""), "modified": info.get("modDate", "")})
    return out


def _to_pdf(page) -> fitz.Matrix:
    """From the page as PyMuPDF holds it (not rotated, origin at the top left of the crop box) to PDF coordinates.
    (page.transformation_matrix leaves out the crop box.)"""
    box = page.cropbox
    return fitz.Matrix(1, 0, 0, -1, box.x0, page.mediabox.y1 - box.y0)


# --- export ---------------------------------------------------------------------------------------------------------
def export(doc, markups, path) -> tuple[int, int]:
    """Write `markups` to `path` (XFDF for a .xfdf name). Returns (number written, number that could not be)."""
    markups = _items(doc, markups)
    if str(path).lower().endswith(".xfdf"):
        return _export_xfdf(doc, markups, path)
    records, failed = [], 0
    replies = _replies(doc, sorted({m.page_no for m in markups}))
    names = meta.layer_names(doc)
    for m in markups:
        try:
            info = m.annot.info
            records.append({
                "page": m.page_no, "data": ms.copy_markup(m), "measure": (m.measurement() or (None, None))[1], "author": info.get("title", ""),
                "created": info.get("creationDate", ""), "modified": info.get("modDate", ""),
                "status": m.status, "custom": m.custom(), "label": meta.label(m), "check": meta.checked(m),
                "locked": ms.is_locked(m), "layer": meta.layer_of(m, names), "group": group_id(m),
                "replies": replies.get((m.page_no, m.xref), [])})
        except (ValueError, RuntimeError, TypeError, KeyError, OverflowError):
            failed += 1
    body = {"format": FORMAT, "version": 1, "columns": doc.columns, "statuses": meta.statuses(doc), "markups": records}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(body, f, separators=(",", ":"), allow_nan=False)
    return len(records), failed


def _hex(rgb) -> str:
    if not rgb:
        return ""
    if len(rgb) == 1:
        rgb = list(rgb) * 3
    elif len(rgb) == 4:
        rgb = [(1 - v) * (1 - rgb[3]) for v in rgb[:3]]
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(v * 255))) for v in rgb[:3])


def _clean(text) -> str:
    """Without the characters XML cannot hold."""
    return re.sub("[^\t\n\r -\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(text))


def _num(v) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".")


def _export_xfdf(doc, markups, path):
    ET.register_namespace("", XFDF_NS)
    root = ET.Element(f"{{{XFDF_NS}}}xfdf")
    annots = ET.SubElement(root, f"{{{XFDF_NS}}}annots")
    replies = _replies(doc, sorted({m.page_no for m in markups}))
    written = failed = 0
    for m in markups:
        tag = _KINDS.get(m.kind)
        if tag is None:
            failed += 1
            continue
        page, a = m._page, m.annot
        # from the displayed page back to PDF coordinates
        to_pdf = page.derotation_matrix * _to_pdf(page)

        def pt(p):
            q = fitz.Point(p) * to_pdf
            return f"{_num(q.x)},{_num(q.y)}"

        r = (turn.box(m) * to_pdf).normalize()           # a turned markup: upright, with its angle
        info = a.info
        name = f"{m.page_no}-{m.xref}-{uuid4().hex[:8]}"
        attrs = {"page": str(m.page_no), "rect": ",".join(map(_num, r)), "name": name}
        for key, value in (("title", info.get("title")), ("subject", info.get("subject")), ("date", info.get("modDate")),
                           ("creationdate", info.get("creationDate"))):
            if value:
                attrs[key] = _clean(value)
        colours = a.colors
        stroke, fill = colours.get("stroke"), colours.get("fill")
        text_colour = None
        if m.kind == "FreeText":          # in XFDF the colour is the box; the text's is in the appearance string
            size, text_colour = ms._da(doc.doc, m.xref)
            stroke, fill = colours.get("stroke"), None
        if a.border.get("dashes"):
            attrs.update(style="dash", dashes=",".join(map(_num, a.border["dashes"])))
        if _hex(stroke):
            attrs["color"] = _hex(stroke)
        if _hex(fill):
            attrs["interior-color"] = _hex(fill)
        if turn.angle(m):                                # OpenRevu's own attribute: others show it upright
            attrs["openrevu-turn"] = _num(turn.angle(m))
        if m.kind in ("Square", "Circle") and any(m._rd()):
            attrs["fringe"] = ",".join(map(_num, m._rd()))
        width = a.border.get("width", -1)
        if width >= 0:
            attrs["width"] = _num(width)
        if 0 <= a.opacity < 1:
            attrs["opacity"] = _num(a.opacity)
        flags = [n for n, bit in (("print", 4), ("locked", 128), ("lockedcontents", 512)) if a.flags > 0 and a.flags & bit]
        if flags:
            attrs["flags"] = ",".join(flags)
        el = ET.SubElement(annots, f"{{{XFDF_NS}}}{tag}", attrs)
        points = m.points()
        if m.kind == "Ink":
            ink = ET.SubElement(el, f"{{{XFDF_NS}}}inklist")
            for stroke_points in points:
                ET.SubElement(ink, f"{{{XFDF_NS}}}gesture").text = ";".join(map(pt, stroke_points))
        elif m.kind == "Line" and points:
            el.set("start", pt(points[0]))
            el.set("end", pt(points[1]))
        elif m.kind in ("PolyLine", "Polygon") and points:
            ET.SubElement(el, f"{{{XFDF_NS}}}vertices").text = ";".join(map(pt, points))
        elif m.kind in _TEXT and points:
            el.set("coords", ",".join(map(pt, points)))
        if m.kind in ("Line", "PolyLine") and a.line_ends and any(a.line_ends):
            names = {v: k for k, v in _ARROWS.items()}
            el.set("head", names.get(a.line_ends[0], "None"))
            el.set("tail", names.get(a.line_ends[1], "None"))
        if text_colour is not None:
            el.set("fontsize", _num(size))
            rgb = list(text_colour) if len(text_colour) == 3 else [0, 0, 0]
            ET.SubElement(el, f"{{{XFDF_NS}}}defaultappearance").text = \
                f"{' '.join(map(_num, rgb))} rg /Helv {_num(size)} Tf"
        ET.SubElement(el, f"{{{XFDF_NS}}}contents").text = _clean(m.comment)
        answers = [(r_["author"], r_["text"], None) for r_ in replies.get((m.page_no, m.xref), [])]
        if m.status:                     # Acrobat's way of carrying a review status: a reply with a state
            answers.append((info.get("title", ""), f"{m.status} set", m.status))
        for author, text, state in answers:
            extra = {"page": str(m.page_no), "rect": attrs["rect"], "inreplyto": name, "name": uuid4().hex,
                     "title": _clean(author), "flags": "hidden,print"}
            if state:
                extra.update(state=_clean(state), statemodel="Review")
            reply = ET.SubElement(annots, f"{{{XFDF_NS}}}text", extra)
            ET.SubElement(reply, f"{{{XFDF_NS}}}contents").text = _clean(text)
        written += 1
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return written, failed


# --- import ---------------------------------------------------------------------------------------------------------
def _read_bytes(path) -> bytes:
    with open(path, "rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise BadFile(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    return data


def _check(value, depth=0, budget=None):
    """Only plain JSON of reasonable size: finite numbers, bounded strings and nesting."""
    budget = [2_000_000] if budget is None else budget
    budget[0] -= 1
    if budget[0] < 0 or depth > 10:
        raise BadFile("the file holds too much data")
    if isinstance(value, float) and not math.isfinite(value) or \
            isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) > 1e9:
        raise BadFile("the file holds a number out of range")
    if isinstance(value, str) and len(value) > MAX_TEXT and not (depth and value.startswith("JVBER")):
        raise BadFile("the file holds a text that is too long")         # (JVBER…: stamp artwork, a small PDF)
    if isinstance(value, str) and len(value) > 8_000_000:
        raise BadFile("a stamp in the file is too large")
    if isinstance(value, dict):
        for v in value.values():
            _check(v, depth + 1, budget)
    elif isinstance(value, list):
        for v in value:
            _check(v, depth + 1, budget)


def read_file(path) -> dict:
    """The checked contents of a markup file, in the OpenRevu layout. Nothing is changed anywhere."""
    data = _read_bytes(path)
    head = data.lstrip(b"\xef\xbb\xbf \t\r\n")[:1]
    try:
        if head == b"<":
            return _read_xfdf(data)
        body = json.loads(data.decode("utf-8-sig"))
        if not isinstance(body, dict) or body.get("format") != FORMAT:
            raise BadFile("this is not an OpenRevu markup file or XFDF")
        if body.get("version") != 1:
            raise BadFile("the file was written by a newer OpenRevu")
        records = body.get("markups")
        if not isinstance(records, list) or len(records) > MAX_MARKUPS:
            raise BadFile(f"the file holds no markup list, or more than {MAX_MARKUPS:,} markups")
        _check(body)
        for r in records:
            d = r["data"]
            if not (isinstance(r["page"], int) and r["page"] >= 0 and isinstance(d["kind"], str)
                    and len(d["rect"]) == 4 and all(isinstance(v, (int, float)) for v in d["rect"])):
                raise BadFile("a markup in the file is damaged")
        return body
    except BadFile:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:
        raise BadFile(f"the file could not be read ({type(e).__name__})") from None


def _refuse_doctype(data):
    """XFDF needs no DTD, and a DTD is how XML attacks start. The XML parser itself reports one."""
    def refuse(*_args):
        raise BadFile("the file declares a document type, which is not accepted")
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = refuse
    try:
        parser.Parse(data, True)
    except expat.ExpatError:
        raise BadFile("the file is not well-formed XML") from None


def _floats(text) -> list:
    values = [float(v) for v in re.split(r"[,;\s]+", (text or "").strip()) if v]
    if any(not math.isfinite(v) or abs(v) > 1e7 for v in values):
        raise BadFile("the file holds a coordinate out of range")
    return values


def _rgb(text):
    r = re.fullmatch(r"#([0-9a-fA-F]{6})", text or "")
    return [int(r[1][i:i + 2], 16) / 255 for i in (0, 2, 4)] if r else None


def _read_xfdf(data) -> dict:
    _refuse_doctype(data)
    root = ET.fromstring(data)
    local = lambda el: el.tag.rsplit("}", 1)[-1]  # noqa: E731
    if local(root) != "xfdf":
        raise BadFile("this is not an XFDF file")
    elements = [el for part in root if local(part) == "annots" for el in part]
    if len(elements) > 3 * MAX_MARKUPS:
        raise BadFile(f"the file holds more than {MAX_MARKUPS:,} markups")
    records, by_name, answers, skipped = [], {}, [], 0
    for el in elements:
        tag, get = local(el), el.get
        child = {local(c): c for c in el}
        text = (child["contents"].text or "") if "contents" in child else ""
        if not text and "contents-richtext" in child:
            text = "".join(child["contents-richtext"].itertext()).strip()
        if len(text) > MAX_TEXT:
            raise BadFile("the file holds a text that is too long")
        grouped = get("inreplyto") if get("replyType") == "group" else None
        if get("inreplyto") and not grouped:
            answers.append((get("inreplyto"), get("state"), get("statemodel"), (get("title") or "")[:200], text,
                            get("creationdate") or "", get("date") or ""))
            continue
        kind = _TAGS.get(tag)
        page = int(get("page", "-1"))
        rect = _floats(get("rect"))
        if kind is None or kind == "Stamp" or len(rect) != 4 or page < 0:
            skipped += 1
            continue
        pairs = lambda values: [values[i:i + 2] for i in range(0, len(values) - 1, 2)]  # noqa: E731
        d = {"kind": kind, "subject": (get("subject") or "")[:500], "comment": text, "rect": rect,
             "stroke": _rgb(get("color")), "fill": _rgb(get("interior-color")),
             "width": max(0.0, min(100.0, float(get("width", "1")))),
             "opacity": max(0.0, min(1.0, float(get("opacity", "1")))), "vertices": None}
        if get("openrevu-turn"):
            d["turn"] = turn.clean(float(get("openrevu-turn")))
        if kind in ("Square", "Circle"):
            fringe = _floats(get("fringe"))
            d["inset"] = fringe if len(fringe) == 4 else [0, 0, 0, 0]
        if kind == "Line":
            d["vertices"] = [_floats(get("start")), _floats(get("end"))]
            if any(len(p) != 2 for p in d["vertices"]):
                raise BadFile("a line in the file has no end points")
        elif kind in ("PolyLine", "Polygon"):
            d["vertices"] = pairs(_floats(child["vertices"].text if "vertices" in child else ""))
        elif kind == "Ink":
            d["vertices"] = [pairs(_floats(g.text)) for g in child.get("inklist", [])]
        elif kind in _TEXT:
            d["quads"] = pairs(_floats(get("coords")))
        if kind in ("Line", "PolyLine"):
            d["ends"] = [_ARROWS.get(get("head"), 0), _ARROWS.get(get("tail"), 0)]
        if get("style") == "dash":
            d["dashes"] = [round(max(0.0, min(1000.0, v))) for v in _floats(get("dashes"))][:8]     # PyMuPDF wants whole numbers
        if kind == "FreeText":
            look = (child["defaultappearance"].text or "")[:200] if "defaultappearance" in child else ""
            colour = re.search(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg", look)
            size = re.search(r"([\d.]+)\s+Tf", look)
            d["fill"] = _rgb(get("color"))
            d["stroke"] = [max(0.0, min(1.0, float(v))) for v in colour.groups()] if colour else [0.0, 0.0, 0.0]
            d["size"] = max(1.0, min(288.0, float(size[1] if size else get("fontsize", "12"))))
        flags = (get("flags") or "").split(",")
        record = {"page": page, "data": d, "pdf_space": True, "author": (get("title") or "")[:200],
                  "created": get("creationdate") or "", "modified": get("date") or "", "status": "", "replies": [],
                  "locked": "locked" in flags or "lockedcontents" in flags}
        records.append(record)
        if grouped:
            record["group"] = grouped
            if grouped in by_name:
                by_name[grouped]["group"] = grouped
        if get("name"):
            by_name[get("name")] = record
    for parent, state, model, author, text, created, modified in answers:
        record = by_name.get(parent)
        if record is None:
            skipped += 1
        elif state and model == "Review":
            record["status"] = "" if state == "None" else state[:60]
        elif not state:
            record["replies"].append({"author": author, "text": text, "created": created, "modified": modified})
    if len(records) > MAX_MARKUPS:
        raise BadFile(f"the file holds more than {MAX_MARKUPS:,} markups")
    return {"format": FORMAT, "version": 1, "columns": [], "statuses": [], "markups": records, "skipped": skipped}


def _to_page(page, record) -> dict:
    """XFDF coordinates are PDF ones; turn them into those of the displayed page."""
    matrix = ~_to_pdf(page) * page.rotation_matrix
    d = dict(record["data"])

    def pt(p):
        return list(fitz.Point(p) * matrix)

    d["rect"] = list((fitz.Rect(d["rect"]) * matrix).normalize())
    if d.get("quads") is not None:
        d["quads"] = [pt(p) for p in d["quads"]]
    if d["vertices"] is not None:
        d["vertices"] = [[pt(p) for p in s] for s in d["vertices"]] if d["kind"] == "Ink" else [pt(p) for p in d["vertices"]]
    d["arrow"] = False
    return d


_DATE = re.compile(r"D:\d{8,14}[-+Z'\d]{0,8}$")


def _set_meta(doc, xref, author, created, modified):
    """Author and dates of the original, written straight into the annotation."""
    for key, value in (("T", str(author)[:200]), ("CreationDate", created), ("M", modified)):
        if value and (key == "T" or _DATE.match(str(value))):
            doc.doc.xref_set_key(xref, key, fitz.get_pdf_str(str(value)))


def import_file(doc, path, page_offset=0) -> dict:
    """Add the markups of `path` to the pages with the same numbers plus `page_offset`, as one undo step.
    Returns counts: "added", "no_page", "failed", "custom" (values that did not fit a column here)."""
    body = read_file(path)
    result = {"added": 0, "no_page": 0, "failed": body.get("skipped", 0), "custom": 0, "remeasured": 0, "columns": 0}
    wanted = []
    for r in body["markups"]:
        if 0 <= r["page"] + page_offset < doc.page_count:
            wanted.append(r)
        else:
            result["no_page"] += 1
    if not wanted:
        return result
    groups: dict = {}
    try:
        with undo_step(doc):
            _merge_setup(doc, body, result)
            placed: dict = {}
            for r in wanted:
                pno = r["page"] + page_offset
                data = _to_page(doc._page(pno), r) if r.get("pdf_space") else r["data"]
                placed.setdefault(pno, []).append((_place(doc, pno, data, r, groups), data, r))
            layers = {name: x for x, name in meta.layer_names(doc).items()}
            for pno, made in placed.items():
                found = {m.xref: m for m in doc.markups(page_no=pno)}          # one read per page
                for xref, data, r in made:
                    _finish(doc, found[xref], data, r, layers, result)
                    result["added"] += 1
    except BadFile:
        raise
    except Exception as e:                    # whatever a damaged entry raises, nothing of the file is kept
        raise BadFile(f"a markup in the file could not be recreated; nothing was imported ({type(e).__name__})") from e
    return result


def _merge_setup(doc, body, result):
    """Columns and statuses of the file that this document does not have. A column goes through the same
    checks as one typed in; one that does not pass is left out and counted."""
    have = {c["name"] for c in doc.columns}
    plain, formulas = [], []
    for col in (body.get("columns") or [])[:200]:
        name = str(col.get("name", "")).strip()[:60]
        if name not in have:
            have.add(name)
            (formulas if col.get("type") == "formula" else plain).append((name, col))
    for name, col in plain:
        try:
            values = col.get("values") or {}
            choices = [f"{c}={values[c]}" if c in values else str(c) for c in (col.get("choices") or [])[:500]]
            doc.add_column(name, col.get("type"), choices, col.get("default", ""))
        except (ValueError, TypeError, KeyError, AttributeError):
            result["columns"] += 1
    while formulas:                              # one may use another that comes later in the file
        left = []
        for name, col in formulas:
            try:
                set_formula(doc, name, str(col.get("formula", ""))[:500])
            except (ValueError, TypeError, KeyError, SyntaxError, RecursionError):
                left.append((name, col))
        if len(left) == len(formulas):
            result["columns"] += len(left)
            break
        formulas = left
    have = {n.lower() for n, _ in meta.statuses(doc)}
    extra = [(str(n)[:60], meta._colour(c)) for n, c in body.get("statuses") or [] if str(n).lower() not in have]
    if extra:
        doc.status_list = (meta.statuses(doc) + extra)[:100]


def _place(doc, pno, data, r, groups) -> int:
    """Draw one markup and join it to its group. Returns its xref."""
    before = doc.doc.xref_length()
    xref = ms.paste_xref(doc, pno, data)
    parts = [xref]
    own = doc.doc.xref_get_key(xref, GROUP_KEY)
    if own[0] == "string":                                  # a Cloud+ arrives with its text box and leader
        parts = [x for x in range(before, doc.doc.xref_length()) if doc.doc.xref_get_key(x, GROUP_KEY)[1] == own[1]]
    if r.get("group"):
        new = groups.setdefault((pno, str(r["group"])), f"({uuid4().hex})")
        for x in parts:
            doc.doc.xref_set_key(x, GROUP_KEY, new)
    for x in parts:
        _set_meta(doc, x, r.get("author"), r.get("created"), r.get("modified"))
    meta.set_string(doc.doc, xref, "OR_Status", str(r.get("status") or "")[:60])
    meta.set_string(doc.doc, xref, meta.LABEL_KEY, str(r.get("label") or ""))
    if r.get("check"):
        doc.doc.xref_set_key(xref, meta.CHECK_KEY, "true")
    return xref


def _finish(doc, m, data, r, layers, result):
    """What needs the markup read back: values, layer, replies, the place of a note and, last, its lock."""
    if data["kind"] == "Text":                              # pasting a note on a turned page shifts its icon
        dx, dy = data["rect"][0] - m.rect.x0, data["rect"][1] - m.rect.y0
        if abs(dx) > 0.5 or abs(dy) > 0.5:
            turn = doc._page(m.page_no).derotation_matrix
            step = fitz.Point(dx, dy) * turn - fitz.Point(0, 0) * turn
            box = [float(v) for v in doc.doc.xref_get_key(m.xref, "Rect")[1].strip("[]").split()]
            doc.doc.xref_set_key(m.xref, "Rect", "[%s]" % " ".join(
                _num(v + d) for v, d in zip(box, (step.x, -step.y, step.x, -step.y))))
    was, now = r.get("measure"), m.measurement()
    if was is not None and now and not math.isclose(now[1], float(was), rel_tol=0.005):
        result["remeasured"] += 1
    for name, value in (r.get("custom") or {}).items():
        try:
            m.set_custom(name, str(value))
        except (ValueError, KeyError):
            result["custom"] += 1
    layer = str(r.get("layer") or "")[:200]
    if layer:
        if layer not in layers:
            layers[layer] = doc.doc.add_ocg(layer)
        m.annot.set_oc(layers[layer])
    for reply in (r.get("replies") or [])[:500]:
        a = doc.add_reply(m, str(reply.get("text", "")))
        _set_meta(doc, a.xref, reply.get("author"), reply.get("created"), reply.get("modified"))
    if r.get("locked"):
        ms.set_locked(m)


def summary(result) -> str:
    text = f"Imported {result['added']:,} markup(s)."
    if result["no_page"]:
        text += f" {result['no_page']:,} were for pages this document does not have."
    if result["failed"]:
        text += f" {result['failed']:,} could not be imported (stamps in XFDF, unknown types)."
    if result["remeasured"]:
        text += f" {result['remeasured']:,} measurement(s) now read differently: they use this document's page scale."
    if result["columns"]:
        text += f" {result['columns']:,} column(s) of the file could not be added."
    if result["custom"]:
        text += f" {result['custom']:,} custom value(s) did not fit the columns here."
    return text
