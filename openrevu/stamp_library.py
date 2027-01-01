"""Persistent custom stamps: text stamps with tokens and imported PNG/JPG/SVG/PDF artwork.

A stamp is placed as a real /Stamp annotation whose appearance is a form XObject,
so text, SVG and PDF artwork stay vector when zoomed, printed or flattened.
This module must not import Qt.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import tempfile
import time
import uuid
import zipfile
import zlib
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from html import escape

import pymupdf as fitz
import pymupdf.mupdf as mupdf

from ._util import replace_file, undo_step

SET_SUFFIX = ".orstamps"
BORDERS = ("none", "rectangle", "rounded")
TOKENS = ("author", "date", "time", "page", "pages", "file")
TYPES = {".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".svg": "svg", ".pdf": "pdf"}

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 50_000_000
MAX_STAMPS = 500
MAX_NAME = 100
MAX_LINE = 200
MAX_MANIFEST_BYTES = 5 * 1024 * 1024
MAX_SET_BYTES = 200 * 1024 * 1024

ART_WIDTH = 216          # natural width of a text stamp, points
NATURAL_SIDE = (36, 216)  # longest side of an imported stamp when placed at a point

# Asset names are generated here; anything else (paths, drive letters, streams) is refused.
_ASSET = re.compile(r"[0-9a-f]{32}\.(png|jpg|svg|pdf)")
_TOKEN = re.compile(r"\{(%s)\}" % "|".join(TOKENS))


@dataclass(frozen=True)
class Stamp:
    name: str
    kind: str = "text"             # "text" or "file"
    lines: tuple = ()
    color: tuple = (0.0, 0.4, 0.25)
    border_color: tuple = (0.0, 0.4, 0.25)
    fill: tuple | None = None
    border: str = "rectangle"
    opacity: float = 1.0
    asset: str | None = None


def stamps_dir() -> str:
    """The default library folder. OPENREVU_STAMPS_DIR overrides it. Does not create it."""
    d = os.environ.get("OPENREVU_STAMPS_DIR")
    if not d:
        if sys.platform.startswith("win"):
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            d = os.path.join(base, "OpenRevu", "stamps")
        elif sys.platform == "darwin":
            d = os.path.expanduser("~/Library/Application Support/OpenRevu/stamps")
        else:
            d = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                             "openrevu", "stamps")
    return d


def resolve_tokens(text: str, doc=None, pno: int = 0, *, now: datetime | None = None) -> str:
    """Replace the known {tokens} in one pass. Anything else, including braces, stays literal."""
    now = now or datetime.now()
    if doc is None:
        import getpass
        author, pages, name, pno = getpass.getuser(), 1, "Document.pdf", 0
    else:
        author, pages = doc.author, doc.page_count
        name = os.path.basename(doc.path or doc.suggested_path or "") or "Untitled"
    values = {"author": author, "date": now.date().isoformat(), "time": now.strftime("%H:%M"),
              "page": str(pno + 1), "pages": str(pages), "file": name}
    return _TOKEN.sub(lambda m: values[m.group(1)], text)


def _color(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3 or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in value):
        raise ValueError("A colour is three numbers from 0 to 1.")
    return tuple(float(v) for v in value)


def _clean_name(name) -> str:
    if not isinstance(name, str):
        raise ValueError("A stamp needs a name.")
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME or not name.isprintable():
        raise ValueError(f"A stamp name is 1 to {MAX_NAME} characters.")
    return name


def _clean(s: Stamp) -> Stamp:
    """Validate and normalise. Every stamp from the user, the disk or a set goes through this."""
    name = _clean_name(s.name)
    if not isinstance(s.lines, (list, tuple)) or len(s.lines) > 3 or any(
            not isinstance(t, str) or len(t) > MAX_LINE for t in s.lines):
        raise ValueError(f"A text stamp has up to 3 lines of {MAX_LINE} characters.")
    lines = tuple(" ".join(t.split()) for t in s.lines)
    opacity = s.opacity
    if isinstance(opacity, bool) or not isinstance(opacity, (int, float)) or not 0.05 <= opacity <= 1:
        raise ValueError("Opacity is between 5% and 100%.")
    if s.border not in BORDERS:
        raise ValueError("Unknown border style.")
    if s.kind == "text":
        if s.asset is not None or not any(lines):
            raise ValueError("A text stamp needs at least one line of text.")
    elif s.kind == "file":
        if not isinstance(s.asset, str) or not _ASSET.fullmatch(s.asset):
            raise ValueError("Invalid stamp asset name.")
    else:
        raise ValueError("Unknown stamp type.")
    return Stamp(name, s.kind, lines, _color(s.color), _color(s.border_color),
                 None if s.fill is None else _color(s.fill), s.border, float(opacity), s.asset)


def _from_dict(d) -> Stamp:
    if not isinstance(d, dict):
        raise ValueError("Invalid stamp entry.")
    return _clean(Stamp(**d))   # TypeError on unknown or missing keys


def _parse_manifest(raw: bytes):
    """(valid stamps, whether anything was wrong)."""
    try:
        entries = json.loads(raw.decode("utf-8"))["stamps"]
        if not isinstance(entries, list) or len(entries) > MAX_STAMPS:
            raise ValueError("Invalid stamp list.")
    except (ValueError, KeyError, TypeError, RecursionError):
        return [], True
    out, bad, names = [], False, set()
    for d in entries:
        try:
            s = _from_dict(d)
            if s.name in names:
                raise ValueError("Duplicate name.")
        except (ValueError, TypeError, OverflowError):
            bad = True
            continue
        names.add(s.name)
        out.append(s)
    return out, bad


def _write_atomic(path: str, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        replace_file(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _read_capped(path: str) -> bytes:
    with open(path, "rb") as f:
        data = f.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"Stamp files are limited to {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    return data


# --- artwork: every stamp becomes a one-page PDF with its origin at (0, 0) ---

def _art_from_data(data: bytes, ext: str) -> fitz.Document:
    """Open validated asset bytes as a PDF page. Raises ValueError if they are not what `ext` says."""
    try:
        if ext in ("png", "jpg"):
            magic = b"\x89PNG\r\n\x1a\n" if ext == "png" else b"\xff\xd8\xff"
            if not data.startswith(magic):
                raise ValueError("The file is not the image type its name says.")
            # Reads the size from the header, before any pixels are decoded.
            image = mupdf.fz_new_image_from_buffer(mupdf.fz_new_buffer_from_copied_data(data))
            w, h = image.w(), image.h()
            if not 0 < w * h <= MAX_PIXELS:
                raise ValueError("The image has more than 50 megapixels.")
            fitz.Pixmap(data)  # decode now, so a truncated file is refused at import
            art = fitz.open()
            page = art.new_page(width=w * .75, height=h * .75)
            page.insert_image(page.rect, stream=data)
            return art
        if ext == "svg":
            with fitz.open(stream=data, filetype="svg") as svg:
                data = svg.convert_to_pdf()
        elif not data.lstrip()[:5] == b"%PDF-":
            raise ValueError("Not a PDF file.")
        art = fitz.open(stream=data, filetype="pdf")
        if art.needs_pass or art.page_count < 1:
            art.close()
            raise ValueError("The file is encrypted or has no pages.")
        rect = art[0].rect
        if not (1 <= rect.width <= 20000 and 1 <= rect.height <= 20000):
            art.close()
            raise ValueError("Unsupported artwork size.")
        return art
    except ValueError:
        raise
    except Exception as e:  # MuPDF reports damaged input with several exception types
        raise ValueError(f"Cannot read this {ext.upper()} file: {e}") from None


def _flat_page(data: bytes, pno: int) -> bytes:
    """One page of a PDF as a plain page: annotations baked, rotation and crop box applied."""
    try:
        with fitz.open(stream=data, filetype="pdf") as src:
            if src.needs_pass:
                raise ValueError("Encrypted PDFs cannot be used as stamps.")
            if not 0 <= pno < src.page_count:
                raise ValueError("That page does not exist.")
            with fitz.open() as one:
                one.insert_pdf(src, from_page=pno, to_page=pno)
                one.bake(annots=True, widgets=True)
                page = one[0]
                size, rotation = page.rect, page.rotation
                page.set_rotation(0)
                with fitz.open() as out:
                    out.new_page(width=size.width, height=size.height).show_pdf_page(
                        fitz.Rect(0, 0, size.width, size.height), one, 0, rotate=-rotation)
                    return out.tobytes(garbage=3, deflate=True)
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Cannot read this PDF page: {e}") from None


def _text_art(s: Stamp, doc, pno):
    """(one-page PDF, resolved text) for a text stamp."""
    now = datetime.now()
    lines = [resolve_tokens(t, doc, pno, now=now) for t in s.lines if t]
    height = 36 + 18 * (len(lines) - 1) + 18
    art = fitz.open()
    page = art.new_page(width=ART_WIDTH, height=height)
    bordered = s.border != "none"
    if bordered or s.fill is not None:
        page.draw_rect(fitz.Rect(1.5, 1.5, ART_WIDTH - 1.5, height - 1.5), width=2.5 if bordered else 0,
                       color=s.border_color if bordered else None, fill=s.fill,
                       radius=.18 if s.border == "rounded" else None)
    ink = "#%02x%02x%02x" % tuple(round(v * 255) for v in s.color)
    top = 9
    for i, line in enumerate(lines):
        row, size = (36, 22) if i == 0 else (18, 11)
        css = (f"* {{margin:0; padding:0; font-family:sans-serif; color:{ink}; white-space:nowrap;"
               f" text-align:center; line-height:1.2; font-size:{size}pt}}")
        html = escape(line)
        page.insert_htmlbox((9, top + (4 if i == 0 else 2), ART_WIDTH - 9, top + row),
                            f"<b>{html}</b>" if i == 0 else html, css=css)
        top += row
    art.subset_fonts()
    return art, "\n".join(lines)


def _add_annot(pdf: fitz.Document, page: fitz.Page, rect, art: fitz.Document, opacity: float,
               inner: int | None = None):
    """A /Stamp annotation at `rect` (annotation space) drawing `art`, upright whatever the page rotation."""
    annot = page.add_stamp_annot(rect, stamp=fitz.Pixmap(fitz.csRGB, (0, 0, 1, 1), True))
    _set_art(pdf, page, annot, rect, art, inner)
    if opacity < 1:
        annot.set_opacity(opacity)  # the annotation's own opacity, so it stays editable
    return annot


def _set_art(pdf: fitz.Document, page: fitz.Page, annot, rect, art: fitz.Document, inner: int | None = None):
    """Put the artwork (page 1 of `art`) into an image stamp and move it to `rect`."""
    annot.set_rect(rect)
    outer = _wrapper(pdf, page, art, inner)
    # Take the image slot of MuPDF's image stamp. MuPDF rebuilds that appearance around
    # whatever is in the slot on update (it needs the Width/Height of an image to do so),
    # so changing and clearing opacity keeps working like on any other markup.
    ap = int(pdf.xref_get_key(annot.xref, "AP/N")[1].split()[0])
    pdf.xref_set_key(ap, "Resources/XObject/I", f"{outer} 0 R")


def _embed(pdf: fitz.Document, art: fitz.Document) -> int:
    """Copy the artwork into the file as a form, which any number of stamps can draw."""
    target = fitz._as_pdf_document(pdf)
    # Private PyMuPDF helper (pinned 1.26.5): copies a page of another PDF into a form XObject.
    inner = mupdf.pdf_to_num(fitz.JM_xobject_from_page(target, art[0], 0, mupdf.pdf_new_graft_map(target)))
    pdf.xref_set_key(inner, "Group", "<</S/Transparency/I true>>")
    return inner


def _wrapper(pdf: fitz.Document, page: fitz.Page, art: fitz.Document, inner: int | None = None) -> int:
    """A form that draws the artwork upright on `page` from an image stamp's slot. `inner`: the artwork is already
    in the file as this form (count marks share it)."""
    if inner is None:
        inner = _embed(pdf, art)
    w, h = art[0].rect.width, art[0].rect.height
    # Maps the artwork onto the unit square, turned against the page rotation.
    x, y = 1 / w, 1 / h
    matrix = {0: (x, 0, 0, y, 0, 0), 90: (0, x, -y, 0, 1, 0),
              180: (-x, 0, 0, -y, 1, 1), 270: (0, -x, y, 0, 0, 1)}[page.rotation % 360]
    outer = pdf.get_new_xref()
    pdf.update_object(outer, f"<</Type/XObject/Subtype/Form/BBox[0 0 {w:g} {h:g}]"
                             f"/Matrix[{' '.join(f'{v:.9f}' for v in matrix)}]"
                             f"/Width {round(w * 10)}/Height {round(h * 10)}"
                             f"/Resources<</XObject<</Art {inner} 0 R>>>>>>")
    pdf.update_stream(outer, b"/Art Do", new=1)
    return outer


def fit_stamp(bounds, aw: float, ah: float, where) -> fitz.Rect:
    """Where artwork of size aw x ah goes on a page of `bounds` (visual coordinates): at a point, centred on it at
    its natural size; in a rectangle, fitted inside it with its proportions kept. Always on the page."""
    where = tuple(float(v) for v in where)
    if len(where) not in (2, 4) or not all(map(math.isfinite, where)):
        raise ValueError("Give a point or a rectangle.")
    if len(where) == 4:
        box = fitz.Rect(where).normalize()
        if box.width < 1 or box.height < 1:
            raise ValueError("The stamp rectangle is too small.")
        scale = min(box.width / aw, box.height / ah)
        cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    else:
        side = max(aw, ah)
        scale = max(NATURAL_SIDE[0], min(side, NATURAL_SIDE[1])) / side
        cx, cy = where
    scale = min(scale, bounds.width / aw, bounds.height / ah)
    w, h = aw * scale, ah * scale
    x = max(0, min(cx - w / 2, bounds.width - w))
    y = max(0, min(cy - h / 2, bounds.height - h))
    return fitz.Rect(x, y, x + w, y + h)


def place_art(doc, art: fitz.Document, pno: int, rect_or_point, *, opacity: float = 1.0, content: str = "Stamp"):
    """Put page 1 of `art` on page `pno` as a stamp, as one undo step, and return the annotation."""
    if not 0 <= pno < doc.page_count:
        raise ValueError("That page does not exist.")
    where = fit_stamp(doc._page(pno).rect, art[0].rect.width, art[0].rect.height, rect_or_point)
    with undo_step(doc):
        page = doc._page(pno)
        annot = _add_annot(doc.doc, page, doc._ru(pno, where), art, opacity)
        annot.set_info(title=doc.author, subject="Stamp", content=content)
        annot.update()
    return annot


def place_on_pages(doc, art: fitz.Document, places: dict, *, content: str = "Stamp") -> None:
    """Put page 1 of `art` on several pages, {page: visual rectangle}, as one undo step. The file holds the artwork
    once, however many pages there are."""
    doc._check(places)
    with undo_step(doc):
        inner = _embed(doc.doc, art)
        for pno, where in places.items():
            page = doc._page(pno)
            annot = _add_annot(doc.doc, page, doc._ru(pno, where), art, 1.0, inner)
            annot.set_info(title=doc.author, subject="Stamp", content=content)
            annot.update()


class StampLibrary:
    """A folder with stamps.json and assets/. Nothing is created until something is saved."""

    def __init__(self, path: str | None = None):
        self.path = os.fspath(path) if path else stamps_dir()
        self.index = os.path.join(self.path, "stamps.json")
        self.assets = os.path.join(self.path, "assets")
        self._stamps: list[Stamp] = []
        self.damaged = False       # stamps.json is unreadable or partly invalid
        self._keep_assets = False  # after damage, never delete assets the old file may use
        self.reload()

    # --- reading ---
    def reload(self) -> None:
        self._stamps, self.damaged = [], False
        try:
            with open(self.index, "rb") as f:
                raw = f.read(MAX_MANIFEST_BYTES + 1)
        except FileNotFoundError:
            return
        except OSError:
            self.damaged = self._keep_assets = True
            return
        if len(raw) > MAX_MANIFEST_BYTES:
            self.damaged = True
        else:
            self._stamps, self.damaged = _parse_manifest(raw)
        self._keep_assets |= self.damaged

    def names(self) -> list[str]:
        return [s.name for s in self._stamps]

    def get(self, name: str) -> Stamp:
        for s in self._stamps:
            if s.name == name:
                return s
        raise KeyError(f"no stamp named {name!r}")

    def asset_path(self, stamp: Stamp) -> str:
        if not stamp.asset or not _ASSET.fullmatch(stamp.asset):
            raise ValueError("Invalid stamp asset name.")
        return os.path.join(self.assets, stamp.asset)

    def _asset_data(self, stamp: Stamp) -> bytes:
        try:
            return _read_capped(self.asset_path(stamp))
        except OSError:
            raise ValueError(f"The artwork of stamp {stamp.name!r} is missing or unreadable.") from None

    # --- writing ---
    def _save(self, stamps: list[Stamp]) -> None:
        if len(stamps) > MAX_STAMPS:
            raise ValueError(f"A library holds at most {MAX_STAMPS} stamps.")
        os.makedirs(self.path, exist_ok=True)
        if self.damaged and os.path.exists(self.index):
            # Raises rather than overwriting if the damaged file cannot be moved.
            os.replace(self.index, f"{self.index}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}")
        data = json.dumps({"version": 1, "stamps": [asdict(s) for s in stamps]}, indent=1, ensure_ascii=False)
        _write_atomic(self.index, data.encode("utf-8"))
        old, self._stamps, self.damaged = self._stamps, stamps, False
        if not self._keep_assets:
            for asset in {s.asset for s in old if s.asset} - {s.asset for s in stamps if s.asset}:
                try:
                    os.unlink(os.path.join(self.assets, asset))
                except OSError:
                    pass

    def _store_asset(self, data: bytes, ext: str) -> str:
        os.makedirs(self.assets, exist_ok=True)
        name = f"{uuid.uuid4().hex}.{ext}"
        _write_atomic(os.path.join(self.assets, name), data)
        return name

    def _discard_assets(self, names) -> None:
        for name in names:
            try:
                os.unlink(os.path.join(self.assets, name))
            except OSError:
                pass

    def unique_name(self, name: str, taken=None) -> str:
        taken = set(self.names() if taken is None else taken)
        base = final = _clean_name(name)
        n = 2
        while final in taken:
            suffix = f" ({n})"
            final, n = base[:MAX_NAME - len(suffix)] + suffix, n + 1
        return final

    def _index_of(self, name: str) -> int:
        return self._stamps.index(self.get(name))

    def _check_free(self, name: str) -> None:
        if name in self.names():
            raise ValueError(f"There is already a stamp named {name!r}.")

    def add(self, stamp: Stamp) -> Stamp:
        """Add a text stamp. Imported artwork is added with import_file."""
        self.reload()
        stamp = _clean(stamp)
        if stamp.kind != "text":
            raise ValueError("Use import_file for image and PDF stamps.")
        self._check_free(stamp.name)
        self._save(self._stamps + [stamp])
        return stamp

    def import_file(self, path, name: str | None = None, page: int = 0, opacity: float = 1.0) -> Stamp:
        """Copy a PNG, JPG, SVG or PDF page (0-based) into the library."""
        path = os.fspath(path)
        ext = TYPES.get(os.path.splitext(path)[1].lower())
        if not ext:
            raise ValueError("Choose a PNG, JPG, SVG or PDF file.")
        data = _read_capped(path)
        if ext == "pdf":
            data = _flat_page(data, page)
            if len(data) > MAX_FILE_BYTES:
                raise ValueError("That PDF page is too large for a stamp.")
        _art_from_data(data, ext).close()
        self.reload()
        stem = os.path.splitext(os.path.basename(path))[0]
        if name is None:
            name = self.unique_name(" ".join(stem.split())[:MAX_NAME] or "Stamp")
        stamp = _clean(Stamp(name, "file", asset=f"{'0' * 32}.{ext}", border="none", opacity=opacity))
        self._check_free(stamp.name)
        stamp = replace(stamp, asset=self._store_asset(data, ext))
        try:
            self._save(self._stamps + [stamp])
        except Exception:
            self._discard_assets([stamp.asset])
            raise
        return stamp

    def update(self, name: str, stamp: Stamp) -> Stamp:
        """Replace the stamp `name`. Its type and artwork cannot change."""
        self.reload()
        i = self._index_of(name)
        old = self._stamps[i]
        stamp = _clean(replace(stamp, kind=old.kind, asset=old.asset))
        if stamp.name != name:
            self._check_free(stamp.name)
        self._save(self._stamps[:i] + [stamp] + self._stamps[i + 1:])
        return stamp

    def rename(self, name: str, new_name: str) -> Stamp:
        self.reload()
        return self.update(name, replace(self.get(name), name=new_name))

    def duplicate(self, name: str) -> str:
        self.reload()
        i = self._index_of(name)
        copy = replace(self._stamps[i], name=self.unique_name(name))
        self._save(self._stamps[:i + 1] + [copy] + self._stamps[i + 1:])  # artwork is shared
        return copy.name

    def remove(self, name: str) -> None:
        self.reload()
        i = self._index_of(name)
        self._save(self._stamps[:i] + self._stamps[i + 1:])

    def move(self, name: str, offset: int) -> None:
        """Move a stamp up (negative) or down the list."""
        self.reload()
        stamps = list(self._stamps)
        i = self._index_of(name)
        stamp = stamps.pop(i)
        stamps.insert(max(0, min(i + offset, len(stamps))), stamp)
        if stamps != self._stamps:
            self._save(stamps)

    def reorder(self, names) -> None:
        self.reload()
        names = list(names)
        if sorted(names) != sorted(self.names()):
            raise ValueError("The new order must list every stamp once.")
        self._save([self.get(n) for n in names])

    # --- shareable sets ---
    def export_set(self, path, names=None) -> str:
        """Write stamps (all by default) to one .orstamps file and return its path."""
        path = os.fspath(path)
        if not path.lower().endswith(SET_SUFFIX):
            path += SET_SUFFIX
        stamps = [self.get(n) for n in (self.names() if names is None else names)]
        if not stamps:
            raise ValueError("There are no stamps to export.")
        assets = {s.asset: self._asset_data(s) for s in stamps if s.asset}
        manifest = json.dumps({"version": 1, "stamps": [asdict(s) for s in stamps]}, ensure_ascii=False)
        if len(manifest.encode("utf-8")) + sum(map(len, assets.values())) > MAX_SET_BYTES:
            raise ValueError("The set is too large; export fewer stamps.")
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("stamps.json", manifest)
                for name, data in assets.items():
                    z.writestr("assets/" + name, data)
            replace_file(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return path

    @staticmethod
    def _read_set(path):
        """Validate a whole set in memory: (stamps, {asset name: bytes}). Nothing is extracted to disk."""
        if os.path.getsize(path) > MAX_SET_BYTES:
            raise ValueError("The stamp set is too large.")
        total, files = 0, {}
        try:
            with zipfile.ZipFile(path) as z:
                members = z.infolist()
                if len(members) > MAX_STAMPS + 1:
                    raise ValueError("The stamp set has too many files.")
                for info in members:
                    name = info.filename
                    if name == "stamps.json":
                        limit = MAX_MANIFEST_BYTES
                    elif name.startswith("assets/") and _ASSET.fullmatch(name[7:]):
                        limit = MAX_FILE_BYTES
                    else:
                        raise ValueError(f"Unexpected file in stamp set: {name!r}")
                    if name in files:
                        raise ValueError("The stamp set repeats a file.")
                    with z.open(info) as f:
                        data = f.read(limit + 1)  # the declared size is not trusted
                    total += len(data)
                    if len(data) > limit or total > MAX_SET_BYTES:
                        raise ValueError("A file in the stamp set is too large.")
                    files[name] = data
        except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, EOFError,
                zlib.error) as e:
            raise ValueError(f"Not a readable stamp set: {e}") from None
        if "stamps.json" not in files:
            raise ValueError("This is not a stamp set.")
        stamps, bad = _parse_manifest(files.pop("stamps.json"))
        if bad or not stamps:
            raise ValueError("The stamp set list is invalid.")
        assets = {name[7:]: data for name, data in files.items()}
        if set(assets) != {s.asset for s in stamps if s.asset}:
            raise ValueError("The stamp set artwork does not match its list.")
        for name, data in assets.items():
            _art_from_data(data, name.rsplit(".", 1)[1]).close()
        return stamps, assets

    def import_set(self, path) -> list[str]:
        """Add every stamp of an .orstamps file, or none. Clashing names get a number. Returns the new names."""
        stamps, assets = self._read_set(os.fspath(path))
        self.reload()
        if len(self._stamps) + len(stamps) > MAX_STAMPS:
            raise ValueError(f"A library holds at most {MAX_STAMPS} stamps.")
        taken, added, stored = self.names(), [], {}
        try:
            for s in stamps:
                if s.asset and s.asset not in stored:
                    stored[s.asset] = self._store_asset(assets[s.asset], s.asset.rsplit(".", 1)[1])
                name = self.unique_name(s.name, taken)
                taken.append(name)
                added.append(replace(s, name=name, asset=stored.get(s.asset)))
            self._save(self._stamps + added)
        except Exception:
            self._discard_assets(stored.values())
            raise
        return [s.name for s in added]

    # --- drawing ---
    def _art(self, stamp: Stamp, doc, pno):
        """(one-page PDF of the artwork, annotation text)."""
        if stamp.kind == "text":
            return _text_art(stamp, doc, pno)
        return _art_from_data(self._asset_data(stamp), stamp.asset.rsplit(".", 1)[1]), stamp.name

    def preview(self, stamp, width: int, doc=None, pno: int = 0) -> fitz.Pixmap:
        """The stamp as it will look, `width` pixels wide, with premultiplied alpha."""
        stamp = self.get(stamp) if isinstance(stamp, str) else _clean(stamp)
        art, _ = self._art(stamp, doc, pno)
        with art, fitz.open() as sheet:
            size = art[0].rect
            page = sheet.new_page(width=size.width, height=size.height)
            _add_annot(sheet, page, page.rect, art, stamp.opacity).update()
            zoom = max(1, width) / size.width
            zoom = min(zoom, 4096 / max(size.width, size.height))
            return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True)

    def place(self, doc, stamp, pno: int, rect_or_point):
        """Place a stamp (name or Stamp) as one undo step and return the annotation.

        A point centres it at its natural size; a rect fits it inside, keeping proportions.
        Coordinates are visual page coordinates and the result is kept on the page.
        """
        stamp = self.get(stamp) if isinstance(stamp, str) else _clean(stamp)
        if not 0 <= pno < doc.page_count:
            raise ValueError("That page does not exist.")
        art, content = self._art(stamp, doc, pno)
        with art:
            return place_art(doc, art, pno, rect_or_point, opacity=stamp.opacity, content=content)
