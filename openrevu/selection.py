"""Page-local markup selection and undoable canvas operations."""
from collections import defaultdict
from uuid import uuid4

import pymupdf as fitz

from . import flip, markup_shapes, turn
from ._util import undo_step
from .geometry import intersection, on_or_inside, vertex_action

GROUP_KEY = 'OpenRevuGroup'


def group_id(m):
    kind, value = m.d.doc.xref_get_key(m.xref, GROUP_KEY)
    return value if kind == 'string' else None


def _paths(m):
    """The line of a line-like markup as a list of point lists, or None for a box."""
    if m.kind == "Ink":
        return m.points()
    if m.kind in ("Line", "PolyLine", "Polygon"):
        pts = m.points()
        return [pts + pts[:1] if m.kind == "Polygon" else pts]
    if turn.angle(m):
        pts = turn.corners(m)
        return [pts + pts[:1]]
    return None


def encloses(rect, m) -> bool:
    paths = _paths(m)
    if paths is None:
        r = m.rect
        pts = [tuple(r.tl), tuple(r.br)]
    else:
        pts = [p for path in paths for p in path]
    return bool(pts) and all(rect.x0 - .5 <= x <= rect.x1 + .5 and rect.y0 - .5 <= y <= rect.y1 + .5 for x, y in pts)


def touches(rect, m) -> bool:
    paths = _paths(m)
    if paths is None:
        return rect.intersects(m.rect)
    edges = [(tuple(rect.tl), tuple(rect.tr)), (tuple(rect.tr), tuple(rect.br)),
             (tuple(rect.br), tuple(rect.bl)), (tuple(rect.bl), tuple(rect.tl))]
    for path in paths:
        if any(rect.x0 <= x <= rect.x1 and rect.y0 <= y <= rect.y1 for x, y in path):
            return True
        if any(intersection(segment, edge) is not None for segment in zip(path, path[1:]) for edge in edges):
            return True
    return bool(turn.angle(m)) and turn.holds(m, tuple(rect.tl))        # drawn inside a turned shape


def lassoed(outline, m) -> bool:
    """Every part of the markup is inside the drawn outline."""
    paths = _paths(m)
    if paths is None:
        r = m.rect
        paths = [[tuple(r.tl), tuple(r.tr), tuple(r.br), tuple(r.bl), tuple(r.tl)]]
    edges = list(zip(outline, outline[1:] + outline[:1]))
    return all(on_or_inside(p, outline) >= 0 for path in paths for p in path) and not any(
        intersection(segment, edge) is not None for path in paths for segment in zip(path, path[1:]) for edge in edges)


