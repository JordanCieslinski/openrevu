"""Overlay Pages: several pages on one new page, each in its own colour and on its own PDF layer. Qt-free.

Each layer is a transparency group that holds the source page as a vector form: white paper, the page, its colour
taken out, then the layer colour blended with Screen (black turns into the colour, white stays white). The groups
are drawn with Multiply, so where drawings agree the colours add up to a dark line.

The page keeps /OR_Overlay (its content stream and its layer forms) so colour, opacity and order can be changed."""
from __future__ import annotations

import re
from uuid import uuid4

import pymupdf as fitz

from . import align, pdfmeasure
from ._util import undo_step

PAGE_KEY = "OR_Overlay"
COLORS = ((0.9, 0.1, 0.1), (0.1, 0.25, 0.9), (0.0, 0.6, 0.2), (0.85, 0.0, 0.85), (0.9, 0.5, 0.0), (0.0, 0.6, 0.7))
_REF = re.compile(r"(\d+) 0 R")


def _new(pdf, body, stream=None):
    xref = pdf.get_new_xref()
    pdf.update_object(xref, body)
    if stream is not None:
        pdf.update_stream(xref, stream)
    return xref


def _num(values):
    return " ".join(f"{v:.6f}".rstrip("0").rstrip(".") for v in values)


def _source_form(pdf, source, pno, markups):
    """Bring page `pno` of `source` into `pdf` as a form XObject. Returns (xref, PDF -> visual matrix, size)."""
    with fitz.open() as one:
        one.insert_pdf(source, from_page=pno, to_page=pno, annots=markups, links=False, widgets=markups)
        if markups:
            one.bake(annots=True, widgets=True)
        at = len(pdf)
        pdf.insert_pdf(one, links=False, annots=False, widgets=False)
    page = pdf[at]
    to_visual = pdfmeasure.pdf_to_visual(page)
    box = page.rect * ~to_visual
    size = page.rect
    holder, resources = page.xref, ("null", "null")
    for _ in range(50):
        resources = pdf.xref_get_key(holder, "Resources")
        parent = pdf.xref_get_key(holder, "Parent")
        if resources[0] != "null" or parent[0] != "xref":
            break
        holder = int(parent[1].split()[0])
    res = resources[1] if resources[0] != "null" else "<<>>"
    form = _new(pdf, f"<</Type/XObject/Subtype/Form/BBox[{_num(box.normalize())}]/Resources {res}>>",
                page.read_contents() or b" ")
    pdf.delete_page(at)
    return form, to_visual, size


def _layer_stream(color, width, height, matrix):
    area = f"0 0 {_num((width, height))} re f"
    return (f"q 1 g {area} Q\nq {_num(matrix)} cm /Src Do Q\nq /Grey gs 0.5 g {area} Q\n"
            f"q /Tint gs {_num(color)} rg {area} Q\n").encode("ascii")


def _page_stream(pdf, forms):
    """The page's content for these layer forms, bottom first."""
    out = []
    for form in forms:
        name = pdf.xref_get_key(form, "OR_Id")[1].lstrip("/")
        out.append(f"q /OC /oc{name} BDC /gs{name} gs /{name} Do EMC Q\n")
    return "".join(out).encode("ascii")


def add_page(pdf: fitz.Document, layers, *, markups=False) -> int:
    """Append an overlay page to `pdf`. Layers, bottom first: {"source": fitz.Document, "page": n,
    "matrix": layer visual points -> first layer's visual points, "color", "opacity", "name", "visible"}.
    Returns the new page number."""
    if len(layers) < 2:
        raise ValueError("Choose at least two pages to overlay.")
    for layer in layers:
        if not 0 <= layer["page"] < len(layer["source"]):
            raise ValueError("A chosen page does not exist.")
    forms = [_source_form(pdf, x["source"], x["page"], markups) for x in layers]
    placed = [fitz.Matrix(*(x.get("matrix") or (1, 0, 0, 1, 0, 0))) for x in layers]
    union = fitz.Rect(forms[0][2])
    for (_form, _vis, size), m in zip(forms[1:], placed[1:]):
        union |= (size * m)
    width, height = union.width, union.height
    if not (0 < width <= 14400 and 0 < height <= 14400):
        raise ValueError("The aligned pages do not fit on one PDF page. Check the alignment.")
    page = pdf.new_page(width=width, height=height)
    index = page.number
    entries, props, states, objects = [], [], [], []
    for layer, (form, to_visual, _size), m in zip(layers, forms, placed):
        name = "OR" + uuid4().hex[:8]
        matrix = to_visual * m * fitz.Matrix(1, 0, 0, 1, -union.x0, -union.y0) * fitz.Matrix(1, 0, 0, -1, 0, height)
        color = tuple(layer.get("color") or (0, 0, 0))
        opacity = float(layer.get("opacity", 1.0))
        group = _new(pdf, f"<</Type/XObject/Subtype/Form/BBox[0 0 {_num((width, height))}]"
                          "/Group<</S/Transparency/CS/DeviceRGB/I true>>"
                          f"/Resources<</XObject<</Src {form} 0 R>>/ExtGState<</Grey<</BM/Saturation>>"
                          "/Tint<</BM/Screen>>>>>>>>", _layer_stream(color, width, height, matrix))
        ocg = pdf.add_ocg(str(layer.get("name") or f"Layer {len(entries) + 1}"), on=bool(layer.get("visible", True)))
        gs = _new(pdf, f"<</Type/ExtGState/BM/Multiply/ca {_num((opacity,))}/CA {_num((opacity,))}>>")
        for key, value in (("OR_Id", f"/{name}"), ("OR_Name", fitz.get_pdf_str(str(layer.get("name") or ""))),
                           ("OR_Color", f"[{_num(color)}]"), ("OR_GS", f"{gs} 0 R"), ("OR_OC", f"{ocg} 0 R"),
                           ("OR_Matrix", f"[{_num(matrix)}]")):
            pdf.xref_set_key(group, key, value)
        entries.append(group)
        props.append(f"/oc{name} {ocg} 0 R")
        states.append(f"/gs{name} {gs} 0 R")
        objects.append(f"/{name} {group} 0 R")
    stream = _new(pdf, "<<>>", _page_stream(pdf, entries))
    pdf.xref_set_key(page.xref, "Resources", f"<</XObject<<{''.join(objects)}>>/ExtGState<<{''.join(states)}>>"
                                             f"/Properties<<{''.join(props)}>>>>")
    pdf.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
    pdf.xref_set_key(page.xref, PAGE_KEY, f"<</Stream {stream} 0 R/Layers[{' '.join(f'{x} 0 R' for x in entries)}]>>")
    return index


