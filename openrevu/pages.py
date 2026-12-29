"""Page- and document-level operations mixed into Document."""
from __future__ import annotations

import datetime
import os
import re
import secrets
import shutil

import pymupdf as fitz  # PyMuPDF

from . import markup_rich, pdfmeasure
from ._util import mutates


def parse_pages(text: str, n: int) -> list[int]:
    """'1-3,5' -> [0,1,2,4] (1-based input, validated against n)."""
    out: list[int] = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a), int(b)
        else:
            lo = hi = int(part)
        if not 1 <= lo <= hi <= n:
            raise ValueError(f"page range {part!r} outside 1-{n}")
        out += range(lo - 1, hi)
    if not out:
        raise ValueError("no pages given")
    return list(dict.fromkeys(out))


# ---- grayscale: low-level PDF object helpers ----
_REF = re.compile(r"\b(\d+) (\d+) R\b")
_NUM = r"(-?(?:\d+\.?\d*|\.\d+))"
_PLAIN_FONTS = ("/Type0", "/Type1", "/MMType1", "/TrueType", "/CIDFontType0", "/CIDFontType2")


def _refs(src):
    return [int(m[1]) for m in _REF.finditer(src)]


def _leaf(doc, x):
    """Objects recolouring never edits in place (so they are neither searched nor copied)."""
    sub, kind = doc.xref_get_key(x, "Subtype")[1], doc.xref_get_key(x, "Type")[1]
    return sub == "/Image" or sub in _PLAIN_FONTS or kind in ("/Page", "/Pages", "/OCG", "/OCMD")


def _has_tiling(doc, src, clean):
    """True if a tiling pattern is reachable from this PDF source text. `clean` caches objects already searched."""
    seen, todo = set(), _refs(src)
    while todo:
        x = todo.pop()
        if x in seen or x in clean:
            continue
        seen.add(x)
        if not _leaf(doc, x):
            if doc.xref_get_key(x, "PatternType")[1] == "1":
                return True
            todo += _refs(doc.xref_object(x, compressed=True))
    clean |= seen
    return False


def _private(doc, src, memo):
    """Deep-copy every editable object referenced in `src`; return the source pointing at the copies."""
    def clone(m):
        x = int(m[1])
        if x not in memo:
            if _leaf(doc, x):
                return m[0]
            new = memo[x] = doc.get_new_xref()
            doc.update_object(new, "<<>>")
            # not Document.xref_copy: it strips the parentheses from string values such as /LastModified
            doc.update_object(new, doc.xref_object(x, compressed=True))
            if doc.xref_is_stream(x):
                doc.update_stream(new, doc.xref_stream_raw(x), new=True, compress=False)
                for k in ("Filter", "DecodeParms"):               # update_stream drops them
                    t, v = doc.xref_get_key(x, k)
                    if t != "null":
                        doc.xref_set_key(new, k, v)
            keys = doc.xref_get_keys(new)
            for k in keys:
                t, v = doc.xref_get_key(new, k)
                if t in ("xref", "array", "dict"):
                    nv = _private(doc, v, memo)
                    if nv != v:
                        doc.xref_set_key(new, k, nv)
            if not keys:                                          # an array or other non-dictionary object
                doc.update_object(new, _private(doc, doc.xref_object(x, compressed=True), memo))
        return f"{memo[x]} 0 R"
    return _REF.sub(clone, src)


def _resolved(doc, xref, key):
    """PDF source of a dictionary entry, following one indirect reference."""
    t, v = doc.xref_get_key(xref, key)
    return doc.xref_object(_refs(v)[0], compressed=True) if t == "xref" else (v if t != "null" else "")


def _page_resources(doc, xref):
    """The page's effective (possibly inherited) resource dictionary, as source text."""
    while True:
        src = _resolved(doc, xref, "Resources")
        if src:
            return src
        t, v = doc.xref_get_key(xref, "Parent")
        if t != "xref":
            return "<<>>"
        xref = _refs(v)[0]


def _annot_xrefs(doc, page_xref):
    return _refs(_resolved(doc, page_xref, "Annots"))


def _appearances(doc, annot_xref):
    """Every appearance stream (normal, down, rollover, all states) of an annotation or widget."""
    seen, out, todo = set(), [], _refs(doc.xref_get_key(annot_xref, "AP")[1])
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        if doc.xref_is_stream(x):
            out.append(x)
        else:
            todo += _refs(doc.xref_object(x, compressed=True))
    return out


def _scratch_recolor(doc, contents, resources):
    """Run MuPDF's recolour on the throw-away last page, so no annotation or cached page object takes part.
    Returns the new (Contents, Resources) source."""
    xref = doc.page_xref(len(doc) - 1)
    doc.xref_set_key(xref, "Resources", resources)
    doc.xref_set_key(xref, "Contents", contents)
    doc[-1].recolor(1)
    return doc.xref_get_key(xref, "Contents")[1], doc.xref_get_key(xref, "Resources")[1]


