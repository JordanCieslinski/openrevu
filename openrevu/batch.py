"""One job over many PDF files, each reported by itself. Qt-free; run_files is what the worker process runs."""
from __future__ import annotations

import os

from . import flattening, page_clip, stamp_pages
from ._util import replace_file
from .batch_files import publish, safe_name, temp_beside, unique
from .core import Document
from .filesafety import PasswordRequired, disk_version

JOBS = {"flatten": "Flatten markups", "stamp": "Stamp pages", "header": "Header, footer and page numbers",
        "numbers": "Bates numbers across the files", "grayscale": "Grayscale", "reduce": "Reduce file size",
        "rotate": "Rotate pages", "crop": "Crop margins", "ocr": "OCR (recognise text)",
        "summary": "Markup summary report", "export": "Export", "combine": "Combine into one PDF", "split": "Split"}
NEW_FILES = ("summary", "export", "combine", "split")          # these never change the originals
EXPORTS = {"csv": "Markups list (CSV)", "totals": "Measurement totals (CSV)", "png": "Pictures of the pages (PNG)",
           "text": "Text of the pages"}
SPLITS = {"pages": "Every so many pages", "bookmarks": "At each top bookmark", "size": "By file size"}
MAX_FILES = 2000


def folder_files(folder: str) -> list:
    """The PDF files directly in a folder, by name."""
    found = sorted((e.path for e in os.scandir(folder)
                    if e.is_file() and e.name.lower().endswith(".pdf") and not e.name.startswith(".openrevu-")),
                   key=str.lower)
    if len(found) > MAX_FILES:
        raise ValueError(f"the folder has more than {MAX_FILES} PDF files")
    return found


def _open(path):
    try:
        doc = Document(path)
    except PasswordRequired:
        raise ValueError("locked: it needs a password, so it was left alone") from None
    except Exception as e:
        raise ValueError(f"it could not be opened; it may be damaged ({e})") from None
    if not doc.page_count:
        doc.doc.close()
        raise ValueError("the file has no pages")
    return doc


def _protected(doc):
    if doc._permissions is not None:
        raise ValueError("protected by its author, so it was left alone")


def _number(options, key, default, lo, hi):
    value = float(options.get(key, default))
    if not lo <= value <= hi:
        raise ValueError(f"{key} must be between {lo:g} and {hi:g}")
    return value


def _change(job, doc, options, state) -> str:
    """Apply a job to an open document. Returns what was done."""
    every = list(range(doc.page_count))
    if job == "flatten":
        try:
            result = flattening.flatten(doc, widgets=bool(options.get("fields")) and bool(doc.doc.is_form_pdf))
        except ValueError as e:
            if "nothing to flatten" not in str(e):
                raise
            return "nothing to flatten"
        locked = f", {result['locked']} locked left alone" if result["locked"] else ""
        return f"{result['markups']} markup(s) flattened{locked}"
    if job == "stamp":
        name = options.get("stamp") or None
        library = None
        if name:
            from .stamp_library import StampLibrary
            library = StampLibrary()
        n = stamp_pages.stamp_pages(doc, every, name=name, library=library, text=None if name else options.get("text"),
                                    position=options.get("position", "br"))
        return f"{n} page(s) stamped"
    if job == "header":
        header = tuple(options.get("header") or ("", "", ""))
        footer = tuple(options.get("footer") or ("", "", ""))
        if not any(header + footer):
            raise ValueError("type some header or footer text first")
        doc.header_footer(header=header, footer=footer, name=os.path.basename(doc.path))
        return f"{doc.page_count} page(s) labelled"
    if job == "numbers":
        start = state.setdefault("next", int(_number(options, "start", 1, 0, 10 ** 9)))
        doc.bates(str(options.get("prefix", "")), start, int(_number(options, "digits", 6, 1, 12)))
        state["next"] = start + doc.page_count
        return f"numbered {start} to {start + doc.page_count - 1}"
    if job == "grayscale":
        return f"{doc.grayscale(None, bool(options.get('markups', True)))} page(s) converted"
    if job == "rotate":
        doc.rotate_pages(every, int(options.get("degrees", 90)))
        return f"{doc.page_count} page(s) rotated"
    if job == "crop":
        left, top, right, bottom = (_number(options, k, 0, 0, 100) * 72 for k in ("left", "top", "right", "bottom"))
        if not left + top + right + bottom:
            raise ValueError("choose how much to trim")
        for i in every:
            size = doc.doc[i].rect
            if size.width - left - right < 36 or size.height - top - bottom < 36:
                raise ValueError(f"page {i + 1} is too small for those margins")
        for i in every:
            size = doc.doc[i].rect
            doc.crop_page(i, (left, top, size.width - right, size.height - bottom))
        return f"{doc.page_count} page(s) cropped"
    if job == "ocr":
        return f"{doc.ocr(options.get('language') or 'eng')} page(s) recognised"
    if job == "reduce":
        return "made smaller"
    raise ValueError(f"unknown job: {job}")


