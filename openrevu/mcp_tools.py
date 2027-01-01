"""The operations Claude can run on the app window. Every method here runs on the GUI thread.

Nothing here may open a dialog (the caller is not at the screen), so it does not use Main._run, Main.open or
Document.save. Expected failures raise Refused; the bridge turns every exception into an error reply."""
from __future__ import annotations

import base64
import hashlib
import math
import multiprocessing
import os
import re
import secrets
import tempfile

import pymupdf as fitz

from . import (__version__, counting, markup_shapes, measure_extend, measure_label, measure_style, quantities,
               scale_ops, scale_setup, stamp_library, takeoff_model, turn, visual_match)
from ._qt import QtCore, QtWidgets as W
from ._util import undo_step
from .core import STATUSES, TEXT_MARKUP_TYPES, UNITS, Document, Markup, Scale, _xget
from .markup_meta import status_names
from .filesafety import PasswordRequired, same_file
from .geometry import SnapIndex, check_cutouts, self_crossing, visual_area
from .selection import GROUP_KEY

ID_KEY = "OR_McpId"            # marks markups made here, and gives them an id that survives undo and save
AUTHOR = "Claude"
SEARCH_TIMEOUT = 300           # seconds
MAX_WORDS, MAX_TEXT = 1000, 4000     # reply sizes: MCP clients cut off long tool output
MAX_MATCHES = 500
# Methods that change something: also refused while the user is half way through drawing.
WRITES = {"open_document", "activate_document", "set_scale", "measure_length", "measure_perimeter", "measure_area",
          "fill_area", "place_counts", "place_symbol_counts", "add_markup", "update_markup", "delete_markups",
          "set_assembly", "set_measurement", "set_units", "undo", "goto", "save_copy", "place_stamp",
          "edit_pages", "print_document"}
# edit_pages: the arguments each action takes, besides `document`
PAGE_ACTIONS = {
    "label": {"labels"}, "number": {"pages", "all_pages", "prefix", "start", "digits"},
    "clear_labels": {"pages", "all_pages"}, "delete": {"pages"}, "move": {"pages", "after"},
    "rotate": {"pages", "all_pages", "degrees"}, "insert_blank": {"after", "size", "width", "height", "orientation"},
    "insert_pdf": {"after", "path"}, "copy": {"pages", "all_pages"}, "cut": {"pages"}, "paste": {"after"},
    "flatten": {"pages", "all_pages"}, "grayscale": {"pages", "all_pages", "include_markups"}}
QUANTITY_KEYS = {"height", "slope", "rise", "drop", "wall_sides", "openings", "total_as"}
STYLE_KEYS = {"format", "label", "line_width", "fill"}
FILLABLE = ("Square", "Circle", "Polygon", "FreeText")


class Refused(Exception):
    """An expected failure; the message goes to Claude as it is."""


# ---------- argument checks ----------
def number(v, what="value", lo=None, hi=None) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise Refused(f"{what} must be a finite number")
    if lo is not None and v < lo or hi is not None and v > hi:
        raise Refused(f"{what} must be between {lo} and {hi}")
    return float(v)


def integer(v, what="value", lo=None, hi=None) -> int:
    if number(v, what, lo, hi) != int(v):
        raise Refused(f"{what} must be a whole number")
    return int(v)


def string(v, what, limit=MAX_TEXT, required=True) -> str:
    if v is None and not required:
        return ""
    if not isinstance(v, str) or len(v) > limit or "\0" in v or (required and not v.strip()):
        raise Refused(f"{what} must be text of at most {limit} characters" + (", not empty" if required else ""))
    return v


def listing(v, what, lo=1, hi=200) -> list:
    if not isinstance(v, list) or not lo <= len(v) <= hi:
        raise Refused(f"{what} must be a list of {lo} to {hi} items")
    return v


