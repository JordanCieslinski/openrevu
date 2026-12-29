"""Page flags: small numbered markups to step through a set of drawings. Qt-free."""
from __future__ import annotations

import pymupdf as fitz

from ._util import undo_step

KEY = "OR_Flag"
SUBJECT = "Flag"
FILL = (0.82, 0.14, 0.12)


def number(doc, xref) -> int | None:
    t, v = doc.xref_get_key(xref, KEY)
    return int(v) if t == "int" and 0 < int(v) < 1_000_000 else None


def flags(d) -> list[tuple]:
    """[(number, markup)] in number order (pages break ties, as after inserting pages from another file)."""
    found = [(number(d.doc, m.xref), m) for m in d.markups() if m.kind == "FreeText"]
    return sorted(((n, m) for n, m in found if n), key=lambda f: (f[0], f[1].page_no))


def add(d, pno, point) -> int:
    """A flag with the next number, its top left at `point` (visual coordinates), kept on the page. Returns the
    object number."""
    d._check([pno])
    n = max((n for n, _ in flags(d)), default=0) + 1
    with undo_step(d, label="Add page flag"):
        page = d._page(pno)
        width, height = 14 + 7 * len(str(n)), 15
        x = max(0, min(point[0], page.rect.width - width))
        y = max(0, min(point[1], page.rect.height - height))
        a = page.add_freetext_annot(d._ru(pno, (x, y, x + width, y + height)), str(n), fontsize=11, fontname="hebo",
                                    text_color=(1, 1, 1), fill_color=FILL, align=fitz.TEXT_ALIGN_CENTER,
                                    rotate=page.rotation)
        stamp = fitz.get_pdf_now()
        a.set_info(title=d.author, subject=SUBJECT, creationDate=stamp, modDate=stamp)
        a.update()
        d.doc.xref_set_key(a.xref, KEY, str(n))
        xref = a.xref
    return xref


def step(d, current=None, page=0, back=False):
    """The flag after (or before) `current`, a (page, object number) pair; without one, from `page`. Wraps around."""
    found = flags(d)
    if not found:
        return None
    at = next((i for i, (_, m) in enumerate(found) if (m.page_no, m.xref) == current), None)
    if at is not None:
        return found[(at - 1 if back else at + 1) % len(found)]
    if back:
        return next((f for f in reversed(found) if f[1].page_no <= page), found[-1])
    return next((f for f in found if f[1].page_no >= page), found[0])
