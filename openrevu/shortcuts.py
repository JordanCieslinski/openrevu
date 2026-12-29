"""The keyboard shortcuts of every command: what they are, what the person changed, and files of them."""
from __future__ import annotations

import json

from PyQt5 import QtCore, QtGui, QtWidgets as W

MAX_BYTES = 256_000
PREF = "shortcuts"
DYNAMIC = ("Workspace",)        # menus that are filled when they open
# keys the drawing handles itself, so no command can have them
FIXED = {"Esc": "Stop the tool", "Return": "Finish a shape", "Enter": "Finish a shape", "Backspace": "Delete",
         "Tab": "Next field", "Left": "Nudge", "Right": "Nudge", "Up": "Nudge", "Down": "Nudge",
         "Shift+Left": "Nudge", "Shift+Right": "Nudge", "Shift+Up": "Nudge", "Shift+Down": "Nudge",
         "F8": "Snap to drawing", "Ctrl+A": "Select all", "Ctrl+G": "Group", "Ctrl+Shift+G": "Ungroup",
         **{str(n): "Tool Chest tool" for n in range(1, 10)}}


def plain_name(text: str) -> str:
    return text.split("\t")[0].replace("&&", "\0").replace("&", "").replace("\0", "&").strip()


def portable(sequence) -> str:
    """The first key of a sequence as stored text, "" when there is none or it is not a key."""
    seq = QtGui.QKeySequence(sequence) if not isinstance(sequence, str) else \
        QtGui.QKeySequence.fromString(sequence, QtGui.QKeySequence.PortableText)
    if not seq.count():
        return ""
    code = seq[0]
    key = code & ~int(QtCore.Qt.KeyboardModifierMask)
    if key in (0, QtCore.Qt.Key_unknown, QtCore.Qt.Key_Shift, QtCore.Qt.Key_Control, QtCore.Qt.Key_Alt,
               QtCore.Qt.Key_Meta):
        return ""
    return QtGui.QKeySequence(code).toString(QtGui.QKeySequence.PortableText)


def key_name(text: str, mac: bool) -> str:
    """A stored key as the keys are called on a Mac or on Windows and Linux."""
    words = {"Ctrl": "Command", "Alt": "Option", "Meta": "Control"} if mac else {"Meta": "Win"}
    if not text:
        return ""
    tail = ""
    if text.endswith("++") or text == "+":
        text, tail = text[:-2], "+"
    parts = [words.get(p, p) for p in text.split("+") if p]
    return "+".join(parts + ([tail] if tail else []))


class Command:
    def __init__(self, ident, group, name, action):
        self.id, self.group, self.name, self.action = ident, group, name, action
        self.defaults = [t for t in map(portable, action.shortcuts()) if t]
        self.tip = action.toolTip()


class Shortcuts:
    def __init__(self, window):
        self.window = window
        self.commands: dict[str, Command] = {}
        for action in window.menuBar().actions():
            if action.menu():
                self._walk(action.menu(), [plain_name(action.text())])
        for name, action in window.tool_actions.items():
            self._add(f"Tools/{name}", "Tools", action.text(), action)
        self.apply(self.saved())

    def _walk(self, menu, path):
        for action in menu.actions():
            name = plain_name(action.text())
            if action.isSeparator() or not name:
                continue
            if action.menu():
                if name not in DYNAMIC:
                    self._walk(action.menu(), path + [name])
            else:
                self._add("/".join(path + [name]), path[0], " > ".join(path[1:] + [name]), action)

    def _add(self, ident, group, name, action):
        if ident not in self.commands and all(c.action is not action for c in self.commands.values()):
            self.commands[ident] = Command(ident, group, name, action)

    # ---- what is in force ----
    def defaults(self) -> dict:
        return {i: list(c.defaults) for i, c in self.commands.items()}

    def merged(self, changes: dict) -> dict:
        """{id: [keys]} with the person's changes over the defaults."""
        keys = self.defaults()
        for ident, value in changes.items():
            if ident in keys and isinstance(value, str):
                key = portable(value) if value else ""
                if value == "" or key:
                    keys[ident] = [key] if key else []
        return keys

    def changes(self, keys: dict) -> dict:
        return {i: (keys[i][0] if keys[i] else "") for i, c in self.commands.items() if keys[i] != c.defaults}

    def saved(self) -> dict:
        try:
            value = json.loads(self.window.prefs.get(PREF, "") or "{}")
        except (ValueError, TypeError, RecursionError):
            return {}
        return value if isinstance(value, dict) else {}

    def conflicts(self, keys: dict) -> dict:
        """{key: [ids]} of keys with two commands, or with a command and a key of the drawing."""
        used: dict = {}
        for ident, values in keys.items():
            for key in values:
                used.setdefault(key, []).append(ident)
        return {k: v for k, v in used.items() if len(v) > 1 or k in FIXED}

    def apply(self, changes: dict):
        """Put the changed keys on the commands. A key in conflict is dropped from the changed command."""
        keys = self.merged(changes)
        for key, owners in self.conflicts(keys).items():
            moved = [i for i in owners if key not in self.commands[i].defaults]
            for ident in moved if moved and (key in FIXED or len(owners) > len(moved)) else owners[1:]:
                keys[ident] = [k for k in keys[ident] if k != key]
        for ident, command in self.commands.items():
            command.action.setShortcuts([QtGui.QKeySequence(k) for k in keys[ident]])
        for name, action in self.window.tool_actions.items():
            command = self.commands.get(f"Tools/{name}")
            if command:
                first = command.tip.split("\n")
                label = first[0].rsplit(" (", 1)[0] if command.defaults else first[0]
                key = keys[command.id]
                native = QtGui.QKeySequence(key[0]).toString(QtGui.QKeySequence.NativeText) if key else ""
                action.setToolTip("\n".join([label + (f" ({native})" if native else ""), *first[1:]]))

    def current(self) -> dict:
        return self.merged(self.saved())

    def store(self, keys: dict):
        """Keep and apply. ValueError while two commands share a key."""
        if self.conflicts(keys):
            raise ValueError("two commands have the same key")
        self.window.prefs.set(PREF, json.dumps(self.changes(keys)))
        self.apply(self.saved())

    # ---- files ----
    def export(self, path, keys=None):
        keys = self.current() if keys is None else keys
        data = {"openrevu_shortcuts": 1, "keys": {i: (v[0] if v else "") for i, v in keys.items()}}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)

    def read(self, path) -> tuple[dict, int]:
        """(changes from a file, entries that were left out). The file is from someone else."""
        with open(path, "rb") as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("that is too large for a shortcuts file")
        try:
            raw = json.loads(data.decode("utf-8"))
            if not isinstance(raw, dict) or raw.get("openrevu_shortcuts") != 1 or not isinstance(raw.get("keys"), dict):
                raise ValueError
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise ValueError("that is not an OpenRevu shortcuts file") from None
        return checked(raw["keys"], self.commands)


def checked(keys: dict, known) -> tuple[dict, int]:
    """The usable entries of {id: key text}, and how many were left out."""
    good, left = {}, 0
    for ident, value in keys.items():
        if ident in known and isinstance(value, str) and len(value) <= 40 and (not value or portable(value)):
            good[ident] = portable(value) if value else ""
        else:
            left += 1
    return good, left


def install(window) -> Shortcuts:
    return Shortcuts(window)
