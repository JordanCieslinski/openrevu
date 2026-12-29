"""The Search panel: what to look in, the results with tick boxes, and what to do with the ticked ones."""
from __future__ import annotations

import multiprocessing
import os
import time

import pymupdf as fitz
from PyQt5 import QtCore, QtWidgets as W

from . import links, textsearch
from ._util import undo_step
from .glass import round_menu
from .gui_ops import ERRORS

SCOPES = {"document": "This document", "page": "This page", "open": "All open documents", "folder": "A folder of PDFs…"}
MARKS = {"highlight": ("Highlight", "Highlight", (1, 1, 0)), "underline": ("Underline", "Underline", (0, 0.6, 0)),
         "strikeout": ("Strike out", "Strikeout", (1, 0, 0)), "redact": ("Mark for redaction", "", None)}
FILE_SECONDS = 60           # a file that takes longer is given up


class FolderSearch(QtCore.QObject):
    """Runs the folder search in a process of its own. A file that crashes it or hangs it is reported and skipped."""
    found = QtCore.pyqtSignal(str, list)
    problem = QtCore.pyqtSignal(str, str)
    progress = QtCore.pyqtSignal(int, int)
    finished = QtCore.pyqtSignal(bool)        # True: cancelled

    def __init__(self, files, query, options, parent=None):
        super().__init__(parent)
        self.files, self.query, self.options = files, query, options
        self.job = self.conn = None
        self.at, self.since, self.count = -1, 0.0, 0
        self.timer = QtCore.QTimer(self, interval=40)
        self.timer.timeout.connect(self.poll)

    def start(self, index=0):
        ctx = multiprocessing.get_context("spawn")
        self.conn, sender = ctx.Pipe(duplex=False)
        self.job = ctx.Process(target=textsearch.folder_worker, daemon=True,
                               args=(sender, self.files, index, self.query, self.options,
                                     textsearch.MAX_HITS - self.count))
        self.job.start()
        sender.close()
        self.at, self.since = index - 1, time.monotonic()
        self.timer.start()

    def _stop_job(self):
        self.timer.stop()
        if self.job is not None:
            if self.job.is_alive():
                self.job.terminate()
            self.job.join(5)
            self.conn.close()
            self.job = None

    def cancel(self):
        if self.job is not None:
            self._stop_job()
            self.finished.emit(True)

    def poll(self):
        try:
            for _ in range(20):
                if self.job is None or not self.conn.poll():
                    break
                message = self.conn.recv()
                self.since = time.monotonic()
                if message[0] == "file":
                    self.at = message[1]
                    self.progress.emit(self.at, len(self.files))
                elif message[0] == "bad":
                    self.problem.emit(self.files[message[1]], message[2])
                elif message[0] == "hits":
                    _, i, hits, note = message
                    self.count += len(hits)
                    if note:
                        self.problem.emit(self.files[i], note)
                    if hits:
                        self.found.emit(self.files[i], hits)
                else:
                    self._stop_job()
                    return self.finished.emit(False)
        except (EOFError, OSError):
            return self._gave_up("the search of this file stopped unexpectedly")
        if self.job is None:
            return
        if not self.job.is_alive() and not self.conn.poll():
            self._gave_up("the search of this file stopped unexpectedly")
        elif time.monotonic() - self.since > FILE_SECONDS:
            self._gave_up("it took too long")

    def _gave_up(self, why):
        self._stop_job()
        bad = max(self.at, 0)
        if self.at >= 0:
            self.problem.emit(self.files[bad], why)
        if self.at < 0 or bad + 1 >= len(self.files):      # a worker that never started is not retried
            return self.finished.emit(False)
        self.start(bad + 1)


