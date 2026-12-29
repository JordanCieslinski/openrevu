"""Rebuild a damaged PDF into a new file and report what came through. Qt-free. The original is only read."""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field

import pymupdf as fitz

from ._util import replace_file
from .filesafety import PasswordRequired, same_file

MAX_SIZE = 1024 * 1024 * 1024


@dataclass
class Report:
    output: str
    damaged: bool                       # the file needed repair to be read at all
    pages: int = 0
    listed: int = 0                     # what the file itself says it has
    bad_pages: list = field(default_factory=list)      # 1-based, kept as blank or partly drawn
    counts: dict = field(default_factory=dict)         # bookmarks, markups, form fields, attachments, signatures
    lost: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def text(self) -> str:
        lines = [f"Saved as {os.path.basename(self.output)}.",
                 "The file was damaged and has been rebuilt." if self.damaged else
                 "No damage to the file structure was found; it was rewritten as it is.", "", "Recovered:",
                 f"  {self.pages} page(s)" + (f" of {self.listed} listed" if self.listed > self.pages else "")]
        lines += [f"  {n} {name}" for name, n in self.counts.items() if n]
        lines += ["", "Lost or doubtful:"] + [f"  {x}" for x in self.lost or ["Nothing that could be detected."]]
        if self.warnings:
            lines += ["", "Messages from the PDF engine:"] + [f"  {w}" for w in self.warnings[:8]]
            if len(self.warnings) > 8:
                lines.append(f"  and {len(self.warnings) - 8} more")
        return "\n".join(lines)


def _messages():
    out = []
    for line in fitz.TOOLS.mupdf_warnings().splitlines():
        line = line.strip()[:200]
        if line and line not in out and not line.startswith("..."):
            out.append(line)
    return out


def _listed_pages(data: bytes) -> int:
    """The page count the file states, or the page objects found in it. A guess that only shows what is missing."""
    counts = [int(n) for n in re.findall(rb"/Type\s*/Pages\b[^>]{0,400}?/Count\s+(\d{1,7})", data)]
    counts += [int(n) for n in re.findall(rb"/Count\s+(\d{1,7})[^>]{0,400}?/Type\s*/Pages\b", data)]
    return max(counts, default=0) or len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))


def _open(data, password):
    try:
        doc = fitz.open("pdf", data)
    except Exception:           # the engine raises several types for unreadable data
        raise ValueError("Nothing could be recovered: this does not read as a PDF.") from None
    if doc.needs_pass and not (password and doc.authenticate(password)):
        doc.close()
        raise PasswordRequired("password required or incorrect")
    return doc


def _count(report, name, fn):
    try:
        report.counts[name] = fn()
    except Exception:
        report.lost.append(f"the {name} could not be read")


def _rebuild_by_page(src):
    """One page at a time, so a page that cannot be copied does not take the others with it."""
    out, bad = fitz.open(), []
    for i in range(src.page_count):
        try:
            out.insert_pdf(src, from_page=i, to_page=i)
        except Exception:
            out.new_page(pno=-1)
            bad.append(i + 1)
    return out, bad


def repair(path, output, password=None) -> Report:
    """Write a rebuilt copy of `path` to `output`, which must be another file."""
    path, output = os.fspath(path), os.fspath(output)
    if same_file(path, output):
        raise ValueError("Choose another name. The damaged file is never replaced.")
    if os.path.getsize(path) > MAX_SIZE:
        raise ValueError("This file is too large to repair.")
    with open(path, "rb") as f:
        data = f.read()
    fitz.TOOLS.reset_mupdf_warnings()
    src = _open(data, password)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(output)), prefix=".openrevu-", suffix=".pdf")
    os.close(fd)
    try:
        try:
            pages = src.page_count
        except Exception:
            pages = 0
        if not pages:
            raise ValueError("Nothing could be recovered: no readable page was found.")
        report = Report(output, bool(src.is_repaired), listed=_listed_pages(data))
        keep = {"encryption": fitz.PDF_ENCRYPT_KEEP}
        try:
            src.save(tmp, garbage=3, deflate=True, **keep)
        except Exception:
            out, bad = _rebuild_by_page(src)
            report.bad_pages = bad
            report.lost.append("the file could only be copied page by page: bookmarks, form logic, attachments and "
                               "other document settings are gone")
            if src.metadata and src.metadata.get("encryption"):
                report.lost.append("the password protection")
            out.save(tmp, garbage=3, deflate=True)
            out.close()
        out = _open(_bytes(tmp), password)
        report.pages = out.page_count
        for i in range(out.page_count):
            try:
                before = len(fitz.TOOLS.mupdf_warnings(reset=False))
                out[i].get_pixmap(dpi=18)
                out[i].get_text()
                if len(fitz.TOOLS.mupdf_warnings(reset=False)) > before and i + 1 not in report.bad_pages:
                    report.bad_pages.append(i + 1)
            except Exception:
                report.bad_pages.append(i + 1)
        _count(report, "bookmarks", lambda: len(out.get_toc()))
        _count(report, "markups", lambda: sum(1 for pg in out for _ in pg.annots() or []))
        _count(report, "form fields", lambda: sum(1 for pg in out for _ in pg.widgets() or []))
        _count(report, "attachments", out.embfile_count)
        _count(report, "signatures", lambda: max(0, sum(1 for pg in out for w in pg.widgets() or []
                                                         if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE
                                                         and w.is_signed)))
        out.close()
        if report.listed > report.pages:
            report.lost.append(f"{report.listed - report.pages} page(s)")
        if report.bad_pages:
            shown = ", ".join(map(str, sorted(report.bad_pages)[:20])) + (" …" if len(report.bad_pages) > 20 else "")
            report.lost.append(f"parts of page(s) {shown}: check them against a paper copy or another source")
        if report.damaged:
            report.lost.append("anything in the unreadable parts of the file cannot be listed")
        if report.counts.get("signatures"):
            report.lost.append("digital signatures no longer verify in a rebuilt file")
        report.warnings = _messages()
        replace_file(tmp, output)
        return report
    finally:
        src.close()
        if os.path.exists(tmp):
            os.unlink(tmp)


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()
