"""Edit what is printed on a page: change or delete a line of text; move, resize, replace or delete a picture.
Qt-free. Coordinates given and returned are those of the page as it is seen.

A line is taken out by MuPDF's redaction and written again at the same place. Pictures are changed in the content
stream where they are drawn, so what lies over them stays over them."""
from __future__ import annotations

import re
from typing import NamedTuple

import pymupdf as fitz

from . import contentstream as cs, erase
from ._util import undo_step
from .pdfobject import Name, Ref

MAX_TEXT, MAX_FILE, MAX_PIXELS, MAX_PICTURES = 2000, 40 * 2 ** 20, 50_000_000, 2000


STANDARD = {"helv": "Helvetica", "hebo": "Helvetica-Bold", "heit": "Helvetica-Oblique",
            "hebi": "Helvetica-BoldOblique", "tiro": "Times-Roman", "tibo": "Times-Bold", "tiit": "Times-Italic",
            "tibi": "Times-BoldItalic", "cour": "Courier", "cobo": "Courier-Bold", "coit": "Courier-Oblique",
            "cobi": "Courier-BoldOblique"}


class Line(NamedTuple):
    rect: tuple            # as seen
    text: str
    font: str              # as the PDF names it, without the subset prefix
    size: float
    color: tuple
    flags: int             # MuPDF's: 2 italic, 4 serif, 8 monospaced, 16 bold
    origin: tuple          # unrotated page coordinates, like direction, centres and width
    direction: tuple
    width: float
    centres: tuple
    mixed: bool
    hidden: bool


def lines(d, pno):
    """The lines of the page content (not of markups)."""
    d._check([pno])
    page = d._page(pno)
    flags = fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE
    data = fitz.TextPage(page.get_displaylist(annots=0).get_textpage(flags)).extractRAWDICT()
    back = page.derotation_matrix
    turn = fitz.Matrix(back.a, back.b, back.c, back.d, 0, 0)
    out = []
    for block in data["blocks"]:
        for line in block.get("lines", ()):
            spans = [s for s in line["spans"] if s["chars"]]
            text = "".join(c["c"] for s in spans for c in s["chars"])
            if not text.strip():
                continue
            main = max(spans, key=lambda s: len(s["chars"]))
            u = fitz.Point(line["dir"]) * turn
            origin = fitz.Point(spans[0]["chars"][0]["origin"]) * back
            boxes = [fitz.Rect(c["bbox"]) * back for s in spans for c in s["chars"]]
            centres = tuple(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) for r in boxes)
            whole = fitz.Rect(boxes[0])
            for r in boxes[1:]:
                whole |= r
            color = main["color"]
            out.append(Line(tuple(line["bbox"]), text[:MAX_TEXT], main["font"], main["size"],
                            ((color >> 16 & 255) / 255, (color >> 8 & 255) / 255, (color & 255) / 255),
                            main["flags"], tuple(origin), tuple(u),
                            whole.width if abs(u.x) >= abs(u.y) else whole.height, centres,
                            len({(s["font"], round(s["size"], 1), s["color"]) for s in spans}) > 1,
                            all(s.get("alpha", 255) == 0 for s in spans)))
    return out


def _similar(line):
    """The standard font nearest to a line's."""
    name = line.font.lower()
    bold = bool(line.flags & 16) or "bold" in name
    italic = bool(line.flags & 2) or "italic" in name or "oblique" in name
    if line.flags & 8 or "courier" in name or "mono" in name:
        family = ("cour", "cobo", "coit", "cobi")
    elif "times" in name or (line.flags & 4 and "helvetica" not in name and "arial" not in name):
        family = ("tiro", "tibo", "tiit", "tibi")
    else:
        family = ("helv", "hebo", "heit", "hebi")
    return family[bold + 2 * italic]



def _is_embedded(page, line):
    return any(ext != "n/a" and _plain(base) == _plain(line.font) for _x, ext, _t, base, *_r in
               page.get_fonts(full=True))


def _covers(font, text):
    """Whether every letter leaves ink. A subset font can keep a letter's number and drop its shape."""
    letters = [c for c in set(text) if not c.isspace()]
    if not all(font.has_glyph(ord(c)) for c in letters):
        return False
    with fitz.open() as probe:
        for c in letters[:200]:
            page = probe.new_page(width=60, height=60)
            writer = fitz.TextWriter(page.rect)
            writer.append((10, 45), c, font=font, fontsize=30)
            writer.write_text(page)
            if page.get_pixmap(colorspace=fitz.csGRAY).is_unicolor:
                return False
    return True