class SearchUi:
    """Mixed into the main window."""
    _folder_job = None
    _search_folder = ""

    def _build_search(self, layout):
        self.search_edit = W.QLineEdit(placeholderText="Search text, then press Enter")
        self.search_edit.returnPressed.connect(self.do_search)
        layout.addWidget(self.search_edit)
        self.search_scope = W.QComboBox()
        for key, text in SCOPES.items():
            self.search_scope.addItem(text, key)
        self.search_scope.setAccessibleName("Where to search")
        self.search_scope.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.search_scope.setMinimumContentsLength(12)
        self.search_scope.activated.connect(self._scope_chosen)
        layout.addWidget(self.search_scope)
        grid = W.QGridLayout()
        self.search_case = W.QCheckBox("Match case")
        self.search_whole = W.QCheckBox("Whole words")
        self.search_text = W.QCheckBox("Page text", checked=True)
        self.search_markups = W.QCheckBox("Markups", checked=True)
        self.search_sub = W.QCheckBox("Include subfolders")
        for i, box in enumerate((self.search_case, self.search_whole, self.search_text, self.search_markups)):
            grid.addWidget(box, i // 2, i % 2)
        grid.addWidget(self.search_sub, 2, 0, 1, 2)
        self.search_sub.hide()
        layout.addLayout(grid)
        self.search_list = W.QListWidget()
        self.search_list.setWordWrap(True)
        self.search_list.setTextElideMode(QtCore.Qt.ElideNone)
        self.search_list.setResizeMode(W.QListView.Adjust)
        self.search_list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.search_list.itemClicked.connect(self._goto_hit)
        layout.addWidget(self.search_list)
        self.search_note = W.QLabel(wordWrap=True)
        self.search_note.setTextFormat(QtCore.Qt.PlainText)
        self.search_note.hide()
        layout.addWidget(self.search_note)
        row = W.QHBoxLayout()
        self.search_tick = W.QPushButton("Tick all")
        self.search_tick.clicked.connect(lambda _=False: self.tick_all())
        self.search_apply = W.QPushButton("With ticked")
        self.search_apply.setToolTip("Highlight, underline, strike out, mark for redaction or link the ticked results")
        menu = W.QMenu(self.search_apply)
        round_menu(menu)
        for key, (text, _subject, _colour) in MARKS.items():
            menu.addAction(text, lambda k=key: self.mark_hits(k))
        menu.addAction("Add a link…", lambda: self.link_hits())
        self.search_apply.setMenu(menu)
        self.search_cancel = W.QPushButton("Cancel")
        self.search_cancel.clicked.connect(lambda _=False: self.cancel_search())
        self.search_cancel.hide()
        for b in (self.search_tick, self.search_apply, self.search_cancel):
            row.addWidget(b)
        layout.addLayout(row)
        self._results: list = []
        self._problems: list = []

    def _scope_chosen(self, _index=0):
        folder = self.search_scope.currentData() == "folder"
        self.search_sub.setVisible(folder)
        if folder:
            path = W.QFileDialog.getExistingDirectory(self, "Search the PDFs in this folder", self._search_folder)
            if path:
                self._search_folder = path
                self.search_scope.setItemText(self.search_scope.currentIndex(), f"Folder: {os.path.basename(path) or path}")
                self.search_scope.setToolTip(path)
                if self.search_edit.text().strip():
                    self.do_search()

    # ---------- searching ----------
    def _search_options(self):
        return {"case": self.search_case.isChecked(), "whole": self.search_whole.isChecked(),
                "text": self.search_text.isChecked(), "markups": self.search_markups.isChecked()}

    def _clear_results(self):
        self.cancel_search()
        self._results, self._hits, self._problems = [], [], []
        self.search_list.clear()
        self.search_note.hide()
        for cv in self.canvases():
            cv.set_hits([])

    def do_search(self):
        query, scope = self.search_edit.text(), self.search_scope.currentData()
        if not query.strip() or (scope != "folder" and not self._need_doc()):
            return
        options = self._search_options()
        if not (options["text"] or options["markups"]):
            return self.statusBar().showMessage("Tick Page text, Markups, or both.")
        self._clear_results()
        regex = textsearch.pattern(query, case=options["case"], whole=options["whole"])
        if scope == "folder":
            return self._search_the_folder(query, options)
        self._hits_doc = self.doc
        docs = [cv.doc for cv in self.documents()] if scope == "open" else [self.doc]
        W.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            for d in docs:
                pages = [self.cv.current_page()] if scope == "page" else range(d.page_count)
                for pno in pages:
                    if len(self._results) >= textsearch.MAX_HITS:
                        break
                    try:
                        for hit in textsearch.search_page(d._page(pno), regex, text=options["text"],
                                                          markups=options["markups"]):
                            self._add_hit({**hit, "page": pno, "doc": d, "gen": d.generation, "path": d.path},
                                          scope == "open")
                            if len(self._results) >= textsearch.MAX_HITS:
                                break
                    except (ValueError, RuntimeError) as e:
                        self._add_problem(f"{self.doc_name(d)}, page {pno + 1}", str(e))
        finally:
            W.QApplication.restoreOverrideCursor()
        self._show_hits_on(self.cv)
        self._search_done(False)
        if self._hits:
            self._goto_hit_idx(0)

    def _search_the_folder(self, query, options):
        if not os.path.isdir(self._search_folder):
            return self.statusBar().showMessage("Choose the folder first: pick “A folder of PDFs…” again.")
        files, notes = textsearch.pdf_files(self._search_folder, self.search_sub.isChecked())
        for note in notes:
            self._add_problem("", note)
        if not files:
            self._search_done(False)
            return self.statusBar().showMessage("That folder has no PDF files.")
        job = self._folder_job = FolderSearch(files, query, options, self)
        job.found.connect(lambda path, hits: [self._add_hit({**h, "doc": None, "gen": None, "path": path}, True)
                                              for h in hits])
        job.problem.connect(self._add_problem)
        job.progress.connect(lambda i, n: self.statusBar().showMessage(f"Searching file {i + 1} of {n}…"))
        job.finished.connect(self._search_done)
        self.search_cancel.show()
        job.start()

    def cancel_search(self):
        job, self._folder_job = self._folder_job, None
        if job is not None:
            job.cancel()
            self.search_cancel.hide()
            self.statusBar().showMessage("Search cancelled.")

    def _search_done(self, cancelled):
        self.search_cancel.hide()
        if cancelled:
            return
        self._folder_job = None
        n = len(self._results)
        limit = f" (the first {n}; refine the search)" if n >= textsearch.MAX_HITS else ""
        unread = f", {len(self._problems)} problem(s)" if self._problems else ""
        self.statusBar().showMessage(f"{n} match(es){limit}{unread}")

    def _add_problem(self, path, why):
        self._problems.append((path, why))
        lines = [f"{os.path.basename(p)}: {w}" if p else w for p, w in self._problems]
        more = f"\n…and {len(lines) - 4} more" if len(lines) > 4 else ""
        self.search_note.setText("Not searched:\n" + "\n".join(lines[:4]) + more)
        self.search_note.setToolTip("\n".join(lines[:100]))
        self.search_note.show()

    def _add_hit(self, hit, named):
        self._results.append(hit)
        self._hits.append((hit["page"], fitz.Rect(hit["rect"])))
        where = f"Page {hit['page'] + 1}"
        if named:
            name = os.path.basename(hit["path"]) if hit["doc"] is None else self.doc_name(hit["doc"])
            where = f"{name}, {where.lower()}"
        if hit["kind"] == "markup":
            where += f" ({hit['type']} markup)"
        start, end = "…" if hit["before"] else "", "…" if hit["after"] else ""
        item = W.QListWidgetItem(f"{where}\n{start}{hit['before']}[{hit['match']}]{hit['after']}{end}")
        item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
        item.setCheckState(QtCore.Qt.Unchecked)
        self.search_list.addItem(item)

    def _show_hits_on(self, cv):
        if cv is not None:
            cv.set_hits([hit for hit, r in zip(self._hits, self._results) if r["doc"] is cv.doc])

    # ---------- going to a result ----------
    def _goto_hit_idx(self, i):
        hit = self._results[i]
        p, r = self._hits[i]
        target = hit["doc"]
        if target is None:                                     # a file of the folder search
            open_now = self._open_document(hit["path"])
            if open_now is None:
                self.open(hit["path"])
                open_now = self._open_document(hit["path"])
            if open_now is None:
                return
            self.show_canvas(open_now)
        elif self.search_scope.currentData() == "open" and target is not self.doc:
            view = next((cv for cv in self.canvases() if cv.doc is target), None)
            if view is None:
                return self.statusBar().showMessage("That PDF has been closed. Search again.")
            self.show_canvas(view)
        elif self.many_panes and self.doc is not self._hits_doc:
            return self.statusBar().showMessage("These results are from another PDF. Press Enter to search this one.")
        if self.cv is None or p >= self.doc.page_count:
            return
        if hit["doc"] is None:
            self.cv.set_hits([x for x, h in zip(self._hits, self._results) if h["path"] == hit["path"]])
        else:
            self._show_hits_on(self.cv)
        self.search_list.setCurrentRow(i)
        self.cv.goto_page(p, max(0, r.y0 - 100))

    def _open_document(self, path):
        """The view of an already open file, or None."""
        want = os.path.normcase(os.path.abspath(path))
        return next((cv for cv in self.canvases()
                     if cv.doc.path and os.path.normcase(os.path.abspath(cv.doc.path)) == want), None)

    def _goto_hit(self, it):
        self._goto_hit_idx(self.search_list.row(it))

    def next_hit(self):
        if self._hits:
            self._goto_hit_idx((self.search_list.currentRow() + 1) % len(self._hits))

    # ---------- the ticked results ----------
    def tick_all(self):
        lst = self.search_list
        on = any(lst.item(i).checkState() != QtCore.Qt.Checked for i in range(lst.count()))
        for i in range(lst.count()):
            lst.item(i).setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)

    def ticked(self) -> list:
        return [self._results[i] for i in range(self.search_list.count())
                if self.search_list.item(i).checkState() == QtCore.Qt.Checked]

    def _ticked_by_document(self, kinds):
        """[(document, hits)] ready to mark, or None with a message."""
        hits = self.ticked()
        say = self.statusBar().showMessage
        if not hits:
            return say("Tick the results first.")
        if any(h["doc"] is None for h in hits):
            return say("Folder results are only listed. Open a file and search “This document” to mark it.")
        usable = [h for h in hits if h["kind"] in kinds]
        if not usable:
            return say("That works on matches in the page text, not on matches in markups.")
        open_docs = [cv.doc for cv in self.documents()]
        if any(h["doc"] not in open_docs or h["doc"].generation != h["gen"] for h in usable):
            return say("The document has changed since this search. Press Enter to search again.")
        if not self.commit_form():
            return None
        groups = [(d, [h for h in usable if h["doc"] is d]) for d in open_docs]
        return [(d, found) for d, found in groups if found], len(hits) - len(usable)

    def _marked(self, documents):
        for d in documents:
            for cv in self.canvases_for(d):
                cv.invalidate()
        self._after_change()

    def mark_hits(self, key):
        found = self._ticked_by_document(("text",))
        if not found:
            return
        groups, left = found
        label, subject, colour = MARKS[key]
        count = 0
        try:
            for d, hits in groups:
                with undo_step(d):
                    for h in hits:
                        page = d._page(h["page"])
                        quads = [fitz.Quad(*q) for q in h["quads"]]
                        if key == "redact":
                            for q in quads:
                                page.add_redact_annot(q.rect, fill=(0, 0, 0))
                        else:
                            a = getattr(page, f"add_{key}_annot")(quads=quads)
                            a.set_colors(stroke=colour)
                            a.set_info(title=d.author, subject=subject, creationDate=fitz.get_pdf_now(),
                                       modDate=fitz.get_pdf_now())
                            a.update()
                        count += 1
        except ERRORS as e:
            self.statusBar().showMessage(f"{label} failed: {e}")
        self._marked([d for d, _ in groups])
        note = f" {left} markup match(es) were left alone." if left else ""
        note += " Use Document ▸ Apply redactions to remove the content." if key == "redact" else ""
        self.statusBar().showMessage(f"{label}: {count} match(es) marked.{note}")

    def link_hits(self):
        from .links_ui import ask_target
        found = self._ticked_by_document(("text", "markup"))
        if not found:
            return
        groups, _ = found
        if len(groups) > 1 or groups[0][0] is not self.doc:
            return self.statusBar().showMessage("Links are added to one document at a time: tick results of the one in view.")
        target = ask_target(self, self.cv, title="Link the ticked results to")
        if not target:
            return
        d, hits = groups[0]
        try:
            with undo_step(d):
                for h in hits:
                    page = d._page(h["page"])
                    for q in h["quads"]:
                        links.add(d, h["page"], fitz.Quad(*q).rect * page.rotation_matrix, target)
        except ERRORS as e:
            return self.statusBar().showMessage(f"Cannot add the link: {e}")
        self._marked([d])
        self.statusBar().showMessage(f"{len(hits)} link(s) added. The Link tool shows and edits them.")