def _target(path, options, ext=".pdf"):
    """Where the result of one file goes: the chosen folder, or beside the file with the suffix."""
    stem = os.path.splitext(os.path.basename(path))[0]
    folder = options.get("folder") or os.path.dirname(os.path.abspath(path))
    suffix = safe_name(options.get("suffix", ""), "", 60)
    if suffix:
        stem += " " + suffix
    elif not options.get("folder"):
        stem += " result"
    return unique(os.path.join(folder, stem + ext))


def _write(target, options, make):
    """Build a new file under a temporary name, then give it its own. make(temp) writes it."""
    temp = temp_beside(target, options.get("run", ""))
    try:
        make(temp)
        publish(temp, target)
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return target


def _bytes(temp, data):
    with open(temp, "xb") as f:
        f.write(data)


def _save(job, doc, temp):
    if job == "reduce":
        doc.optimize(temp)
    else:
        doc.save(temp)


def _replace(job, doc, path, options):
    """Put the result in place of the original, unless that could lose something."""
    if doc.signed:
        raise ValueError("it is digitally signed, so it was not replaced")
    if doc.doc.is_repaired:
        raise ValueError("it is damaged, so it was not replaced")
    if doc._permissions is not None:
        raise ValueError("its author restricts changes, so it was not replaced")
    before = doc._disk
    temp = temp_beside(path, options.get("run", ""))
    try:
        _save(job, doc, temp)

        def unchanged():
            if disk_version(os.path.realpath(path))[0] != before:
                raise ValueError("the file changed on disk meanwhile, so it was not replaced")

        replace_file(temp, os.path.realpath(path), unchanged)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def process(job, path, options, state) -> tuple[str, list]:
    """One file. (what was done, the files written). Raises when nothing was."""
    doc = _open(path)
    try:
        notes = ["it was damaged; check the result"] if doc.doc.is_repaired else []
        if doc._permissions is not None and job not in ("summary", "export"):
            notes.append("its author restricts changes; the result keeps that protection")
        if job == "summary":
            target = _target(path, {**options, "suffix": options.get("suffix") or "summary"})
            count = []
            _write(target, options, lambda t: count.append(doc.export_markup_summary(t)))
            return "; ".join([f"{count[0]} markup(s) in the report", *notes]), [target]
        if job == "export":
            return _export(doc, path, options, notes)
        if job == "split":
            return _split(doc, path, options, notes)
        was = os.path.getsize(path)
        done = _change(job, doc, options, state)
        if doc.signed:
            notes.append("its signature will not be valid in the result")
        if options.get("replace"):
            if done == "nothing to flatten":
                return done, []
            _replace(job, doc, path, options)
            target = path
        else:
            target = _write(_target(path, options), options, lambda t: _save(job, doc, t))
        if job == "reduce":
            done = f"{was // 1024:,} KB to {os.path.getsize(target) // 1024:,} KB"
        return "; ".join([done, *notes]), [target]
    finally:
        doc.doc.close()


def _export(doc, path, options, notes):
    kind = options.get("format", "csv")
    if kind in ("csv", "totals"):
        target = _target(path, {**options, "suffix": options.get("suffix") or ("markups" if kind == "csv" else "totals")},
                         ".csv")
        _write(target, options, doc.export_csv if kind == "csv" else doc.export_summary_csv)
        return "; ".join(["exported", *notes]), [target]
    if kind == "text":
        target = _target(path, {**options, "suffix": options.get("suffix") or "text"}, ".txt")
        text = "\f".join(doc.page_text(i) for i in range(doc.page_count))
        _write(target, options, lambda t: _bytes(t, text.encode("utf-8")))
        return "; ".join(["exported", *notes]), [target]
    if kind != "png":
        raise ValueError(f"unknown format: {kind}")
    dpi = _number(options, "dpi", 150, 36, 600)
    made = []
    for i in range(doc.page_count):
        size = doc.doc[i].rect
        zoom = min(dpi / 72, 10000 / max(size.width, size.height))
        target = _target(path, {**options, "suffix": f"{options.get('suffix', '')} page {i + 1:03d}"}, ".png")
        data = doc.render(i, zoom).tobytes("png")
        made.append(_write(target, options, lambda t: _bytes(t, data)))
    return "; ".join([f"{len(made)} picture(s)", *notes]), made