def _plain(name):
    return re.sub(r"[^a-z0-9]", "", name.split("+", 1)[-1].lower())


def _standard_text(pdf, page_xref, matrix, origin, direction, squeeze, text, size, color, font):
    """Write with a font every reader has (no font file). `matrix` leads to the content stream's coordinates."""
    start = fitz.Point(origin) * matrix
    along = fitz.Point(fitz.Point(origin) + direction) * matrix - start
    ux, uy = along.x / (abs(along) or 1), along.y / (abs(along) or 1)
    ref = pdf.get_new_xref()
    pdf.update_object(ref, f"<</Type/Font/Subtype/Type1/BaseFont/{font}/Encoding/WinAnsiEncoding>>")
    name = f"ORF{ref}"
    cs.own_resources(pdf, page_xref, Font={name: Ref(ref)})
    before, after = cs.balance(cs.operations(cs.read_contents(pdf, page_xref)))
    write = (f"{'Q ' * after}\nQ\nq BT /{name} {cs.num(size)} Tf {cs.num(*color)} rg "
             f"{cs.num(squeeze * ux, squeeze * uy, -uy, ux, start.x, start.y)} Tm "
             f"<{text.encode('cp1252').hex()}> Tj ET Q")
    cs.set_contents(pdf, page_xref, [cs.new_stream(pdf, f"q {'q ' * before}".encode()),
                                     *cs.contents_of(pdf, page_xref), cs.new_stream(pdf, write.encode())])


def _cp1252(text):
    try:
        text.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


def font_for(d, pno, line, text):
    """(font to write `text` with, its name, whether it is the line's own). Missing letters are the reason for
    another font: an embedded subset often holds only the letters that were used."""
    pdf = d.doc
    for xref, ext, _type, base, *_rest in d._page(pno).get_fonts(full=True):
        if _plain(base) != _plain(line.font):
            continue
        try:
            if ext == "n/a":                                        # a standard font the reader provides
                code = {"Helvetica": "helv", "Times-Roman": "tiro", "Courier": "cour"}.get(line.font.split("-")[0])
                code = _similar(line) if code or line.font.startswith(("Helvetica", "Times", "Courier")) else None
                if code and all(ord(c) < 256 for c in text):
                    return fitz.Font(code), line.font, True
                continue
            buffer = pdf.extract_font(xref)[3]
            if buffer:
                font = fitz.Font(fontbuffer=buffer)
                if _covers(font, text):
                    return font, line.font, True
        except (RuntimeError, ValueError):
            continue
    code = _similar(line)
    font = fitz.Font(code)
    return font, font.name, False


def _blank_scratch(pdf, page_xref):
    """A scratch page with the page's content, neither rotated nor cropped."""
    scratch = erase._scratch(pdf, page_xref)
    pdf.xref_set_key(scratch, "Rotate", "0")
    pdf.xref_set_key(scratch, "CropBox", "null")
    return scratch


def _copy_back(pdf, scratch, page_xref):
    for key in ("Contents", "Resources"):
        kind, value = pdf.xref_get_key(scratch, key)
        pdf.xref_set_key(page_xref, key, value if kind != "null" else "null")


def replace_text(d, pno, line, text, *, force=False):
    """Write `text` instead of a line; an empty text deletes it. One undo step. Returns (font name, own font)."""
    cs.check_signed(d, force)
    text = " ".join(str(text).split("\n"))
    if len(text) > MAX_TEXT:
        raise ValueError("That text is too long for one line.")
    if line.hidden:
        raise ValueError("This is the hidden text of a scanned page. Erase the area and add a text box instead.")
    if line not in lines(d, pno):
        raise ValueError("That line has changed. Choose it again.")
    font, name, own = font_for(d, pno, line, text or " ")
    pdf = d.doc
    embedded = _is_embedded(d._page(pno), line)
    with undo_step(d, label="Edit page text" if text else "Delete page text"):
        page_xref = pdf.page_xref(pno)
        matrix = cs.pdf_matrix(d._page(pno))
        # how much the original was squeezed or stretched, to do the same
        squeeze = 1.0
        if own and font.text_length(line.text, line.size):
            squeeze = min(max(line.width / font.text_length(line.text.rstrip(), line.size), 0.6), 1.6)
        _blank_scratch(pdf, page_xref)
        d._invalidate_pages()
        page = pdf[len(pdf) - 1]
        box = page.mediabox
        flat = cs.pdf_matrix(page)
        # from the page's unrotated coordinates to the scratch page's
        over = matrix * ~flat
        for x, y in line.centres:
            p = fitz.Point(x, y) * over
            page.add_redact_annot(fitz.Rect(p.x - 0.05, p.y - 0.05, p.x + 0.05, p.y + 0.05), fill=False, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                              text=fitz.PDF_REDACT_TEXT_REMOVE)
        code = None if own and embedded else _similar(line)
        standard = bool(text) and code is not None and _cp1252(text)
        if text and not standard:
            origin = fitz.Point(line.origin) * over
            ux, uy = line.direction
            writer = fitz.TextWriter(fitz.Rect(0, 0, box.width, box.height))
            writer.append(origin, text, font=font, fontsize=line.size)
            turned = fitz.Matrix(squeeze, 1) * fitz.Matrix(ux, uy, -uy, ux, 0, 0)
            writer.write_text(page, color=line.color, morph=(origin, turned))
        _copy_back(pdf, page.xref, page_xref)
        page = None
        pdf.delete_page(len(pdf) - 1)
        if standard:
            _standard_text(pdf, page_xref, matrix, line.origin, line.direction, squeeze, text, line.size, line.color,
                           STANDARD[code])
    d._invalidate_pages()
    return name, own


