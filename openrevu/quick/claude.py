"""Claude and ChatGPT in the Qt Quick interface: the switch (File and More menus) and what mcp_tools needs from this window.

The operations are mcp_tools.Tools and the listener is mcp_bridge.McpBridge, both shared with the classic
application. Off until the person turns it on; the choice is remembered."""
from __future__ import annotations

import os

from PySide6.QtCore import Property, QObject, Qt, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickWindow
from PySide6.QtWidgets import QApplication

from openrevu import mcp_server, recovery
from openrevu.mcp_tools import Refused

from . import editor, stamp_art


def _on_screen() -> str:
    """What is open in the window: a dialog, a list or menu, a field being typed in, or "". Every popup and file
    dialog is found, so new ones need nothing here."""
    menu = typing = False
    for window in QGuiApplication.topLevelWindows():
        if not isinstance(window, QQuickWindow) or not window.isVisible():
            continue
        if any(o.inherits("QQuickAbstractDialog") and o.property("visible") for o in window.findChildren(QObject)):
            return "a dialog is open"
        for layer in window.contentItem().childItems():
            if not layer.inherits("QQuickOverlay"):
                continue
            for item in layer.childItems():
                popup = item.parent()                          # the Popup that this item shows
                if (not item.isVisible() or popup is None or not popup.inherits("QQuickPopup")
                        or popup.inherits("QQuickToolTip")):
                    continue
                if popup.property("modal"):
                    return "a dialog is open"
                menu = True
        menu = menu or bool(window.property("searchShown"))
        field = window.activeFocusItem()
        if field is not None and (field.inherits("QQuickTextInput") or field.inherits("QQuickTextEdit")):
            # a value in the inspector that is only focused is not being typed
            typing = not field.property("readOnly") and field.property("text") != (field.property("value") or "")
    return "a menu is open" if menu else "the user is typing" if typing else ""


class _View:
    """One open tab, as mcp_tools sees a view of a document."""

    def __init__(self, backend, tab):
        self.backend, self.tab, self.doc = backend, tab, tab.document
        if not getattr(self.doc, "recovery_id", None):
            self.doc.recovery_id = recovery.new_id()          # Claude's name for the document

    def current_page(self):
        # a page remembered for a tab behind may be gone by now
        return min(self.backend.view.page_of(self.tab.id), self.doc.page_count - 1)

    def goto_page(self, pno):
        self.backend.view.go_to(pno)

    def catch_up(self):
        pass                                                  # a tab is brought up to date when it is shown


class QuickHost:
    """See mcp_tools.ClassicHost."""

    def __init__(self, backend):
        self.backend = backend

    def busy(self, write: bool) -> str:
        b = self.backend
        if QApplication.activeModalWidget() is not None or QGuiApplication.modalWindow() is not None:
            return "a dialog is open"
        if QGuiApplication.mouseButtons() != Qt.NoButton:
            return "a mouse button is held down"
        if b._blocked():
            return "a question is open"
        shown = _on_screen()
        if shown == "a dialog is open":
            return shown
        if b._drag:
            return "the user is dragging"
        if write:
            if b._text.get("active"):
                return "the user is typing the text of a markup"
            if b.form_fields.typing:
                return "the user is filling in a form field"
            if b._draft:
                return "the user is drawing a markup"
            return shown
        return ""

    def dress(self, markup, tool):
        editor._dress(markup, self.backend._defaults(tool))       # as when the person draws one

    def stamps(self):
        return stamp_art, self.backend.stamps.folder

    def page_ops(self):
        from . import page_ops
        return page_ops

    def pages_moved(self, view):
        b = self.backend
        if view.tab is b._current:
            b._selection, b._clicks, b._calibration = [], [], None
            b._update_selection()
        else:
            view.tab.selection, view.tab.text = [], None          # picked pages are followed when it is shown

    def print_sheet(self, view, pages):
        b = self.backend
        self.show(view)
        tools = b.page_tools
        if pages:
            b.view.go_to(pages[0])                  # a single picked page is let go of when it is out of view
            tools.pick(pages)
            tools.printPicked()
        else:
            tools.run("print")
        if not tools.waiting:
            raise Refused("OpenRevu could not open the print sheet now")

    def active(self):
        b = self.backend
        return _View(b, b._current) if b._current else None

    def documents(self):
        return [_View(self.backend, tab) for tab in self.backend._tabs]

    def name(self, doc) -> str:
        if doc.path:
            return os.path.basename(doc.path)
        return next((tab.name for tab in self.backend._tabs if tab.document is doc), "Untitled")

    def show(self, view):
        self.backend._activate(view.tab)

    def load(self, path):
        document = editor.Drawing(path)
        if document.page_count == 0:
            raise ValueError("the file has no pages")
        return document

    def attach(self, document, path):
        b = self.backend
        tab = b._add_tab(path, document)
        b._activate(tab)
        b.stateChanged.emit()
        return _View(b, tab)

    def refresh(self, view, reload=False):
        """Show a change. A tab that is not in front catches up when it is shown (Backend._activate)."""
        b = self.backend
        if view.tab is b._current:
            b.view.clear_floating()
            b._renew_pages()
            b._after_edit(None)
        else:
            b.stateChanged.emit()                             # its name may now say it has changes

    def undone(self, view):
        pass


class Claude(QObject):
    """backend.claude: whether the connection is on, and the switch."""
    changed = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.backend = backend
        self.bridge = None                                    # made when first wanted: it loads the engine tools
        self._client = ""                                     # who asked last: "Claude", "ChatGPT" or "AI"

    on = Property(bool, lambda self: bool(self.bridge and self.bridge.running), notify=changed)
    used = Property(bool, lambda self: bool(self._client), notify=changed)        # it has asked for something
    client = Property(str, lambda self: self._client, notify=changed)
    command = Property(str, lambda self: mcp_server.add_command(), constant=True)              # for Terminal
    chatgptCommand = Property(str, lambda self: mcp_server.command_line(), constant=True)      # for its settings

    def _start(self) -> bool:
        if self.bridge is None:
            from openrevu.mcp_bridge import McpBridge
            self.bridge = McpBridge(self.backend, QuickHost(self.backend))
            self.bridge.state_changed.connect(self._state)
            self.bridge.served.connect(self._served)
        if self.bridge.start():
            return True
        self.backend.message.emit(self.bridge.error)
        return False

    def _state(self, on):
        self._client = ""
        self.changed.emit()

    def _served(self, who):
        if who != self._client:
            self._client = who
            self.changed.emit()

    @Slot()
    def toggle(self):
        if self.on:
            self.bridge.stop()
            self.backend.settings.set("claude", False)
        elif self._start():
            self.backend.settings.set("claude", True)
            self.backend.uiRequest.emit("claudeOn")           # how to tell the AI about this app

    @Slot()
    def restore(self):
        """At start: on again if it was left on."""
        if self.backend.settings.get("claude") is True:
            self._start()

    @Slot(str)
    def copy(self, text):
        QGuiApplication.clipboard().setText(text)

    def shutdown(self):
        """The app is closing. The choice stays."""
        if self.bridge:
            self.bridge.stop()
