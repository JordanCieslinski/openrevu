"""The report builder: chosen columns of chosen markups, sorted and grouped, to PDF, CSV, Excel or XML. No Qt."""
from __future__ import annotations

import csv
import os
import tempfile
from xml.etree import ElementTree as ET

from . import markup_meta as meta
from . import markup_rows as R
from . import quantities
from ._util import undo_step
from .markup_io import _clean

FORMATS = {".pdf": "PDF", ".csv": "CSV", ".xlsx": "Excel", ".xml": "XML"}


class Report:
    """`markups`: the ones to report (None for all). `columns`: column ids of markup_rows, in order."""

    def __init__(self, doc, markups=None, columns=None, sort=None, descending=False, group=None):
        self.doc = doc
        rows, has_spaces = R.build(doc, None if markups is None else list(markups))
        known = {c[0]: c for c in R.columns(doc, has_spaces, rows)}
        wanted = columns if columns is not None else [c[0] for c in R.BASE] + [k for k in known if k.startswith("c:")]
        self.columns = [known[c] for c in wanted if c in known]
        if not self.columns:
            raise ValueError("choose at least one column")
        rows.sort(key=lambda r: (r.m.page_no, r.m.rect.y0, r.m.rect.x0))
        if sort in known:
            rows = R.sort_rows(rows, sort, known[sort][2], descending)
        self.rows = rows
        self.group = known.get(group)
        self.sections = R.group_rows(rows, group, known[group][2]) if self.group else [(None, rows)]

    def heading(self, value) -> str | None:
        return None if self.group is None else f"{self.group[1]}: {value or '(none)'}"

    def totals(self, rows) -> dict:
        return R.totals(self.doc, rows, self.columns)

    # ---------- tables ----------
    def headers(self) -> list:
        out = []
        for cid, title, _kind in self.columns:
            out += [title, "Unit"] if cid == "value" else [title]
        return out

    def values(self, row) -> list:
        """One table row; numbers stay numbers, and a measurement's unit has a column of its own."""
        out = []
        for cid, _title, kind in self.columns:
            number = row.number(cid) if kind == "number" else None
            if cid == "value":
                out += [number if number is not None else "", quantities.unit_text(row.measure[0], row.measure[2], quantities.names(self.doc))
                        if row.measure else ""]
            else:
                out.append(int(number) if cid == "page" else number if number is not None else row.text(cid))
        return out

    def total_row(self, rows, label) -> list | None:
        totals = self.totals(rows)
        if not totals:
            return None
        out = []
        for i, (cid, _title, _kind) in enumerate(self.columns):
            value = totals.get(cid, "")
            if value and cid != "value":
                value = float(value)
            elif not value and i == 0:
                value = label
            out += [value, ""] if cid == "value" else [value]
        return out

    def table(self) -> list:
        out = [self.headers()]
        for value, rows in self.sections:
            if self.group:
                out.append([self.heading(value)])
            out += [self.values(r) for r in rows]
            if self.group and (line := self.total_row(rows, "Subtotal")):
                out.append(line)
        if line := self.total_row(self.rows, "Total"):
            out.append(line)
        return out

    # ---------- writers ----------
    def write(self, path, *, pictures=True, encryption=None) -> int:
        """The format follows the name of the file. Returns the number of markups."""
        kind = os.path.splitext(str(path))[1].lower()
        if kind not in FORMATS:
            raise ValueError("save the report as .pdf, .csv, .xlsx or .xml")
        {".pdf": lambda: self._pdf(path, pictures, encryption), ".csv": lambda: self._csv(path),
         ".xlsx": lambda: self._xlsx(path), ".xml": lambda: self._xml(path)}[kind]()
        return len(self.rows)

    def _csv(self, path):
        def safe(v):
            # a spreadsheet would run a text that starts like a formula
            return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f).writerows([safe(v) for v in line] for line in self.table())

    def _xlsx(self, path):
        from .estimate_xlsx import _header, _workbook
        table = self.table()
        widths = [min(60, max([10] + [len(str(line[i])) + 2 for line in table[:500] if i < len(line)]))
                  for i in range(len(table[0]))]
        _workbook(path, [("Markups", widths, [_header(table[0])] + table[1:])])

    def _xml(self, path):
        root = ET.Element("markups", count=str(len(self.rows)))

        def fields(parent, cells):
            for title, value in zip(self.headers(), cells):
                ET.SubElement(parent, "field", name=_clean(title)).text = _clean(value)

        for value, rows in self.sections:
            parent = ET.SubElement(root, "group", name=_clean(self.heading(value))) if self.group else root
            for r in rows:
                fields(ET.SubElement(parent, "markup"), self.values(r))
            if self.group and (line := self.total_row(rows, "Subtotal")):
                fields(ET.SubElement(parent, "total"), line)
        if line := self.total_row(self.rows, "Total"):
            fields(ET.SubElement(root, "total"), line)
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)

    def entries(self) -> list:
        """The PDF's entries for report.markup_summary_pdf."""
        out = []
        wants_replies = any(cid == "comment" for cid, _, _ in self.columns)
        replies = meta.reply_index(self.doc, sorted({r.m.page_no for r in self.rows})) if wants_replies else {}

        def totals(rows, title, label):
            sums = self.totals(rows)
            if sums:
                names = {c[0]: c[1] for c in self.columns}
                out.append((title, None, [("b", f"{label} ({len(rows)} markup{'' if len(rows) == 1 else 's'})")]
                            + [("", f"{names[cid]}: {text}") for cid, text in sums.items()]))

        for value, rows in self.sections:
            for r in rows:
                lines = [("", f"{title}: {r.text(cid)}") for cid, title, _ in self.columns if r.text(cid)]
                lines += [("i", f"Reply from {a}: {t}") for a, t in replies.get(r.key, ())]
                out.append((self.heading(value), r.m, lines or [("", r.m.kind)]))
            if self.group:
                totals(rows, self.heading(value), "Subtotal")
        totals(self.rows, "Totals", "Total")
        return out

    def _pdf(self, path, pictures, encryption):
        from .report import markup_summary_pdf
        markup_summary_pdf(self.doc, path, pictures, encryption=encryption, entries=self.entries())

    def append(self, *, pictures=True):
        """Add the report's pages to the end of the document, as one undo step."""
        keys = self.doc._encryption_kwargs()          # an encrypted document's report is not written in the clear
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "summary.pdf")
            self._pdf(path, pictures, keys)
            with undo_step(self.doc):
                self.doc.insert_pdf(path, None, None, keys.get("owner_pw"))
        return len(self.rows)