def _new_stream(doc, data):
    x = doc.get_new_xref()
    doc.update_object(x, "<<>>")
    doc.update_stream(x, data)
    return x


def _desaturate_overlay(doc, pno):
    """Vector fallback for pages with tiling patterns (which MuPDF's recolour turns into solid fills): paint white
    over the page content in the Color blend mode. The content is untouched and looks gray."""
    pg = doc[pno]
    push, pop = pg._count_q_balance()
    box, xref = pg.mediabox, pg.xref
    res = doc.get_new_xref()
    doc.update_object(res, _page_resources(doc, xref))
    states = _resolved(doc, res, "ExtGState") or "<<>>"
    doc.xref_set_key(res, "ExtGState", states[:states.rindex(">>")] + "/ORGray<</Type/ExtGState/BM/Color/ca 1>>>>")
    doc.xref_set_key(xref, "Resources", doc.xref_object(res, compressed=True))
    old = " ".join(f"{x} 0 R" for x in pg.get_contents())
    head = _new_stream(doc, b"q\n" * (push + 1))
    tail = _new_stream(doc, b"\nQ" * (pop + 1) + f"\nq /ORGray gs 1 g {box.x0:g} {box.y0:g} {box.width:g} {box.height:g} "
                            "re f Q\n".encode())
    doc.xref_set_key(xref, "Contents", f"[{head} 0 R {old} {tail} 0 R]")
    doc.xref_set_key(xref, "Group", "<</S/Transparency/CS/DeviceRGB>>")


def _gray_value(comps):
    """Gray level of an RGB or CMYK colour, by the same conversion MuPDF uses for page content."""
    pix = fitz.Pixmap(fitz.csRGB if len(comps) == 3 else fitz.csCMYK, fitz.IRect(0, 0, 1, 1), False)
    pix.set_rect(pix.irect, [round(min(max(c, 0), 1) * 255) for c in comps])
    return round(fitz.Pixmap(fitz.csGRAY, pix).pixel(0, 0)[0] / 255, 4)


def _gray_array(doc, xref, key):
    t, v = doc.xref_get_key(xref, key)
    if t == "xref":
        v = doc.xref_object(_refs(v)[0], compressed=True)
    comps = [float(n) for n in re.findall(_NUM, v)] if v.startswith("[") else []
    if len(comps) in (3, 4):
        g = _gray_value(comps)
        doc.xref_set_key(xref, key, f"[{g:g} {g:g} {g:g}]")


def _gray_strings(doc, xref):
    """Default appearance (DA) and rich text style (DS, RC) colours."""
    def ops(m):
        g = _gray_value([float(v) for v in m.groups()[:-1]])
        return f"{g:g} {g:g} {g:g} {'rg' if m[m.lastindex].islower() else 'RG'}"

    def hexa(m):
        g = round(_gray_value([int(m[1][i:i + 2], 16) / 255 for i in (0, 2, 4)]) * 255)
        return "#" + f"{g:02X}" * 3

    s = r"\s+"
    for key in ("DA", "DS", "RC"):
        t, v = doc.xref_get_key(xref, key)
        if t != "string":
            continue
        new = re.sub(s.join([_NUM] * 3) + s + r"(rg|RG)\b", ops, v)
        new = re.sub(s.join([_NUM] * 4) + s + r"(k|K)\b", ops, new)
        new = re.sub(r"#([0-9a-fA-F]{6})\b", hexa, new)
        if new != v:
            doc.xref_set_key(xref, key, fitz.get_pdf_str(new))
    markup_rich.gray(doc, xref, _gray_value)


def _gray_keys(doc, xref):
    """Gray the colour entries an appearance would be regenerated from."""
    for key in ("C", "IC"):
        _gray_array(doc, xref, key)
    t, v = doc.xref_get_key(xref, "MK")
    for key in ("BG", "BC"):
        if t == "xref":
            _gray_array(doc, _refs(v)[0], key)
        elif t == "dict" and f"/{key}" in v:
            _gray_array(doc, xref, f"MK/{key}")
    if doc.xref_get_key(xref, "Subtype")[1] == "/Widget":
        _own_da(doc, xref)
    _gray_strings(doc, xref)


def _own_da(doc, xref):
    """Give a widget its own copy of an inherited default appearance: the parent field and the form default may
    serve widgets on pages that are not being converted."""
    node, seen = xref, set()
    while doc.xref_get_key(node, "DA")[0] != "string":
        t, v = doc.xref_get_key(node, "Parent")
        if t != "xref" or node in seen:
            t, v = doc.xref_get_key(doc.pdf_catalog(), "AcroForm")
            t, v = doc.xref_get_key(_refs(v)[0], "DA") if t == "xref" else doc.xref_get_key(doc.pdf_catalog(), "AcroForm/DA")
            break
        seen.add(node)
        node = _refs(v)[0]
    else:
        t, v = doc.xref_get_key(node, "DA")
    if t == "string":
        doc.xref_set_key(xref, "DA", fitz.get_pdf_str(v))


