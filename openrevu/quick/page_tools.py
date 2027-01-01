"""What is done to whole pages from the window: which pages are picked in the sidebar, and what happens to them."""
from __future__ import annotations

import os

from PySide6.QtCore import Property, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtPrintSupport import QAbstractPrintDialog, QPrintDialog, QPrinter

from openrevu import page_clip, printing
from openrevu.filesafety import PasswordRequired

from . import clip, page_ops
from .print_job import PrintRun

COMMANDS = {"cutPages", "copyPages", "pastePages", "deletePages", "insertBlank", "insertPdf", "pageLabels",
            "stampPages", "flatten", "grayscale", "print"}
# what Copy, Delete and Select All mean while the page list has the keys
FOCUSED = {"cut": "cutPages", "copy": "copyPages", "paste": "pastePages", "delete": "deletePages", "selectAll": "selectAll"}


def _pages(count) -> str:
    return "1 page" if count == 1 else f"{count} pages"


class PageTools(QObject):
    selectionChanged = Signal()
    asked = Signal(str, "QVariantMap")      # a question for the person: which sheet, and what it shows
    filesWanted = Signal(int)               # the window asks which files to insert after this page
    finished = Signal(str)                  # the sheet that only waits can go
    printProgress = Signal(float, str)      # how much is done (0 to 1), and in words

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self._focused = False           # the sidebar's page list has the keys
        self._ask = None                # (which sheet, what it is about) while one is open
        self._printing = None           # the PrintRun under way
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
        tab, picked = self.b._current, self._picked()
        if tab is None:
            return
        if modifiers & Qt.ShiftModifier.value:          # from where the last click was, if that still holds
            first = current if not picked else tab.anchor if tab.anchor in picked else min(picked)
            span = range(min(first, page), max(first, page) + 1)
            more = picked if modifiers & Qt.ControlModifier.value else set()
            tab.anchor = first
            self.pick(more | set(span))
        elif modifiers & Qt.ControlModifier.value:              # Cmd on the Mac
            tab.anchor = page
            self.pick(set(self.pages()) ^ {page})
        else:
            tab.anchor = page
            self.pick(())                                       # the page gone to is the page acted on
            self.b.view.go_to(page)

    @Slot(int)
    def rightClick(self, page):
        if page not in self.pages():
            self.b._current.anchor = page
            self.pick({page})

    @Slot()
    def selectAll(self):
        self.pick(range(len(self.b.view.pages)))

    def _scrolled(self):
        """A single picked page is let go of when the reader moves on: what is acted on must be in view."""
        picked = self._picked()
        if len(picked) == 1 and self.b.view.currentPage not in picked:
            self.pick(())

    # --- commands ---
    def takes(self, command) -> bool:
        if command == "paste" and clip.latest == "markups":     # copied on the drawing, then this list was clicked
            return False
        return command in COMMANDS or (self._focused and command in FOCUSED)

    def run(self, command):
        command = FOCUSED.get(command, command)
        if command == "selectAll":
            self.selectAll()
        elif command == "copyPages":
            self.copy()
        elif command == "cutPages":
            self.cut()
        elif command == "pastePages":
            self.paste(-1)
        elif command == "deletePages":
            self.delete()
        elif command == "insertBlank":
            self.insertBlank(-1)
        elif command == "insertPdf":
            self.insertPdf(-1)
        elif command == "pageLabels":
            self.ask("labels", self.pages(), label=self.b.pageLabel(self.pages()[0]))
        elif command == "stampPages":
            pages = self.pages()
            width, height = self.b.view.pages[pages[0]][2:] if pages else (1, 1)
            self.ask("stamp", pages, wide=width, high=height)
        elif command in ("flatten", "grayscale", "print"):
            self.ask(command, self.pages())

    @property
    def waiting(self) -> bool:
        """A question is open: nothing else may change the document or show another one."""
        return self._ask is not None

    def ask(self, sheet, about=None, **shown):
        if not self.b.document or self.b._blocked():
            return
        self.b._finish_typing()
        self._ask = sheet, about
        self.asked.emit(sheet, {"pages": len(self.b.view.pages), "picked": len(self.pages()),
                                "page": self.b.view.currentPage, **shown})

    def _answer(self, sheet):
        """What the open question was about, or None if it is not this one. The question is then over."""
        if not self._ask or self._ask[0] != sheet:
            return None
        about, self._ask = self._ask[1], None
        return True if about is None else about

    @Slot(str)
    def cancel(self, sheet):
        if self._answer(sheet) is not None:
            self.b._drain()                             # files that arrived meanwhile

    @Slot()
    def copy(self):
        if not self.b.document or self.b._blocked():
            return
        self.b._finish_typing()
        try:
            count = page_ops.copy_pages(self.b.document, self.pages())
        except Exception as error:
            self.b.message.emit(f"Could not copy: {error}")
            return
        clip.latest = "pages"
        self.b.message.emit(f"Copied {_pages(count)}.")

    @Slot()
    def cut(self):
        if not self.b.document:
            return
        pages = self.pages()
        count = self.b.edit_pages(lambda document: page_ops.cut_pages(document, pages))
        if count:
            clip.latest = "pages"
            self._land(pages[0], ())
            self.b.message.emit(f"Cut {_pages(count)}.")

    @Slot(int)
    def paste(self, after):
        """Put the copied pages after page `after`; -1: after the last picked page."""
        if not self.b.document:
            return
        if page_clip.clipboard is None:
            self.b.message.emit("Copy or cut pages first.")
            return
        after = self.pages()[-1] if after < 0 else after
        new = self.b.edit_pages(lambda document: page_ops.paste_pages(document, after))
        if new:
            self._land(new[0], new)

    @Slot()
    def delete(self):
        if not self.b.document or self.b._blocked():
            return
        pages = self.pages()
        if len(pages) >= self.b.document.page_count:
            self.b.message.emit(page_ops.KEEP_ONE)
            return
        markups = page_ops.markup_count(self.b.document, pages)
        if markups:
            self.ask("delete", pages, markups=markups)
        else:
            self._delete(pages)

    @Slot()
    def confirmDelete(self):
        pages = self._answer("delete")
        if pages:
            self._delete(pages)
            self.b._drain()

    def _delete(self, pages):
        count = self.b.document.page_count
        self.b.edit_pages(lambda document: page_ops.delete_pages(document, pages))
        if self.b.document.page_count < count:
            self._land(pages[0], ())

    # --- blank pages ---
    @Slot(int)
    def insertBlank(self, after):
        """Ask what blank page to put after page `after` (-1: after the one being looked at)."""
        if not self.b.document:
            return
        after = self.b.view.currentPage if after < 0 else after
        self.ask("blank", after, after=after, landscape=self._wide(after))

    def _wide(self, page):
        width, height = self.b.view.pages[page][2:]
        return width > height

    @Slot(int, int, bool, str, str, result=str)
    def addBlank(self, after, size, landscape, width, height):
        """`size`: 0 is the size of the page the question was about, then page_ops.PAGE_SIZES, then a size typed in
        inches. Returns why it cannot be done, or ""."""
        if not self._ask or self._ask[0] != "blank":
            return ""
        page = self._ask[1]
        if size > len(page_ops.PAGE_SIZES):                 # typed: it says itself which way round it is
            try:
                wide, high = (float(v.strip().replace(",", ".")) * 72 for v in (width, height))
            except ValueError:
                return "Type the width and height in inches, for example 24 and 36."
        else:
            if size == 0:
                wide, high = self.b.view.pages[page][2:]
            else:
                _, wide, high = page_ops.PAGE_SIZES[size - 1]
            if (wide > high) != landscape:
                wide, high = high, wide
        if not (page_ops.SMALLEST <= wide <= page_ops.LARGEST and page_ops.SMALLEST <= high <= page_ops.LARGEST):
            return "A page can be from 0.05 to 200 inches on each side."
        if not 0 <= after <= len(self.b.view.pages):
            return f"Type a page from 0 to {len(self.b.view.pages)}."
        self._answer("blank")
        new = self.b.edit_pages(lambda document: page_ops.insert_blank(document, after - 1, wide, high))
        if new:
            self._land(new[0], new)
        self.b._drain()
        return ""

    # --- pages from other files ---
    @Slot(int)
    def insertPdf(self, after):
        """Choose files to insert after page `after` (-1: after the one being looked at)."""
        if self.b.document and not self.b._blocked():
            self.filesWanted.emit(self.b.view.currentPage if after < 0 else after)

    @Slot("QVariantList", int)
    def prepare(self, values, after):
        """Read the files (dropped or chosen), then ask where their pages go."""
        if hasattr(values, "toVariant"):
            values = values.toVariant()
        paths = []
        for value in values:
            if isinstance(value, QUrl):
                value = value.toLocalFile() if value.isLocalFile() else value.toString()
            elif str(value).startswith("file:"):
                value = QUrl(str(value)).toLocalFile()
            paths.append(os.path.abspath(str(value)))
        if not paths or not self.b.document or self.b._blocked():
            return
        self.b._finish_typing()
        self._read({"paths": paths, "sources": [], "names": [],
                    "after": self.b.view.currentPage if after < 0 else after})

    def _read(self, job, password=None):
        while job["paths"]:
            path = job["paths"][0]
            name = os.path.basename(path)
            try:
                source = page_ops.load_source(path, password)
            except PasswordRequired:
                self._ask = "sourcePassword", job
                self.asked.emit("sourcePassword", {"name": name, "wrong": password is not None})
                return
            except Exception as error:
                self.b.message.emit(f"Could not add {name}: {error}")
            else:
                job["sources"].append(source)
                job["names"].append(name)
            job["paths"].pop(0)
            password = None
        if not job["sources"]:
            self.b._drain()
            return
        names = job["names"]
        self.ask("insert", job, after=job["after"], count=sum(s.count for s in job["sources"]),
                 name=names[0] if len(names) == 1 else f"{len(names)} files")

    @Slot(str)
    def password(self, text):
        job = self._answer("sourcePassword")
        if job:
            self._read(job, text)

    @Slot()
    def skipFile(self):
        """No password for this one: go on with the others."""
        job = self._answer("sourcePassword")
        if job:
            job["paths"].pop(0)
            self._read(job)

    @Slot(int, result=str)
    def addSources(self, after):
        """Insert what was read after page number `after` (0: at the start). Returns why it cannot be done, or ""."""
        if not self._ask or self._ask[0] != "insert":
            return ""
        if not 0 <= after <= len(self.b.view.pages):
            return f"Type a page from 0 to {len(self.b.view.pages)}."
        job = self._answer("insert")
        new = self.b.edit_pages(lambda document: page_ops.insert_sources(document, after - 1, job["sources"]))
        if new:
            self._land(new[0], new)
        self.b._drain()
        return ""

    # --- page labels ---
    @Slot(int, str)
    def rename(self, page, text):
        """Call page `page` `text`; nothing gives it its number again."""
        if not 0 <= page < len(self.b.view.pages) or text.strip() == self.b.pageLabel(page):
            return
        self.b.edit_pages(lambda document: page_ops.set_labels(document, {page: text}), areas={})

    @Slot(str, bool, str, str, int, result=str)
    def labelPages(self, what, everything, text, start, digits):
        """`what`: "number" (`text` is the prefix), "name" (one page), or "clear". Returns why it cannot be done."""
        if not self._ask or self._ask[0] != "labels":
            return ""
        pages = list(range(len(self.b.view.pages))) if everything else self._ask[1]
        if what == "number" and not start.strip().isdigit():
            return "Type the number to start at, for example 1 or 101."
        if what == "name" and len(pages) != 1:
            return "A name is for one page. Number several pages instead."
        self._answer("labels")

        def change(document):
            if what == "number":
                page_ops.number_pages(document, pages, text, int(start), digits)
            elif what == "name":
                page_ops.set_labels(document, {pages[0]: text})
            else:
                page_ops.clear_labels(document, pages)
        self.b.edit_pages(change, areas={})
        self.b._drain()
        return ""

    # --- what is on the pages ---
    @Slot(bool, str, int, int)
    def stamp(self, everything, key, column, row):
        """Put the stamp `key` on the pages, in one of nine places (column and row, 0 to 2)."""
        pages = self._answer("stamp")
        if not pages:
            return
        count = self.b.edit_pages(lambda document: page_ops.stamp_pages(
            document, range(document.page_count) if everything else pages, key, column, row))
        if count:
            self.b.message.emit(f"Stamped {_pages(count)}.")
        self.b._drain()

    @Slot(bool)
    def flatten(self, everything):
        pages = self._answer("flatten")
        if not pages:
            return
        done = self.b.edit_pages(lambda document: page_ops.flatten(document, None if everything else pages))
        if done:
            count, locked = done["markups"], done["locked"]
            fields = done["fields"]
            parts = [f"{count} markup{'' if count == 1 else 's'}"] if count or not fields else []
            parts += [f"{fields} form field{'' if fields == 1 else 's'}"] if fields else []
            said = f"Flattened {' and '.join(parts)}."
            if locked:
                said += f" {locked} locked markup{' was' if locked == 1 else 's were'} left alone."
            self.b.message.emit(said)
        self.b._drain()

    @Slot(bool, bool)
    def grayscale(self, everything, include_markups):
        """Turn pages gray. It can take a while, so say so first and let that be drawn."""
        pages = self._answer("grayscale")
        if not pages:
            return
        self._ask = "working", None
        self.asked.emit("working", {"title": "Converting to grayscale…"})
        tab = self.b._current

        def convert():
            self._ask = None
            problem = []

            def change(document):
                try:
                    return page_ops.grayscale(document, None if everything else pages, include_markups)
                except ValueError as error:
                    problem.append(str(error))

            count = self.b.edit_pages(change) if self.b._current is tab else None
            self.finished.emit("working")
            if problem:
                self.ask("notice", title="Could not convert to grayscale",
                         message=problem[0][:1].upper() + problem[0][1:])
                return
            if count:
                self.b.message.emit(f"Converted {_pages(count)} to grayscale.")
            self.b._drain()
        QTimer.singleShot(100, self, convert)

    # --- printing ---
    @property
    def printing(self) -> bool:
        return self._printing is not None

    @Slot()
    def printPicked(self):
        self.ask("print", self.pages(), chosen=True)

    @Slot(str, str, bool, bool, result=str)
    def printPages(self, what, text, actual, markups):
        """`what`: "all", "current", "picked" or "range" (`text`, such as "1-3, 7"). Returns why it cannot be done,
        or ""; the system's print dialog comes next."""
        if not self._ask or self._ask[0] != "print":
            return ""
        count = len(self.b.view.pages)
        try:
            pages = (list(range(count)) if what == "all" else [self.b.view.currentPage] if what == "current"
                     else self._ask[1] if what == "picked" else printing.parse_range(text, count))
        except ValueError as error:
            text = str(error)
            return text[:1].upper() + text[1:]
        self._answer("print")
        self._ask = "printing", None                    # from now until the job has gone
        options = dict(pages=pages, scale="actual" if actual else "fit",
                       content="markups" if markups else "document")
        tab = self.b._current
        QTimer.singleShot(0, self, lambda: self._print(tab, options))      # once the sheet has closed
        return ""

    def choose_printer(self, printer) -> bool:
        """The system's print dialog. False if the person cancels it."""
        dialog = QPrintDialog(printer)
        option = QAbstractPrintDialog.PrintDialogOption             # the pages have been chosen already
        dialog.setOptions(option.PrintToFile | option.PrintCollateCopies | option.PrintShowPageSize)
        accepted = dialog.exec() == QPrintDialog.DialogCode.Accepted
        dialog.deleteLater()
        return accepted

    def _print(self, tab, options):
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setDocName(tab.name)
        if tab is self.b._current and self.choose_printer(printer):
            self.start_print(printer, **options)
        else:
            self._print_over()

    def start_print(self, printer, pages=None, scale="fit", content="markups"):
        """Print the shown document on `printer`, already set up. The window stays usable."""
        try:
            run = PrintRun(printer, self.b.document, self.b._current.password, pages, scale, content, self)
        except Exception as error:
            self._print_over()
            self.ask("notice", title="Could not print", message=str(error))
            return
        self._ask = "printing", None
        self._printing = run
        run.progressed.connect(lambda done, total, sheet, sheets: self.printProgress.emit(
            done / total, f"Sheet {sheet} of {sheets}"))
        run.ended.connect(self._printed)
        self.asked.emit("printing", {"title": "Printing…"})
        self.printProgress.emit(0.0, "Getting ready…")

    def _printed(self, how, why):
        run, self._printing = self._printing, None
        self._print_over()
        if how == "failed":
            self.ask("notice", title="Could not print", message=why)
        elif how == "cancelled":
            self.b.message.emit("Printing cancelled.")
        else:
            said = "PDF saved." if run.printer.outputFileName() else "Sent to the printer."
            self.b.message.emit(" ".join([said, *run.notes]))
        run.deleteLater()

    def _print_over(self):
        self._ask = None
        self.finished.emit("printing")
        self.b._drain()

    @Slot()
    def cancelPrint(self):
        if self._printing:
            self._printing.cancel()

    def shutdown(self):
        if self._printing:
            self._printing.ended.disconnect()
            self._printing.cancel()
            self._printing = None

    def _land(self, page, picked):
        """Show `page`, and pick `picked`, after pages were added or taken away."""
        self.b.view.go_to(min(page, len(self.b.view.pages) - 1))
        self.pick(picked)

    # --- staying on the same pages while pages come and go ---
    def snapshot(self):
        tab = self.b._current
        return [state[3][0] for state in self.b.view.state], set(self._picked()), tab.anchor if tab else 0

    def follow(self, before):
        """After a step that changed the pages: pick the same pages again, wherever they are now."""
        old, picked, anchor = before
        new = [state[3][0] for state in self.b.view.state]
        if anchor < len(old) and old[anchor] in new:
            self.b._current.anchor = new.index(old[anchor])
        if not picked:
            return
        if set(new) <= set(old) or set(new) >= set(old):        # the pages kept their numbers in the file
            gone = {old[i] for i in picked if i < len(old)}
            kept = {i for i, xref in enumerate(new) if xref in gone}
        else:                                                   # saving renumbered them: keep the places
            kept = {i for i in picked if i < len(new)}
        self.b._current.pages = kept
        self.selectionChanged.emit()
