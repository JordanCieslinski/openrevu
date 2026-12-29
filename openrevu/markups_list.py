"""The Markups List panel: columns that can be shown, hidden and moved, filters on any column with saved sets,
sorting and grouping, a totals row, and hiding markups on the drawing."""
from __future__ import annotations

import json

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import markup_meta as meta
from . import markup_rows as R
from .glass import round_menu

WIDTHS = {"page": 60, "subject": 140, "type": 90, "author": 90, "status": 90, "comment": 260, "value": 100}
MAX_TICKS = 1000            # a column with more different values than this is filtered by text or range


def _swatch(colour, cache={}):
    if colour not in cache:
        pm = QtGui.QPixmap(10, 10)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(colour))
        p.drawEllipse(0, 0, 10, 10)
        p.end()
        cache[colour] = QtGui.QIcon(pm)
    return cache[colour]


class Model(QtCore.QAbstractTableModel):
    """`lines` are rows, or ("heading text",) for the heading of a group."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel, self.cols, self.lines = panel, [], []

    def show_lines(self, cols, lines):
        self.beginResetModel()
        self.cols, self.lines = cols, lines
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.lines)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if orientation != QtCore.Qt.Horizontal or not 0 <= section < len(self.cols):
            return None
        cid, title, kind = self.cols[section]
        if role == QtCore.Qt.DisplayRole:
            return title + (" (filtered)" if cid in self.panel.filters else "")
        if role == QtCore.Qt.TextAlignmentRole:
            side = QtCore.Qt.AlignRight if cid == "value" or kind == "number" and cid != "page" else QtCore.Qt.AlignLeft
            return int(side | QtCore.Qt.AlignVCenter)
        return None

    def flags(self, index):
        line = self.lines[index.row()]
        if isinstance(line, tuple):
            return QtCore.Qt.ItemIsEnabled
        base = QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
        return base | QtCore.Qt.ItemIsUserCheckable if self.cols[index.column()][2] == "check" else base

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        line = self.lines[index.row()]
        cid, _title, kind = self.cols[index.column()]
        if isinstance(line, tuple):
            if role in (QtCore.Qt.DisplayRole, QtCore.Qt.ToolTipRole) and index.column() == 0:
                return line[0]
            if role == QtCore.Qt.FontRole:
                font = QtGui.QFont()
                font.setBold(True)
                return font
            return None
        if role in (QtCore.Qt.DisplayRole, QtCore.Qt.ToolTipRole):
            if kind == "check":
                return ""
            if role == QtCore.Qt.DisplayRole and cid == "page":
                return line.cells["page"]
            return line.text(cid)
        if role == QtCore.Qt.CheckStateRole and kind == "check":
            return QtCore.Qt.Checked if line.text(cid) == "Yes" else QtCore.Qt.Unchecked
        if role == QtCore.Qt.TextAlignmentRole and (cid == "value" or kind == "number" and cid != "page"):
            return int(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        if role == QtCore.Qt.DecorationRole:
            if cid == "colour" and line.text(cid):
                return _swatch(line.text(cid))
            if cid == "status" and line.text(cid):
                colour = self.panel.status_colours.get(line.text(cid))
                return _swatch(colour) if colour else None
        return None

    def setData(self, index, value, role=QtCore.Qt.EditRole):
        if role != QtCore.Qt.CheckStateRole or isinstance(self.lines[index.row()], tuple):
            return False
        row, cid, on = self.lines[index.row()], self.cols[index.column()][0], value == QtCore.Qt.Checked
        # the change redraws the list, so it waits until the view has finished with this click
        QtCore.QTimer.singleShot(0, lambda: self.panel.toggle(row.key, cid, on))
        return True

    def sort(self, column, order=QtCore.Qt.AscendingOrder):
        if 0 <= column < len(self.cols):
            self.panel.sort_by = self.cols[column][0], order == QtCore.Qt.DescendingOrder
            QtCore.QTimer.singleShot(0, self.panel.apply) if self.panel.busy else self.panel.apply()


class Table(W.QTableView):
    itemSelectionChanged = QtCore.pyqtSignal()

    def setModel(self, model):
        super().setModel(model)
        self.selectionModel().selectionChanged.connect(lambda *_: self.itemSelectionChanged.emit())

    def rowCount(self):
        return self.model().rowCount()

    def columnCount(self):
        return self.model().columnCount()

    def item(self, row, column):
        """A copy of one cell as a table item (text, tooltip, data)."""
        model = self.model()
        index = model.index(row, column)
        if not index.isValid():
            return None
        value = model.data(index)
        it = W.QTableWidgetItem("" if value is None else str(value))
        it.setToolTip(model.data(index, QtCore.Qt.ToolTipRole) or "")
        line = model.lines[row]
        if not isinstance(line, tuple):
            it.setData(QtCore.Qt.UserRole, line.key)
            state = model.data(index, QtCore.Qt.CheckStateRole)
            if state is not None:
                it.setCheckState(state)
        return it

    def horizontalHeaderItem(self, column):
        return W.QTableWidgetItem(self.model().cols[column][1]) if 0 <= column < self.columnCount() else None

    def selected_keys(self) -> list:
        lines = self.model().lines
        rows = sorted(i.row() for i in self.selectionModel().selectedRows())
        return [lines[r].key for r in rows if not isinstance(lines[r], tuple)]

    def current_key(self):
        i = self.currentIndex()
        line = self.model().lines[i.row()] if i.isValid() else ()
        return None if isinstance(line, tuple) else line.key

    def select_keys(self, keys):
        """Highlight these markups without telling anyone."""
        wanted, model = set(keys), self.model()
        chosen = QtCore.QItemSelection()
        last = model.columnCount() - 1
        for r, line in enumerate(model.lines):
            if not isinstance(line, tuple) and line.key in wanted:
                chosen.select(model.index(r, 0), model.index(r, last))
        sm = self.selectionModel()
        was = self.blockSignals(True)
        sm.select(chosen, QtCore.QItemSelectionModel.ClearAndSelect)
        self.blockSignals(was)
        self.viewport().update()


class FilterDialog(W.QDialog):
    """Tick values, text contains and, for numbers and dates, a range."""

    def __init__(self, parent, title, kind, values, current):
        super().__init__(parent)
        self.setWindowTitle(f"Filter by {title}")
        self.kind, self.cleared = kind, False
        form = W.QFormLayout(self)
        self.contains = W.QLineEdit(current.get("contains", ""), placeholderText="any text")
        if kind != "check":
            form.addRow("Contains", self.contains)
        self.low = self.high = None
        if kind in ("number", "date"):
            hint = "YYYY-MM-DD" if kind == "date" else "number"
            show = lambda v: "" if v is None else R.custom_text(v)  # noqa: E731
            self.low = W.QLineEdit(show(current.get("min")), placeholderText=hint)
            self.high = W.QLineEdit(show(current.get("max")), placeholderText=hint)
            form.addRow("From", self.low)
            form.addRow("To", self.high)
        self.ticks = None
        if len(values) <= MAX_TICKS:
            self.ticks = W.QListWidget()
            keep = current.get("values")
            for v in values:
                it = W.QListWidgetItem(v or "(empty)")
                it.setData(QtCore.Qt.UserRole, v)
                it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
                it.setCheckState(QtCore.Qt.Checked if keep is None or v in keep else QtCore.Qt.Unchecked)
                self.ticks.addItem(it)
            row = W.QHBoxLayout()
            for text, state in (("Tick all", QtCore.Qt.Checked), ("Tick none", QtCore.Qt.Unchecked)):
                b = W.QPushButton(text, autoDefault=False)
                b.clicked.connect(lambda _=False, s=state: [self.ticks.item(i).setCheckState(s)
                                                            for i in range(self.ticks.count())])
                row.addWidget(b)
            form.addRow(self.ticks)
            form.addRow(row)
        bb = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        clear = bb.addButton("Clear filter", W.QDialogButtonBox.ResetRole)
        clear.clicked.connect(self._clear)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _clear(self):
        self.cleared = True
        self.accept()

    def result_filter(self) -> dict:
        """The chosen filter, {} for none. Raises ValueError for a bad range."""
        if self.cleared:
            return {}
        out = {}
        if self.contains.text().strip():
            out["contains"] = self.contains.text().strip()
        for key, edit in (("min", self.low), ("max", self.high)):
            text = edit.text().strip() if edit is not None else ""
            if not text:
                continue
            if self.kind == "date":
                if not QtCore.QDate.fromString(text, "yyyy-MM-dd").isValid():
                    raise ValueError("Write dates as YYYY-MM-DD.")
                out[key] = text
            else:
                try:
                    out[key] = float(text.replace(",", ""))
                except ValueError:
                    raise ValueError(f"{text!r} is not a number.") from None
        if self.ticks is not None:
            items = [self.ticks.item(i) for i in range(self.ticks.count())]
            if any(it.checkState() != QtCore.Qt.Checked for it in items):
                out["values"] = [it.data(QtCore.Qt.UserRole) for it in items if it.checkState() == QtCore.Qt.Checked]
        return out


class MarkupsPanel(W.QWidget):
    def __init__(self, window):
        super().__init__()
        self.win = window
        self.rows: list = []
        self.all_cols = R.columns(None)
        self.filters: dict = {}
        self.group_by = None
        self.sort_by = None                # (column id, descending); None keeps document order
        self.shown: list = []              # the rows that pass the filters, in the order listed
        self.status_colours: dict = {}
        self.busy = False
        self._cache = None
        self._layout = self._load("markup_columns")

        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        row = W.QHBoxLayout()
        self.filter = W.QLineEdit(placeholderText="Filter markups…")
        self.status = W.QComboBox()
        self.status.addItems(["Any status"] + ["(none)"] + [n for n, _ in meta.DEFAULT_STATUSES])
        row.addWidget(self.filter, 2)
        row.addWidget(self.status)
        self.buttons = {}
        for text, tip, fill in (("Filters", "Filter by column, and saved filter sets", self.fill_filter_menu),
                                ("View", "Columns, grouping and hiding markups", self.fill_view_menu),
                                ("Markups", "Statuses, import, export and summary report", self.fill_more_menu)):
            b = W.QPushButton(text)
            b.setToolTip(tip)
            b.setAutoDefault(False)
            menu = W.QMenu(b)
            round_menu(menu)
            menu.aboutToShow.connect(lambda m=menu, f=fill: (m.clear(), f(m)))
            b.setMenu(menu)
            row.addWidget(b)
            self.buttons[text] = b
        self.filtered = W.QPushButton(flat=True, autoDefault=False)
        self.filtered.setToolTip("Some markups are filtered out of the list. Click to clear every filter.")
        self.filtered.setStyleSheet("color: #0a62cf; font-weight: bold;")
        self.filtered.clicked.connect(lambda: self.clear_filters())
        self.filtered.hide()
        row.addWidget(self.filtered)
        self.totals = W.QLabel()
        self.totals.setMinimumWidth(60)
        row.addWidget(self.totals, 3)
        layout.addLayout(row)

        self.model = Model(self)
        t = self.table = Table(selectionBehavior=W.QAbstractItemView.SelectRows,
                               editTriggers=W.QAbstractItemView.NoEditTriggers)
        t.setModel(self.model)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(22)
        t.setWordWrap(False)
        t.setShowGrid(False)
        t.setTextElideMode(QtCore.Qt.ElideRight)
        t.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        t.setHorizontalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        hh = t.horizontalHeader()
        hh.setStretchLastSection(True)
        hh.setSectionResizeMode(W.QHeaderView.Interactive)     # the user can widen a column
        hh.setSectionsMovable(True)
        hh.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        hh.setToolTip("Click to sort. Drag to move a column. Right-click to filter, group, add or remove columns")
        hh.setSortIndicator(-1, QtCore.Qt.AscendingOrder)
        t.setSortingEnabled(True)
        hh.sectionMoved.connect(self._section_moved)
        hh.sectionResized.connect(self._section_resized)
        layout.addWidget(t)

        self.footer = W.QTableWidget(1, 0, editTriggers=W.QAbstractItemView.NoEditTriggers)
        f = self.footer
        f.horizontalHeader().hide()
        f.verticalHeader().hide()
        f.verticalHeader().setDefaultSectionSize(22)
        f.setShowGrid(False)
        f.setSelectionMode(W.QAbstractItemView.NoSelection)
        f.setFocusPolicy(QtCore.Qt.NoFocus)
        f.setHorizontalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        f.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        f.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        f.setFixedHeight(24)
        f.horizontalHeader().setStretchLastSection(True)
        f.hide()
        t.horizontalScrollBar().valueChanged.connect(f.horizontalScrollBar().setValue)
        layout.addWidget(f)

    # ---------- preferences ----------
    def _load(self, key) -> dict:
        try:
            v = json.loads(self.win.prefs.get(key, "") or "{}")
            return v if isinstance(v, dict) else {}
        except (TypeError, ValueError):
            return {}

    def _save_layout(self):
        self.win.prefs.set("markup_columns", json.dumps(self._layout))

    # ---------- columns ----------
    def ordered_columns(self) -> list:
        order = self._layout.get("order", [])
        at = {cid: i for i, cid in enumerate(order)}
        natural = {c[0]: i for i, c in enumerate(self.all_cols)}

        def key(c):
            if c[0] in at:
                return at[c[0]], 0
            # a column not placed yet follows the nearest earlier column that is
            before = [at[x[0]] for x in self.all_cols[:natural[c[0]]] if x[0] in at]
            return (before[-1] if before else -1), 1 + natural[c[0]]
        return sorted(self.all_cols, key=key)

    def is_shown(self, cid) -> bool:
        if cid in self._layout.get("hidden", []):
            return False
        return cid not in R.HIDDEN_BY_DEFAULT or cid in self._layout.get("shown", [])

    def visible_columns(self) -> list:
        return [c for c in self.ordered_columns() if self.is_shown(c[0])]

    def show_column(self, cid, on=True):
        hidden, shown = set(self._layout.get("hidden", [])), set(self._layout.get("shown", []))
        if not on and len(self.visible_columns()) <= 1:
            return
        (hidden.discard if on else hidden.add)(cid)
        (shown.add if on else shown.discard)(cid)
        self._layout.update(hidden=sorted(hidden), shown=sorted(shown))
        self._save_layout()
        self.apply()

    def move_column(self, cid, to):
        """Put a column at position `to` among the shown ones."""
        visible = [c[0] for c in self.visible_columns()]
        visible.remove(cid)
        visible.insert(max(0, min(to, len(visible))), cid)
        rest = iter(visible)
        self._layout["order"] = [next(rest) if self.is_shown(c[0]) else c[0] for c in self.ordered_columns()]
        self._save_layout()
        self.apply()

    def _section_moved(self, logical, _old, new):
        if self.busy:
            return
        cid = self.model.cols[logical][0]
        hh = self.table.horizontalHeader()
        self.busy = True
        hh.moveSection(new, logical)        # the order lives in the model, not in the header
        self.busy = False
        QtCore.QTimer.singleShot(0, lambda: self.move_column(cid, new))

    def _section_resized(self, logical, _old, size):
        if not self.busy and 0 <= logical < len(self.model.cols):
            if logical != len(self.model.cols) - 1:          # the last one only stretches
                self._layout.setdefault("widths", {})[self.model.cols[logical][0]] = size
                self._save_layout()
            if logical < self.footer.columnCount():
                self.footer.setColumnWidth(logical, size)

    # ---------- reading and showing ----------
    def rows_of(self, doc, *, fresh=False):
        state = doc, doc.generation, doc.revision
        if fresh or self._cache is None or self._cache[0] != state:
            self._cache = state, R.build(doc)
        return self._cache[1]

    def refresh(self):
        """Read the document again."""
        doc = self.win.doc
        if doc is None:
            self.rows, self.all_cols, self.status_colours = [], R.columns(None), {}
            self._cache = None
        else:
            self.rows, spaces = self.rows_of(doc, fresh=True)
            self.all_cols = R.columns(doc, spaces, self.rows)
            self.status_colours = dict(meta.statuses(doc))
        self._fill_status(doc)
        self.apply()

    def _fill_status(self, doc):
        names = ["(none)"] + [n for n, _ in (meta.statuses(doc) if doc else meta.DEFAULT_STATUSES)]
        names += sorted({r.text("status") for r in self.rows if r.text("status")} - set(names))
        if names != [self.status.itemText(i) for i in range(1, self.status.count())]:
            current = self.status.currentText()
            self.status.blockSignals(True)
            self.status.clear()
            self.status.addItems(["Any status"] + names)
            self.status.setCurrentIndex(max(0, self.status.findText(current)))
            self.status.blockSignals(False)

    def spec(self) -> dict:
        """The filter in force, in the form markup_rows.matches takes."""
        status = None
        if self.status.currentIndex() > 0:
            status = "" if self.status.currentText() == "(none)" else self.status.currentText()
        return {"filters": json.loads(json.dumps(self.filters)), "q": self.filter.text(), "status": status}

    def is_filtered(self) -> bool:
        ids = {c[0] for c in self.all_cols}
        return bool(self.filter.text() or self.status.currentIndex() > 0 or set(self.filters) & ids)

    def filtered_rows(self) -> list:
        spec = self.spec()
        ids = {c[0] for c in self.all_cols}
        filters = {k: v for k, v in spec["filters"].items() if k in ids}     # a column this document does not have
        return [r for r in self.rows if R.matches(r, filters, spec["q"], spec["status"])]

    def apply(self):
        """Filter, sort and group what was read, and show it."""
        t = self.table
        keys = self.win.list_keys() or [(m.page_no, m.xref) for m in (self.win.cv.selection if self.win.cv else ())]
        scroll = t.verticalScrollBar().value(), t.horizontalScrollBar().value()
        current = t.current_key()
        cols = self.visible_columns()
        kinds = {c[0]: c[2] for c in self.all_cols}
        rows = self.filtered_rows()
        if self.sort_by and self.sort_by[0] in kinds:
            rows = R.sort_rows(rows, self.sort_by[0], kinds[self.sort_by[0]], self.sort_by[1])
        self.shown = rows
        doc = self.win.doc
        lines = rows
        if self.group_by in kinds and doc:
            title = next(c[1] for c in self.all_cols if c[0] == self.group_by)
            lines = []
            for value, members in R.group_rows(rows, self.group_by, kinds[self.group_by]):
                sums = R.totals(doc, members, [c for c in self.all_cols if c[0] != self.group_by])
                names = {c[0]: c[1] for c in self.all_cols}
                text = "".join(f"   {names[k]}: {v}" for k, v in sums.items())
                lines.append((f"{title}: {value or '(empty)'} ({len(members)}){text}",))
                lines += members
        self.busy = True
        try:
            t.clearSpans()
            self.model.show_lines(cols, lines)
            widths = self._layout.get("widths", {})
            for i, (cid, _t, _k) in enumerate(cols):
                t.setColumnWidth(i, widths.get(cid, WIDTHS.get(cid, 110)))
            if lines is not rows and len(cols) > 1:
                for r, line in enumerate(lines):
                    if isinstance(line, tuple):
                        t.setSpan(r, 0, 1, len(cols))
            if self.sort_by is None:
                t.horizontalHeader().setSortIndicator(-1, QtCore.Qt.AscendingOrder)
        finally:
            self.busy = False
        t.select_keys(keys)
        if current is not None:
            for r, line in enumerate(lines):
                if not isinstance(line, tuple) and line.key == current:
                    t.selectionModel().setCurrentIndex(self.model.index(r, 0), QtCore.QItemSelectionModel.NoUpdate)
                    break
        t.verticalScrollBar().setValue(scroll[0])
        t.horizontalScrollBar().setValue(scroll[1])
        self._show_totals(doc, cols, rows)
        self.filtered.setVisible(self.is_filtered())
        if self.is_filtered():
            self.filtered.setText(f"Filtered: {len(rows)} of {len(self.rows)} · Clear")
        self._follow_hidden()

    def _show_totals(self, doc, cols, rows):
        if doc:
            sums = R.measure_totals(rows)
            lines = [f"{k.title()}: {doc.fmt(k, v, u)}" for (k, u), v in sorted(sums.items())]
            text = "Totals — " + ("; ".join(lines) if lines else "no measurements yet")
        else:
            text = ""
        self.totals.setText(text)
        self.totals.setToolTip(text)
        totals = R.totals(doc, rows, cols) if doc else {}
        f = self.footer
        f.setVisible(bool(totals))
        f.setColumnCount(len(cols))
        for i, (cid, _title, _kind) in enumerate(cols):
            value = totals.get(cid, "")
            it = W.QTableWidgetItem(value or ("Σ" if i == 0 else ""))
            it.setToolTip(value and f"Total of the listed rows: {value}")
            if value:
                it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            font = it.font()
            font.setBold(True)
            it.setFont(font)
            f.setItem(0, i, it)
            f.setColumnWidth(i, self.table.columnWidth(i))
        # the list's vertical scroll bar takes width the totals row does not have
        bar = self.table.verticalScrollBar()
        f.setViewportMargins(0, 0, bar.sizeHint().width() if bar.maximum() > 0 else 0, 0)
        f.horizontalScrollBar().setValue(self.table.horizontalScrollBar().value())

    # ---------- filters ----------
    def set_filter(self, cid, spec: dict):
        if spec:
            self.filters[cid] = spec
        else:
            self.filters.pop(cid, None)
        self.apply()

    def clear_filters(self):
        self.filters.clear()
        for w in (self.filter, self.status):
            w.blockSignals(True)
        self.filter.clear()
        self.status.setCurrentIndex(0)
        for w in (self.filter, self.status):
            w.blockSignals(False)
        self.apply()

    def filter_dialog(self, cid):
        col = next(c for c in self.all_cols if c[0] == cid)
        values = sorted({r.text(cid) for r in self.rows}, key=str.casefold)
        if col[2] == "number":
            values = [r.text(cid) for r in R.sort_rows(list({r.text(cid): r for r in self.rows}.values()), cid, "number")]
        dlg = FilterDialog(self.win, col[1], col[2], values, self.filters.get(cid, {}))
        while dlg.exec_() == W.QDialog.Accepted:
            try:
                self.set_filter(cid, dlg.result_filter())
                break
            except ValueError as e:
                self.win.statusBar().showMessage(str(e))
        dlg.deleteLater()

    def saved_sets(self) -> dict:
        return self._load("filter_sets")

    def save_set(self, name):
        sets = self.saved_sets()
        sets[name] = self.spec()
        self.win.prefs.set("filter_sets", json.dumps(sets))

    def delete_set(self, name):
        sets = self.saved_sets()
        sets.pop(name, None)
        self.win.prefs.set("filter_sets", json.dumps(sets))

    def use_set(self, name):
        spec = self.saved_sets()[name]
        for w in (self.filter, self.status):
            w.blockSignals(True)
        self.filters = dict(spec.get("filters", {}))
        self.filter.setText(spec.get("q", ""))
        status = spec.get("status")
        self.status.setCurrentIndex(0 if status is None else max(0, self.status.findText(status or "(none)")))
        for w in (self.filter, self.status):
            w.blockSignals(False)
        self.apply()

    def _ask_set_name(self):
        name, ok = W.QInputDialog.getText(self.win, "Save filter set", "Name:")
        if ok and name.strip():
            self.save_set(name.strip())

    # ---------- hiding markups on the drawing ----------
    def hide_mode(self) -> str:
        doc = self.win.doc
        if not doc or not doc.hidden:
            return "show"
        return "all" if doc.hidden.visible is None else "filter"

    def set_hide(self, mode):
        """"show", "all", or "filter" (hide what does not match the filter). Never saved, never printed."""
        doc = self.win.doc
        if not doc:
            return
        if mode == "show":
            doc.hidden = None
        elif mode == "all":
            doc.hidden = meta.HideView(doc)
        else:
            doc.hidden = self._filter_view(doc)
        self._redraw(doc)
        self.win.statusBar().showMessage(
            "All markups are shown." if mode == "show" else
            "Markups are hidden on screen only. Saving and printing keep every markup.")

    def _filter_view(self, doc):
        spec, ids = self.spec(), {c[0] for c in self.all_cols}
        filters = {k: v for k, v in spec["filters"].items() if k in ids}

        def visible(d):
            return {r.key for r in self.rows_of(d)[0] if R.matches(r, filters, spec["q"], spec["status"])}
        view = meta.HideView(doc, visible)
        view.spec = spec
        return view

    def _follow_hidden(self):
        """Hide-by-filter follows the filter as it changes."""
        doc = self.win.doc
        if doc and self.hide_mode() == "filter" and doc.hidden.spec != self.spec():
            doc.hidden = self._filter_view(doc)
            self._redraw(doc)

    def _redraw(self, doc):
        drawn = False               # the views after the first share what it renders
        for cv in self.win.canvases():
            if cv.doc is doc:
                if doc.hidden:          # nothing that cannot be seen stays selected
                    unseen = {}
                    kept = [m for m in cv.selection
                            if m.xref not in unseen.setdefault(m.page_no, doc.hidden.xrefs(m.page_no))]
                    if len(kept) != len(cv.selection):
                        cv._set_selection(kept)
                cv.invalidate(shared=drawn)
                drawn = True
        self.win._show_hidden_state()

    # ---------- menus ----------
    def fill_filter_menu(self, menu):
        sub = menu.addMenu("Filter by column")
        for cid, title, _kind in self.ordered_columns():
            a = sub.addAction(title + "…")
            a.setCheckable(True)
            a.setChecked(cid in self.filters)
            a.triggered.connect(lambda _=False, c=cid: self.filter_dialog(c))
        menu.addAction("Clear all filters", self.clear_filters).setEnabled(self.is_filtered())
        menu.addSeparator()
        menu.addAction("Save filter set…", self._ask_set_name).setEnabled(self.is_filtered())
        sets = self.saved_sets()
        for name in sorted(sets):
            menu.addAction(name, lambda n=name: self.use_set(n))
        if sets:
            remove = menu.addMenu("Delete filter set")
            for name in sorted(sets):
                remove.addAction(name, lambda n=name: self.delete_set(n))

    def fill_view_menu(self, menu):
        cols = menu.addMenu("Columns")
        for cid, title, _kind in self.ordered_columns():
            a = cols.addAction(title)
            a.setCheckable(True)
            a.setChecked(self.is_shown(cid))
            a.triggered.connect(lambda on, c=cid: self.show_column(c, on))
        group = menu.addMenu("Group by")
        for cid, title in [(None, "Nothing")] + [c[:2] for c in self.ordered_columns()]:
            a = group.addAction(title)
            a.setCheckable(True)
            a.setChecked(self.group_by == cid)
            a.triggered.connect(lambda _=False, c=cid: self.group(c))
        menu.addAction("Document order (no sorting)", lambda: self.sort(None)).setEnabled(bool(self.sort_by))
        menu.addSeparator()
        mode = self.hide_mode()
        for key, text in (("show", "Show all markups"), ("all", "Hide all markups"),
                          ("filter", "Hide markups not matching the filter")):
            a = menu.addAction(text)
            a.setCheckable(True)
            a.setChecked(mode == key)
            a.setEnabled(bool(self.win.doc))
            a.triggered.connect(lambda _=False, k=key: self.set_hide(k))

    def fill_more_menu(self, menu):
        for text, name in self.win.markup_commands():
            if text is None:
                menu.addSeparator()
            else:
                menu.addAction(text, name)

    def header_menu(self, menu, column):
        if not 0 <= column < len(self.model.cols):
            return
        cid, title, _kind = self.model.cols[column]
        menu.addAction(f"Filter by {title}…", lambda: self.filter_dialog(cid))
        if cid in self.filters:
            menu.addAction("Clear this filter", lambda: self.set_filter(cid, {}))
        menu.addAction(f"Group by {title}", lambda: self.group(cid))
        if self.group_by:
            menu.addAction("Stop grouping", lambda: self.group(None))
        menu.addAction(f"Hide column {title}", lambda: self.show_column(cid, False))
        if column:
            menu.addAction("Move column left", lambda: self.move_column(cid, column - 1))
        if column < len(self.model.cols) - 1:
            menu.addAction("Move column right", lambda: self.move_column(cid, column + 1))
        menu.addSeparator()

    def group(self, cid):
        self.group_by = cid
        self.apply()

    def sort(self, cid, descending=False):
        self.sort_by = None if cid is None else (cid, descending)
        self.apply()

    # ---------- ticking ----------
    def toggle(self, key, cid, on):
        """A click on a checkmark: the clicked markup, or all selected ones when it is among them."""
        keys = self.table.selected_keys()
        keys = keys if key in keys else [key]
        self.win.set_checks(keys, cid, on)
