"""Slip sheets with chosen pairs and choices. Qt-free. (SheetOps.slip_sheet stays for scripts and projects.)"""
from __future__ import annotations

import datetime
import os
from dataclasses import dataclass, field

import pymupdf as fitz

from . import align, links, page_clip, pdfmeasure
from ._util import undo_step
from .core import Document
from .filesafety import same_file
from .markup_shapes import is_locked
from .sheets import read_record, write_record

MATCHES = {"number": "Sheet number", "label": "Page label", "order": "Page order"}
OLD_PAGES = {"remove": "Remove them", "end": "Put them at the end", "file": "Move them to a separate file"}


def names(doc: Document) -> list[tuple[str, str, str]]:
    """(sheet number, title, page label) of every page."""
    out = []
    for i in range(doc.page_count):
        info = doc.sheet_info(i)
        out.append((info["number"], info["title"], doc.page_label(i) or ""))
    return out


def match(old: Document, new: Document, by: str = "number") -> list:
    """For each page of `new`, the page of `old` it replaces, or None. A name that two pages share is left
    for the person to pair."""
    if by not in MATCHES:
        raise ValueError(f"unknown way to match: {by}")
    if by == "order":
        return [i if i < old.page_count else None for i in range(new.page_count)]
    at = 0 if by == "number" else 2
    table: dict = {}
    for i, row in enumerate(names(old)):
        key = row[at].strip().lower()
        if key:
            table[key] = None if key in table else i
    wanted = [row[at].strip().lower() for row in names(new)]
    return [table.get(key) if key and wanted.count(key) == 1 else None for key in wanted]


@dataclass
class Report:
    replaced: list = field(default_factory=list)     # names of the sheets
    added: list = field(default_factory=list)
    kept: int = 0                                    # pages of this document that had no new version
    markups: int = 0
    locked: int = 0
    shifted: int = 0
    notes: list = field(default_factory=list)

    def summary(self) -> str:
        lines = [f"Replaced: {len(self.replaced)}" + (f" ({', '.join(self.replaced[:30])})" if self.replaced else ""),
                 f"Added: {len(self.added)}" + (f" ({', '.join(self.added[:30])})" if self.added else ""),
                 f"Pages left as they were: {self.kept}", f"Markups moved to the new sheets: {self.markups}"]
        if self.shifted:
            lines.append(f"Sheets lined up by shifting: {self.shifted}")
        if self.locked:
            lines.append(f"Locked markups left exactly as they were: {self.locked}")
        return "\n".join(lines + self.notes)


def _shift(old_page, new_page):
    """(dx, dy) in visual points from the old sheet to the new one, or None when it is more than a shift."""
    m = align.auto(old_page, new_page)
    if m is None or abs(m.a - 1) > .004 or abs(m.d - 1) > .004 or abs(m.b) > .004 or abs(m.c) > .004:
        return None
    centre = fitz.Point(old_page.rect.width / 2, old_page.rect.height / 2)
    delta = centre * m - centre
    return (0.0, 0.0) if abs(delta) < .75 else (delta.x, delta.y)


def _centre(r):
    return fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)


def _annots(pdf, pno):
    """(markup and field xrefs, link xrefs) of a page."""
    all_ = pdf.page_annot_xrefs(pno)
    return ([x for x, kind, _ in all_ if kind != fitz.PDF_ANNOT_LINK],
            [x for x, kind, _ in all_ if kind == fitz.PDF_ANNOT_LINK])


def _move(pdf, old_x, new_x, old_pno, new_pno, chosen):
    """Re-attach the chosen annotation objects of the old page to the new page."""
    if not chosen:
        return
    have = [x for x, _k, _i in pdf.page_annot_xrefs(new_pno)]
    stay = [x for x, _k, _i in pdf.page_annot_xrefs(old_pno) if x not in set(chosen)]
    links._set_annots(pdf, new_x, have + chosen)
    links._set_annots(pdf, old_x, stay)
    for x in chosen:
        if pdf.xref_get_key(x, "P")[0] != "null":
            pdf.xref_set_key(x, "P", f"{new_x} 0 R")


def _locked(doc, pno) -> set:
    """Objects of the locked markups of a page and of what belongs to them."""
    out = set()
    for m in doc.markups(include_children=True, page_no=pno):
        if is_locked(m):
            out.add(m.xref)
            out.update(c.xref for c in m._children())
    return out


def _save_old(doc, pages, path, supersede):
    """The replaced pages, with their markups, as a file of their own."""
    clip = page_clip._build(doc, pages)
    if supersede:
        with clip.open() as pdf:
            kwargs = {}
            if clip.password:
                kwargs = dict(encryption=fitz.PDF_ENCRYPT_KEEP)
            for page in pdf:
                _stamp_page(page)
            clip = page_clip.PageClip(pdf.tobytes(garbage=3, deflate=True, **kwargs), clip.count, clip.password)
    page_clip._write(clip, path)