def colour(v, default):
    if v is None:
        return default
    if not isinstance(v, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        raise Refused("color must be '#rrggbb'")
    return tuple(int(v[i:i + 2], 16) / 255 for i in (1, 3, 5))


def point(v, bounds, what="point") -> tuple:
    if not isinstance(v, list) or len(v) != 2:
        raise Refused(f"{what} must be [x, y]")
    x, y = number(v[0], what), number(v[1], what)
    if not (-.5 <= x <= bounds.width + .5 and -.5 <= y <= bounds.height + .5):
        raise Refused(f"{what} ({x:g}, {y:g}) is outside the page ({bounds.width:g} x {bounds.height:g} points)")
    return x, y


_point = point        # where a method has an argument of the same name


def points(v, bounds, lo, hi=500, what="points") -> list:
    return [point(p, bounds, what) for p in listing(v, what, lo, hi)]


def rectangle(v, bounds, what="rect") -> fitz.Rect:
    if not isinstance(v, list) or len(v) != 4:
        raise Refused(f"{what} must be [x0, y0, x1, y1]")
    r = fitz.Rect(*point(v[:2], bounds, what), *point(v[2:], bounds, what)).normalize()
    if r.width < 1 or r.height < 1:
        raise Refused(f"{what} must have a width and a height")
    return r


def outline(v, bounds, what="points") -> list:
    """A simple polygon. Crossing edges would silently give a wrong area."""
    pts = points(v, bounds, 3, what=what)
    if len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1e-6:
        pts.pop()
    if self_crossing(pts):
        raise Refused(f"the edges of {what} cross each other; give the corners in order around the shape")
    if visual_area(pts) < 1:
        raise Refused(f"{what} has no area")
    return pts


def hex_colour(rgb):
    """'#rrggbb' for a PDF colour (gray or RGB), else None."""
    rgb = list(rgb or ())
    if len(rgb) == 1:
        rgb *= 3
    return "#" + "".join(f"{round(v * 255):02x}" for v in rgb) if len(rgb) == 3 else None


def style_options(format=None, label=None, line_width=None, fill=None) -> dict:  # noqa: A002
    """Checked arguments of Tools._restyle. A measurement's label takes font, bold, size, color ('line': the
    line's) and box ('none': no box); fill 'none' takes the fill away."""
    out = {}
    if format is not None:
        out["format"] = string(format, "format", 20, required=False)
    if label is not None:
        if not isinstance(label, dict) or not label or set(label) - {"font", "bold", "size", "color", "box"}:
            raise Refused("label takes font, bold, size, color and box")
        look = {}
        if "font" in label:
            if label["font"] not in measure_label.FONTS:
                raise Refused(f"font must be one of {', '.join(measure_label.FONTS)}")
            look["font"] = label["font"]
        if "bold" in label:
            if not isinstance(label["bold"], bool):
                raise Refused("bold must be true or false")
            look["bold"] = label["bold"]
        if "size" in label:
            look["size"] = number(label["size"], "label size", 4, 288)
        if "color" in label:
            look["color"] = None if label["color"] == "line" else list(colour(label["color"], None) or ()) or None
        if "box" in label:
            look["fill"] = [] if label["box"] in ("none", None) else list(colour(label["box"], None))
        out["label"] = look
    if line_width is not None:
        out["width"] = number(line_width, "line_width", 0, 50)
    if fill is not None:
        out["fill"] = [] if fill == "none" else list(colour(fill, None))
    return out


def rounded(values) -> list:
    return [round(float(v), 2) for v in values]


def quantity_changes(item, unit) -> dict:
    """The keys of an item that set measurement properties, as arguments of quantities.set_properties.
    Lengths are in the scale's unit, openings in that unit squared."""
    changes = {}
    for key, name in (("height", "depth_in"), ("depth", "depth_in"), ("rise", "rise_in"), ("drop", "drop_in")):
        if item.get(key) is not None:
            v = number(item[key], key, 0, 1e6)
            changes[name] = v / UNITS[unit] if v else None
    if item.get("openings") is not None:
        v = number(item["openings"], "openings", 0, 1e9)
        changes["openings_sq_in"] = v / quantities.per_inch(unit, 2) or None
    if item.get("slope") is not None:
        changes["slope"] = string(item["slope"], "slope", 20, required=False)
    if item.get("wall_sides") is not None:
        changes["sides"] = integer(item["wall_sides"], "wall_sides", 1, 2)
    if item.get("total_as") is not None:
        changes["main"] = string(item["total_as"], "total_as", 20, required=False)
    return changes


# ---------- markup ids ----------
def _fingerprint(m) -> str:
    """For markups not made here: changes when the markup's object, identity or geometry changes, so a stale id
    matches nothing and never hits another markup (undo can give a new markup the xref of an old one)."""
    doc = m.d.doc
    parts = [str(m.xref)] + [str(_xget(doc, m.xref, k))
                             for k in ("Subtype", "NM", "CreationDate", "Rect", "Vertices", "L", "InkList",
                                       "QuadPoints")]
    return "u" + hashlib.sha1("|".join(parts).encode("utf-8", "replace")).hexdigest()[:16]


def marked_keys(markups) -> list:
    """[(key, markup)] for every markup, stable keys for the ones made here."""
    marks = [_xget(m.d.doc, m.xref, ID_KEY) for m in markups]
    seen: dict = {}
    for k in marks:
        seen[k] = seen.get(k, 0) + 1
    # A duplicated page copies the mark; then neither copy may be found by it.
    return [("c" + k if k and seen[k] == 1 else _fingerprint(m), m) for k, m in zip(marks, markups)]


def doc_id(doc) -> str:
    return doc.recovery_id[:12]


def _layout(doc) -> list:
    """Which pages there are, in what order and which way round."""
    xrefs = [doc.doc.page_xref(i) for i in range(doc.page_count)]
    return [(x, doc.doc.xref_get_key(x, "Rotate")[1]) for x in xrefs]


class Pending:
    """A reply that comes later: the symbol search runs in its own process, so the window stays responsive."""

    def __init__(self, tools, doc, rect, options):
        self.tools, self.doc, self.rect = tools, doc, rect
        self.revision, self.pages = doc.revision, options["pages"]
        self.done = None
        ctx = multiprocessing.get_context("spawn")
        self.receiver, sender = ctx.Pipe(duplex=False)
        self.job = ctx.Process(target=visual_match.worker,
                               args=(sender, doc._dump(), doc._password, options), daemon=True)
        try:
            self.job.start()
        finally:
            sender.close()
        self.clock = QtCore.QElapsedTimer()
        self.clock.start()
        self.timer = QtCore.QTimer(interval=50)
        self.timer.timeout.connect(self._poll)
        self.timer.start()

    def _poll(self):
        outcome = None
        try:
            while outcome is None and self.receiver.poll():
                kind, data = self.receiver.recv()
                if kind != "progress":
                    outcome = kind, data
        except (OSError, EOFError):
            outcome = "error", "the search process stopped unexpectedly"
        if outcome is None:
            if self.clock.elapsed() < SEARCH_TIMEOUT * 1000:
                return
            outcome = "error", "the search took too long; search fewer pages"
        done = self.done
        self.cancel()
        try:
            if outcome[0] != "result":
                raise Refused(str(outcome[1]))
            done(True, self.tools.finish_search(self, outcome[1]))
        except Exception as e:  # noqa: BLE001 - becomes the error reply
            done(False, str(e))

    def cancel(self):
        if self.tools.pending is not self:
            return
        self.tools.pending = None
        self.done = None
        self.timer.stop()
        if self.job.is_alive():
            self.job.join(timeout=.05)
        if self.job.is_alive():
            self.job.terminate()
        self.job.join()
        self.job.close()
        self.receiver.close()


class ClassicHost:
    """What Tools needs from the classic window. The Qt Quick interface has its own, in quick/claude.py.

    A host gives `views` of the open documents, each with .doc, .current_page(), .goto_page(i) and .catch_up()."""

    def __init__(self, window):
        self.window = window

    def busy(self, write: bool) -> str:
        """Why the window cannot be touched now, or ""."""
        app = W.QApplication
        if app.activeModalWidget() is not None:
            return "a dialog is open"
        if app.mouseButtons() != QtCore.Qt.NoButton:
            return "a mouse button is held down"
        if self.window._busy:
            return "the window is updating"
        canvases = self.window.canvases()
        if any(cv._mode for cv in canvases):
            return "the user is dragging"
        if write:
            if any(cv.text_editor for cv in canvases):
                return "the user is typing the text of a markup"
            if any(cv.drawing() for cv in canvases):
                return "the user is drawing a markup"
            if any(cv.forms.editing for cv in canvases):
                return "the user is filling in a form field"
            if app.activePopupWidget() is not None:
                return "a menu is open"
            comment = self.window.p_comment
            selected = self.window._selected()
            if comment.hasFocus() and selected is not None and comment.toPlainText() != selected.comment:
                return "the user is typing a comment"
            fields = [self.window.p_subject] + [ed for _, ed in self.window.p_custom_editors.values()]
            if any(isinstance(f, W.QLineEdit) and f.hasFocus() and f.isModified() for f in fields):
                return "the user is typing in the properties panel"
        return ""

    def dress(self, markup, tool):
        """The ways of writing a new measurement that the app uses for the person's own."""

    def stamps(self):
        """(the stamp_art module, the folder of the person's stamps)."""
        raise Refused("stamps are placed through this connection in the new OpenRevu only; in this app, ask the user "
                      "to place the stamp")

    def page_ops(self):
        """The module that does things to whole pages."""
        raise Refused("page changes are made through this connection in the new OpenRevu only; in this app, ask the "
                      "user to do it")

    def pages_moved(self, view):
        """Pages were added, removed, moved or turned: page numbers kept elsewhere are stale."""

    def print_sheet(self, view, pages):
        raise Refused("printing through this connection needs the new OpenRevu; in this app, ask the user to press "
                      "Ctrl+P (Cmd+P on a Mac)")

    def active(self):
        return self.window.cv

    def documents(self):
        """One view of each open document, the one in the active pane where there are two."""
        return self.window.documents()

    def name(self, doc) -> str:
        return self.window.doc_name(doc)

    def show(self, view):
        self.window.show_canvas(view)

    def load(self, path):
        return Document(path)

    def attach(self, doc, path):
        """Show a document just loaded; returns its view."""
        self.window.prefs.add_recent(path)
        self.window._attach(doc, os.path.basename(path))
        return self.window.cv

    def refresh(self, view, reload=False):
        """What Main._run does after an operation."""
        view.reload() if reload else view.invalidate()
        if view.doc is self.window.doc:
            self.window._after_change()
        else:
            self.window._update_titles(view.doc)

    def undone(self, view):
        if view.doc is self.window.doc:
            self.window.refresh_thumbs()
            self.window.refresh_toc()
            self.window.refresh_layers()


class Tools:
    def __init__(self, window, host=None):
        self.host = host or ClassicHost(window)
        self.pending = None
        self.author = AUTHOR         # who asked; the bridge sets it for each request
        self.searches: dict = {}     # search_id -> {doc, revision, matches, rect}

    def call(self, method: str, params: dict):
        """Run one operation. Returns a JSON-able result or a Pending."""
        op = getattr(self, "op_" + method, None) if isinstance(method, str) else None
        if op is None or not isinstance(params, dict):
            raise Refused("unknown request")
        if method != "status":
            reason = self.busy(method in WRITES)
            if reason:
                raise Refused(f"OpenRevu is busy: {reason}. Try again when the user has finished.")
        try:
            return op(**params)
        except TypeError as e:
            if "op_" in str(e):
                raise Refused(f"wrong arguments for {method}") from None
            raise

    def close(self):
        if self.pending:
            done, self.pending.done = self.pending.done, None
            self.pending.cancel()
            if done:
                done(False, "the AI connection was turned off")
        self.searches.clear()

    # ---------- the window ----------
    def busy(self, write: bool) -> str:
        return self.host.busy(write)

    def _documents(self):
        return self.host.documents()

    def _canvas(self, document=None):
        """The view of a document, or of the one in front."""
        if document is None:
            view = self.host.active()
            if view is None:
                raise Refused("no document is open; use open_document")
            return view
        for cv in self._documents():
            if doc_id(cv.doc) == document:
                cv.catch_up()
                return cv
        raise Refused(f"no open document has the id {document!r}; see list_documents")

    def _page(self, cv, page) -> int:
        return integer(page, "page", 1, cv.doc.page_count) - 1

    def _carry(self, doc, before):
        """Our own change does not alter page content: searches that were current stay usable."""
        for s in self.searches.values():
            if s["doc"] is doc and s["revision"] == before:
                s["revision"] = doc.revision
        if self.pending and self.pending.doc is doc and self.pending.revision == before:
            self.pending.revision = doc.revision

    def _write(self, cv, change, *, reload=False):
        """Run change() as one undo step, all or nothing, and show the result."""
        doc = cv.doc
        before, generation, author = doc.revision, doc.generation, doc.author
        layout = _layout(doc)
        doc.author = self.author
        try:
            with undo_step(doc):
                result = change()
        except Exception:
            if doc.generation != generation:     # rolled back: the page objects are new
                if getattr(doc, "_mcp_revision", None) == before:
                    doc._mcp_revision = doc.revision
                self._carry(doc, before)
                self.host.refresh(cv, reload=True)
            raise
        finally:
            doc.author = author
        ours = getattr(doc, "_mcp_revision", None) == before
        doc._mcp_steps = (doc._mcp_steps if ours else 0) + 1
        doc._mcp_revision = doc.revision
        if _layout(doc) == layout:          # otherwise a search's page numbers are stale: it is not carried
            self._carry(doc, before)
        else:
            self.host.pages_moved(cv)
        self.host.refresh(cv, reload=reload or doc.generation != generation)
        return result

    def _tag(self, doc, xref) -> str:
        key = secrets.token_hex(8)
        doc.doc.xref_set_key(xref, ID_KEY, f"({key})")
        return f"{doc_id(doc)}:c{key}"

    # ---------- documents ----------
    def _describe_doc(self, cv):
        d, front = cv.doc, self.host.active()
        return {"document": doc_id(d), "name": self.host.name(d), "path": d.path, "pages": d.page_count,
                "unsaved_changes": d.modified, "active": front is not None and d is front.doc,
                "current_page": cv.current_page() + 1}

    def op_status(self):
        cv = self.host.active()
        return {"connected": True, "version": __version__, "busy": self.busy(True) or None,
                "open_documents": len(self._documents()),
                "active": self._describe_doc(cv) if cv else None}

    def op_list_documents(self):
        return {"documents": [self._describe_doc(cv) for cv in self._documents()]}

    def op_open_document(self, path):
        path = string(path, "path")
        if not os.path.isabs(path) or not path.lower().endswith(".pdf"):
            raise Refused("give the absolute path of a .pdf file")
        for cv in self._documents():
            if cv.doc.path and same_file(cv.doc.path, path):
                self.host.show(cv)
                return self._describe_doc(cv)
        if not os.path.isfile(path):
            raise Refused(f"no such file: {path}")
        try:
            doc = self.host.load(path)
        except PasswordRequired:
            raise Refused("this PDF needs a password: ask the user to open it in OpenRevu") from None
        except Exception as e:  # noqa: BLE001 - unreadable or corrupt file
            raise Refused(f"cannot open the file: {e}") from None
        return self._describe_doc(self.host.attach(doc, path))

    def op_activate_document(self, document):
        cv = self._canvas(string(document, "document"))
        self.host.show(cv)
        return self._describe_doc(cv)

    def op_goto(self, page, document=None):
        cv = self._canvas(document)
        pno = self._page(cv, page)
        self.host.show(cv)
        cv.goto_page(pno)
        return self._describe_doc(cv)

    # ---------- reading a page ----------
    def _scale_info(self, doc, pno):
        calibrated = scale_setup.is_calibrated(doc, pno)
        sc = doc.scale_for(pno)
        return {"calibrated": calibrated,
                "scale": scale_setup.describe(sc) if calibrated else "not set",
                "unit": sc.unit if calibrated else None,
                "units_per_point": sc.unit_per_pt if calibrated else None,
                "viewports": [{"rect": rounded(r), "scale": scale_setup.describe(s), "unit": s.unit,
                               "units_per_point": s.unit_per_pt}
                              for p, r, s in doc.viewports if p == pno]}

    def op_get_page_info(self, page, document=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        pg = doc._page(pno)
        sheet = doc.sheet_info(pno)
        return {"document": doc_id(doc), "page": pno + 1, "width": round(pg.rect.width, 2),
                "height": round(pg.rect.height, 2), "rotation": pg.rotation,
                "sheet_number": sheet.get("number") or None, "sheet_title": sheet.get("title") or None,
                **self._scale_info(doc, pno)}

    @staticmethod
    def _windows(doc):
        return [{"window": i, "page": p + 1, "rect": rounded(r), "scale": scale_setup.describe(s), "unit": s.unit,
                 "units_per_point": s.unit_per_pt} for i, p, r, s in scale_ops.windows(doc)]

    def op_get_scale(self, page=None, document=None):
        cv = self._canvas(document)
        pno = cv.current_page() if page is None else self._page(cv, page)
        return {"document": doc_id(cv.doc), "page": pno + 1, **self._scale_info(cv.doc, pno),
                "windows": self._windows(cv.doc), "presets": list(scale_setup.PRESETS)}

    def op_render_page(self, page, clip=None, max_px=1400, markups=True, document=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        pg = doc._page(pno)
        area = fitz.Rect(pg.rect) if clip is None else rectangle(clip, pg.rect, "clip")
        max_px = integer(max_px, "max_px", 100, 1600)
        zoom = min(20.0, (max_px - 2) / max(area.width, area.height))   # MuPDF rounds the clip outwards
        pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=area, annots=bool(markups), alpha=False)
        x0, y0, per_px = pix.x / zoom, pix.y / zoom, 1 / zoom
        return {"png": base64.b64encode(pix.tobytes("png")).decode("ascii"),
                "document": doc_id(doc), "page": pno + 1, "width_px": pix.width, "height_px": pix.height,
                "clip": rounded((x0, y0, x0 + pix.width * per_px, y0 + pix.height * per_px)),
                "points_per_pixel": per_px,
                "to_page_points": f"x = {x0:.4f} + px * {per_px:.6f}; y = {y0:.4f} + py * {per_px:.6f}. "
                                  f"If you see the image resized: x = {x0:.4f} + (px / image width) * "
                                  f"{pix.width * per_px:.4f}; y = {y0:.4f} + (py / image height) * "
                                  f"{pix.height * per_px:.4f}."}

    def op_get_page_text(self, page, clip=None, document=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        pg = doc._page(pno)
        area = None if clip is None else rectangle(clip, pg.rect, "clip")
        words = []
        for w in pg.get_text("words"):
            r = fitz.Rect(w[:4]) * pg.rotation_matrix
            if area is None or r.intersects(area):
                words.append([*rounded(r), w[4][:200]])
        return {"document": doc_id(doc), "page": pno + 1, "words": words[:MAX_WORDS],
                "truncated": len(words) > MAX_WORDS}

    def op_get_vectors(self, page, clip, limit=400, document=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        pg = doc._page(pno)
        area = rectangle(clip, pg.rect, "clip")
        limit = integer(limit, "limit", 1, 1000)
        m = pg.rotation_matrix
        lines, rects = [], []

        def touches(x0, y0, x1, y1):    # also true for horizontal and vertical lines, unlike Rect.intersects
            return min(x0, x1) <= area.x1 and max(x0, x1) >= area.x0 and min(y0, y1) <= area.y1 \
                and max(y0, y1) >= area.y0

        def line(a, b, width):
            a, b = a * m, b * m
            if touches(a.x, a.y, b.x, b.y):
                lines.append([*rounded((a.x, a.y, b.x, b.y)), width])

        for path in pg.get_drawings():
            width = round(path.get("width") or 0, 2)
            for item in path["items"]:
                if item[0] == "l":
                    line(item[1], item[2], width)
                elif item[0] == "re":
                    r = item[1] * m
                    if touches(*r):
                        rects.append([*rounded(r), width])
                elif item[0] == "qu":
                    q = item[1]
                    for a, b in ((q.ul, q.ur), (q.ur, q.lr), (q.lr, q.ll), (q.ll, q.ul)):
                        line(a, b, width)
        lines.sort(key=lambda s: (-s[4], -math.hypot(s[2] - s[0], s[3] - s[1])))
        rects.sort(key=lambda s: (-s[4], -(s[2] - s[0]) * (s[3] - s[1])))
        return {"document": doc_id(doc), "page": pno + 1, "lines": lines[:limit], "rects": rects[:limit],
                "truncated": len(lines) > limit or len(rects) > limit}

    def op_snap_points(self, page, points, tolerance=4.0, document=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        pg = doc._page(pno)
        wanted = [point(p, pg.rect) for p in listing(points, "points")]
        tolerance = number(tolerance, "tolerance", .01, 50)
        index = SnapIndex(pg)
        out = []
        for p in wanted:
            best, kind = index.nearest(p, tolerance)
            out.append({"point": rounded(best), "snapped": kind.lower() if kind else None})
        return {"document": doc_id(doc), "page": pno + 1, "points": out}

    # ---------- scale ----------
    def op_set_scale(self, preset=None, paper_inches=None, real_length=None, unit=None, points=None,
                     known_length=None, page=None, all_pages=False, recalculate=False, document=None,
                     window=None, change_window=None, delete_window=None, preview=False):
        cv = self._canvas(document)
        doc = cv.doc
        index = change_window if change_window is not None else delete_window
        pno = None if page is None else self._page(cv, page)
        if index is not None:
            if (change_window is not None and delete_window is not None) or page is not None or all_pages \
                    or window is not None:
                raise Refused("change_window and delete_window take no page, all_pages or window")
            if not doc.viewports:
                raise Refused("this document has no detail windows")
            index = integer(index, "window", 0, len(doc.viewports) - 1)
            pno = doc.viewports[index][0]
        elif window is not None:
            if page is None or all_pages:
                raise Refused("a new detail window needs the page it is on")
        elif (page is None) == (not all_pages):
            raise Refused("give either page or all_pages=true")
        ratio = paper_inches is not None or real_length is not None
        ways = (preset is not None) + ratio + (points is not None or known_length is not None)
        if delete_window is not None:
            if ways or unit is not None:
                raise Refused("delete_window takes no scale")
            scale = None
        elif ways != 1:
            raise Refused("give exactly one of: preset; paper_inches, real_length and unit; "
                          "points, known_length and unit")
        elif preset is not None:
            scale = self._preset(string(preset, "preset", 100))
        else:
            if unit not in UNITS:
                raise Refused(f"unit must be one of {', '.join(UNITS)}")
            if ratio:
                scale = Scale.from_ratio(number(paper_inches, "paper_inches", 1e-6, 1e6),
                                         number(real_length, "real_length", 1e-6, 1e9), unit)
            else:
                bounds = doc._page(cv.current_page() if pno is None else pno).rect
                a, b = [point(p, bounds) for p in listing(points, "points", 2, 2)]
                if math.dist(a, b) < 1:
                    raise Refused("the two calibration points are too close")
                scale = Scale.from_calibration(a, b, number(known_length, "known_length", 1e-6, 1e9), unit)
        if window is not None:
            what, extra = "window", {"pno": pno, "rect": rectangle(window, doc._page(pno).rect, "window")}
            applied = f"a detail window on page {pno + 1}"
        elif index is not None:
            what, extra = "change" if scale else "delete", {"index": index}
            applied = f"detail window {index} on page {pno + 1}"
        elif all_pages:
            what, extra, applied = "all", {}, "all pages"
        else:
            what, extra, applied = "page", {"pno": pno}, f"page {pno + 1}"
        affected = scale_ops.affected(doc, what, scale=scale, **extra)
        if preview:
            return {"document": doc_id(doc), "preview": True, "changed": False, "applied_to": applied,
                    "measurements_affected": affected}
        self._write(cv, lambda: scale_ops.apply(doc, what, scale=scale, recalculate=bool(recalculate), **extra),
                    reload=bool(recalculate))
        shown = cv.current_page() if pno is None else pno
        return {"document": doc_id(doc), "applied_to": applied, "measurements_affected": affected,
                "recalculated": bool(recalculate) and affected > 0, **self._scale_info(doc, shown),
                "windows": self._windows(doc)}

    @staticmethod
    def _preset(name):
        def plain(s):   # the preset names use typographic marks; accept what is typed on a keyboard
            for a, b in (("″", '"'), ("′", "'"), ("·", " "), ("”", '"'), ("’", "'")):
                s = s.replace(a, b)
            return "".join(s.lower().split())
        wanted = plain(name)
        for full, scale in scale_setup.PRESETS.items():
            if wanted in (plain(full), plain(full.split("·", 1)[1])):
                return scale
        raise Refused(f"no scale preset named {name!r}; get_scale lists the names")

    # ---------- measuring ----------
    def _need_scale(self, doc, pno, pts):
        centre = fitz.Point(doc._centroid(pts))
        if not (scale_setup.is_calibrated(doc, pno) or any(p == pno and r.contains(centre)
                                                           for p, r, _ in doc.viewports)):
            raise Refused(f"page {pno + 1} has no scale. Set it first with set_scale, and check it against a "
                          "printed dimension.")

    def _warnings(self, doc, pno, pts):
        """The condition scale_prompt.confirm_boundary asks the user about."""
        xs, ys = zip(*pts)
        box = fitz.Rect(min(xs), min(ys), max(xs), max(ys))
        scale = doc.scale_at(pno, pts)
        for p, r, other in reversed(doc.viewports):
            if p != pno or box.x1 < r.x0 or box.x0 >= r.x1 or box.y1 < r.y0 or box.y0 >= r.y1:
                continue
            if r.x0 <= box.x0 and box.x1 < r.x1 and r.y0 <= box.y0 and box.y1 < r.y1:
                break
            if other != scale or scale != doc.scale_for(pno):
                return ["may cross a detail viewport with a different scale; the centre scale "
                        f"({scale_setup.describe(scale)}) was used"]
        return []

    def _measure(self, kind, page, items, document):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        bounds = fitz.Rect(doc._page(pno).rect)
        allowed = {"subject", "color", "comment"} | QUANTITY_KEYS | STYLE_KEYS | {
            "length": {"points", "extension"}, "perimeter": {"points"},
                                                                     "area": {"points", "cutouts", "depth"},
                                                                     "fill": {"point"}}[kind]
        jobs = []
        for i, item in enumerate(listing(items, "items", 1, 10 if kind == "fill" else 200)):
            try:     # check everything before the first change
                if not isinstance(item, dict) or set(item) - allowed:
                    raise Refused(f"allowed keys are {', '.join(sorted(allowed))}")
                job = {"subject": string(item.get("subject"), "subject", 200),
                       "comment": string(item.get("comment"), "comment", required=False)}
                col = colour(item.get("color"), (0, 0.4, 1) if kind in ("length", "perimeter") else (0, 0.6, 0.2))
                kw = {"subject": job["subject"], "color": col}
                if kind == "fill":
                    pt = point(item.get("point"), bounds)
                    try:          # before any change, so the scale check sees the region that will be measured
                        shape, holes = doc.region_polygon(pno, pt)
                    except (ValueError, RuntimeError) as e:
                        raise Refused(str(e)) from None
                    args, kw["cutouts"] = (pno, shape), holes
                else:
                    if kind == "length":
                        shape = points(item.get("points"), bounds, 2)
                        if sum(math.dist(a, b) for a, b in zip(shape, shape[1:])) < .1:
                            raise Refused("the points are on top of each other")
                    else:
                        shape = outline(item.get("points"), bounds)
                    args = (pno, shape)
                if item.get("height") is not None and item.get("depth") is not None:
                    raise Refused("give height or depth, not both")
                if kind == "area":
                    holes = [outline(c, bounds, "cutout") for c in listing(item.get("cutouts", []), "cutouts", 0, 100)]
                    try:
                        check_cutouts(shape, holes)
                    except ValueError as e:
                        raise Refused(str(e)) from None
                    kw["cutouts"] = holes
                    if item.get("depth") is not None:
                        kw["depth"] = number(item["depth"], "depth", 1e-6, 1e6)
                self._need_scale(doc, pno, shape)
                changes = quantity_changes({k: item[k] for k in QUANTITY_KEYS if k in item},
                                           doc.scale_at(pno, shape).unit)
                look = style_options(**{k: item[k] for k in STYLE_KEYS if k in item})
                if item.get("extension") is not None:
                    if len(shape) != 2:
                        raise Refused("only a length between two points can be extended")
                    look["extension"] = number(item["extension"], "extension", -1e4, 1e4)
                job.update(args=args, kw=kw, warnings=self._warnings(doc, pno, shape), changes=changes, look=look)
                jobs.append(job)
            except Refused as e:
                raise Refused(f"item {i}: {e}") from None
        add = {"length": doc.add_length, "perimeter": doc.add_perimeter, "area": doc.add_area,
               "fill": doc.add_area}[kind]

        def change():
            made = []
            for i, job in enumerate(jobs):
                try:
                    annot, _ = add(*job["args"], **job["kw"])
                    if job["changes"]:
                        xref = annot.xref
                        quantities.set_properties(Markup(annot, pno, doc._page(pno), doc), **job["changes"])
                        annot = next(a for a in doc._page(pno).annots() if a.xref == xref)
                    xref = annot.xref
                    self.host.dress(Markup(annot, pno, doc._page(pno), doc), "area" if kind == "fill" else kind)
                    self._restyle(doc, pno, xref, job["look"])
                    annot = self._find(doc, pno, xref).annot
                except (ValueError, RuntimeError) as e:
                    raise Refused(f"item {i}: {e}. Nothing was added.") from None
                if job["comment"]:
                    annot.set_info(content=job["comment"])
                    annot.update()
                made.append((self._tag(doc, annot.xref), annot.xref, job))
            return made

        made = self._write(cv, change)
        found = {m.xref: m for m in doc.markups(page_no=pno)}
        results = []
        for ident, xref, job in made:
            row = {"id": ident, "subject": job["subject"], **self._quantity(found[xref]),
                   "text": quantities.text(found[xref])}
            if job["warnings"]:
                row["warnings"] = job["warnings"]
            results.append(row)
        return {"document": doc_id(doc), "page": pno + 1, "results": results}

    def op_measure_length(self, page, items, document=None):
        return self._measure("length", page, items, document)

    def op_measure_perimeter(self, page, items, document=None):
        return self._measure("perimeter", page, items, document)

    def op_measure_area(self, page, items, document=None):
        return self._measure("area", page, items, document)

    def op_fill_area(self, page, items, document=None):
        return self._measure("fill", page, items, document)

    def op_place_counts(self, page, points, group, color=None, comment=None, document=None, symbol="circle",
                        size=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        bounds = fitz.Rect(doc._page(pno).rect)
        where = [point(p, bounds) for p in listing(points, "points", 1, 1000)]
        group = string(group, "group", 200).strip()
        col = colour(color, (0.8, 0, 0.8))
        comment = string(comment, "comment", required=False)
        style = self._count_style(symbol, size)

        def change():
            ids = []
            for p in where:
                annot = doc.add_count(pno, p, color=col, group=group, **style)
                if comment:
                    annot.set_info(content=comment)
                    annot.update()
                ids.append(self._tag(doc, annot.xref))
            return ids

        ids = self._write(cv, change)
        return {"document": doc_id(doc), "page": pno + 1, "group": group, "placed": len(ids), "ids": ids}

    @staticmethod
    def _count_style(symbol, size):
        if symbol not in counting.SYMBOLS:
            raise Refused(f"symbol must be one of {counting.SYMBOLS}")
        return {"symbol": symbol,
                "size": None if size is None else number(size, "size", counting.MIN_SIZE, counting.MAX_SIZE)}

    # ---------- symbol search ----------
    def op_find_symbols(self, page, box, pages=None, sensitivity=50, document=None, turned=False, mirrored=False,
                        region=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        rect = rectangle(box, doc._page(pno).rect, "box")
        if min(rect.width, rect.height) < 4:
            raise Refused("draw a larger box around the symbol")
        where = [pno] if pages is None else [self._page(cv, p) for p in listing(pages, "pages", 1, 500)]
        if self.pending:
            raise Refused("a symbol search is already running")
        options = {"source": pno, "rect": rect, "pages": list(dict.fromkeys(where)),
                   "sensitivity": integer(sensitivity, "sensitivity", 0, 100),
                   "turns": bool(turned), "mirror": bool(mirrored)}
        if region is not None:
            options["region"] = tuple(rectangle(region, doc._page(where[0]).rect, "region"))
        self.pending = Pending(self, doc, rect, options)
        return self.pending

    def finish_search(self, job, matches):
        doc = job.doc
        cv = next((c for c in self._documents() if c.doc is doc), None)
        if cv is None or doc.revision != job.revision:
            raise Refused("the document changed during the search; run find_symbols again")
        search_id = secrets.token_hex(6)
        self.searches[search_id] = {"doc": doc, "revision": doc.revision, "matches": matches, "rect": job.rect}
        while len(self.searches) > 8:
            del self.searches[next(iter(self.searches))]
        fresh = set(visual_match.uncounted(doc, matches, job.rect))
        return {"document": doc_id(doc), "search_id": search_id, "count": len(matches),
                "already_counted": len(matches) - len(fresh),
                "matches": [{"index": i, "page": m.page + 1, "point": rounded((m.x, m.y)),
                             "score": round(m.score, 3), "already_counted": m not in fresh,
                             **({"turned": m.angle} if m.angle else {}),
                             **({"mirrored": True} if m.mirrored else {})}
                            for i, m in enumerate(matches[:MAX_MATCHES])],
                "truncated": len(matches) > MAX_MATCHES}

    def op_place_symbol_counts(self, search_id, group, exclude=(), color=None, symbol="circle", size=None):
        search = self.searches.get(string(search_id, "search_id", 40))
        cv = search and next((c for c in self._documents() if c.doc is search["doc"]), None)
        if cv is None:
            raise Refused("unknown search_id; run find_symbols again")
        doc = cv.doc
        if doc.revision != search["revision"]:
            raise Refused("the document changed since the search; run find_symbols again")
        group = string(group, "group", 200).strip()
        col = colour(color, (0.8, 0, 0.8))
        style = self._count_style(symbol, size)
        matches = search["matches"]
        skip = {integer(i, "exclude index", 0, len(matches) - 1)
                for i in listing(list(exclude), "exclude", 0, len(matches))}
        kept = [m for i, m in enumerate(matches) if i not in skip]
        pending = visual_match.uncounted(doc, kept, search["rect"])
        ids = []
        if pending:
            ids = self._write(cv, lambda: [self._tag(doc, doc.add_count(m.page, (m.x, m.y), color=col, group=group,
                                                                        **style).xref) for m in pending])
        return {"document": doc_id(doc), "group": group, "placed": len(ids), "excluded": len(skip),
                "already_counted": len(kept) - len(pending), "ids": ids}

    # ---------- markups ----------
    def op_add_markup(self, page, items, document=None):
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        bounds = fitz.Rect(doc._page(pno).rect)
        needs = {"rectangle": ("rect",), "cloud": ("rect",), "highlight": ("rect",), "text": ("rect", "text"),
                 "callout": ("rect", "text", "tip"), "note": ("point", "text")}
        jobs = []
        for i, item in enumerate(listing(items, "items")):
            try:
                kind = item.get("type") if isinstance(item, dict) else None
                if kind not in needs:
                    raise Refused(f"type must be one of {', '.join(needs)}")
                if set(item) - {"type", "subject", "color", "comment", *needs[kind]}:
                    raise Refused(f"{kind} takes {', '.join(needs[kind])}, subject, color and comment")
                job = {"type": kind, "subject": string(item.get("subject"), "subject", 200, required=False),
                       "comment": string(item.get("comment"), "comment", required=False),
                       "color": colour(item.get("color"), (1, 1, 0) if kind == "highlight" else (1, 0, 0))}
                if "rect" in needs[kind]:
                    job["rect"] = rectangle(item.get("rect"), bounds)
                for key in ("point", "tip"):
                    if key in needs[kind]:
                        job[key] = point(item.get(key), bounds, key)
                if "text" in needs[kind]:
                    job["text"] = string(item.get("text"), "text")
                    if job["comment"]:
                        raise Refused(f"the text of a {kind} is its comment; give only text")
                jobs.append(job)
            except Refused as e:
                raise Refused(f"item {i}: {e}") from None

        def change():
            made = []
            for job in jobs:
                kind, col, extra = job["type"], job["color"], {}
                if kind == "rectangle":
                    annot = doc.add_rect(pno, job["rect"], col)
                elif kind == "cloud":
                    annot = doc.add_cloud(pno, job["rect"], col)
                elif kind == "highlight":
                    annot = doc.add_highlight(pno, job["rect"], col)
                elif kind == "text":
                    annot = doc.add_text(pno, job["rect"], job["text"], col)
                elif kind == "note":
                    annot = doc.add_note(pno, job["point"], job["text"])
                    annot.set_colors(stroke=col)
                    annot.update()
                else:
                    before = {m.xref for m in doc.markups(page_no=pno)}
                    annot = doc.add_callout(pno, job["rect"], job["text"], job["tip"], col)
                    leader = [m.xref for m in doc.markups(page_no=pno) if m.xref not in before | {annot.xref}]
                    extra = {"leader_id": self._tag(doc, leader[0])}
                info = {k: v for k, v in (("subject", job["subject"]), ("content", job["comment"])) if v}
                if info:
                    annot.set_info(**info)
                    annot.update()
                made.append({"id": self._tag(doc, annot.xref), "type": kind, **extra})
            return made

        return {"document": doc_id(doc), "page": pno + 1, "results": self._write(cv, change)}

    def _describe_markup(self, doc, key, m):
        row = {"id": f"{doc_id(doc)}:{key}", "page": m.page_no + 1, "kind": m.kind, "subject": m.subject,
               "comment": m.comment[:300], "author": m.author, "status": m.status, "rect": rounded(m.rect),
               "made_by_claude": _xget(doc.doc, m.xref, ID_KEY) is not None}
        if turn.angle(m):                       # rect is then the bounds of the turned markup
            row["rotation"] = turn.angle(m)
        if m.kind in FILLABLE:
            # PyMuPDF reports a text box's ground as its stroke colour
            fill = hex_colour(markup_shapes._colour(doc.doc, m.xref, "C") if m.kind == "FreeText"
                              else m.annot.colors.get("fill"))
            if fill:
                row["fill"] = fill
        if m.measurement():
            found = self._quantity(m)
            row.update(measure=found.pop("kind"), **found, text=quantities.text(m))
            style = measure_style.current(m)
            if style:
                row["format"] = style
            if any(c.subject == "Label" for c in m._children_markups()):
                look = measure_label.look(m)
                row["label"] = {"font": look["font"], "bold": look["bold"], "size": look["size"],
                                "color": hex_colour(look["color"]) or "line",
                                "box": hex_colour(look["fill"]) or "none"}
            if measure_extend.can_extend(m) and measure_extend.extension(m):
                row["extension"] = round(measure_extend.extension(m), 2)
        return row

    @staticmethod
    def _quantity(m):
        """kind, value and unit as shown and totalled; the other quantities when properties give more."""
        kind, value, unit = quantities.reported(m)
        out = {"kind": kind, "value": round(value, 4), "unit": takeoff_model.unit_text(kind, unit, m.d)}
        if quantities.props(m):
            out["quantities"] = {name: {"value": round(v, 4), "unit": takeoff_model.unit_text(name, u, m.d)}
                                 for name, (v, u) in quantities.quantities(m).items()}
        return out

    @staticmethod
    def _units(length, area, volume) -> dict:
        """The display units given, by kind of quantity; '' goes back to the scale's."""
        try:
            return {name: quantities.normalize_unit(v, dim) or None for dim, (name, v) in
                    enumerate((("length", length), ("area", area), ("volume", volume)), 1) if v is not None}
        except ValueError as e:
            raise Refused(str(e)) from None

    def op_set_measurement(self, markup_id, height=None, depth=None, slope=None, rise=None, drop=None,
                           wall_sides=None, openings=None, total_as=None, label=None, length_unit=None,
                           area_unit=None, volume_unit=None, precision=None):
        cv, (m,) = self._resolve([markup_id])
        doc = cv.doc
        measured = m.measurement()
        if not measured:
            raise Refused("that markup is not a measurement")
        if height is not None and depth is not None:
            raise Refused("give height or depth, not both")
        unit = measured[2] if measured[2] in UNITS else "ft"
        changes = quantity_changes(dict(height=height, depth=depth, slope=slope, rise=rise, drop=drop,
                                        wall_sides=wall_sides, openings=openings, total_as=total_as), unit)
        if label is not None:
            changes["label"] = bool(label)
        units = self._units(length_unit, area_unit, volume_unit)
        if units:
            changes["units"] = units
        if precision is not None:
            changes["precision"] = integer(precision, "precision", 0, quantities.MAX_PRECISION)
        if not changes:
            raise Refused("give something to change")
        try:
            self._write(cv, lambda: quantities.set_properties(m, **changes))
        except ValueError as e:
            raise Refused(str(e)) from None
        key = next(k for k, other in marked_keys(doc.markups()) if other.xref == m.xref)
        fresh = next(other for other in doc.markups(page_no=m.page_no) if other.xref == m.xref)
        return self._describe_markup(doc, key, fresh)

    def op_set_units(self, length=None, area=None, volume=None, precision=None, estimator_names=None,
                     quantity_columns=None, document=None):
        cv = self._canvas(document)
        doc = cv.doc
        changes = self._units(length, area, volume)
        if precision is not None:
            changes["precision"] = integer(precision, "precision", 0, quantities.MAX_PRECISION)
        if estimator_names is not None:
            changes["names"] = bool(estimator_names)
        if quantity_columns is not None:
            changes["columns"] = bool(quantity_columns)
        if changes:
            try:
                self._write(cv, lambda: quantities.set_document_units(doc, **changes))
            except ValueError as e:
                raise Refused(str(e)) from None
        return {"document": doc_id(doc), "units": quantities.document_units(doc)}

    def op_list_markups(self, page=None, subject=None, author=None, kind=None, status=None, limit=200, offset=0,
                        document=None):
        cv = self._canvas(document)
        doc = cv.doc
        pno = None if page is None else self._page(cv, page)
        limit, offset = integer(limit, "limit", 1, 500), integer(offset, "offset", 0)
        found = [(k, m) for k, m in marked_keys(doc.markups())
                 if (pno is None or m.page_no == pno) and (subject is None or m.subject == subject)
                 and (author is None or m.author == author) and (kind is None or m.kind == kind)
                 and (status is None or m.status == status)]
        return {"document": doc_id(doc), "total": len(found),
                "markups": [self._describe_markup(doc, k, m) for k, m in found[offset:offset + limit]]}

    def _resolve(self, ids):
        """(canvas, [markup]) for ids from one document. A stale id raises; it never finds a different markup."""
        parsed = [string(i, "markup id", 100).partition(":") for i in ids]
        if len({p[0] for p in parsed}) != 1:
            raise Refused("all ids must belong to the same document")
        try:
            cv = self._canvas(parsed[0][0])
        except Refused:
            raise Refused(f"stale markup id {ids[0]!r}: its document is not open. Use list_markups.") from None
        table: dict = {}
        for key, m in marked_keys(cv.doc.markups()):
            table.setdefault(key, []).append(m)
        found = []
        for ident, (_, _, key) in zip(ids, parsed):
            hits = table.get(key, ())
            if len(hits) != 1:
                raise Refused(f"stale or unknown markup id {ident!r}: it was deleted, undone or changed. "
                              "Use list_markups.")
            found.append(hits[0])
        return cv, found

    @staticmethod
    def _find(doc, pno, xref):
        """The markup afresh: redrawing a label leaves earlier wrappers behind."""
        return next(m for m in doc.markups(page_no=pno) if m.xref == xref)

    def _described(self, doc, wanted):
        """The rows of list_markups for [(page, xref)]."""
        keys = {(m.page_no, m.xref): (k, m) for k, m in marked_keys(doc.markups())}
        return [self._describe_markup(doc, *keys[w]) for w in wanted]

    def _restyle(self, doc, pno, xref, look):
        """Apply what style_options and update_markup accept to one markup. Each step is part of the caller's."""
        if "color" in look:
            m, col = self._find(doc, pno, xref), look["color"]
            m.check_unlocked()
            if m.kind == "FreeText":
                m.set_colors(stroke=col)
            else:
                filled = m.annot.colors.get("fill")
                m.set_colors(stroke=col, fill=col if filled else None)
                r = m.measurement()
                if r and r[0] != "count":
                    m._relabel(r[0])
        if "fill" in look:
            m = self._find(doc, pno, xref)
            if m.kind not in FILLABLE:
                raise ValueError("only areas, rectangles, ellipses, polygons and text boxes have a fill")
            m.set_colors(fill=look["fill"])
        if "width" in look:
            m = self._find(doc, pno, xref)
            if m.kind in TEXT_MARKUP_TYPES or m.kind in ("FreeText", "Text", "Stamp"):
                raise ValueError(f"{m.kind} markups have no line width")
            m.set_width(look["width"])
        if "format" in look:
            measure_style.set_style(self._find(doc, pno, xref), look["format"])
        if "label" in look:
            measure_label.set_look(self._find(doc, pno, xref), **look["label"])
        if "extension" in look:
            measure_extend.set_extension(self._find(doc, pno, xref), look["extension"])

    def _whole(self, doc, m):
        """`m` with what only moves along with it: its group, and the parts of a Cloud+."""
        found = {(m.page_no, m.xref)}
        parts = [markup_shapes.cloud_part(m, t) for t in ("cloudplus", "cloudbox", "leader")]
        found |= {(p.page_no, p.xref) for p in parts if p is not None}
        group = _xget(doc.doc, m.xref, GROUP_KEY)
        if group:
            found |= {(m.page_no, o.xref) for o in doc.markups(page_no=m.page_no)
                      if _xget(doc.doc, o.xref, GROUP_KEY) == group}
        return found

    def op_update_markup(self, markup_id=None, subject=None, comment=None, status=None, color=None,
                         markup_ids=None, fill=None, line_width=None, format=None, label=None,  # noqa: A002
                         extension=None, move=None):
        if (markup_id is None) == (markup_ids is None):
            raise Refused("give markup_id or markup_ids")
        ids = [markup_id] if markup_ids is None else listing(markup_ids, "markup_ids", 1, 500)
        cv, found = self._resolve(list(dict.fromkeys(string(i, "markup id", 100) for i in ids)))
        doc = cv.doc
        look = style_options(format, label, line_width, fill)
        if color is not None:
            look["color"] = colour(color, None)
        if extension is not None:
            look["extension"] = number(extension, "extension", -1e4, 1e4)
        if move is not None:
            if not isinstance(move, list) or len(move) != 2:
                raise Refused("move must be [dx, dy] in page points")
            move = [number(v, "move", -1e5, 1e5) for v in move]
        if subject is None and comment is None and status is None and move is None and not look:
            raise Refused("give something to change: subject, comment, status, color, fill, line_width, format, "
                          "label, extension or move")
        if subject is not None:
            string(subject, "subject", 200, required=False)
        if comment is not None:
            string(comment, "comment", required=False)
        if status is not None and status not in STATUSES + status_names(doc):
            raise Refused(f"status must be one of {status_names(doc)}")
        wanted = [(m.page_no, m.xref) for m in found]
        moved = set()
        if move is not None:
            for m in found:
                if markup_shapes.is_locked(m):
                    raise Refused("a markup is locked; nothing was changed")
                if not (m.rect + (move[0], move[1], move[0], move[1])).intersects(doc._page(m.page_no).rect):
                    raise Refused("that would move a markup off its page; nothing was changed")
                moved |= self._whole(doc, m)

        def change():
            for pno, xref in wanted:
                m = self._find(doc, pno, xref)
                if subject is not None:
                    m.set_subject(subject)
                if comment is not None:
                    m.set_comment(comment)
                if status is not None:
                    m.set_status(status)
                self._restyle(doc, pno, xref, look)
            for pno, xref in sorted(moved):
                self._find(doc, pno, xref).move(*move)

        try:
            self._write(cv, change)
        except ValueError as e:
            raise Refused(f"{e}. Nothing was changed.") from None
        rows = self._described(doc, wanted)
        return rows[0] if markup_ids is None else {"document": doc_id(doc), "markups": rows}

    # ---------- stamps ----------
    def _stamp_keys(self):
        """[(key, name, group)] of what may be placed: the folder's files, then the built-in stamps."""
        art, folder = self.host.stamps()
        out = [("file:" + path, os.path.splitext(os.path.basename(path))[0], heading)
               for heading, paths in art.listing(folder) for path in paths]
        return art, folder, out + [("builtin:" + name, name, "Built in") for name in art.BUILT_IN]

    def op_list_stamps(self):
        _, folder, found = self._stamp_keys()
        return {"folder": folder, "stamps": [{"stamp": k, "name": n, "group": g} for k, n, g in found]}

    def op_place_stamp(self, page, stamp, point=None, rect=None, document=None):  # noqa: A002
        cv = self._canvas(document)
        doc, pno = cv.doc, self._page(cv, page)
        art, _, found = self._stamp_keys()
        # only what the folder lists now: never another path
        if string(stamp, "stamp", 1000) not in {k for k, _, _ in found}:
            raise Refused("no such stamp; use list_stamps and give its `stamp` value")
        if (point is None) == (rect is None):
            raise Refused("give point (natural size) or rect (fitted inside it)")
        bounds = fitz.Rect(doc._page(pno).rect)
        where = _point(point, bounds) if rect is None else tuple(rectangle(rect, bounds))

        def change():
            made, text = art.art(stamp, doc, pno)
            with made:
                annot = stamp_library.place_art(doc, made, pno, where, content=text)
            return annot.xref, self._tag(doc, annot.xref)

        try:
            xref, ident = self._write(cv, change)
        except (ValueError, RuntimeError) as e:
            raise Refused(f"cannot place this stamp: {e}") from None
        return {"document": doc_id(doc), "page": pno + 1, "id": ident,
                "rect": rounded(self._find(doc, pno, xref).rect)}

    def op_delete_markups(self, ids):
        ids = list(dict.fromkeys(string(i, "markup id", 100) for i in listing(ids, "ids", 1, 1000)))
        cv, found = self._resolve(ids)
        doc = cv.doc
        whole = {}                                   # a Cloud+ is one markup: any part deletes all three
        for m in found:
            parts = [markup_shapes.cloud_part(m, t) for t in ("cloudplus", "cloudbox", "leader")]
            whole.update({(p.page_no, p.xref): p for p in [m, *parts] if p is not None})
        if any(map(markup_shapes.is_locked, whole.values())):
            raise Refused("a markup is locked; nothing was deleted")
        self._write(cv, lambda: [doc.delete(m) for m in whole.values()], reload=True)
        return {"document": doc_id(doc), "deleted": len(found)}

    # ---------- pages ----------
    def _pages(self, cv, pages, all_pages=False) -> list:
        """0-based page numbers from `pages` (1-based) or all_pages."""
        if all_pages is None:
            if pages is None:
                raise Refused("give pages")
        elif (pages is None) == (not all_pages):
            raise Refused("give either pages or all_pages=true")
        if all_pages:
            return list(range(cv.doc.page_count))
        return sorted({self._page(cv, p) for p in listing(pages, "pages", 1, 10000)})

    def op_edit_pages(self, action, document=None, **given):
        if action not in PAGE_ACTIONS:
            raise Refused(f"action must be one of {', '.join(PAGE_ACTIONS)}")
        given = {k: v for k, v in given.items() if v is not None and v is not False or k == "include_markups"
                 and v is not None}
        extra = set(given) - PAGE_ACTIONS[action]
        if extra:
            raise Refused(f"{action} does not take {', '.join(sorted(extra))}")
        cv = self._canvas(document)
        doc = cv.doc
        ops = self.host.page_ops()
        pnos = None
        if "pages" in PAGE_ACTIONS[action]:
            whole = bool(given.get("all_pages")) if "all_pages" in PAGE_ACTIONS[action] else None
            pnos = self._pages(cv, given.get("pages"), whole)
        after = None
        if "after" in PAGE_ACTIONS[action]:
            if "after" not in given:
                raise Refused(f"{action} needs `after`: the page to put them after, 0 for the start")
            after = integer(given["after"], "after", 0, doc.page_count) - 1
        try:
            done = self._page_action(cv, ops, action, pnos, after, given)
        except (ValueError, RuntimeError, IndexError, OSError) as e:
            raise Refused(f"{e}. Nothing was changed.") from None
        return {"document": doc_id(doc), "action": action, **done, "page_count": doc.page_count,
                "unsaved_changes": doc.modified}

    def _page_action(self, cv, ops, action, pnos, after, given) -> dict:
        doc = cv.doc

        def write(change):
            return self._write(cv, change, reload=True)

        def numbers(found):
            return [p + 1 for p in found]

        if action == "copy":                                 # the document does not change
            return {"copied": ops.copy_pages(doc, pnos)}
        if action == "delete":
            return {"deleted": write(lambda: ops.delete_pages(doc, pnos))}
        if action == "cut":
            return {"cut": write(lambda: ops.cut_pages(doc, pnos))}
        if action == "move":
            others = [p for p in range(doc.page_count) if p not in pnos]
            start = sum(p <= after for p in others)
            if others[:start] + pnos + others[start:] == list(range(doc.page_count)):
                return {"now_pages": numbers(pnos)}             # there already: nothing to undo
            return {"now_pages": numbers(write(lambda: ops.move_pages(doc, pnos, after)))}
        if action == "paste":
            return {"new_pages": numbers(write(lambda: ops.paste_pages(doc, after)))}
        if action == "rotate":
            degrees = given.get("degrees")
            if degrees not in (90, 180, 270, -90):
                raise Refused("degrees must be 90, 180, 270 or -90 (clockwise)")
            write(lambda: doc.rotate_pages(pnos, degrees))
            return {"rotated": len(pnos)}
        if action == "label":
            labels = given.get("labels")
            if not isinstance(labels, dict) or not 1 <= len(labels) <= 10000:
                raise Refused("label needs labels: {page number: text}")
            names = {}
            for key, text in labels.items():
                if not str(key).isdecimal():
                    raise Refused("the keys of labels are page numbers")
                names[self._page(cv, int(key))] = string(text, "label", 100, required=False)
            return {"labelled": write(lambda: ops.set_labels(doc, names))}
        if action == "number":
            prefix = string(given.get("prefix"), "prefix", 50, required=False)
            start = integer(given.get("start", 1), "start", 0, 1000000)
            digits = integer(given.get("digits", 0), "digits", 0, 10)
            return {"labelled": write(lambda: ops.number_pages(doc, pnos, prefix, start, digits))}
        if action == "clear_labels":
            return {"labelled": write(lambda: ops.clear_labels(doc, pnos))}
        if action == "insert_blank":
            width, height = self._blank_size(doc, ops, after, given)
            return {"new_pages": numbers(write(lambda: ops.insert_blank(doc, after, width, height)))}
        if action == "insert_pdf":
            path = string(given.get("path"), "path")
            if not os.path.isabs(path) or not path.lower().endswith(".pdf"):
                raise Refused("give the absolute path of a .pdf file")
            if not os.path.isfile(path):
                raise Refused(f"no such file: {path}")
            try:
                source = ops.load_source(path)
            except PasswordRequired:
                raise Refused("that PDF needs a password: ask the user to insert it in OpenRevu") from None
            except Exception as e:  # noqa: BLE001 - unreadable or corrupt file
                raise Refused(f"cannot read the file: {e}") from None
            return {"new_pages": numbers(write(lambda: ops.insert_sources(doc, after, [source])))}
        if action == "flatten":
            if not ops.markup_count(doc, pnos):
                return {"flattened": 0, "locked_left_alone": 0}
            done = write(lambda: ops.flatten(doc, pnos))
            return {"flattened": done["markups"], "locked_left_alone": done["locked"]}
        if not isinstance(given.get("include_markups", True), bool):
            raise Refused("include_markups must be true or false")
        return {"grayscale": write(lambda: ops.grayscale(doc, pnos, given.get("include_markups", True)))}

    def _blank_size(self, doc, ops, after, given):
        """Width and height in points of a new blank page, as it is seen."""
        size, width, height = given.get("size"), given.get("width"), given.get("height")
        orientation = given.get("orientation")
        if orientation not in (None, "portrait", "landscape"):
            raise Refused("orientation must be portrait or landscape")
        if width is not None or height is not None:
            if size is not None:
                raise Refused("give size, or width and height, not both")
            wide, high = (number(v, "width and height (inches)", .05, 200) * 72 for v in (width, height))
        elif size is not None:
            names = {" ".join(n.split("  ")[0].split()).lower(): (w, h) for n, w, h in ops.PAGE_SIZES}
            if str(size).strip().lower() not in names:
                raise Refused(f"size must be one of {', '.join(names)}")
            wide, high = names[str(size).strip().lower()]
        else:                                                # like its neighbour
            seen = doc._page(max(after, 0)).rect
            wide, high = seen.width, seen.height
        if orientation and (wide > high) != (orientation == "landscape"):
            wide, high = high, wide
        return wide, high

    def op_print_document(self, pages=None, document=None):
        cv = self._canvas(document)
        pnos = None if pages is None else self._pages(cv, pages, None)
        self.host.print_sheet(cv, pnos)
        return {"document": doc_id(cv.doc), "print_sheet_open": True, "printed": False,
                "note": "The user now confirms or cancels printing in OpenRevu."}

    # ---------- takeoff ----------
    def op_takeoff_summary(self, by="subject", document=None):
        if by not in ("subject", "space"):
            raise Refused("by must be 'subject' or 'space'")
        doc = self._canvas(document).doc
        groups: dict = {}
        totals = [0, 0, 0]
        for row in takeoff_model.rows(doc):
            _, space, subject, kind, unit, qty, names, material, labor, total = row[:10]
            g = groups.setdefault((subject if by == "subject" else space, kind, unit), [0, 0.0, 0, 0, 0, False])
            g[0] += 1
            g[1] += qty
            cents = [round(v * 100) for v in (material, labor, total)]
            for i, c in enumerate(cents):
                g[2 + i] += c
                totals[i] += c
            g[5] |= not names
        return {"document": doc_id(doc),
                "groups": [{by: name, "kind": kind, "unit": unit, "items": n, "quantity": round(q, 4),
                            "material": mat / 100, "labor": lab / 100, "total": tot / 100, "unpriced": unpriced}
                           for (name, kind, unit), (n, q, mat, lab, tot, unpriced) in sorted(groups.items())],
                "material": totals[0] / 100, "labor": totals[1] / 100, "total": totals[2] / 100}

    def op_list_assemblies(self, document=None):
        doc = self._canvas(document).doc
        return {"document": doc_id(doc), "assemblies": [vars(a).copy() for a in takeoff_model.assemblies(doc)]}

    def op_set_assembly(self, name, subject=None, kind=None, unit=None, material=0, labor=0, waste_pct=0,
                        remove=False, document=None):
        cv = self._canvas(document)
        doc = cv.doc
        name = string(name, "name", 200)
        if remove:
            if name not in {a.name for a in takeoff_model.assemblies(doc)}:
                raise Refused(f"no assembly named {name!r}")
            self._write(cv, lambda: takeoff_model.set_assembly(doc, remove=name))
        else:
            if kind not in ("length", "perimeter", "area", "volume", "wall area", "diameter", "radius", "angle",
                            "count"):
                raise Refused("kind must be length, perimeter, area, volume, wall area, diameter, radius, angle "
                              "or count")
            try:
                unit = quantities.normalize_unit(string(unit, "unit", 10), quantities.DIMS.get(kind))
            except ValueError as e:
                raise Refused(str(e)) from None
            item = takeoff_model.Assembly(
                name, string(subject, "subject", 200), kind,
                unit,
                number(material, "material", 0, 1e12), number(labor, "labor", 0, 1e12),
                number(waste_pct, "waste_pct", 0, 1e4))
            self._write(cv, lambda: takeoff_model.set_assembly(doc, item))
        return self.op_list_assemblies(doc_id(doc))

    # ---------- files ----------
    @staticmethod
    def _new_file(path, suffixes):
        path = string(path, "path")
        if not os.path.isabs(path) or os.path.splitext(path)[1].lower() not in suffixes:
            raise Refused(f"give an absolute path ending in {' or '.join(suffixes)}")
        if not os.path.isdir(os.path.dirname(path)):
            raise Refused("the folder does not exist")
        if os.path.lexists(path):
            raise Refused("that file already exists; OpenRevu never overwrites it. Choose another name.")
        return path

    @staticmethod
    def _create(path, data):
        """Write a file that must not exist yet ('x' mode closes the gap after the check above)."""
        try:
            f = open(path, "xb")
        except FileExistsError:
            raise Refused("that file already exists; choose another name") from None
        try:
            with f:
                f.write(data)
        except BaseException:
            os.unlink(path)
            raise

    def op_export_takeoff(self, path, document=None):
        doc = self._canvas(document).doc
        path = self._new_file(path, (".xlsx", ".csv"))
        export = takeoff_model.export_xlsx if path.lower().endswith(".xlsx") else takeoff_model.export_csv
        with tempfile.TemporaryDirectory() as tmp:
            made = os.path.join(tmp, "takeoff" + os.path.splitext(path)[1].lower())
            export(doc, made)
            with open(made, "rb") as f:
                self._create(path, f.read())
        return {"document": doc_id(doc), "path": path, "rows": sum(1 for _ in takeoff_model.rows(doc))}

    def op_save_copy(self, path, document=None):
        doc = self._canvas(document).doc
        path = self._new_file(path, (".pdf",))
        # Work on a separate copy: Document.save would point the open document at the new file.
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = os.path.join(tmp, "copy.pdf")
            with open(snapshot, "wb") as f:
                f.write(doc._snapshot())          # keeps the document's encryption
            copy = Document(snapshot, doc._owner_pw or doc._password)
            try:
                takeoff_model.render_legends(copy)
                copy._store_scales()
                data = copy.doc.tobytes(garbage=3, deflate=True, **copy._encryption_kwargs(same_document=True))
            finally:
                copy.doc.close()
        self._create(path, data)
        return {"document": doc_id(doc), "path": path, "pages": doc.page_count}

    def op_undo(self, force=False, document=None):
        cv = self._canvas(document)
        doc = cv.doc
        ours = getattr(doc, "_mcp_revision", None) == doc.revision and doc._mcp_steps > 0
        if not ours and not force:
            raise Refused("the last change was not made through this connection (or the document was saved since). "
                          "Ask the user before using force=true.")
        before, layout = doc.revision, _layout(doc)
        if not doc.undo():
            raise Refused("there is nothing to undo")
        doc._mcp_steps = doc._mcp_steps - 1 if ours else 0
        doc._mcp_revision = doc.revision
        if _layout(doc) != layout:
            self.host.pages_moved(cv)
        elif ours:
            self._carry(doc, before)
        self.host.refresh(cv, reload=True)
        self.host.undone(cv)
        return {"document": doc_id(doc), "undone": True, "more_of_yours_to_undo": doc._mcp_steps}
