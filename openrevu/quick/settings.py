"""What the Qt Quick interface remembers between sessions. Its keys start with "quick/": the classic
application uses the same organisation and application name."""
from __future__ import annotations

import json
import os

from PySide6.QtCore import QSettings


class Settings:
    def __init__(self):
        kept = not os.environ.get("OPENREVU_NO_SETTINGS")
        self._store = QSettings("OpenRevu", "OpenRevu") if kept else None
        self._memory: dict = {}

    def get(self, key, fallback=None):
        text = self._memory.get(key) if self._store is None else self._store.value("quick/" + key)
        try:
            return fallback if text is None else json.loads(text)
        except (TypeError, ValueError):
            return fallback

    def set(self, key, value):
        if self._store is None:
            self._memory[key] = json.dumps(value)
        else:
            self._store.setValue("quick/" + key, json.dumps(value))