def _stamp_rect(size):
    w = min(220.0, size.width * .6)
    return fitz.Rect((size.width - w) / 2, 24, (size.width + w) / 2, 24 + w * .25)


def _stamp_page(page):
    """SUPERSEDED in the page content, for pages that go to their own file."""
    box = _stamp_rect(page.rect) * page.derotation_matrix
    page.draw_rect(box, color=(.8, 0, 0), width=2)
    page.insert_textbox(box, "SUPERSEDED", fontsize=max(box.width, box.height) / 7.5,
                        fontname="hebo", color=(.8, 0, 0), align=1, rotate=page.rotation)


def slip(doc: Document, source: Document, pairs, *, markups=True, keep_links=True, bookmarks=True, scales=True,
         old="remove", old_path=None, supersede=False, line_up=False, add_new=True, revision="", description="",
         progress=None) -> Report:
    """`pairs` is [(page of doc or None, page of source)]. A pair without an old page is a new sheet, added at
    the end when `add_new` is set. One undo step."""
    if old not in OLD_PAGES:
        raise ValueError(f"unknown choice for the old pages: {old}")
    count = doc.page_count
    swaps = [(i, j) for i, j in pairs if i is not None]
    fresh = [j for i, j in pairs if i is None] if add_new else []
    if any(not 0 <= i < count for i, _ in swaps) or any(not 0 <= j < source.page_count for _, j in pairs):
        raise IndexError("a page in the list no longer exists")
    if len({i for i, _ in swaps}) != len(swaps) or len({j for _, j in pairs}) != len(pairs):
        raise ValueError("a page is paired twice")
    if not swaps and not fresh:
        raise ValueError("there is nothing to replace or add")
    new_names = names(source)
    old_names = names(doc)
    called = lambda i: old_names[i][0] or f"page {i + 1}"  # noqa: E731
    if revision:
        for i, _j in swaps:
            if any(r["rev"] == revision for r in read_record(doc.doc, i).get("revisions", [])):
                raise ValueError(f"revision {revision!r} already exists on sheet {called(i)}")
    report = Report()
    shifts = {}
    for k, (i, j) in enumerate(swaps):
        if progress:
            progress(k, len(swaps))
        before, after = doc.doc[i], source.doc[j]
        if before.rotation != after.rotation:
            report.notes.append(f"{called(i)}: the new sheet is rotated differently. Check where the markups are.")
        elif abs(before.rect.width - after.rect.width) > 1 or abs(before.rect.height - after.rect.height) > 1:
            report.notes.append(f"{called(i)}: the sheet size changed. Check where the markups are.")
        if line_up:
            delta = _shift(before, after)
            if delta is None:
                report.notes.append(f"{called(i)}: could not be lined up by shifting, so nothing was moved on it.")
            elif delta != (0.0, 0.0):
                shifts[i] = delta
    old_pages = sorted(i for i, _ in swaps)
    if old == "file" and old_pages:
        if not old_path:
            raise ValueError("choose a file for the old pages")
        if any(same_file(old_path, p) for p in (doc.path, doc._loaded_path, source.path)):
            raise ValueError("choose a different file for the old pages")
        _save_old(doc, old_pages, old_path, supersede)

    wanted = sorted([j for _, j in swaps] + fresh)
    with undo_step(doc):
        clip = page_clip._build(source, wanted)
        labels = page_clip._labels(doc.doc)
        page_clip.paste(doc, count, clip)                 # the new pages go to the end first
        at = {j: count + k for k, j in enumerate(wanted)}
        pdf = doc.doc
        replaced = {at[j] for _, j in swaps}
        if swaps:                                         # bookmarks: the old ones follow, or the new file's stay
            toc = pdf.get_toc(simple=False)
            drop = replaced if bookmarks else {i for i, _ in swaps}
            left = [e for e in toc if e[2] - 1 not in drop]
            if len(left) != len(toc):
                pdf.set_toc(page_clip._relevel(left))
        mapping, move_later = {}, []
        for i, j in swaps:
            p = at[j]
            old_x, new_x = pdf.page_xref(i), pdf.page_xref(p)
            mapping[old_x] = new_x
            marks, page_links = _annots(pdf, i)
            locked = _locked(doc, i)
            report.locked += len(locked & set(marks))
            have_fields = any(k == fitz.PDF_ANNOT_WIDGET for _x, k, _i in pdf.page_annot_xrefs(p))
            if have_fields:
                fields = {x for x, k, _i in pdf.page_annot_xrefs(i) if k == fitz.PDF_ANNOT_WIDGET}
                marks = [x for x in marks if x not in fields]
            if not markups:                               # locked ones are never lost with a removed page
                marks = [x for x in marks if x in locked] if old != "end" else []
            top = [m.xref for m in doc.markups(page_no=i)]
            report.markups += sum(1 for x in top if x in set(marks))
            chosen = marks + (page_links if keep_links else [])
            seen = {m.xref: _centre(m.rect) for m in doc.markups(page_no=i)}       # where each is on screen
            seen.update({x: _centre(r) for x, r in links.rects(doc, i)})
            _move(pdf, old_x, new_x, i, p, chosen)
            move_later.append((i, p, set(chosen), seen))
        doc._invalidate_pages()
        for i, p, chosen, seen in move_later:
            # A markup keeps its place on screen (plus the shift), also on a sheet cropped or turned differently.
            shift = fitz.Point(shifts.get(i, (0, 0)))
            report.shifted += i in shifts
            for m in doc.markups(page_no=p):
                if m.xref in chosen and m.xref in seen and not is_locked(m):
                    delta = seen[m.xref] + shift - _centre(m.rect)
                    if abs(delta) > .5:
                        try:
                            m.move(delta.x, delta.y)
                        except ValueError:
                            report.notes.append(f"{called(i)}: a {m.kind} markup could not be moved.")
            for x, r in links.rects(doc, p):
                if x in chosen and x in seen:
                    delta = seen[x] + shift - _centre(r)
                    if abs(delta) > .5:
                        box = r + (delta.x, delta.y, delta.x, delta.y)
                        pdf.xref_set_key(x, "Rect", links._pdf_rect(doc._page(p), box))

        today = datetime.date.today().isoformat()
        for i, j in swaps:
            p = at[j]
            rec, new = read_record(pdf, i), read_record(source.doc, j)
            merged = {**rec, **{k: v for k, v in new.items() if k in ("title", "discipline") and v}}
            merged.pop("unnumbered", None)
            number = new_names[j][0] or old_names[i][0]
            merged["number"] = number
            merged["title"] = merged.get("title") or new_names[j][1] or old_names[i][1]
            revs = list(rec.get("revisions", []))
            if revision:
                revs.append({"rev": revision, "date": today, "description": description})
            merged["revisions"] = revs
            write_record(pdf, p, {k: v for k, v in merged.items() if v not in ("", None, [])})
            title = rec.get("title") or old_names[i][1]
            write_record(pdf, i, {"unnumbered": True, "title": f"Superseded {old_names[i][0]} {title}".strip(),
                                  **({"discipline": rec["discipline"]} if rec.get("discipline") else {})})
            report.replaced.append(number or f"page {i + 1}")
            if scales:
                view = [(r, sc) for q, r, sc in doc.viewports if q == i]
                if i in doc.page_scales:
                    doc.page_scales[p] = doc.page_scales[i]
                elif doc.default_scale_explicit:
                    doc.page_scales.pop(p, None)
                if view:
                    dx, dy = shifts.get(i, (0, 0))
                    doc.viewports = [v for v in doc.viewports if v[0] != p] + \
                        [(p, r + (dx, dy, dx, dy), sc) for r, sc in view]
        for j in fresh:
            p = at[j]
            number = new_names[j][0]
            clash = number and any(read_record(pdf, q).get("number") == number for q in range(len(pdf)) if q != p)
            rec = read_record(pdf, p)
            if number and not clash:
                rec.pop("unnumbered", None)
                rec["number"] = number
            write_record(pdf, p, rec)
            if clash:
                report.notes.append(f"{number}: added without its number, which another page already has.")
            report.added.append(number or f"page {j + 1}")
        doc._retarget_destinations(mapping)
        pdf.init_doc()
        doc._invalidate_pages()

        if old == "end" and supersede:
            for i, _j in swaps:
                doc.add_stamp(i, _stamp_rect(doc._page(i).rect), "SUPERSEDED", (.8, 0, 0))
        slot = dict((i, at[j]) for i, j in swaps)
        order = [slot.get(i, i) for i in range(count)] + [at[j] for j in fresh]
        order += old_pages
        total = doc.page_count
        keep = total - (0 if old == "end" else len(old_pages))
        page_clip._reorder(doc, order)
        if labels:                                       # a replaced sheet keeps the label of its place
            now = page_clip._labels(doc.doc) or [""] * total
            for i in old_pages:
                now[i] = labels[i]
            page_clip._set_labels(doc.doc, now)
        if keep < total:
            page_clip.delete(doc, range(keep, total))
        report.kept = count - len(swaps)
    return report


def default_old_path(path: str) -> str:
    stem = os.path.splitext(path or "sheets.pdf")[0]
    return f"{stem} superseded.pdf"
