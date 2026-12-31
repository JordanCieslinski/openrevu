"""Copy and paste of markups, between pages and between open documents. No Qt.

What is copied is a description (markup_shapes.copy_markup), not a piece of the file, so it outlives its document."""
from __future__ import annotations

from uuid import uuid4

import pymupdf as fitz

from openrevu import markup_shapes, measure_extend, measure_label, measure_style
from openrevu._util import undo_step
from openrevu.core import PARENT_KEY, _xget
from openrevu.measurement_tools import describe
from openrevu.quick import editor
from openrevu.selection import GROUP_KEY, group_id

TEXT_MARKS = ("Highlight", "Underline", "StrikeOut", "Squiggly")
LOOKS = (measure_style.KEY, measure_label.KEY)
clipboard: dict | None = None
latest = ""                    # "markups" or "pages": which was copied last


def _describe(m) -> dict:
    """copy_markup, with a markup's custom fields and a measurement's line style. ValueError if it cannot be made
    again. As toolchest.tool_snapshot, which needs the classic application's Qt."""
    if any(_xget(m.d.doc, m.xref, key) for key in (PARENT_KEY, "IRT")):
        raise ValueError("a label or reply cannot be copied on its own")
    if m.kind not in TEXT_MARKS and m.kind != "Stamp" and not m.can_copy:
        describe(m)                         # refuses anything that is not a measurement it knows
    data = markup_shapes.copy_markup(m)
    if "measurement" in data:
        a = m.annot
        data["dashes"], data["ends"] = list(a.border.get("dashes") or ()), list(a.line_ends or (0, 0))
    else:
        custom = m.custom()
        data["custom"] = custom if isinstance(custom, dict) else {}
        data["column_types"] = {c["name"]: c["type"] for c in m.d.columns}
    return data


def _finish(doc, m, data):
    """What paste_markup does not bring back."""
    if "measurement" in data:
        a, dashes, ends = m.annot, data["dashes"], data["ends"]
        if dashes:
            a.set_border(style="D", dashes=dashes)
        if a.type[1] in ("Line", "PolyLine") and any(ends):
            a.set_line_ends(*ends)
        if dashes or any(ends):
            a.update()
        return
    for col in doc.columns:
        value = data["custom"].get(col["name"])
        if value is not None and data["column_types"].get(col["name"]) == col["type"] \
                and (col["type"] != "choice" or value in col["choices"]):
            m.set_custom(col["name"], value)


def take(doc, selection):
    """(description of the selected markups or None, the selection that is in it, how many are not)."""
    items, taken, failed = [], [], set()
    whole = markup_shapes.without_parts(editor.selected(doc, selection))
    for m in whole:
        try:
            data = _describe(m)
        except (ValueError, RuntimeError, TypeError, OverflowError):
            failed.add((m.page_no, m.xref))
            continue
        looks = None
        if m.measurement():
            looks = {"keys": {k: _xget(doc.doc, m.xref, k) for k in LOOKS}, "extension": measure_extend.extension(m)}
        items.append({"data": data, "page": m.page_no, "group": group_id(m), "looks": looks})
        taken += editor.with_group(doc, m.page_no, m.xref)          # the text box and leader of a Cloud+ too
    if not items:
        return None, [], len(failed)
    first = min(i["page"] for i in items)
    boxes = [fitz.Rect(i["data"]["rect"]) for i in items if i["page"] == first]
    rect = fitz.Rect(boxes[0])
    for box in boxes[1:]:
        rect |= box
    chosen = set(selection) - failed
    return {"items": items, "first": first, "rect": tuple(rect)}, [s for s in dict.fromkeys(taken) if s in chosen], len(failed)


def placed(clip, size, offset):
    """The offset, changed so that the markups land on a page of this size."""
    x0, y0, x1, y1 = clip["rect"]
    return tuple(max(-low, min(high_page - high, by)) for low, high, high_page, by in
                 ((x0, x1, size[0], offset[0]), (y0, y1, size[1], offset[1])))


def paste(doc, clip, page, offset, label="paste"):
    """Put the markups on `page`, and those of later pages on the pages after it, as one undo step.
    Returns (selection, areas to redraw)."""
    made, groups, before = [], {}, {}
    with undo_step(doc, label=label):
        for item in clip["items"]:
            pno = page + item["page"] - clip["first"]
            if pno >= doc.page_count:
                continue
            if pno not in before:
                before[pno] = {m.xref for m in doc.markups(page_no=pno, include_children=True)}
            data, looks = item["data"], item["looks"]
            m = markup_shapes.paste_markup(doc, pno, data, offset)
            xref = m.xref
            _finish(doc, m, data)
            m = editor.find(doc, pno, xref)
            if looks:
                for key, value in looks["keys"].items():
                    if value:
                        doc.doc.xref_set_key(xref, key, fitz.get_pdf_str(value))
                if looks["extension"]:
                    measure_extend.put(m, looks["extension"])
                m._relabel(m.measurement()[0])
            own = group_id(m)                               # a Cloud+ comes with a group of its own
            parts = [x for x in doc.markups(page_no=pno) if group_id(x) == own] if own else [m]
            made += [(pno, x.xref) for x in parts]
            if item["group"]:
                new = groups.setdefault((pno, item["group"]), f"({uuid4().hex})")
                for x in parts:
                    doc.doc.xref_set_key(x.xref, GROUP_KEY, new)
    areas = {pno: [tuple(m.rect) for m in doc.markups(page_no=pno, include_children=True) if m.xref not in old]
             for pno, old in before.items()}
    return made, areas
