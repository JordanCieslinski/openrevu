"""Editing several markups at once in the window: the selection (from the drawing or the Markups List),
the Properties panel with mixed values, and cut, copy, paste and delete. One action is one undo step."""
from __future__ import annotations

from uuid import uuid4

from PyQt5 import QtCore, QtWidgets as W

from . import docs_ui, markup_meta as meta, turn_ui
from . import markup_shapes as ms
from . import markup_style, takeoff
from ._util import undo_step
from .gui_ops import ERRORS
from .markup_rows import custom_text
from .selection import GROUP_KEY, group_id
from .toolchest import snapshot

MIXED = "(mixed)"


def skipped_text(n: int) -> str:
    return "1 locked markup was skipped." if n == 1 else f"{n} locked markups were skipped."


def split_locked(items):
    """(markups free to change, how many are left out). A group or Cloud+ with a locked member stays whole."""
    held = {(m.page_no, group_id(m) or m.xref) for m in items if ms.is_locked(m)}
    free = [m for m in items if (m.page_no, group_id(m) or m.xref) not in held]
    return free, len(ms.without_parts(items)) - len(ms.without_parts(free))


def one_value(values):
    """(mixed, the common value or None)"""
    first = values[0]
    mixed = any(v != first for v in values[1:])
    return mixed, None if mixed else first


def paste_many(doc, clip, page, offset):
    """Paste a copy of several markups from page `page` on, keeping their places, pages and groups.
    Returns (number pasted, number that had no page to go to)."""
    first = min(item["page"] for item in clip["items"])
    groups, done, skipped = {}, 0, 0
    with undo_step(doc):
        for item in clip["items"]:
            target = page + item["page"] - first
            if target >= doc.page_count:
                skipped += 1
                continue
            xref = ms.paste_xref(doc, target, item["data"], offset)
            done += 1
            if item["group"] is None:
                continue
            new = groups.setdefault((target, item["group"]), f"({uuid4().hex})")
            own = doc.doc.xref_get_key(xref, GROUP_KEY)     # a Cloud+ comes with a group of its own
            parts = [xref]
            if own[0] == "string":
                parts = [m.xref for m in doc.markups(page_no=target) if group_id(m) == own[1]]
            for x in parts:
                doc.doc.xref_set_key(x, GROUP_KEY, new)
    return done, skipped


