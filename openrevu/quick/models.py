"""One list model for everything QML repeats over: rows are dicts with a unique 'key'."""
from __future__ import annotations

from PySide6.QtCore import Property, QAbstractListModel, QByteArray, QModelIndex, Qt, Signal


class Rows(QAbstractListModel):
    countChanged = Signal()

    def __init__(self, roles, parent=None):
        super().__init__(parent)
        self._roles = list(roles)
        self.rows: list = []

    def roleNames(self):
        return {Qt.UserRole + 1 + i: QByteArray(name.encode()) for i, name in enumerate(self._roles)}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        i = role - Qt.UserRole - 1
        if not index.isValid() or not 0 <= i < len(self._roles):
            return None
        return self.rows[index.row()].get(self._roles[i])

    @Property(int, notify=countChanged)
    def count(self):
        return len(self.rows)

    def reset(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()
        self.countChanged.emit()

    def sync(self, rows):
        """Make the model equal to `rows` while keeping the delegates of rows that stay."""
        wanted = {row["key"]: row for row in rows}
        changed = False
        for i in range(len(self.rows) - 1, -1, -1):
            if self.rows[i]["key"] not in wanted:
                self.beginRemoveRows(QModelIndex(), i, i)
                del self.rows[i]
                self.endRemoveRows()
                changed = True
        have = {}
        for i, row in enumerate(self.rows):
            have[row["key"]] = i
            new = wanted[row["key"]]
            if new != row:
                self.rows[i] = new
                self.dataChanged.emit(self.index(i), self.index(i))
        added = [row for row in rows if row["key"] not in have]
        if added:
            n = len(self.rows)
            self.beginInsertRows(QModelIndex(), n, n + len(added) - 1)
            self.rows.extend(added)
            self.endInsertRows()
            changed = True
        if changed:
            self.countChanged.emit()

    def update(self, key, **values):
        for i, row in enumerate(self.rows):
            if row["key"] == key:
                if any(row.get(k) != v for k, v in values.items()):
                    self.rows[i] = {**row, **values}
                    self.dataChanged.emit(self.index(i), self.index(i))
                return
