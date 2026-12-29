"""The Tool Chest panel: tool sets, thumbnails, search, drag and drop, number keys, and placing or drawing with a
tool. ChestOps is mixed into Main."""
from __future__ import annotations

import copy
import functools
import json

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import markup_shapes as ms
from . import stamp_ui, tool_files, tool_look
from .dynfill_ui import LOOK_TOOLS
from .appearance import tool_icon
from .core import Scale
from .glass import round_menu
from .gui_ops import ERRORS, plain
from .scale_setup import PRESETS, describe as describe_scale
from .toolchest import MY, RECENT, group_snapshot, tool_snapshot

Qt = QtCore.Qt
MIME = "application/x-openrevu-tool"
THUMB = (40, 26)                 # thumbnail in the list and the grid, in logical pixels
CELL = QtCore.QSize(50, 38)      # one tool of a set shown as a grid
RECORD_LIMIT = 300_000           # a picture larger than this is not worth keeping as a recent tool
_thumbs: dict = {}
MARKUP_ERRORS = (*ERRORS, TypeError, OverflowError, KeyError)


def thumbnail(data, ratio=1.0) -> QtGui.QPixmap:
    """The tool drawn from its real markup on a small white card. Cached by content."""
    key = (json.dumps(data, sort_keys=True, default=str), ratio)
    pm = _thumbs.get(key)
    if pm is None:
        w, h = (round(v * ratio) for v in THUMB)
        pm = QtGui.QPixmap(w, h)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QColor(0, 0, 0, 40))
        p.setBrush(Qt.white)
        p.drawRoundedRect(QtCore.QRectF(.5, .5, w - 1, h - 1), 4, 4)
        try:
            pix = tool_look.render(data, THUMB[0] - 4, THUMB[1] - 4, ratio)
            img = QtGui.QImage(pix.samples, pix.width, pix.height, pix.stride, QtGui.QImage.Format_RGB888)
            p.drawImage((w - pix.width) // 2, (h - pix.height) // 2, img)
        except Exception:  # noqa: BLE001 - a tool that cannot be drawn must not stop the panel
            p.setPen(QtGui.QColor("#888888"))
            p.drawText(pm.rect(), Qt.AlignCenter, "?")
        p.end()
        pm.setDevicePixelRatio(ratio)
        if len(_thumbs) > 2000:
            _thumbs.clear()
        _thumbs[key] = pm
    return pm


def _drag(widget, payload):
    mime = QtCore.QMimeData()
    mime.setData(MIME, json.dumps(payload).encode("utf-8"))
    drag = QtGui.QDrag(widget)
    drag.setMimeData(mime)
    drag.exec_(Qt.MoveAction | Qt.CopyAction, Qt.MoveAction)


def _payload(mime):
    if not mime.hasFormat(MIME):
        return None
    try:
        return json.loads(bytes(mime.data(MIME)).decode("utf-8"))
    except ValueError:
        return None


class _Drops:
    """Drag and drop of tools and sets. Qt never moves items itself: the model changes, then the panel is rebuilt."""

    def dragEnterEvent(self, ev):
        ev.acceptProposedAction() if ev.mimeData().hasFormat(MIME) else ev.ignore()

    def dragMoveEvent(self, ev):
        self.dragEnterEvent(ev)

    def dropEvent(self, ev):
        payload = _payload(ev.mimeData())
        target = self.drop_target(ev.pos())
        if payload is None or target is None:
            return ev.ignore()
        copying = bool(ev.keyboardModifiers() & Qt.ControlModifier)
        ev.setDropAction(Qt.CopyAction)        # so that Qt removes nothing
        ev.accept()
        QtCore.QTimer.singleShot(0, functools.partial(self.window_.chest_drop, payload, *target, copying))


class ToolGrid(_Drops, W.QListWidget):
    """The tools of one set as a grid of thumbnails."""

    def __init__(self, window, sid):
        super().__init__()
        self.window_, self.sid = window, sid
        self.setViewMode(W.QListView.IconMode)
        self.setIconSize(QtCore.QSize(*THUMB))
        self.setGridSize(CELL)
        self.setResizeMode(W.QListView.Adjust)
        self.setMovement(W.QListView.Static)
        self.setUniformItemSizes(True)
        self.setFrameShape(W.QFrame.NoFrame)
        self.setStyleSheet("QListWidget { background: transparent; }")
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.itemClicked.connect(lambda it: window._arm_chest(it.data(Qt.UserRole), sid))
        self.itemDoubleClicked.connect(lambda it: window.chest_toggle_mode(sid, it.data(Qt.UserRole)))
        self.customContextMenuRequested.connect(self._menu)

    def _menu(self, pos):
        it = self.itemAt(pos)
        if it:
            self.window_.chest_tool_menu(self.sid, it.data(Qt.UserRole)).exec_(self.viewport().mapToGlobal(pos))

    def startDrag(self, _actions):
        it = self.currentItem()
        if it:
            _drag(self, ["tool", self.sid, it.data(Qt.UserRole)])

    def drop_target(self, pos):
        it = self.itemAt(pos)
        return self.sid, it.data(Qt.UserRole) if it else None

    def fit(self, width):
        per_row = max(1, (width - 1) // CELL.width())
        rows = max(1, -(-self.count() // per_row))
        return rows * CELL.height() + 6


class ToolTree(_Drops, W.QTreeWidget):
    def __init__(self, window):
        super().__init__(headerHidden=True, iconSize=QtCore.QSize(20, 20))
        self.window_ = window
        self.setColumnCount(3)          # name, number key, mode mark
        head = self.header()
        head.setStretchLastSection(False)
        head.setMinimumSectionSize(14)
        head.setSectionResizeMode(0, W.QHeaderView.Stretch)
        for column, width in ((1, 38), (2, 22)):
            head.setSectionResizeMode(column, W.QHeaderView.Fixed)
            self.setColumnWidth(column, width)
        self.setIndentation(14)
        self.setExpandsOnDoubleClick(False)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(W.QAbstractItemView.DragDrop)
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def startDrag(self, _actions):
        it = self.currentItem()
        data = it.data(0, Qt.UserRole) if it else None
        if data and data[0] == "saved":
            _drag(self, ["tool", data[2], data[1]])
        elif data and data[0] == "set":
            _drag(self, ["set", data[1]])

    def drop_target(self, pos):
        """(set id, name of the tool to go ahead of or None) for a drop at `pos`."""
        it = self.itemAt(pos)
        data = it.data(0, Qt.UserRole) if it else None
        if not data:
            return None
        if data[0] == "saved":
            before = data[1]
            if pos.y() > self.visualItemRect(it).center().y():       # the lower half: behind this one
                below = it.parent().child(it.parent().indexOfChild(it) + 1)
                before = below.data(0, Qt.UserRole)[1] if below else None
            return data[2], before
        return (data[1], None) if data[0] == "set" else None

    def fit_grids(self):
        width = self.viewport().width() - 2 * self.indentation() - 4      # the room inside the set
        for i in range(self.topLevelItemCount()):
            child = self.topLevelItem(i).child(0)
            grid = child and self.itemWidget(child, 0)
            if isinstance(grid, ToolGrid):
                height = grid.fit(width)
                grid.setFixedHeight(height)
                child.setSizeHint(0, QtCore.QSize(width, height))
        self.doItemsLayout()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.fit_grids()


class ChestOps:
    """Needs self.chest, self.cv, self.doc, self._run, self.set_tool, self.canvases() and self.show_panel."""

    def _build_chest(self) -> W.QWidget:
        cw = W.QWidget()
        cl = W.QVBoxLayout(cw)
        self.chest_search = W.QLineEdit(placeholderText="Search all tools")
        self.chest_search.setClearButtonEnabled(True)
        self.chest_search.textChanged.connect(lambda _t: self._refresh_chest())
        cl.addWidget(self.chest_search)
        self.chest_tree = tree = ToolTree(self)
        tree.itemClicked.connect(self._chest_clicked)
        tree.itemDoubleClicked.connect(self._chest_double_clicked)
        tree.customContextMenuRequested.connect(self._chest_context)
        tree.itemExpanded.connect(lambda it: self._chest_folded(it, False))
        tree.itemCollapsed.connect(lambda it: self._chest_folded(it, True))
        cl.addWidget(tree)
        row = W.QHBoxLayout()
        for text, icon, tip, fn in (("Add", "add", "Save the selected markups as a tool", self.chest_add),
                                    ("Remove", "delete", "Remove the selected tool from its set", self.chest_remove)):
            b = W.QPushButton(tool_icon(icon, 18), text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        sets = W.QPushButton("Sets")
        sets.setToolTip("New, import, show or hide tool sets")
        sets.clicked.connect(lambda: self._chest_sets_button(sets))
        row.addWidget(sets)
        cl.addLayout(row)
        self._chest_timer = QtCore.QTimer(self, singleShot=True, interval=0)
        self._chest_timer.timeout.connect(self._refresh_chest)
        if self.chest.problems:
            QtCore.QTimer.singleShot(0, self._chest_problems)
        return cw

    def _chest_problems(self):
        W.QMessageBox.warning(self, "Tool Chest", plain("\n\n".join(self.chest.problems)))

    def _chest_try(self, fn, *a, **kw):
        """Change the tool sets. Say what went wrong; rebuild the panel once Qt is done with its items."""
        try:
            return fn(*a, **kw)
        except (OSError, ValueError, KeyError) as e:
            W.QMessageBox.warning(self, "Tool Chest", plain(str(e.args[0] if isinstance(e, KeyError) else e)))
        finally:
            self._chest_timer.start()

    # ---------- the panel ----------
    def _chest_header(self, title, key=None):
        top = W.QTreeWidgetItem([title])
        top.setFlags(Qt.ItemIsEnabled | (Qt.ItemIsSelectable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled if key else
                                         Qt.NoItemFlags))
        f = top.font(0)
        f.setBold(True)
        top.setFont(0, f)
        if key:
            top.setData(0, Qt.UserRole, ("set", key))
        self.chest_tree.addTopLevelItem(top)
        return top

    def _mode_mark(self, data):
        draws = data.get("mode") == "draw"
        return tool_icon("Pen" if draws else "copy", 14), \
            ("Draws a new markup with this look. " if draws else "Places an exact copy. ") + \
            ("Click the mark or double-click to change." if tool_look.canvas_tool(data) else "It can only be copied.")

    def _tool_tip(self, sid, name, data):
        lines = [name]
        if data.get("subject") and data["subject"] != name:
            lines.append(f"Subject: {data['subject']}")
        lines.append(self._mode_mark(data)[1])
        keys = list(self.chest.tools(sid))
        if sid == self.chest.active and keys.index(name) < 9:
            lines.append(f"Key {keys.index(name) + 1}")
        return plain("\n".join(lines))

    def _add_set(self, sid, needle):
        chest = self.chest
        tools = chest.tools(sid)
        title = chest.set_name(sid)
        whole = not needle or needle in title.casefold()
        names = [n for n, d in tools.items()
                 if whole or needle in n.casefold() or needle in str(d.get("subject", "")).casefold()]
        if needle and not names and not whole:
            return None
        top = self._chest_header(title, sid)
        if sid == chest.active:
            top.setText(1, "1–9")
        scale = chest.get(sid, "scale")
        top.setToolTip(0, plain(title + (f"\nDrawn at {describe_scale(Scale.from_dict(scale))}" if scale else "")
                                + ("\nThe number keys 1 to 9 pick its tools." if sid == chest.active else "")))
        ratio = self.devicePixelRatioF()
        if chest.get(sid, "view") == "grid" and names:
            child = W.QTreeWidgetItem(top)
            child.setFlags(Qt.ItemIsEnabled)
            child.setFirstColumnSpanned(True)
            grid = ToolGrid(self, sid)
            for name in names:
                it = W.QListWidgetItem(QtGui.QIcon(thumbnail(tools[name], ratio)), "")
                it.setData(Qt.UserRole, name)
                it.setSizeHint(CELL)
                it.setToolTip(self._tool_tip(sid, name, tools[name]))
                grid.addItem(it)
            self.chest_tree.setItemWidget(child, 0, grid)
        else:
            order = list(tools)
            for name in names:
                it = W.QTreeWidgetItem(top, [name])
                it.setData(0, Qt.DecorationRole, thumbnail(tools[name], ratio))
                it.setData(0, Qt.UserRole, ("saved", name, sid))
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled)
                it.setToolTip(0, self._tool_tip(sid, name, tools[name]))
                if sid == chest.active and order.index(name) < 9:
                    it.setText(1, str(order.index(name) + 1))
                    it.setForeground(1, self.chest_tree.palette().brush(QtGui.QPalette.Disabled, QtGui.QPalette.Text))
                icon, tip = self._mode_mark(tools[name])
                it.setIcon(2, icon)
                it.setToolTip(2, tip)
        top.setExpanded(bool(needle) or not chest.get(sid, "collapsed", False))
        return top

    def _refresh_chest(self):
        from .gui import LABELS, STAMPS, TOOL_GROUPS
        tree = self.chest_tree
        needle = self.chest_search.text().strip().casefold()
        current = tree.currentItem().data(0, Qt.UserRole) if tree.currentItem() else None
        opened = {tree.topLevelItem(i).text(0): tree.topLevelItem(i).isExpanded()
                  for i in range(tree.topLevelItemCount()) if not tree.topLevelItem(i).data(0, Qt.UserRole)}
        scroll = tree.verticalScrollBar().value()
        tree.blockSignals(True)
        tree.clear()
        self.chest_my = None
        for sid in self.chest.order:
            if self.chest.get(sid, "hidden", False) or (sid == RECENT and not self.chest.tools(sid)):
                continue
            top = self._add_set(sid, needle)
            if sid == MY:
                self.chest_my = top

        def group(title, rows, expanded):
            rows = [r for r in rows if not needle or needle in r[0].casefold() or needle in title.casefold()]
            if not rows:
                return
            top = self._chest_header(title)
            for text, data, decorate in rows:
                it = W.QTreeWidgetItem(top, [text])
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                it.setData(0, Qt.UserRole, data)
                decorate(it)
            top.setExpanded(bool(needle) or opened.get(title, expanded))

        for title, names in TOOL_GROUPS.items():
            group(title, [(LABELS.get(n, n), ("tool", n), lambda it, n=n: it.setIcon(0, tool_icon(n))) for n in names],
                  title in ("Shapes", "Measure"))

        def stamp_picture(it, name):
            try:     # as a pixmap, so the row is as wide as the stamp and tool icons keep their size
                it.setData(0, Qt.DecorationRole, stamp_ui._pixmap(self.stamp_library.preview(name, 144), 72, 30))
            except stamp_ui.ERRORS as e:
                it.setToolTip(0, str(e))

        group("Stamps", [(s, ("stamp", s), lambda it: it.setIcon(0, tool_icon("Stamp"))) for s in STAMPS]
              + [(n, ("custom", n), lambda it, n=n: stamp_picture(it, n)) for n in self.stamp_library.names()], False)
        if current:
            for it in self._chest_items():
                if it.data(0, Qt.UserRole) == current:
                    tree.setCurrentItem(it)
                    break
        tree.blockSignals(False)
        tree.fit_grids()
        tree.verticalScrollBar().setValue(scroll)

    def _chest_items(self):
        it = W.QTreeWidgetItemIterator(self.chest_tree)
        while it.value():
            yield it.value()
            it += 1

    def _chest_folded(self, item, collapsed):
        data = item.data(0, Qt.UserRole)
        if data and data[0] == "set" and not self.chest_search.text():
            try:
                self.chest.set(data[1], "collapsed", collapsed or None)
            except OSError as e:
                self.statusBar().showMessage(str(e))

    def _chest_clicked(self, item, column=0):
        data = item.data(0, Qt.UserRole)
        if not data or data[0] == "set":
            item.setExpanded(not item.isExpanded())
            return
        kind, value = data[0], data[1]
        if kind == "tool":
            self.set_tool(value)
        elif kind == "stamp":
            self.w_stamp.setCurrentIndex(self.w_stamp.findText(value))        # the built-in one comes first
            self._stamp_changed()
            self.set_tool("Stamp")
        elif kind == "custom":
            self.arm_custom_stamp(value)
        elif kind == "saved":
            if column == 2:
                return self.chest_toggle_mode(data[2], value)
            self._arm_chest(value, data[2])

    def _chest_double_clicked(self, item, column=0):
        data = item.data(0, Qt.UserRole)
        if data and data[0] == "saved" and column != 2:     # the mark has already answered the clicks
            self.chest_toggle_mode(data[2], data[1])

    def chest_toggle_mode(self, sid, name):
        data = self.chest.tools(sid).get(name)
        if data is None:
            return
        if not tool_look.canvas_tool(data):
            return self.statusBar().showMessage("This tool can only place a copy.")
        mode = "copy" if data.get("mode") == "draw" else "draw"
        try:
            self.chest.set_mode(sid, name, mode)
        except OSError as e:
            return self.statusBar().showMessage(str(e))
        for it in self._chest_items():
            if it.data(0, Qt.UserRole) == ("saved", name, sid):
                icon, tip = self._mode_mark(data)
                it.setIcon(2, icon)
                it.setToolTip(2, tip)
                it.setToolTip(0, self._tool_tip(sid, name, data))
        self._arm_chest(name, sid)

    # ---------- using a tool ----------
    def _arm_chest(self, name, sid=MY):
        if not self.cv:
            return self.statusBar().showMessage("Open a document to use the tool.")
        data = self.chest.tools(sid).get(name)
        if data is None:
            return
        if data.get("mode") == "draw" and self.cv.fill_session and tool_look.canvas_tool(data) in LOOK_TOOLS:
            for cv in self.canvases():
                cv.look = copy.deepcopy(data)
            self.statusBar().showMessage(f"The fill takes the look of '{name}'.")
        elif data.get("mode") == "draw" and tool_look.canvas_tool(data):
            self.set_tool(tool_look.canvas_tool(data), announce=False)
            for cv in self.canvases():
                cv.look = copy.deepcopy(data)
            self.statusBar().showMessage(f"Draw on the page with the look of '{name}'. Esc ends.")
        else:
            self.set_tool("Select", announce=False)
            for cv in self.canvases():
                cv.tool_chest_item = functools.partial(self._place_chest, cv, sid, name)
                cv.viewport().setCursor(Qt.CrossCursor)
            self.statusBar().showMessage(f"Click on the page to place '{name}'.")
        self.cv.setFocus()

    def _place_chest(self, cv, sid, name, pno, pt):
        for c in self.canvases():
            c.tool_chest_item = None
            c._tool_cursor()
        if name not in self.chest.tools(sid):
            return
        if self._run(self.chest.place, cv.doc, name, pno, pt, sid) is not None:
            if self.chest.note:
                self.statusBar().showMessage(self.chest.note)
            self._record_tool(self.chest.placed)

    def _record_tool(self, data):
        data.pop("mode", None)
        try:
            if len(json.dumps(data)) <= RECORD_LIMIT:
                self.chest.record(data)
                self._chest_timer.start()
        except OSError as e:
            self.statusBar().showMessage(str(e))

    def _tool_made(self, cv, pno, xrefs):
        """A drawing tool made these markups: keep the first as a recent tool."""
        if not self.chest.recent_on:
            return
        try:
            made = ms.without_parts(tool_look.find_markups(cv.doc, pno, xrefs))
            if made:
                self._record_tool(tool_snapshot(made[0]))
        except MARKUP_ERRORS:
            pass                        # a redaction mark or such: not something a tool can make again

    def chest_key(self, index):
        """A number key: the tool of the set that is marked 1-9."""
        sid = self.chest.active
        names = list(self.chest.tools(sid))
        if index < len(names):
            self._arm_chest(names[index], sid)
        else:
            self.statusBar().showMessage(f"{self.chest.set_name(sid)} has no tool {index + 1}.")

    # ---------- adding and removing ----------
    def _current_set(self):
        it = self.chest_tree.currentItem()
        data = it.data(0, Qt.UserRole) if it else None
        if data and data[0] == "saved" and data[2] != RECENT:
            return data[2]
        if data and data[0] == "set" and data[1] != RECENT:
            return data[1]
        return self.chest.active

    def chest_add(self, sid=None):
        m = self._selected()
        if m is None:
            return self.statusBar().showMessage("Select a markup first.")
        chosen = [m] if self.cv.single_markup() else list(self.cv.selection)
        bad = next((x for x in chosen if not self.chest.can_add(x)), None)
        if bad is not None:
            return self.statusBar().showMessage(f"A {bad.subject or bad.kind} markup cannot be saved as a tool.")
        sid = sid or self._current_set()
        several = len(ms.without_parts(chosen)) > 1
        name, ok = W.QInputDialog.getText(self, "Tool Chest", f"Name in {self.chest.set_name(sid)}:",
                                          text="Group" if several else m.subject)
        if not (ok and name.strip()):
            return
        try:
            data = group_snapshot(chosen)
            scale = self.chest.get(sid, "scale")
            if scale:           # the set holds its tools at its own scale
                factor = tool_look.scale_factor(m.d, m.page_no, tuple(m.rect.tl), Scale.from_dict(scale))
                if factor:
                    data = tool_look.scaled(data, 1 / factor)
            if several:
                data["subject"] = name.strip()
            self.chest.set(sid, "hidden", None)
            self.chest.add_tool(sid, name, data)
        except (*MARKUP_ERRORS, OSError) as exc:
            return W.QMessageBox.warning(self, "Tool Chest", plain(str(exc)))
        self.chest_search.clear()
        self._refresh_chest()
        self.show_panel("Tool Chest")

    def add_chest_menu(self, menu):
        """The "Add to Tool Chest" submenu of the right-click menu."""
        sub = menu.addMenu(tool_icon("toolchest"), "Add to Tool Chest…")
        round_menu(sub)
        for sid in self.chest.user_sets():
            a = sub.addAction(self.chest.set_name(sid).replace("&", "&&"))
            a.triggered.connect(lambda _=False, s=sid: self.chest_add(s))
        sub.addSeparator()
        sub.addAction("New tool set…").triggered.connect(lambda _=False: self._add_to_new_set())

    def _add_to_new_set(self):
        sid = self.chest_new_set()
        if sid:
            self.chest_add(sid)

    def chest_remove(self):
        it = self.chest_tree.currentItem()
        data = it.data(0, Qt.UserRole) if it else None
        if data and data[0] == "saved":
            self._chest_try(self.chest.remove, data[1], data[2])
            self._refresh_chest()
        else:
            self.statusBar().showMessage("Select one of your own tools first.")

    # ---------- drag and drop ----------
    def chest_drop(self, payload, sid, before, copying=False):
        if payload[0] == "set":
            return self._chest_try(self.chest.move_set, payload[1], sid)
        _, source, name = payload
        if name not in self.chest.tools(source):
            return
        if sid == RECENT and source != RECENT:
            return self.statusBar().showMessage("Recent Tools fills itself.")
        self._transfer(source, name, sid, copying or (source == RECENT and sid != RECENT), before)

    def _transfer(self, source, name, sid, copying, before=None):
        """Move or copy, resizing between two sets that have scales."""
        def run():
            new = self.chest.transfer(source, name, sid, copy=copying, before=before)
            one, two = self.chest.get(source, "scale"), self.chest.get(sid, "scale")
            if one and two and one != two:
                a, b = Scale.from_dict(one), Scale.from_dict(two)
                from .core import UNITS
                factor = (a.unit_per_pt / UNITS[a.unit]) / (b.unit_per_pt / UNITS[b.unit])
                self.chest.tools(sid)[new] = tool_look.scaled(self.chest.tools(sid)[new], factor)
                self.chest.save()
        self._chest_try(run)

    # ---------- menus ----------
    def _chest_context(self, pos):
        it = self.chest_tree.itemAt(pos)
        data = it.data(0, Qt.UserRole) if it else None
        if data and data[0] == "saved":
            menu = self.chest_tool_menu(data[2], data[1])
        elif data and data[0] == "set":
            menu = self.chest_set_menu(data[1])
        else:
            menu = self.chest_set_menu(None)
        menu.exec_(self.chest_tree.viewport().mapToGlobal(pos))

    def _menu_add(self, menu, text, fn, *, on=None, enabled=True):
        a = menu.addAction(text.replace("&", "&&"))
        if on is not None:
            a.setCheckable(True)
            a.setChecked(on)
        a.setEnabled(enabled)
        a.triggered.connect(lambda _=False, f=fn: f())
        return a

    def chest_tool_menu(self, sid, name):
        chest, add = self.chest, self._menu_add
        data = chest.tools(sid)[name]
        menu = W.QMenu(self)
        round_menu(menu)
        add(menu, "Draw with this look", lambda: self.chest_toggle_mode(sid, name), on=data.get("mode") == "draw",
            enabled=bool(tool_look.canvas_tool(data)))
        add(menu, "Rename…", lambda: self._rename_tool(sid, name))
        for title, copying in (("Move to", False), ("Copy to", True)):
            sub = menu.addMenu(title)
            for other in chest.user_sets():
                if other != sid or copying:
                    add(sub, chest.set_name(other), functools.partial(self._transfer, sid, name, other, copying))
            sub.setEnabled(bool(sub.actions()))
        names = list(chest.tools(sid))
        i = names.index(name)
        add(menu, "Move up", lambda: self._transfer(sid, name, sid, False, names[i - 1]), enabled=i > 0)
        add(menu, "Move down", lambda: self._transfer(sid, name, sid, False,
            names[i + 2] if i + 2 < len(names) else None), enabled=i + 1 < len(names))
        menu.addSeparator()
        add(menu, "Remove", lambda: self._chest_try(chest.remove, name, sid))
        return menu

    def chest_set_menu(self, sid):
        """The menu of one set; sid None: only what concerns all of them."""
        chest, add = self.chest, self._menu_add
        menu = W.QMenu(self)
        round_menu(menu)
        add(menu, "New tool set…", self.chest_new_set)
        add(menu, "Import tool set…", self.import_tools)
        add(menu, "Import Bluebeam tool set (.btx)…", self.import_btx)
        if sid is not None:
            menu.addSeparator()
            user = sid != RECENT
            add(menu, "Rename…", lambda: self._rename_set(sid), enabled=user)
            add(menu, "Delete…", lambda: self._delete_set(sid), enabled=sid not in (MY, RECENT))
            visible = [s for s in chest.order if not chest.get(s, "hidden", False)]
            i = visible.index(sid) if sid in visible else 0
            add(menu, "Move set up", lambda: self._chest_try(chest.move_set, sid, visible[i - 1]), enabled=i > 0)
            add(menu, "Move set down", lambda: self._chest_try(
                chest.move_set, sid, chest.order[chest.order.index(visible[i + 1]) + 1]
                if chest.order.index(visible[i + 1]) + 1 < len(chest.order) else None), enabled=i + 1 < len(visible))
            add(menu, "Pick with keys 1–9", lambda: self._chest_try(chest.set_active, sid), on=chest.active == sid)
            add(menu, "Show as grid", lambda: self._chest_try(
                chest.set, sid, "view", None if chest.get(sid, "view") == "grid" else "grid"),
                on=chest.get(sid, "view") == "grid")
            add(menu, "Set drawing scale…", lambda: self.chest_set_scale(sid), enabled=user)
            add(menu, "Export set…", lambda: self.export_tools(sid), enabled=bool(chest.tools(sid)))
            add(menu, "Hide set", lambda: self._chest_try(chest.set, sid, "hidden", True))
        menu.addSeparator()
        sub = menu.addMenu("Show sets")
        for other in chest.order:
            shown = not chest.get(other, "hidden", False)
            add(sub, chest.set_name(other), functools.partial(self._chest_try, chest.set, other, "hidden",
                                                              True if shown else None), on=shown)
        add(menu, "Keep Recent Tools", lambda: self._chest_try(chest.set_recent_on, not chest.recent_on),
            on=chest.recent_on)
        return menu

    def _chest_sets_button(self, button):
        sid = self._current_set() if self.chest_tree.currentItem() else None
        self.chest_set_menu(sid).exec_(button.mapToGlobal(QtCore.QPoint(0, button.height())))

    # ---------- sets ----------
    def chest_new_set(self):
        name, ok = W.QInputDialog.getText(self, "New tool set", "Name:")
        if ok and name.strip():
            return self._chest_try(self.chest.new_set, name)

    def _rename_set(self, sid):
        name, ok = W.QInputDialog.getText(self, "Rename tool set", "Name:", text=self.chest.set_name(sid))
        if ok and name.strip():
            self._chest_try(self.chest.rename_set, sid, name)

    def _rename_tool(self, sid, name):
        new, ok = W.QInputDialog.getText(self, "Rename tool", "Name:", text=name)
        if ok and new.strip():
            self._chest_try(self.chest.rename_tool, sid, name, new)

    def _delete_set(self, sid):
        n = len(self.chest.tools(sid))
        ask = f"Delete the tool set '{self.chest.set_name(sid)}' and its {n} tool(s)?\nThis cannot be undone."
        if W.QMessageBox.question(self, "Delete tool set", plain(ask)) == W.QMessageBox.Yes:
            self._chest_try(self.chest.delete_set, sid)

    def chest_set_scale(self, sid):
        stored = self.chest.get(sid, "scale")
        names = ["No scale", *PRESETS]
        if stored:
            now = describe_scale(Scale.from_dict(stored))
            if now not in names:
                now = f"1:{72 * stored['unit_per_pt']:.12g}:{stored['unit']}"
                names.insert(1, now)
        else:
            now = "No scale"
        text, ok = W.QInputDialog.getItem(self, "Tool set scale",
                                          "Drawing scale of these tools. Pick one, or type\n"
                                          "paper inches : real length : unit (e.g. 0.5:1:ft)",
                                          names, names.index(now), True)
        if not ok:
            return
        text = text.strip()
        try:
            if text in ("", "No scale"):
                scale = None
            elif text in PRESETS:
                scale = PRESETS[text]
            else:
                inches, length, unit = text.split(":")
                scale = Scale.from_ratio(float(inches), float(length), unit.strip())
                if not 0 < scale.unit_per_pt < float("inf"):
                    raise ValueError("invalid ratio")
        except (ValueError, ZeroDivisionError):
            return W.QMessageBox.warning(self, "Tool set scale",
                                         "Type the scale as paper inches : real length : unit, for example 0.25:1:ft.")
        self._chest_try(self.chest.set, sid, "scale", scale)

    # ---------- files ----------
    def export_tools(self, sid):
        name = self.chest.set_name(sid)
        safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip() or "tools"
        path, _ = W.QFileDialog.getSaveFileName(self, "Export tool set", safe + tool_files.SUFFIX, tool_files.FILTER)
        if not path:
            return
        try:
            tool_files.export_set(path, name, self.chest.tools(sid), self.chest.get(sid, "scale"))
        except (OSError, ValueError) as e:
            return W.QMessageBox.warning(self, "Export tool set", plain(str(e)))
        self.statusBar().showMessage(f"Exported {name}.")

    def import_tools(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "Import tool set", "", tool_files.FILTER)
        if not path:
            return
        try:
            W.QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                name, scale, tools, res = tool_files.import_tools(path)
            finally:
                W.QApplication.restoreOverrideCursor()
            if tools:
                sid = self.chest.new_set(name)
                self.chest.tools(sid).update(tools)
                if scale:
                    self.chest.set(sid, "scale", Scale.from_dict(scale))
                self.chest.save()
        except (ValueError, OSError) as e:
            return W.QMessageBox.warning(self, "Import tool set", plain(str(e)))
        self._imported(res)

    def import_btx(self):
        p, _ = W.QFileDialog.getOpenFileName(self, "Bluebeam tool set", "", "Bluebeam tool sets (*.btx);;All files (*)")
        if not p:
            return
        try:
            res = self.chest.import_btx(p, new_set=True)
        except (ValueError, OSError) as e:
            return W.QMessageBox.warning(self, "Import tool set", plain(str(e)))
        self._imported(res)

    def _imported(self, res):
        self.chest_search.clear()
        self._refresh_chest()
        self.show_panel("Tool Chest")
        box = W.QMessageBox(self)
        box.setWindowTitle("Import tool set")
        box.setIcon(W.QMessageBox.Information if res.imported else W.QMessageBox.Warning)
        box.setText(res.summary())
        if res.skipped:
            box.setInformativeText("Some tools could not be imported. Press Show Details to see why.")
            box.setDetailedText("\n".join(f"{n}: {why}" for n, why in res.skipped))
        box.exec_()