class MarkupEdit:
    """Mixed into the main window."""

    _list_keys = None          # (doc, generation, [(page, xref)]) while the Markups List drives the selection
    _syncing = False

    # ---------- what is selected ----------
    def list_keys(self) -> list:
        k = self._list_keys
        return k[2] if k and k[0] is self.doc and k[1] == self.doc.generation else []

    def targets(self) -> list:
        """Every annotation the selection stands for, with the parts of groups and Cloud+."""
        if not self.cv:
            return []
        keys = self.list_keys()
        return meta.expand(self.doc, keys) if keys else list(self.cv.selection)

    def units(self) -> list:
        """The selected markups: each Cloud+ once."""
        return ms.without_parts(self.targets())

    def _selection_changed(self):
        """The selection was changed on the drawing: the list follows it."""
        if self._syncing:
            return
        if self.sender() is None or self.sender() is self.cv:
            self._list_keys = None
            if self.cv:
                self.mk_table.select_keys([(m.page_no, m.xref) for m in self.cv.selection])
        self._load_props()

    def _table_select(self):
        if self._syncing or not self.cv:
            return
        keys = self.mk_table.selected_keys()
        if not keys:
            self._list_keys = None
            return self._load_props()
        current = self.mk_table.current_key()
        current = current if current in keys else keys[0]
        page = current[0]
        here = meta.expand(self.doc, [k for k in keys if k[0] == page])
        here.sort(key=lambda m: (m.page_no, m.xref) == current)         # the current row is the primary markup
        self._syncing = True
        try:
            self.cv._set_selection(here)
            primary = next((m for m in here if m.xref == current[1]), None)
            if primary is not None:
                self.cv.goto_page(page, max(0, primary.rect.y0 - 80))
        finally:
            self._syncing = False
        self._list_keys = self.doc, self.doc.generation, keys
        self._load_props()

    def select_all_on_page(self):
        if self.cv:
            self.cv.select_all()

    # ---------- changing ----------
    def _prop(self, fn, only_if_changed=False, *, applies=None, locked_ok=False):
        """Apply `fn` to every selected markup."""
        units = self.units()
        if len(units) > 1:
            return self._prop_many(fn, units, only_if_changed, applies, locked_ok)
        m = units[0] if units else None
        if m is None:
            return
        if only_if_changed and self.p_comment.toPlainText() == m.comment:
            return
        try:
            fn(m)
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
            return self._load_props()          # put the stored value back into the field that was refused
        self.cv.invalidate([m.page_no])
        self._after_change()
        return True

    def _prop_many(self, fn, units, only_if_changed, applies, locked_ok):
        if only_if_changed and not self.p_comment.document().isModified():
            return
        skipped = 0
        items = units
        if not locked_ok:
            free, skipped = split_locked(self.targets())
            items = ms.without_parts(free)
        if applies:
            items = [m for m in items if applies(m)]
        if not items:
            self.statusBar().showMessage(skipped_text(skipped) if skipped else "That does not apply to these markups.")
            return self._load_props()
        here = [(m.page_no, m.xref) for m in self.cv.selection]
        try:
            with undo_step(self.doc):
                for m in items:
                    fn(m)
        except ERRORS as e:                    # the step was rolled back and the document reloaded
            self._list_keys = None
            self.cv.reselect(here)
            self.statusBar().showMessage(str(e))
            return self._after_change()
        self.cv.invalidate({m.page_no for m in items})
        self._after_change()
        if skipped:
            self.statusBar().showMessage(f"Changed {len(items)}. {skipped_text(skipped)}")
        return True

    def lock_selection(self, locked):
        if not (self.targets() and self.commit_form()):
            return
        items = self.targets()
        try:
            with undo_step(self.doc):
                for m in items:
                    ms.set_locked(m, locked)
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
            return self.cv.reload()
        self.cv.invalidate({m.page_no for m in items})
        self._after_change()
        self.statusBar().showMessage("Locked." if locked else "Unlocked.")

    def reorder_selection(self, front):
        if not (self.targets() and self.commit_form()):
            return
        keys = [(m.page_no, m.xref) for m in self.targets()]
        list_keys = self.list_keys()
        try:
            with undo_step(self.doc):
                for pno in sorted({p for p, _ in keys}):
                    items = [m for m in self.doc.markups(page_no=pno) if (pno, m.xref) in keys]
                    (ms.bring_to_front if front else ms.send_to_back)(self.doc, items)
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
        self.cv.reselect(keys)                  # reordering reloads the document: old handles are stale
        if list_keys:
            self._list_keys = self.doc, self.doc.generation, list_keys
        self._after_change()

    # ---------- clipboard ----------
    def copy_markup(self, items=None) -> bool:
        units = self.units() if items is None else items
        if not units:
            return False
        copied, failed = [], []
        for m in units:
            try:
                copied.append({"data": snapshot(m), "page": m.page_no, "group": group_id(m) if len(units) > 1 else None})
            except (*ERRORS, TypeError, OverflowError):
                failed.append(m)
        if not copied:
            m = failed[0]
            self.statusBar().showMessage(f"A {m.subject or m.kind} markup cannot be copied. Place a new one instead.")
            return False
        self._picture_newer = False           # this copy is now newer than the system clipboard
        if len(units) == 1:
            self.clipboard = copied[0]["data"]
        else:
            rects = [c["data"]["rect"] for c in copied]
            self.clipboard = {"items": copied, "rect": [min(r[0] for r in rects), min(r[1] for r in rects),
                                                        max(r[2] for r in rects), max(r[3] for r in rects)]}
            note = f" {len(failed)} could not be copied." if failed else ""
            self.statusBar().showMessage(f"Copied {len(copied)} markups.{note}")
        return True

    def cut_markup(self):
        units = self.units()
        if not units:
            return
        if len(units) == 1:
            if ms.is_locked(units[0]):
                return self.statusBar().showMessage(markup_style.LOCKED)
            if self.copy_markup():                  # nothing is removed that could not be copied
                self._delete_items(self.targets())
            return
        free, skipped = split_locked(self.targets())
        able, refused = [], 0
        for m in ms.without_parts(free):
            try:
                snapshot(m)
                able.append(m)
            except (*ERRORS, TypeError, OverflowError):
                refused += 1
        if able and self.copy_markup(able):
            keep = {(m.page_no, group_id(m) or m.xref) for m in able}
            self._delete_items([m for m in free if (m.page_no, group_id(m) or m.xref) in keep])
        note = (f" {skipped_text(skipped)}" if skipped else "") + (f" {refused} could not be copied." if refused else "")
        self.statusBar().showMessage(f"Cut {len(able)} markups.{note}")

    def duplicate_selected(self):
        if self.cv and self.cv.field_mode:
            return self.duplicate_field()
        if self.copy_markup():
            items = self.clipboard.get("items")
            self.paste_markup(min(i["page"] for i in items) if items else None)

    def paste_in_place(self):
        """The copied markups at the same spot on the current page."""
        self.paste_markup(in_place=True)

    def paste_markup(self, pno=None, pt=None, *, in_place=False):
        """Paste what was copied: at a clicked point if given, otherwise offset slightly on the current page."""
        if docs_ui.paste_picture(self, pno, pt) or not (self._need_doc() and self.clipboard):
            return
        page = self.cv.current_page() if pno is None else pno
        x, y = self.clipboard["rect"][:2]
        off = (0, 0) if in_place else (12, 12) if pt is None else (pt[0] - x, pt[1] - y)
        if "items" not in self.clipboard:
            return self._run(ms.paste_markup, self.doc, page, self.clipboard, off, msg="Pasted")
        done = self._run(paste_many, self.doc, self.clipboard, page, off)
        if done:
            note = f" {done[1]} had no page to go to." if done[1] else ""
            self.statusBar().showMessage(f"Pasted {done[0]} markups.{note}")

    def delete_selected(self):
        if self.cv and self.cv.tool == "EditContent" and self.cv._content:
            self.cv.delete_picture()
        elif self.cv and self.cv.picked_link():
            self.cv.delete_link()
        elif self.cv and self.cv.field_mode:
            if self.cv.picked_field() is not None:
                self.delete_field()
        elif self.cv:
            if not self.list_keys():
                return self.cv.delete_selection()
            free, skipped = split_locked(self.targets())
            if free:
                self._delete_items(free)
            if skipped:
                self.statusBar().showMessage(skipped_text(skipped))

    def _delete_items(self, items):
        self._list_keys = None
        self.cv.select(None)
        pages = {m.page_no for m in items}
        try:
            with undo_step(self.doc):
                for m in items:
                    self.doc.delete(m)
        except ERRORS as e:
            self.statusBar().showMessage(str(e))
        self.cv.invalidate(pages)
        self._after_change()

    # ---------- the Properties panel with several markups ----------
    def _mixed_combo(self, box, value, mixed):
        """Show `value`, or an extra "(mixed)" entry that does nothing when chosen."""
        at = box.findText(MIXED)
        if at >= 0:
            box.removeItem(at)
        if mixed:
            box.addItem(MIXED)
            box.setCurrentIndex(box.count() - 1)
        else:
            box.setCurrentText(value)

    def _mixed_line(self, edit, values):
        mixed, value = one_value(values)
        edit.setText("" if mixed else value)
        edit.setPlaceholderText(MIXED if mixed else "")
        edit.setModified(False)

    def _mixed_spin(self, spin, values):
        """A spin box shows "mixed" as one step below its range; stepping or typing then sets every markup."""
        low = spin.property("low")
        if low is None:
            low = spin.minimum()
            spin.setProperty("low", low)
        mixed, value = one_value(values)
        spin.setMinimum(low - spin.singleStep() if mixed else low)
        spin.setSpecialValueText(f"{spin.prefix().strip()} mixed" if mixed else "")
        spin.setValue(spin.minimum() if mixed else value)

    def _mixed_swatch(self, button, values, default):
        mixed, value = one_value(values)
        if mixed:
            pal = W.QApplication.palette()
            button.setStyleSheet("background: %s; color: %s;" % (pal.base().color().name(), pal.text().color().name()))
            button.setText("≠")
        else:
            self._paint_swatch(button, value or default)

    def _load_many(self, units):
        """Fill the panel for several markups. A field shows a value only when they all have it."""
        pages = len({m.page_no for m in units})
        locked = sum(map(ms.is_locked, units))
        text = f"{len(units)} markups selected" + (f" on {pages} pages" if pages > 1 else "")
        if locked:
            text += f"\n{locked} locked"
        sums = self.doc.takeoff(units)
        text += "".join(f"\n{kind.title()}: {self.doc.fmt(kind, v, u)}" for (kind, u), v in sorted(sums.items()))
        self.p_info.setText(text)
        self._mixed_line(self.p_subject, [m.subject for m in units])
        self._mixed_line(self.p_label, [meta.label(m) for m in units])
        mixed, comment = one_value([m.comment for m in units])
        self.p_comment.setPlainText("" if mixed else comment)
        self.p_comment.setPlaceholderText(MIXED if mixed else "")
        if mixed:       # Qt only works out whether to show the placeholder when the text changes
            blocked = self.p_comment.blockSignals(False)
            self.p_comment.setPlainText(" ")
            self.p_comment.clear()
            self.p_comment.blockSignals(blocked)
        self.p_comment.document().setModified(False)
        mixed, status = one_value([m.status for m in units])
        self._mixed_combo(self.p_status, status or "(none)", mixed)
        colours = [m.annot.colors for m in units]
        self._mixed_swatch(self.btn_stroke, [tuple(c.get("stroke") or ()) for c in colours], self.color)
        self._mixed_swatch(self.btn_fill, [tuple(c.get("fill") or ()) for c in colours], None)
        self._mixed_spin(self.w_width, [m.annot.border.get("width", 1) or 1 for m in units])
        self._mixed_spin(self.w_opacity, [m.annot.opacity if m.annot.opacity >= 0 else 1 for m in units])
        values = [takeoff.values(m) for m in units]
        for name, (col, ed) in self.p_custom_editors.items():
            shown = [custom_text(v.get(name, "")) for v in values]
            ed.blockSignals(True)
            if isinstance(ed, W.QComboBox):
                mixed, value = one_value(shown)
                self._mixed_combo(ed, value or "", mixed)
            else:
                self._mixed_line(ed, shown)
                ed.setPlaceholderText(MIXED if len(set(shown)) > 1 else "")
            ed.blockSignals(False)
            ed.setEnabled(True)

    def _clear_mixed(self):
        """Put the panel back to showing one markup."""
        for spin in (self.w_width, self.w_opacity):
            if spin.property("low") is not None:
                spin.setSpecialValueText("")
                spin.setMinimum(spin.property("low"))
        for box in (self.p_status, *[e for _, e in self.p_custom_editors.values() if isinstance(e, W.QComboBox)]):
            at = box.findText(MIXED)
            if at >= 0:
                box.removeItem(at)
        for edit in (self.p_subject, self.p_label):
            edit.setPlaceholderText("")
        for col, ed in self.p_custom_editors.values():
            if isinstance(ed, W.QLineEdit):
                ed.setPlaceholderText({"number": "number", "date": "YYYY-MM-DD"}.get(col["type"], ""))
        self.p_comment.setPlaceholderText("")
        self.p_locked.setTristate(False)

    def _load_shape_many(self, units):
        hatches = [(ms.hatch_of(m) or {}).get("pattern") for m in units if ms.can_hatch(m)]
        formats = [f for f in (markup_style.text_formats(m) for m in units) if f]
        wanted = [self.p_turn] if all(map(turn_ui.offered, units)) else []
        if wanted:
            turn_ui.load(self, units)
        wanted += [self.p_hatch] if hatches else []
        if formats:
            wanted += [self.p_font, self.p_size, self.p_text_row]
        wanted += [self.p_order_row, self.p_locked]
        self._show_shape_rows(wanted)
        if hatches:
            mixed, value = one_value(hatches)
            self.p_hatch.setCurrentIndex(-1 if mixed else self.p_hatch.findData(value))
        if formats:
            self.p_size.blockSignals(True)
            mixed, value = one_value([f["font"] for f in formats])
            self.p_font.setCurrentIndex(-1 if mixed else self.p_font.findData(value))
            self.p_size.setValue(formats[0]["size"])
            self.p_size.blockSignals(False)
            self.p_bold.setChecked(all(f["bold"] for f in formats))
            self.p_italic.setChecked(all(f["italic"] for f in formats))
            aligned = [f["align"] for f in formats if "align" in f]
            self.p_align.setVisible(bool(aligned))
            if aligned:
                mixed, value = one_value(aligned)
                self.p_align.setCurrentIndex(-1 if mixed else self.p_align.findData(value))
        locks = {ms.is_locked(m) for m in units}
        self.p_locked.setTristate(len(locks) > 1)
        self.p_locked.setCheckState(QtCore.Qt.PartiallyChecked if len(locks) > 1
                                    else QtCore.Qt.Checked if True in locks else QtCore.Qt.Unchecked)