# --- pictures --------------------------------------------------------------------------------------------------------
class Picture(NamedTuple):
    index: int             # in the order they are drawn
    rect: tuple            # as seen
    inline: bool


def _walk(pdf, data, res, ctm, found, depth):
    """Every place a picture is drawn: (op, operations, ctm, form chain)."""
    forms = cs.category(pdf, res, "XObject")
    stack = []
    for op in cs.operations(data):
        a = op.args
        if op.name == "q":
            stack.append(ctm)
        elif op.name == "Q" and stack:
            ctm = stack.pop()
        elif op.name == "cm" and len(a) == 6 and all(isinstance(v, float) for v in a):
            ctm = fitz.Matrix(*a) * ctm
        elif op.name == "BI":
            found.append((op, ctm, ()))
        elif op.name == "Do" and a and isinstance(a[-1], Name):
            ref = forms.get(str(a[-1]))
            if not isinstance(ref, Ref):
                continue
            kind = pdf.xref_get_key(ref.num, "Subtype")[1]
            if kind == "/Image":
                found.append((op, ctm, ()))
            elif kind == "/Form" and depth < 12:
                matrix = cs.parse(cs.resolved(pdf, ref.num, "Matrix"), [])
                inner = (fitz.Matrix(*matrix) if len(matrix) == 6 else fitz.Matrix(1, 1)) * ctm
                own = cs.resolved(pdf, ref.num, "Resources")
                below = []
                _walk(pdf, pdf.xref_stream(ref.num) or b"", cs.parse(own, {}) if own else res, inner, below, depth + 1)
                found += [(o, m, ((op, ref.num), *chain)) for o, m, chain in below]
        if len(found) > MAX_PICTURES:
            raise ValueError("This page draws too many pictures to edit.")


def _found(d, pno):
    pdf = d.doc
    xref = pdf.page_xref(pno)
    found = []
    _walk(pdf, cs.read_contents(pdf, xref), cs.parse(cs.page_resources(pdf, xref), {}), fitz.Matrix(1, 1), found, 0)
    return found


