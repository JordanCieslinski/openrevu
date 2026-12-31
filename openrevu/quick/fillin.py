"""Forms: backend.forms. Filling in the fields of a PDF with Pan or Select, and placing and changing fields with
the form tools. What a field is and how it is written is openrevu.forms."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import Property, QObject, Signal, Slot

from openrevu import forms
from openrevu._util import undo_step

from . import editor

FILLED_IN = ("text", "checkbox", "radio", "combo", "list")
SIZES = {"text": (160.0, 20.0), "checkbox": (14.0, 14.0), "combo": (160.0, 20.0)}     # placed with a click
NAMES = {"text": "Text", "checkbox": "Check box", "combo": "List"}
TITLES = {"text": "Text field", "checkbox": "Check box", "radio": "Option button", "combo": "Drop-down list",
          "list": "List", "button": "Button", "signature": "Signature field"}
LEAST = 6.0                 # the narrowest field, in points
SHOWN = 3000                # more fields than this are not tinted
GRAB = 8                    # as for the handles of markups


class Forms(QObject):
    boxesChanged = Signal()
    activeChanged = Signal()
    pickedChanged = Signal()
    hoverChanged = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self._known = None, []              # (document state, its fields)
        self._boxes: list = []
        self._field = None                  # the one being filled in
        self._text = ""
        self._picked = None                 # the one being changed with a form tool
        self._rect = None                   # (page, rectangle) while a field is drawn, moved or resized
        self._hover = ""
        backend.stateChanged.connect(self.refresh)
        backend.view.layoutChanged.connect(self.refresh)
        backend.toolChanged.connect(self._tool_changed)

    # --- the fields ---
    def fields(self):
        d = self.b.document
        if d is None:
            return []
        state = id(d), d.generation, d.revision
        if self._known[0] != state:
            self._known = state, [f for f in forms.fields(d) if not f.hidden]
        return self._known[1]

    def _at(self, pno, point):
        hit = [f for f in self.fields() if f.page == pno and fitz.Point(point) in fitz.Rect(f.rect)]
        return hit[-1] if hit else None

    def _again(self, field):
        """The field as it is now, or None if it is gone."""
        try:
            return forms.resolve(self.b.document, field) if field and self.b.document else None
        except (KeyError, ValueError, RuntimeError):
            return None

    def _world(self, pno, rect):
        x, y = self.b.view.page_to_world(pno, rect[:2])
        return {"x": float(x), "y": float(y), "w": float(rect[2] - rect[0]), "h": float(rect[3] - rect[1])}

    @Slot()
    def refresh(self):
        """After any change: what is tinted, and the field in hand, which undo may have moved or removed."""
        pages, found = self.b.view.pages, self.fields()
        boxes = []
        if len(found) <= SHOWN:
            for f in found:
                if f.kind in FILLED_IN and not f.readonly and f.page < len(pages):
                    w = self._world(f.page, f.rect)
                    boxes.append([w["x"], w["y"], w["w"], w["h"]])
        if boxes != self._boxes:
            self._boxes = boxes
            self.boxesChanged.emit()
        if self._picked:
            self._picked = self._again(self._picked)
            self.pickedChanged.emit()
        if self._field:
            self._field = self._again(self._field)
            self.activeChanged.emit()

    boxes = Property("QVariantList", lambda self: self._boxes, notify=boxesChanged)
    hover = Property(str, lambda self: self._hover, notify=hoverChanged)

    def moved_over(self, x, y):
        """What the pointer shows: "text", "press", "move" or ""."""
        name, b = "", self.b
        if self.fields() and not b._drag and (b._tool in ("pan", "select") or b._tool in editor.FIELD_TOOLS):
            where = b._point(x, y)
            f = where and self._at(*where)
            if f:
                name = ("move" if b._tool in editor.FIELD_TOOLS else "" if f.readonly or f.kind not in FILLED_IN
                        else "text" if f.kind == "text" else "press")
        if name != self._hover:
            self._hover = name
            self.hoverChanged.emit()

    # --- filling in ---
    def _active(self):
        f = self._field
        if not f:
            return {"active": False}
        value = f.value if isinstance(f.value, tuple) else (f.value,)
        # 0 is "as fits": about what the page will show
        size = f.font_size or (12.0 if f.multiline else max(4.0, (f.rect[3] - f.rect[1]) * .7))
        return {"active": True, "kind": f.kind, "name": f.tooltip or f.name, **self._world(f.page, f.rect),
                "text": f.value if isinstance(f.value, str) else "", "size": float(size), "align": f.align,
                "multiline": f.multiline, "password": f.password, "maxLength": f.max_length or 32767,
                "typed": f.kind == "text" or (f.kind == "combo" and f.editable), "toggle": f.kind in forms.TOGGLES,
                "choices": [{"label": label, "value": export, "on": export in value} for label, export in f.choices]}

    active = Property("QVariantMap", _active, notify=activeChanged)
    typing = property(lambda self: self._field is not None)

    def _open(self, field):
        self._field = field
        self._text = field.value if field and isinstance(field.value, str) else ""
        if field and self.b._selection:         # Delete is for the text now
            self.b._selection = []
            self.b._update_selection()
        self.activeChanged.emit()

    def click(self, x, y):
        """A click with Pan or Select. True if it was on a field, which is then filled in."""
        b = self.b
        where = self.fields() and b._point(x, y)
        f = where and self._at(*where)
        if not f or editor.hit(b.document, where[0], where[1], b._tol()) is not None:       # a markup lies on it
            return False
        if f.kind not in FILLED_IN:
            b.message.emit("OpenRevu cannot sign signature fields. You can place a stamp on it."
                           if f.kind == "signature" else "Buttons in forms do nothing in OpenRevu.")
        elif f.readonly:
            b.message.emit("This field is locked by the form.")
        else:
            if f.kind in forms.TOGGLES:
                self._change(lambda d: forms.toggle(d, f), f.name)
            self._open(self._again(f))
        return True

    def over(self, x, y):
        where = self.fields() and self.b._point(x, y)
        return bool(where and self._at(*where))

    def _change(self, action, name=None):
        """Run action(document) as an edit and draw the fields called `name` again. What it returned, or None."""
        b, areas = self.b, {}
        try:
            return action(b.document)
        except (ValueError, KeyError, RuntimeError) as error:
            text = str(error)
            b.message.emit(text[:1].upper() + text[1:])
        finally:
            for f in self.fields():
                if f.name == name:
                    areas.setdefault(f.page, []).append(tuple(f.rect))
            b._after_edit(areas if name else None)

    @Slot(str)
    def setText(self, text):
        self._text = text

    @Slot()
    def commit(self):
        """Put what is typed into the field and close it."""
        f, text = self._field, self._text
        if not f:
            return
        self._field = None
        self.activeChanged.emit()
        if (f.kind == "text" or (f.kind == "combo" and f.editable)) and text != f.value:
            self._change(lambda d: forms.set_value(d, f, text), f.name)

    @Slot()
    def cancel(self):
        self._field = None
        self.activeChanged.emit()

    @Slot()
    def toggle(self):
        f = self._field
        if f and f.kind in forms.TOGGLES:
            self._change(lambda d: forms.toggle(d, f), f.name)

    @Slot(str)
    def choose(self, value):
        f = self._field
        if not f or not f.choices:
            return
        if f.kind == "list" and f.multiselect:
            have = f.value if isinstance(f.value, tuple) else (f.value,) if f.value else ()
            new = tuple(e for _, e in f.choices if (e in have) != (e == value))
            self._change(lambda d: forms.set_value(d, f, new), f.name)      # it stays open for the next one
            return
        self._field = None
        self.activeChanged.emit()
        if value != f.value:
            self._change(lambda d: forms.set_value(d, f, value), f.name)

    @Slot(int)
    def step(self, by):
        """Tab and Shift+Tab: to the next field to fill in."""
        f = self._field
        if not f:
            return
        self.commit()
        order = [x for x in self.fields() if x.kind in FILLED_IN and not x.readonly]
        at = next((i for i, x in enumerate(order) if x.key == f.key), None)
        if at is None:
            return
        new = order[(at + by) % len(order)]
        x, y = self.b.view.page_to_screen(new.page, new.rect[:2])
        x1, y1 = self.b.view.page_to_screen(new.page, new.rect[2:])
        if not (x >= 0 and y >= 60 and x1 <= self.b.view._w and y1 <= self.b.view._h - 60):
            self.b.view.go_to(new.page, tuple(new.rect))
        self._open(new)

    # --- placing and changing ---
    def _tool_changed(self):
        if self.b._tool not in editor.FIELD_TOOLS:
            self.unpick()
        self.moved_over(-1, -1)

    def unpick(self):
        if self._picked or self._rect:
            self._picked = self._rect = None
            self.pickedChanged.emit()

    def _shown(self):
        f = self._picked
        if self._rect:
            return {"shown": True, "panel": False, **self._world(*self._rect)}
        if not f:
            return {"shown": False, "panel": False}
        return {"shown": True, "panel": True, **self._world(f.page, f.rect), "title": TITLES[f.kind], "name": f.name,
                "text": f.kind == "text", "multiline": f.multiline, "choosing": f.kind in ("combo", "list"),
                "choices": ", ".join(label for label, _ in f.choices)}

    picked = Property("QVariantMap", _shown, notify=pickedChanged)
    chosen = property(lambda self: self._picked is not None)

    def press(self, x, y):
        """The button goes down with a form tool: on a handle, on a field, or to draw a new one."""
        b, f = self.b, self._picked
        if f:
            for i, (fx, fy) in enumerate(editor.HANDLES):
                r = f.rect
                sx, sy = b.view.page_to_screen(f.page, (r[0] + fx * (r[2] - r[0]), r[1] + fy * (r[3] - r[1])))
                if abs(sx - x) <= GRAB and abs(sy - y) <= GRAB and not self._inside(f, x, y):
                    self._hold(x, y, f.page, "size", f.rect, i)
                    return
        where = b._point(x, y)
        if where is None:
            self.unpick()
            return
        self._picked = self._at(*where)
        self._hold(x, y, where[0], "move" if self._picked else "new", self._picked and self._picked.rect)
        self.pickedChanged.emit()

    def _inside(self, f, x, y):
        """Well inside a small field, where the handles would otherwise leave nothing to move it by."""
        pno, p = self.b._point(x, y, f.page)
        r = fitz.Rect(f.rect)
        return fitz.Point(p) in fitz.Rect(r.x0 + r.width / 4, r.y0 + r.height / 4, r.x1 - r.width / 4, r.y1 - r.height / 4)

    def _hold(self, x, y, pno, mode, rect, handle=0):
        self.b._drag = {"kind": "field", "page": pno, "screen": (x, y), "moved": False, "mode": mode, "rect": rect,
                        "from": self.b._point(x, y, pno)[1], "handle": handle}

    def dragged(self, x, y):
        drag = self.b._drag
        pno = drag["page"]
        (x0, y0), (px, py) = drag["from"], self.b._point(x, y, pno)[1]
        width, height = self.b.view.pages[pno][2:]
        dx, dy = px - x0, py - y0
        if drag["mode"] == "new":
            rect = fitz.Rect((x0, y0), (px, py)).normalize()
            if self.b._tool == "checkField":            # square
                side = max(rect.width, rect.height)
                rect = fitz.Rect(x0 if px >= x0 else x0 - side, y0 if py >= y0 else y0 - side, 0, 0)
                rect.x1, rect.y1 = rect.x0 + side, rect.y0 + side
        elif drag["mode"] == "move":
            r = drag["rect"]
            dx, dy = min(max(dx, -r[0]), width - r[2]), min(max(dy, -r[1]), height - r[3])
            rect = fitz.Rect(r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)
        else:
            fx, fy = editor.HANDLES[drag["handle"]]
            r = list(drag["rect"])
            if fx == 0:
                r[0] = min(r[0] + dx, r[2] - LEAST)
            elif fx == 1:
                r[2] = max(r[2] + dx, r[0] + LEAST)
            if fy == 0:
                r[1] = min(r[1] + dy, r[3] - LEAST)
            elif fy == 1:
                r[3] = max(r[3] + dy, r[1] + LEAST)
            rect = fitz.Rect(r)
        self._rect = pno, tuple(rect & fitz.Rect(0, 0, width, height))
        self.pickedChanged.emit()

    def dropped(self, drag):
        held, self._rect = self._rect, None
        pno = drag["page"]
        if drag["mode"] == "new":
            kind = editor.FIELD_TOOLS[self.b._tool]
            rect = fitz.Rect(held[1]) if held else None
            if rect is None or min(rect.width, rect.height) < LEAST:
                w, h = SIZES[kind]
                width, height = self.b.view.pages[pno][2:]
                x, y = min(drag["from"][0], width - w), min(drag["from"][1], height - h)
                rect = fitz.Rect(max(x, 0), max(y, 0), max(x, 0) + w, max(y, 0) + h)
            self._add(pno, rect, kind)
        elif held and self._picked:
            f = self._picked
            self._picked = self._change(lambda d: forms.move_field(d, f, held[1])) or self._again(f)
        self.pickedChanged.emit()

    def _add(self, pno, rect, kind):
        def add(d):
            more = {"choices": ("Choice 1", "Choice 2", "Choice 3")} if kind == "combo" else {}
            with undo_step(d, label="add field"):
                f = forms.add_field(d, pno, tuple(rect), forms.unique_name(d, NAMES[kind]), kind, **more)
                if kind != "checkbox":              # nothing of its own on the page but what is filled in
                    for key in ("MK/BG", "MK/BC"):
                        d.doc.xref_set_key(f.xref, key, "null")
                    d.doc.xref_set_key(f.xref, "BS", "<</W 0>>")
                    forms._render(d, pno, f.xref)
                return forms.resolve(d, f)
        self._picked = self._change(add)

    @Slot(str)
    def rename(self, name):
        """Fields that share a name are filled in together. Only this one is renamed, unless they are one field."""
        f, name = self._picked, name.strip()
        if not f or name == f.name:
            return

        def change(d):
            group = [g for g in forms.fields(d) if g.name == f.name]
            nodes = {g.xref: forms._m.pdf_to_num(forms._node(forms._ind(d, g.xref))) for g in group}
            alone = [x for x, node in nodes.items() if node == nodes[f.xref]] == [f.xref]
            if len(group) == 1 or not alone or "." in f.name:
                return forms.rename_field(d, f, name)
            forms._check_name(forms.fields(d), name)
            if any(g.name == name for g in forms.fields(d)):
                raise forms.FormError(f"field name {name!r} is already used")
            with undo_step(d, label="rename field"):
                forms._put(d, forms._node(forms._ind(d, f.xref)), "T", name)
            return next(g for g in forms.fields(d, f.page) if g.xref == f.xref)
        self._picked = self._change(change) or self._again(f)
        self.pickedChanged.emit()

    def _update(self, **what):
        f = self._picked
        if f:
            self._picked = self._change(lambda d: forms.update_field(d, f, **what)) or self._again(f)
            self.pickedChanged.emit()

    @Slot(bool)
    def setMultiline(self, on):
        self._update(multiline=on)

    @Slot(str)
    def setChoices(self, text):
        self._update(choices=tuple(dict.fromkeys(c.strip() for c in text.split(",") if c.strip())))

    @Slot()
    def remove(self):
        f, self._picked = self._picked, None
        if f:
            self._change(lambda d: forms.delete_field(d, f))
            self.pickedChanged.emit()

    def duplicate(self):
        f = self._picked
        if f:
            self._picked = self._change(lambda d: forms.duplicate_field(d, f)) or f
            self.pickedChanged.emit()