class SelectionOps:
    @property
    def selected(self):
        """Primary markup used by the existing properties and review panels."""
        return self.selection[-1] if self.selection else None

    @staticmethod
    def _primary_last(items):
        """A Cloud+ is edited through its cloud: if its box or leader is primary, make the cloud primary."""
        items = list(items)
        if items:
            cloud = markup_shapes.whole(items[-1])
            if cloud.xref != items[-1].xref:
                items = [m for m in items if m.xref != cloud.xref] + [cloud]
        return tuple(items)

    def single_markup(self) -> bool:
        """One markup is selected: a plain one, or all the parts of one Cloud+."""
        if len(self.selection) < 2:
            return bool(self.selection)
        parts = markup_shapes.cloud_part(self.selected, "cloudbox")
        return bool(parts) and len(markup_shapes.without_parts(self.selection)) == 1

    def _set_selection(self, items):
        self.selection = self._primary_last(items)
        self._draw_selection()
        self.selection_changed.emit()

    def reselect(self, keys):
        """Draw the pages again and select the (page, xref) pairs, after the document was reloaded."""
        self.selection = ()
        self.invalidate()
        found = {}
        for pno in {pno for pno, _ in keys}:
            found.update({(pno, m.xref): m for m in self._page_markups(pno)})
        self._set_selection([found[k] for k in keys if k in found])

    def _page_markups(self, pno):
        items = self.doc.markups(page_no=pno)
        if self.doc.hidden:             # what is hidden cannot be picked
            unseen = self.doc.hidden.xrefs(pno)
            items = [m for m in items if m.xref not in unseen]
        return items

    def select(self, m, *, toggle=False, preserve=False):
        if m is None:
            return self._set_selection([])
        previous = self.selection if self.selected and self.selected.page_no == m.page_no else ()
        held = {x.xref for x in previous}
        if preserve and m.xref in held:
            return self._set_selection([x for x in previous if x.xref != m.xref] + [m])
        group = group_id(m)
        members = [x for x in self._page_markups(m.page_no) if x.xref != m.xref and group_id(x) == group] if group else []
        members.append(m)
        if toggle:
            if m.xref in held:
                removed = {x.xref for x in members}
                members = [x for x in previous if x.xref not in removed]
            else:
                members = list(previous) + members
        self._set_selection(members)

    def select_all(self):
        self._set_selection(self._page_markups(self.current_page()))

    def _marquee(self, pno, rect, *, inside=False):
        """A drag to the right takes what is fully inside; to the left, what it touches."""
        items = self._page_markups(pno)
        test = encloses if inside else touches
        self._add_to_selection(pno, items, {m.xref for m in items if test(rect, m)})

    def _add_to_selection(self, pno, items, chosen):
        chosen.update(m.xref for m in self.selection if m.page_no == pno)
        groups = {group_id(m) for m in items if m.xref in chosen} - {None}
        self._set_selection([m for m in items if m.xref in chosen or group_id(m) in groups])

    def _preview_lasso(self, sp):
        from PyQt5 import QtCore, QtGui          # the rest of this module serves the command line too
        self._pts.append(self._to_pdf(self._pg, sp))
        self._clear_overlay()
        path = QtGui.QPainterPath(self._to_scene(self._pg, self._pts[0]))
        for p in self._pts[1:]:
            path.lineTo(self._to_scene(self._pg, p))
        item = self.scene().addPath(path, QtGui.QPen(QtGui.QColor(0, 120, 255), 1.5, QtCore.Qt.DashLine))
        item.setZValue(10)
        self._overlay.append(item)

    def _release_lasso(self, modifiers):
        from PyQt5 import QtCore
        pno, outline = self._pg, list(self._pts)
        self._reset()
        items = self._page_markups(pno)
        chosen = {m.xref for m in items if lassoed(outline, m)} if len(outline) > 2 else set()
        if not modifiers & (QtCore.Qt.ShiftModifier | QtCore.Qt.ControlModifier):
            self.selection = ()
        self._add_to_selection(pno, items, chosen)
        if chosen:
            self.tool_done.emit()

    def _edit_selection(self, operation, *, deleting=False, items=None):
        if not self.selection:
            return False
        items = self.selection if items is None else items
        pno = items[0].page_no
        if any(map(markup_shapes.is_locked, items)):       # before the step, so that nothing is reloaded
            self.status.emit('This markup is locked. Unlock it first.')
            self._draw_selection()
            return False
        if deleting:
            self._set_selection([])
        try:
            with undo_step(self.doc):
                for m in items:
                    operation(m)
        except Exception as exc:  # rollback reopens the PDF; discard all old handles
            self._set_selection([])
            self.invalidate([pno])
            self.changed.emit()
            self.status.emit(f'Cannot edit selection: {exc}')
            return False
        self._done([pno])
        self.selection_changed.emit()
        return True

    def delete_selection(self):
        """Delete what is selected. With several markups, the locked ones stay and are reported."""
        from .markup_edit import skipped_text, split_locked
        free, skipped = split_locked(self.selection)
        if not (free and skipped):
            return self._edit_selection(self.doc.delete, deleting=True)
        self._set_selection(free)
        done = self._edit_selection(self.doc.delete, deleting=True)
        self.status.emit(skipped_text(skipped))
        return done

    def group_selection(self):
        if len(self.selection) < 2:
            return self.status.emit('Select at least two markups on the same page.')
        if sum(bool(markup_shapes.cloud_part(m, "cloudbox")) and markup_shapes.whole(m).xref == m.xref
               for m in self.selection) > 1:
            return self.status.emit('Two Cloud+ markups cannot be in one group.')
        group = f'({uuid4().hex})'
        self._edit_selection(lambda m: self.doc.doc.xref_set_key(m.xref, GROUP_KEY, group))

    def ungroup_selection(self):
        if self._can_ungroup():
            # the parts of a Cloud+ are one markup: they leave the group together
            keep = {m.xref: f'({uuid4().hex})' for m in self.selection if markup_shapes.cloud_part(m, "cloudbox")
                    and markup_shapes.whole(m).xref == m.xref}
            group = {m.xref: keep.get(markup_shapes.whole(m).xref, 'null') for m in self.selection}
            self._edit_selection(lambda m: self.doc.doc.xref_set_key(m.xref, GROUP_KEY, group[m.xref]))

    def _can_ungroup(self) -> bool:
        return any(map(group_id, self.selection)) and not (len(self.selection) > 1 and self.single_markup())

    def move_selection(self, dx, dy):
        return self._edit_selection(lambda m: m.move(dx, dy))

    def align_selection(self, direction):
        """Align to the selection envelope; groups maintain their internal offsets."""
        units = defaultdict(list)
        for m in self.selection:
            units[group_id(m) or m.xref].append(m)
        if len(units) < 2:
            return self.status.emit('Select at least two separate markups or groups.')
        bounds = []
        for members in units.values():
            box = fitz.Rect()
            for m in members:
                box |= m.rect
            bounds.append((box, members))
        horizontal = direction in ('left', 'right', 'horizontal')
        axis = 0 if horizontal else 1
        offsets = {}
        if direction in ('horizontal', 'vertical'):
            if len(bounds) < 3:
                return self.status.emit('Select at least three items to distribute.')
            def center(item):
                return (item[0][axis] + item[0][axis + 2]) / 2
            bounds.sort(key=center)
            first = center(bounds[0])
            step = (center(bounds[-1]) - first) / (len(bounds) - 1)
            for i, item in enumerate(bounds):
                offsets.update({m.xref: first + i * step - center(item) for m in item[1]})
        else:
            edge = ('left', 'top', 'right', 'bottom').index(direction)
            target = (min if edge < 2 else max)(box[edge] for box, _ in bounds)
            for box, members in bounds:
                offsets.update({m.xref: target - box[edge] for m in members})

        def move(m):
            delta = offsets[m.xref]
            if abs(delta) > 1e-6:
                m.move(delta if horizontal else 0, 0 if horizontal else delta)
        self._edit_selection(move)

    def flip_selection(self, horizontal=True):
        if not self.selection:
            return self.status.emit('Select a markup to flip.')
        items, box = flip.with_leader(self.selection)
        if box is None and any(map(flip.can_flip, items)) and not flip.changes(items):
            return self.status.emit('Flipping would not change this markup.')
        try:
            mirror = flip.Flip(items, horizontal)
        except ValueError as e:
            return self.status.emit(str(e)[0].upper() + str(e)[1:] + '.')
        if box is not None:                        # a callout: only its arrow goes to the other side
            mirror.total = box.x0 + box.x1 if horizontal else box.y0 + box.y1
            items = items[1:]
        return self._edit_selection(mirror, items=items)

    def set_vertices(self, points):
        if self.single_markup():
            return self._edit_selection(lambda m: m.reshape(points), items=[self.selected])

    def _apply_vertex_action(self, action):
        _, i, point = action
        points = self.selected.points()
        if point is None:
            points.pop(i)
        else:
            points.insert(i, point)
        self.set_vertices(points)

    def add_selection_actions(self, menu, pt=None):
        """Append canvas actions to the host's markup context menu."""
        if not self.selection:
            return
        if self.single_markup() and pt is not None:
            action = vertex_action(self.selected, pt, 8 / self.zoom)
            if action:
                menu.addAction(action[0], lambda: self._apply_vertex_action(action))
        if len(self.selection) > 1 and not self.single_markup():
            menu.addAction('Group\tCtrl+G', self.group_selection)
            sub = menu.addMenu('Align / distribute')
            for direction in ('left', 'right', 'top', 'bottom', 'horizontal', 'vertical'):
                label = ('Distribute ' if direction in ('horizontal', 'vertical') else 'Align ') + direction
                sub.addAction(label, lambda checked=False, d=direction: self.align_selection(d))
        if flip.changes(self.selection):
            menu.addAction('Flip horizontally', lambda: self.flip_selection(True))
            menu.addAction('Flip vertically', lambda: self.flip_selection(False))
        if self._can_ungroup():
            menu.addAction('Ungroup\tCtrl+Shift+G', self.ungroup_selection)