def _box_of(ctm):
    corners = [fitz.Point(x, y) * ctm for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
    return fitz.Rect(min(p.x for p in corners), min(p.y for p in corners),
                     max(p.x for p in corners), max(p.y for p in corners))


def pictures(d, pno):
    d._check([pno])
    page = d._page(pno)
    view = ~cs.pdf_matrix(page) * page.rotation_matrix
    return [Picture(i, tuple((_box_of(ctm) * view).normalize()), op.name == "BI")
            for i, (op, ctm, _chain) in enumerate(_found(d, pno))]


def _image_xobject(pdf, data):
    """A new image object from a picture file's bytes, with its pixel size."""
    if len(data) > MAX_FILE:
        raise ValueError("That picture file is too large.")
    try:
        with fitz.open(stream=data) as probe:
            if probe.is_pdf:
                raise ValueError("Choose a picture file, not a PDF.")
        pix = fitz.Pixmap(data)
    except (RuntimeError, fitz.FileDataError) as e:
        raise ValueError("That file is not a picture OpenRevu can read.") from e
    if pix.width * pix.height > MAX_PIXELS:
        raise ValueError("That picture has too many pixels.")
    pdf.new_page(-1)
    page = pdf[len(pdf) - 1]
    xref = page.insert_image(page.rect, stream=data)
    page = None
    pdf.delete_page(len(pdf) - 1)
    return xref, pix.width, pix.height


def _rewrite(pdf, data, res, chain, target, new_bytes, added):
    """`data` with one operator replaced, making private copies of the forms on the way. -> (data, resources)"""
    if not chain:
        res = dict(res, XObject={**cs.category(pdf, res, "XObject"), **added}) if added else res
        data = cs.splice(data, {(target.start, target.end): new_bytes})
        gone = {str(target.args[-1])} if target.name == "Do" else set()
        return data, cs.prune(pdf, res, data, gone)
    (op, form), rest = chain[0], chain[1:]
    own = cs.resolved(pdf, form, "Resources")
    inner_res = cs.parse(own, {}) if own else res
    inner, inner_res = _rewrite(pdf, pdf.xref_stream(form) or b"", inner_res, rest, target, new_bytes, added)
    new = pdf.get_new_xref()
    pdf.update_object(new, pdf.xref_object(form, compressed=True))
    pdf.update_stream(new, inner, new=1)
    pdf.xref_set_key(new, "Resources", cs.source(inner_res))
    name = f"ORPc{new}"
    res = dict(res, XObject={**cs.category(pdf, res, "XObject"), name: Ref(new)})
    data = cs.splice(data, {(op.start, op.end): f"/{name} Do".encode()})
    return data, cs.prune(pdf, res, data, {str(op.args[-1])})


def change_picture(d, pno, index, *, rect=None, image=None, delete=False, force=False):
    """Move or resize a picture (`rect`, as seen), replace it (`image`: the bytes of a picture file, fitted into
    the same place) or delete it. One undo step."""
    cs.check_signed(d, force)
    d._check([pno])
    found = _found(d, pno)
    if not 0 <= index < len(found):
        raise ValueError("That picture is no longer there.")
    op, ctm, chain = found[index]
    pdf = d.doc
    label = "Delete picture" if delete else "Replace picture" if image is not None else "Move picture"
    with undo_step(d, label=label):
        page_xref = pdf.page_xref(pno)
        page = d._page(pno)
        data = cs.read_contents(pdf, page_xref)
        original = (data if not chain else pdf.xref_stream(chain[-1][1]))[op.start:op.end]
        added, new = {}, original
        if delete:
            new = b""
        else:
            matrix = fitz.Matrix(1, 1)                 # applied to the unit square before the picture's own matrix
            if image is not None:
                xref, width, height = _image_xobject(pdf, image)
                box_w = (fitz.Point(1, 0) * ctm - fitz.Point(0, 0) * ctm)
                box_h = (fitz.Point(0, 1) * ctm - fitz.Point(0, 0) * ctm)
                ratio = (width / height) / ((abs(box_w) or 1) / (abs(box_h) or 1))
                sx, sy = min(ratio, 1), min(1 / ratio, 1)
                matrix = fitz.Matrix(sx, 0, 0, sy, (1 - sx) / 2, (1 - sy) / 2)
                added = {f"ORIm{xref}": Ref(xref)}
                new = f"/ORIm{xref} Do".encode()
                page_xref, page = pdf.page_xref(pno), None
            if rect is not None:
                target = fitz.Rect(rect).normalize()
                if target.width < 2 or target.height < 2 or max(target) > 1e6 or min(target) < -1e6:
                    raise ValueError("A picture needs some width and some height.")
                page = d._page(pno)
                to_pdf = page.derotation_matrix * cs.pdf_matrix(page)
                target = (target * to_pdf).normalize()
                old = _box_of(ctm)
                if not old.width or not old.height:
                    raise ValueError("This picture cannot be moved.")
                move = (fitz.Matrix(1, 0, 0, 1, -old.x0, -old.y0) * fitz.Matrix(target.width / old.width,
                                                                              target.height / old.height)
                        * fitz.Matrix(1, 0, 0, 1, target.x0, target.y0))
                inverse = fitz.Matrix(ctm)
                if inverse.invert():
                    raise ValueError("This picture cannot be moved.")
                matrix = matrix * ctm * move * inverse
            new = f"q {cs.num(*matrix)} cm ".encode() + new + b" Q"
        res = cs.parse(cs.page_resources(pdf, page_xref), {})
        changed, res = _rewrite(pdf, data, res, chain, op, new, added)
        cs.set_contents(pdf, page_xref, [cs.new_stream(pdf, changed)])
        pdf.xref_set_key(page_xref, "Resources", cs.source(res))
    d._invalidate_pages()