class PageOps:
    # ---- helpers ----
    def _remap_scales(self, mapping: dict):
        """mapping: old page index -> new index (missing = page removed)."""
        self.page_scales = {mapping[k]: v for k, v in self.page_scales.items() if k in mapping}
        self.viewports = [(mapping[p], r, sc) for p, r, sc in self.viewports if p in mapping]
        self._invalidate_pages()

    def _transform_viewports(self, pno, matrix):
        self._vp_state = None  # even a page with no details needs a new page-scale BBox
        self.viewports = [(p, r * matrix if p == pno else r, sc) for p, r, sc in self.viewports]

    def _check(self, pnos):
        for p in pnos:
            if not 0 <= p < len(self.doc):
                raise IndexError(f"page {p} out of range")

    # ---- page management ----
    @mutates
    def insert_blank(self, at=None, width=612, height=792):
        at = len(self.doc) if at is None else at
        n = len(self.doc)
        self.doc.new_page(pno=at, width=width, height=height)
        self._remap_scales({i: i + (i >= at) for i in range(n)})

    @mutates
    def delete_pages(self, pnos):
        pnos = sorted(set(pnos))
        self._check(pnos)
        if len(pnos) >= len(self.doc):
            raise ValueError("cannot delete every page")
        n = len(self.doc)
        self.doc.delete_pages(pnos)
        keep = [i for i in range(n) if i not in pnos]
        self._remap_scales({old: new for new, old in enumerate(keep)})
        from .page_clip import _prune_fields       # imported here: page_clip imports core, which imports this
        _prune_fields(self.doc)                    # no form fields left behind without a page

    @mutates
    def rotate_pages(self, pnos, degrees):
        if degrees % 90:
            raise ValueError("rotation must be a multiple of 90")
        self._check(pnos)
        for p in pnos:
            pg = self._page(p)
            old = pg.derotation_matrix
            pg.set_rotation((pg.rotation + degrees) % 360)
            self._transform_viewports(p, old * pg.rotation_matrix)

    @mutates
    def move_page(self, src, dst):
        self._check([src, dst])
        n = len(self.doc)
        order = [i for i in range(n) if i != src]
        order.insert(dst, src)
        self._arrange(order)

    @mutates
    def reorder(self, order):
        if sorted(order) != list(range(len(self.doc))):
            raise ValueError("order must be a permutation of all pages")
        self._arrange(list(order))

    def _arrange(self, order):
        """Put the pages in `order` (old page numbers). Not Document.select: it drops the form fields, page labels
        and assemblies of a PDF."""
        from .page_clip import _reorder
        _reorder(self, order)

    @mutates
    def crop_page(self, pno, rect):
        """Crop to rect given in visual page coordinates (relative to the currently visible area)."""
        self._check([pno])
        pg = self._page(pno)
        r = self._ru(pno, fitz.Rect(rect) & pg.rect)
        if r.is_empty or r.width < 1 or r.height < 1:
            raise ValueError("crop rectangle outside page")
        cb = pg.cropbox
        old = ~pdfmeasure.pdf_to_visual(pg)
        pg.set_cropbox(fitz.Rect(r.x0 + cb.x0, r.y0 + cb.y0, r.x1 + cb.x0, r.y1 + cb.y0))
        self._transform_viewports(pno, old * pdfmeasure.pdf_to_visual(pg))

    @mutates
    def insert_pdf(self, path, at=None, pages=None, password=None):
        from .sheets import copy_records
        n = len(self.doc)
        first = n if at is None else at
        with self._open(path) as src:
            if src.needs_pass and not src.authenticate(password or ""):
                raise PermissionError("source PDF is encrypted")
            selected = range(len(src)) if pages is None else list(pages)
            if any(not 0 <= q < len(src) for q in selected):
                raise IndexError(f"the source PDF has {len(src)} pages; asked for {sorted(selected)}")
            k = len(selected)
            default, scales, details, *_, explicit = self._read_scales(src)
            if pages is None:
                self.doc.insert_pdf(src, start_at=first)
            else:
                for i, p in enumerate(selected, first):
                    self.doc.insert_pdf(src, from_page=p, to_page=p, start_at=i)
            copy_records(src, selected, self.doc, first)
            pdfmeasure.copy_viewports(src, selected, self.doc, first)
        self._remap_scales({i: i + (k if i >= first else 0) for i in range(n)})
        for i, p in enumerate(selected, first):
            if p in scales or (explicit and (default != self.default_scale or not self.default_scale_explicit)):
                self.page_scales[i] = scales.get(p, default)
            self.viewports.extend((i, r, sc) for q, r, sc in details if q == p)
        return k

    @mutates
    def insert_image_page(self, image_path, at=None):
        at = len(self.doc) if at is None else at
        img = fitz.open(image_path)
        pdfbytes = img.convert_to_pdf()
        src = fitz.open("pdf", pdfbytes)
        n = len(self.doc)
        self.doc.insert_pdf(src, start_at=at)
        self._remap_scales({i: i + (i >= at) for i in range(n)})

    def extract_pages(self, pnos, out_path):
        self._check(pnos)
        from .sheets import copy_records
        out = fitz.open()
        for p in pnos:
            out.insert_pdf(self.doc, from_page=p, to_page=p)
        copy_records(self.doc, pnos, out, 0)
        pdfmeasure.copy_viewports(self.doc, pnos, out, 0)
        self._write_settings(out, list(pnos))      # scales, viewports, custom columns, and the unit style go with the pages
        out.save(out_path, garbage=3, deflate=True, **self._encryption_kwargs())   # a protected document stays protected
        return out_path

    def split(self, out_dir, every=None, ranges=None, prefix="part"):
        """Split into files: every N pages, or explicit inclusive ranges [(first,last), ...]."""
        n = len(self.doc)
        if ranges is None:
            if not every or every < 1:
                raise ValueError("give every>=1 or ranges")
            ranges = [(i, min(i + every, n) - 1) for i in range(0, n, every)]
        os.makedirs(out_dir, exist_ok=True)
        outs = []
        for i, (a, b) in enumerate(ranges, 1):
            if not 0 <= a <= b < n:
                raise IndexError(f"bad range {(a, b)}")
            outs.append(self.extract_pages(list(range(a, b + 1)), os.path.join(out_dir, f"{prefix}_{i:03d}.pdf")))
        return outs

    @classmethod
    def from_images(cls, paths):
        d = cls()
        for p in paths:
            d.doc.insert_pdf(fitz.open("pdf", fitz.open(p).convert_to_pdf()))
        return d

    # ---- navigation: bookmarks, links, labels ----
    def toc(self):
        return self.doc.get_toc()

    @mutates
    def set_toc(self, toc):
        self.doc.set_toc(toc)

    @mutates
    def add_bookmark(self, title, pno, level=1):
        from . import bookmarks
        self._check([pno])
        bookmarks.add(self, title, {"kind": "page", "page": pno}, level)

    @mutates
    def add_link_uri(self, pno, rect, uri):
        self._page(pno).insert_link({"kind": fitz.LINK_URI, "from": self._ru(pno, rect), "uri": uri})

    @mutates
    def add_link_goto(self, pno, rect, target_page):
        self._check([target_page])
        self._page(pno).insert_link({"kind": fitz.LINK_GOTO, "from": self._ru(pno, rect), "page": target_page})

    def links(self, pno):
        # PyMuPDF's in-memory link list lags behind insert_link on a modified page; a serialized copy is exact.
        # The copy is rebuilt only when the document has changed.
        if self._link_doc is None or self._link_rev != self.revision:
            self._link_doc, self._link_rev = fitz.open("pdf", self.doc.tobytes()), self.revision
        return self._link_doc[pno].get_links()

    @mutates
    def set_page_labels(self, rules):
        """rules: [{'startpage':0,'prefix':'A-','style':'D','firstpagenum':1}, ...]"""
        self.doc.set_page_labels(rules)

    def page_label(self, pno):
        return self._page(pno).get_label()

    # ---- text: search / OCR ----
    def search(self, text, pages=None):
        out = []
        for p in (range(len(self.doc)) if pages is None else pages):
            out += [(p, self._rv(p, r)) for r in self.doc[p].search_for(text)]
        return out

    def page_text(self, pno):
        return self._page(pno).get_text()

    @staticmethod
    def ocr_available() -> bool:
        """True if the tesseract binary is on PATH; also locates its language data when TESSDATA_PREFIX is unset."""
        exe = shutil.which("tesseract")
        if exe and not os.environ.get("TESSDATA_PREFIX"):
            root = os.path.dirname(os.path.dirname(os.path.realpath(exe)))
            for cand in (os.path.join(root, "share", "tessdata"), "/usr/share/tesseract-ocr/5/tessdata",
                         "/usr/share/tesseract-ocr/4.00/tessdata", "/usr/share/tessdata"):
                if os.path.isdir(cand):
                    os.environ["TESSDATA_PREFIX"] = cand
                    break
        return exe is not None

    @mutates
    def ocr(self, language="eng", dpi=300, pages=None):
        """Add an invisible text layer to scanned pages (needs the tesseract binary)."""
        if not self.ocr_available():
            raise RuntimeError("OCR needs the 'tesseract' binary installed and on PATH")
        done = 0
        for p in (range(len(self.doc)) if pages is None else pages):
            pg = self.doc[p]
            if pg.get_text().strip():
                continue
            tp = pg.get_textpage_ocr(language=language, dpi=dpi, full=True)
            for x0, y0, x1, y1, w, *_ in pg.get_text("words", textpage=tp):
                pg.insert_text((x0, y1), w, fontsize=max(1, y1 - y0), render_mode=3)
            done += 1
        return done

    # ---- stamping the whole document ----
    @mutates
    def watermark(self, text, pages=None, color=(0.7, 0.7, 0.7), opacity=0.3, fontsize=64, angle=45):
        from . import pagemarks
        group = pagemarks.new_group(self)
        settings = dict(text=text, color=list(color), opacity=opacity, fontsize=fontsize, angle=angle)
        for p in (range(len(self.doc)) if pages is None else pages):
            with pagemarks.tag(self, p, group, "watermark", settings):
                pg = self.doc[p]
                c = self._tu(p, (pg.rect.width / 2, pg.rect.height / 2))  # centre in API (unrotated) space
                w = fitz.get_text_length(text, "helv", fontsize)
                pg.insert_text((c.x - w / 2, c.y + fontsize / 3), text, fontsize=fontsize, fontname="helv", color=color,
                               fill_opacity=opacity, stroke_opacity=opacity,
                               morph=(c, fitz.Matrix(-(angle + pg.rotation))))

    @mutates
    def watermark_image(self, image_path, pages=None, opacity=0.3, scale=0.6):
        from . import pagemarks
        group = pagemarks.new_group(self)
        for p in (range(len(self.doc)) if pages is None else pages):
            with pagemarks.tag(self, p, group, "watermark_image", dict(opacity=opacity, scale=scale)):
                pg = self.doc[p]
                w, h = pg.rect.width * scale, pg.rect.height * scale
                c = fitz.Point(pg.rect.width / 2, pg.rect.height / 2)
                box = self._ru(p, fitz.Rect(c.x - w / 2, c.y - h / 2, c.x + w / 2, c.y + h / 2))
                pg.insert_image(box, filename=image_path, overlay=True, keep_proportion=True, rotate=pg.rotation)

    def _put_text(self, pno, x, y, text, fontsize, fontname="helv"):
        """Insert upright text with its baseline start at visual point (x, y)."""
        pg = self._page(pno)
        pg.insert_text(self._tu(pno, (x, y)), text, fontsize=fontsize, fontname=fontname, rotate=pg.rotation)

    @mutates
    def header_footer(self, header=("", "", ""), footer=("", "", ""), fontsize=9, margin=24, pages=None, name=""):
        """Tokens: {page} {pages} {date} {name}. Triples are (left, centre, right)."""
        n, today = len(self.doc), datetime.date.today().isoformat()
        font = fitz.Font("helv")
        from . import pagemarks
        group = pagemarks.new_group(self)
        settings = dict(header=list(header), footer=list(footer), fontsize=fontsize, margin=margin, name=name)
        for p in (range(n) if pages is None else pages):
            r = self.doc[p].rect

            def put(texts, y):
                for t, align in zip(texts, (0, 1, 2)):
                    t = t.replace("{page}", str(p + 1)).replace("{pages}", str(n)).replace("{date}", today).replace("{name}", name)
                    if not t:
                        continue
                    w = font.text_length(t, fontsize)
                    x = (margin, (r.width - w) / 2, r.width - margin - w)[align]
                    self._put_text(p, x, y, t, fontsize)

            with pagemarks.tag(self, p, group, "header_footer", settings):
                put(header, margin)
                put(footer, r.height - margin + fontsize)

    @mutates
    def bates(self, prefix="", start=1, digits=6, pages=None, position="br"):
        from . import pagemarks
        n, group = len(self.doc), pagemarks.new_group(self)
        for i, p in enumerate(range(n) if pages is None else pages):
            r = self.doc[p].rect
            t = f"{prefix}{start + i:0{digits}d}"
            w = fitz.Font("helv").text_length(t, 10)
            x = r.width - 24 - w if "r" in position else 24
            y = r.height - 18 if "b" in position else 28
            settings = dict(prefix=prefix, number=start + i, digits=digits, position=position)
            with pagemarks.tag(self, p, group, "bates", settings):
                self._put_text(p, x, y, t, 10)

    # ---- redaction / flatten / security ----
    @mutates
    def mark_redaction(self, pno, rect, fill=(0, 0, 0)):
        self._page(pno).add_redact_annot(self._ru(pno, rect), fill=fill)

    @mutates
    def mark_redaction_text(self, text, fill=(0, 0, 0)):
        """Mark page text matches, and any annotation whose comment/subject contains the text."""
        n = 0
        for p, r in self.search(text):
            self.doc[p].add_redact_annot(self._ru(p, r), fill=fill)
            n += 1
        from .flattening import matching
        needle = text.lower()
        for pg in self.doc:
            hits = [a.rect for a in pg.annots() or []
                    if a.type[1] != "Redact" and needle in (a.info.get("content", "") + a.info.get("subject", "")).lower()]
            hits += matching(self, pg.number, needle)          # flattened markups that could still be restored
            for r in hits:
                pg.add_redact_annot(r, fill=fill)
                n += 1
        return n

    @mutates
    def apply_redactions(self):
        """Permanently remove content under marked areas: page text, images, line art, and any annotation
        (notes, comments, stamps...) overlapping a mark."""
        from . import pagemarks
        from .flattening import forget
        n = 0
        for pg in self.doc:
            marks = [a for a in pg.annots() or [] if a.type[1] == "Redact"]
            if not marks:
                continue
            areas = [m.rect for m in marks]
            forget(self, [pg.number])          # nothing redacted may come back with Unflatten
            for a in list(pg.annots() or []):
                if a.type[1] != "Redact" and any(a.rect.intersects(r) for r in areas):
                    pg.delete_annot(a)
            pg.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
            pagemarks.forget(self, [pg.number])      # stored header or watermark text must go too
            n += len(marks)
        self._invalidate_pages()
        return n

    @mutates
    def flatten(self, annots=True, widgets=True):
        """Permanently bake every markup and field into the pages (flattening.flatten chooses and can restore)."""
        from .links import _set_annots
        if annots:
            from .flattening import forget
            forget(self, range(len(self.doc)))
        clips = {}                                     # paperclips stay: baking one would throw its file away
        for p in range(len(self.doc)) if annots else ():
            found = [x for x, kind, _ in self.doc.page_annot_xrefs(p) if kind == fitz.PDF_ANNOT_FILE_ATTACHMENT]
            if found:
                clips[self.doc.page_xref(p)] = found
                rest = [x for x, _k, _i in self.doc.page_annot_xrefs(p) if x not in found]
                _set_annots(self.doc, self.doc.page_xref(p), rest)
        if clips:
            self._invalidate_pages()
        self.doc.bake(annots=annots, widgets=widgets)
        for p in range(len(self.doc)):
            x = self.doc.page_xref(p)
            if x in clips:
                _set_annots(self.doc, x, [a for a, _k, _i in self.doc.page_annot_xrefs(p)] + clips[x])
        # Markup objects still held (a selection) make MuPDF draw translucent content twice. Reload to drop them.
        self._reopen(self._snapshot())

    @mutates
    def grayscale(self, pages=None, include_markups=True):
        """Convert page content (and form fields, and markups unless include_markups=False) to gray, staying vector.
        Pages with tiling patterns (hatches) keep their colour operators and get a desaturating overlay instead.
        Returns the number of pages converted."""
        pnos = list(range(len(self.doc))) if pages is None else list(dict.fromkeys(pages))
        self._check(pnos)
        self._invalidate_pages()                       # no live page objects while the page tree is edited
        doc = self.doc
        shared = len(pnos) < len(doc) or not include_markups     # something must keep its colour
        memo, forms, keyed, plan, clean = {}, [], [], [], set()
        for p in pnos:                                  # inspect every page before editing any
            xref = doc.page_xref(p)
            resources = _page_resources(doc, xref)
            annots = [(a, doc.xref_get_key(a, "Subtype")[1] == "/Widget") for a in _annot_xrefs(doc, xref)]
            annots = [(a, widget) for a, widget in annots if widget or include_markups]
            for a, widget in annots:
                if _has_tiling(doc, doc.xref_get_key(a, "AP")[1], clean):
                    what, hint = ("form field", "") if widget else ("markup", "keep markups in colour, or ")
                    raise ValueError(f"page {p + 1} has a {what} with a hatch pattern, which cannot be converted to "
                                     f"gray; {hint}leave that page out.")
            plan.append((p, xref, resources, [a for a, _ in annots], _has_tiling(doc, resources, clean)))
        doc.new_page()                                  # the scratch page, deleted at the end
        for p, xref, resources, annots, hatched in plan:
            for a in annots:
                if shared and doc.xref_get_key(a, "AP")[0] != "null":
                    doc.xref_set_key(a, "AP", _private(doc, _resolved(doc, a, "AP"), memo))
                forms += _appearances(doc, a)
                keyed.append(a)
            if hatched:
                _desaturate_overlay(doc, p)
                continue
            contents = doc[p].get_contents()
            if contents:
                if shared:
                    resources = _private(doc, resources, memo)
                new, res = _scratch_recolor(doc, "[" + " ".join(f"{c} 0 R" for c in contents) + "]", resources)
                doc.xref_set_key(xref, "Contents", new)
                doc.xref_set_key(xref, "Resources", res)
        forms = list(dict.fromkeys(forms))
        if forms:
            for x in forms:
                if doc.xref_get_key(x, "Subtype")[0] == "null":
                    doc.xref_set_key(x, "Subtype", "/Form")
            draw = _new_stream(doc, "".join(f"q /F{i} Do Q\n" for i in range(len(forms))).encode())
            _scratch_recolor(doc, f"{draw} 0 R",
                             "<</XObject<<" + "".join(f"/F{i} {x} 0 R" for i, x in enumerate(forms)) + ">>>>")
        doc.delete_page(len(doc) - 1)
        for a in dict.fromkeys(keyed):
            _gray_keys(doc, a)
        self._invalidate_pages()
        return len(pnos)

    def save_encrypted(self, path, user_pw, owner_pw=None, allow_print=True, allow_copy=False, allow_modify=False):
        perm = fitz.PDF_PERM_ACCESSIBILITY
        if allow_print:
            perm |= fitz.PDF_PERM_PRINT | fitz.PDF_PERM_PRINT_HQ
        if allow_copy:
            perm |= fitz.PDF_PERM_COPY
        if allow_modify:
            perm |= fitz.PDF_PERM_MODIFY | fitz.PDF_PERM_ANNOTATE | fitz.PDF_PERM_FORM
        self._store_scales()
        self.doc.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=user_pw,
                      owner_pw=owner_pw or secrets.token_urlsafe(24), permissions=perm, garbage=3, deflate=True)

    @mutates
    def set_metadata(self, **fields):
        md = dict(self.doc.metadata or {})
        md.update({k: v for k, v in fields.items() if k in ("title", "author", "subject", "keywords")})
        self.doc.set_metadata(md)

    def export_pdfa(self, path, level="2b", flatten=True):
        """Save a PDF/A copy (Ghostscript) and check it with veraPDF if available. Returns a PdfaReport.
        By default markups are flattened first, because conversion may not keep every annotation."""
        import tempfile, os
        from . import pdfa
        if not pdfa.available():
            raise RuntimeError("PDF/A export needs Ghostscript (https://ghostscript.com) on your PATH.")
        self._store_scales()
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.pdf")
            data = self.doc.tobytes()
            tmpdoc = fitz.open("pdf", data)
            if tmpdoc.needs_pass:
                raise PermissionError("decrypt the document before you export it as PDF/A")
            if level == "1b":
                self._blend_transparency(tmpdoc)   # PDF/A-1 has no transparency
            if flatten:
                tmpdoc.bake(annots=True, widgets=True)
            tmpdoc.save(src)
            before = [pg.get_text().strip() for pg in tmpdoc]
            tmpdoc.close()
            rep = pdfa.convert(src, path, level)
            if self._password:
                rep.warnings.append("the PDF/A copy is not password protected, because PDF/A does not allow encryption. "
                                    "Keep the file in a safe place.")
            out = fitz.open(path)
            links_before = sum(len(self.links(i)) for i in range(len(self.doc)))
            links_after = sum(len(pg.get_links()) for pg in out)
            if links_after < links_before:
                rep.warnings.append(f"{links_before - links_after} link(s) were removed: Ghostscript does not keep links in "
                                    "PDF/A output.")
            for i in range(min(len(out), len(self.doc))):
                a_, b_ = self.doc[i].rect, out[i].rect
                if abs(a_.width - b_.width) > 1 or abs(a_.height - b_.height) > 1:
                    rep.warnings.append(f"page {i + 1} was turned: it is {b_.width:.0f} x {b_.height:.0f} points in the copy "
                                        f"and was {a_.width:.0f} x {a_.height:.0f}.")
            for i, text in enumerate(before):
                if text and i < len(out) and not out[i].get_text().strip():
                    rep.warnings.append(f"page {i + 1} lost its selectable text (it was drawn as an image). "
                                        "It uses transparency, which this PDF/A level does not allow. Try level 2b.")
            out.close()
            return rep

    @staticmethod
    def _blend_transparency(doc):
        """Replace each partly transparent markup colour by the same colour mixed with white, at full opacity."""
        for pg in doc:
            for a in list(pg.annots() or []):
                op = a.opacity
                if op is None or not (0 <= op < 1):
                    continue
                c = a.colors
                mix = lambda col: tuple(v * op + (1 - op) for v in col) if col else None  # noqa: E731
                try:
                    a.set_colors(stroke=mix(c.get("stroke")), fill=mix(c.get("fill")))
                    a.set_opacity(1)
                    a.update()
                except Exception:
                    pass

    def export_markup_summary(self, path, include_images=True, statuses=None):
        """Write a PDF report of the markups (page, subject, author, status, comment, replies, measurement,
        custom columns, and a picture). statuses limits the report, for example ["Accepted"]. Returns the count."""
        from .report import markup_summary_pdf
        return markup_summary_pdf(self, path, include_images, statuses, encryption=self._encryption_kwargs())

    def optimize(self, path):
        """Save with maximum structural compression; returns (before, after) byte sizes."""
        self._store_scales()
        before = len(self.doc.tobytes())
        from .flattening import restorable
        from . import pagemarks
        clean = not restorable(self) and not pagemarks.present(self)   # cleaning rewrites the content both need
        self.doc.save(path, garbage=4, clean=clean, deflate=True, deflate_images=True, deflate_fonts=True,
                      **self._encryption_kwargs())
        self._invalidate_pages()              # collecting garbage renumbers the open document too
        return before, os.path.getsize(path)

    # ---- forms (the engine is openrevu.forms) ----
    def form_fields(self):
        from . import forms
        return [{"page": f.page, "name": f.name, "type": forms.TYPE_NAMES[f.kind], "value": f.value}
                for f in forms.fields(self)]

    def set_form_value(self, name, value):
        """Set every widget of a field; KeyError if there is none. Returns the number of widgets."""
        from . import forms
        return forms.set_value(self, name, value)

    def add_form_field(self, pno, rect, name, kind="text", value="", choices=()):
        """Create a new fillable field (rect in visual coords); the name must not be used yet.
        openrevu.forms.add_field also links same-named fields and makes radio groups."""
        from . import forms
        forms.add_field(self, pno, rect, name, kind, value, choices=choices, link=False)

    # ---- sheet manager ----
    SHEET_RE = r"\b[A-Z]{1,3}[-.]?\d{1,3}(?:\.\d{1,2})?\b"

    def sheet_index(self, pattern=None, corner=None):
        """Detect each page's sheet number (largest text matching `pattern`; `corner` optionally restricts the search
        to a visual-coordinate rect such as the title block). Returns [(page, number or None)]."""
        import re
        rx = re.compile(pattern or self.SHEET_RE)
        out = []
        for i, pg in enumerate(self.doc):
            best = (0.0, None)
            for b in pg.get_text("dict")["blocks"]:
                for ln in b.get("lines", []):
                    for sp in ln["spans"]:
                        t = sp["text"].strip()
                        if corner is not None and not fitz.Rect(corner).intersects(self._rv(i, fitz.Rect(sp["bbox"]))):
                            continue
                        if rx.fullmatch(t) and sp["size"] > best[0]:
                            best = (sp["size"], t)
            out.append((i, best[1]))
        return out

    @mutates
    def auto_bookmarks(self, pattern=None, corner=None, *, add=False):
        """One bookmark per detected sheet number, instead of the old ones or (`add`) after them.
        Returns how many were created."""
        toc = [[1, num, i + 1] for i, num in self.sheet_index(pattern, corner) if num]
        if not add:
            self.doc.set_toc(toc)
            return len(toc)
        from . import bookmarks
        return bookmarks.add_pages(self, [(title, page - 1) for _level, title, page in toc])

    @mutates
    def auto_hyperlinks(self, pattern=None, corner=None):
        """Turn every whole-word mention of another sheet's number (e.g. 'see A-102') into a link to that sheet."""
        sheets = {num: i for i, num in self.sheet_index(pattern, corner) if num}
        made = 0
        for i in range(len(self.doc)):
            pg = self._page(i)
            for x0, y0, x1, y1, word, *_ in pg.get_text("words"):
                num = word.strip(".,;:()[]")
                target = sheets.get(num)
                if target is not None and target != i:
                    pg.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(x0, y0, x1, y1), "page": target})
                    made += 1
        return made

    # ---- layers ----
    def layers(self):
        return [{**c, "on": bool(c["on"])} for c in self.doc.layer_ui_configs()]

    @mutates
    def set_layer(self, number, on):
        self.doc.set_layer_ui_config(number, action=0 if on else 1)

    # ---- images / thumbnails ----
    def thumbnail(self, pno, width=120):
        pg = self._page(pno)
        z = width / pg.rect.width
        return pg.get_pixmap(matrix=fitz.Matrix(z, z), annots=True)

    def export_png(self, pno, path, dpi=150, clip=None):
        self._page(pno).get_pixmap(dpi=dpi, annots=True, clip=clip).save(path)
        return path

    # ---- signatures (visual) ----
    @mutates
    def add_signature_text(self, pno, rect, name=None):
        name = name or self.author
        sig = fitz.open()
        sp = sig.new_page(width=300, height=90)
        sp.insert_textbox(fitz.Rect(5, 5, 295, 50), name, fontsize=30, fontname="heit", color=(0, 0, 0.6))
        sp.insert_textbox(fitz.Rect(5, 55, 295, 88), f"Digitally placed {datetime.date.today().isoformat()}",
                          fontsize=11, color=(0.3, 0.3, 0.3))
        sp.set_rotation((360 - self._page(pno).rotation) % 360)
        a = self._page(pno).add_stamp_annot(self._ru(pno, rect), stamp=sp.get_pixmap(dpi=144))
        a.set_info(title=self.author, subject="Signature", content=name)
        a.update()
        return a


def compare_pdfs(old_path, new_path, out_path, dpi=100):
    """Overlay comparison by page position. Returns the share of each page's area that differs.
    (For sheet matching, tolerance, and text differences use openrevu.compare.compare_documents.)"""
    from .compare import compare_documents
    return [r.area_fraction for r in compare_documents(old_path, new_path, out_path, match="page", dpi=dpi, tolerance=0)]