# ---- reading and changing an overlay ----
def read(pdf: fitz.Document, pno: int) -> list[dict]:
    """The layers of an overlay page, bottom first ([] for any other page)."""
    kind, value = pdf.xref_get_key(pdf.page_xref(pno), PAGE_KEY + "/Layers")
    if kind != "array":
        return []
    out = []
    off = set((pdf.get_layer(-1) or {}).get("off", ()))
    for match in _REF.finditer(value):
        form = int(match.group(1))
        gs_kind, gs = pdf.xref_get_key(form, "OR_GS")
        oc_kind, oc = pdf.xref_get_key(form, "OR_OC")
        if gs_kind != "xref" or oc_kind != "xref":
            return []
        color = tuple(float(v) for v in pdf.xref_get_key(form, "OR_Color")[1].strip("[]").split())
        ocg = int(oc.split()[0])
        out.append({"form": form, "name": pdf.xref_get_key(form, "OR_Name")[1], "color": color,
                    "opacity": float(pdf.xref_get_key(int(gs.split()[0]), "ca")[1]), "visible": ocg not in off,
                    "ocg": ocg})
    return out


def change(doc, pno: int, layers) -> None:
    """Apply new colour, opacity, visibility and order (bottom first) to an overlay page as one undo step.
    `layers` are entries from read(), edited and reordered."""
    pdf = doc.doc
    current = {x["ocg"]: x for x in read(pdf, pno)}
    if sorted(current) != sorted(x["ocg"] for x in layers):
        raise ValueError("The overlay has changed. Open the window again.")
    with undo_step(doc):
        for x in layers:
            form = current[x["ocg"]]["form"]
            matrix = [float(v) for v in pdf.xref_get_key(form, "OR_Matrix")[1].strip("[]").split()]
            box = pdf.xref_get_key(form, "BBox")[1].strip("[]").split()
            pdf.update_stream(form, _layer_stream(x["color"], float(box[2]), float(box[3]), matrix))
            pdf.xref_set_key(form, "OR_Color", f"[{_num(x['color'])}]")
            gs = int(pdf.xref_get_key(form, "OR_GS")[1].split()[0])
            for key in ("ca", "CA"):
                pdf.xref_set_key(gs, key, _num((float(x["opacity"]),)))
        stream = int(pdf.xref_get_key(pdf.page_xref(pno), PAGE_KEY + "/Stream")[1].split()[0])
        forms = [current[x["ocg"]]["form"] for x in layers]
        pdf.update_stream(stream, _page_stream(pdf, forms))
        pdf.xref_set_key(pdf.page_xref(pno), PAGE_KEY + "/Layers", f"[{' '.join(f'{f} 0 R' for f in forms)}]")
        set_visible(pdf, {x["ocg"]: x["visible"] for x in layers})
    reload(doc)


def reload(doc):
    """Read the document again from memory: MuPDF lists new or switched layers only then."""
    doc._reopen(doc._snapshot())          # with the scales, which reopening reads back


def set_visible(pdf: fitz.Document, states: dict) -> None:
    """Switch layers on or off in the file itself, so that it is saved."""
    config = pdf.get_layer(-1) or {}
    off = set(config.get("off", ()))
    for ocg, on in states.items():
        off.discard(ocg) if on else off.add(ocg)
    on = [x for x in pdf.get_ocgs() if x not in off]
    pdf.set_layer(-1, on=on, off=sorted(off))


# ---- lining up in a background process ----
def worker(sender, sources, pages):
    """sources: [(bytes, password)]; pages: [(source index, page)]. Sends one matrix (or None) per page after the first."""
    with sender:
        try:
            docs = []
            for data, password in sources:
                pdf = fitz.open("pdf", data)
                if (pdf.needs_pass or password) and not pdf.authenticate(password or ""):
                    raise PermissionError("Cannot unlock the document.")
                docs.append(pdf)
            base = docs[pages[0][0]][pages[0][1]]
            out = []
            for k, (source, pno) in enumerate(pages[1:]):
                sender.send(("progress", (k, len(pages) - 1)))
                found = align.auto(docs[source][pno], base)
                out.append(None if found is None else tuple(found))
            sender.send(("result", out))
        except Exception as exc:
            sender.send(("error", str(exc)))
