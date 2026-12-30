"""What is done to whole pages from the window: which pages are picked in the sidebar, and what happens to them."""
from __future__ import annotations

from PySide6.QtCore import Property, QObject, Qt, Signal, Slot


class PageTools(QObject):
    selectionChanged = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self._focused = False           # the sidebar's page list has the keys
        self._anchor = 0                # where a Shift-click starts from
        backend.view.pageChanged.connect(self._scrolled)

    # --- which pages ---
    def _picked(self) -> set:
        """The pages picked in the sidebar of the shown tab; empty stands for the page being looked at."""
        return self.b._current.pages if self.b._current else set()

    def pages(self) -> list:
        """The pages an action is about."""
        if not self.b.document:
            return []
        return sorted(self._picked()) or [self.b.view.currentPage]

    def pick(self, pages):
        if self.b._current and set(pages) != self._picked():
            self.b._current.pages = set(pages)
            self.selectionChanged.emit()

    selected = Property("QVariantList", lambda self: sorted(self._picked()), notify=selectionChanged)

    def _set_focused(self, value):
        self._focused = value

    focused = Property(bool, lambda self: self._focused, _set_focused)

    @Slot()
    def clear(self):
        self.pick(())

    @Slot(int, int)
    def click(self, page, modifiers):
        current = self.b.view.currentPage
        if modifiers & Qt.ShiftModifier.value:
            first = self._anchor if self._picked() else current
            span = range(min(first, page), max(first, page) + 1)
            more = self._picked() if modifiers & Qt.ControlModifier.value else set()
            self._anchor = first
            self.pick(more | set(span))
        elif modifiers & Qt.ControlModifier.value:              # Cmd on the Mac
            self._anchor = page
            self.pick(set(self.pages()) ^ {page})
        else:
            self._anchor = page
            self.pick(())                                       # the page gone to is the page acted on
            self.b.view.go_to(page)

    @Slot(int)
    def rightClick(self, page):
        if page not in self.pages():
            self._anchor = page
            self.pick({page})

    @Slot()
    def selectAll(self):
        self.pick(range(len(self.b.view.pages)))

    def _scrolled(self):
        """A single picked page is let go of when the reader moves on: what is acted on must be in view."""
        picked = self._picked()
        if len(picked) == 1 and self.b.view.currentPage not in picked:
            self.pick(())

    # --- staying on the same pages while pages come and go ---
    def snapshot(self):
        return [state[3][0] for state in self.b.view.state], set(self._picked())

    def follow(self, before):
        """After a step that changed the pages: pick the same pages again, wherever they are now."""
        old, picked = before
        if not picked:
            return
        new = [state[3][0] for state in self.b.view.state]
        if set(new) <= set(old) or set(new) >= set(old):        # the pages kept their numbers in the file
            gone = {old[i] for i in picked if i < len(old)}
            kept = {i for i, xref in enumerate(new) if xref in gone}
        else:                                                   # saving renumbered them: keep the places
            kept = {i for i in picked if i < len(new)}
        self.b._current.pages = kept
        self.selectionChanged.emit()