def _parts(doc, options) -> list:
    """[(name part, pages)] of a split."""
    count, how = doc.page_count, options.get("how", "pages")
    if how == "pages":
        every = int(_number(options, "every", 1, 1, 100000))
        return [(f"{i // every + 1:03d}", list(range(i, min(i + every, count)))) for i in range(0, count, every)]
    if how == "bookmarks":
        starts = {}
        for level, title, page in doc.doc.get_toc():
            if level == 1 and 1 <= page <= count:
                starts.setdefault(page - 1, title)
        if not starts:
            raise ValueError("it has no bookmarks to split at")
        starts.setdefault(0, "Start")
        at = sorted(starts)
        return [(f"{k + 1:03d} {safe_name(starts[a])}", list(range(a, b)))
                for k, (a, b) in enumerate(zip(at, at[1:] + [count]))]
    if how == "size":
        limit = _number(options, "megabytes", 10, .01, 100000) * 1024 * 1024
        size = lambda a, b: len(page_clip._build(doc, list(range(a, b))).data)  # noqa: E731
        parts, start = [], 0
        while start < count:
            fits, over = start + 1, None                  # one page always goes, however big
            step = 1
            while over is None and fits < count:
                end = min(fits + step, count)
                if size(start, end) <= limit:
                    fits, step = end, step * 2
                else:
                    over = end
            while over is not None and over - fits > 1:
                middle = (fits + over) // 2
                fits, over = (middle, over) if size(start, middle) <= limit else (fits, middle)
            parts.append((f"{len(parts) + 1:03d}", list(range(start, fits))))
            start = fits
        return parts
    raise ValueError(f"unknown way to split: {how}")


def _split(doc, path, options, notes):
    made, big = [], 0
    for name, pages in _parts(doc, options):
        clip = page_clip._build(doc, pages)
        if options.get("how") == "size" and len(clip.data) > float(options.get("megabytes", 10)) * 1024 * 1024:
            big += 1
        target = _target(path, {**options, "suffix": f"{options.get('suffix', '')} {name}"})
        made.append(_write(target, options, lambda t: _bytes(t, clip.data)))
    if big:
        notes = [*notes, f"{big} single page(s) are larger than the size asked for"]
    return "; ".join([f"{len(made)} file(s)", *notes]), made


def combine(paths, options, send, stopped) -> None:
    """Every readable file, in order, into one new PDF with a bookmark for each."""
    merged, starts = None, []
    try:
        for i, path in enumerate(paths):
            if stopped():
                return
            send("start", i, None)
            try:
                probe = _open(path)
                try:
                    _protected(probe)
                    pages = probe.page_count
                    damaged = "; it was damaged, check the result" if probe.doc.is_repaired else ""
                finally:
                    probe.doc.close()
                if merged is None:
                    merged, at = _open(path), 0
                else:
                    at = merged.page_count
                    page_clip.insert_file(merged, path, at)
                    merged.clear_history()
                starts.append((os.path.splitext(os.path.basename(path))[0], at))
                send("done", i, (True, f"{pages} page(s) added{damaged}", []))
            except Exception as e:
                send("done", i, (False, str(e) or type(e).__name__, []))
        if merged is None or stopped():
            return
        toc, ends = [], [at for _n, at in starts[1:]] + [merged.page_count]
        have = merged.doc.get_toc()
        for (name, at), end in zip(starts, ends):
            toc.append([1, name, at + 1])
            toc += [[level + 1, title, page] for level, title, page in have if at < page <= end]
        merged.doc.set_toc(page_clip._relevel(toc))
        folder = options.get("folder") or os.path.dirname(os.path.abspath(paths[0]))
        target = unique(os.path.join(folder, safe_name(options.get("name", ""), "Combined") + ".pdf"))
        _write(target, options, merged.save)
        send("made", -1, target)
    finally:
        if merged is not None:
            merged.doc.close()


def run_files(job, paths, options, send, stopped=lambda: False, first=0) -> None:
    """send(kind, index, data): "start", "done" (ok, message, files), and "made" for the combined file."""
    if job not in JOBS:
        raise ValueError(f"unknown job: {job}")
    if job == "combine":
        return combine(paths, options, send, stopped)
    state = {"next": options["next"]} if "next" in options else {}
    for i in range(first, len(paths)):
        if stopped():
            return
        send("start", i, None)
        try:
            message, made = process(job, paths[i], options, state)
            send("done", i, (True, message, made))
        except Exception as e:                  # this file is reported, the rest go on
            send("done", i, (False, str(e) or type(e).__name__, []))
        if "next" in state:
            send("state", i, state["next"])


def worker(sender, stop, job, paths, options, first=0):
    """The batch process."""
    import pymupdf as fitz
    fitz.TOOLS.mupdf_display_errors(False)
    with sender:
        try:
            run_files(job, paths, options, lambda *message: sender.send(message), stop.is_set, first)
            sender.send(("end", -1, None))
        except Exception as e:
            sender.send(("error", -1, str(e) or type(e).__name__))
