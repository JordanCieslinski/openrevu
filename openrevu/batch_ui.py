"""The Batch window: files, a job, its choices, and a result for every file. The work runs in its own process."""
from __future__ import annotations

import multiprocessing
import os
import uuid

from PyQt5 import QtCore, QtWidgets as W

from . import batch
from .batch_files import sweep
from .core import Document
from .filesafety import same_file
from .page_tools_ui import _Dialog, _note
from .stamp_pages import POSITIONS

TEXT_STAMP = "Text stamp"
GRACE = 40                      # polls (4 seconds) a stopped job gets to finish its file


class BatchDialog(_Dialog):
    def __init__(self, window):
        super().__init__(window)
        self.main = window
        self.job = self.receiver = self.stop = None
        self.results = []
        self.stopping = 0
        self.setWindowTitle("Batch")
        layout = W.QHBoxLayout(self)
        left, right = W.QVBoxLayout(), W.QVBoxLayout()
        layout.addLayout(left, 1)
        layout.addLayout(right, 1)

        left.addWidget(W.QLabel("Files"))
        self.files = W.QListWidget()
        self.files.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.files.setWordWrap(True)
        self.files.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.files.setMinimumSize(360, 180)
        left.addWidget(self.files, 1)
        row = W.QHBoxLayout()
        self.file_buttons = []
        for text, fn in (("Add files…", self.add_files), ("Add folder…", self.add_folder), ("Take out", self.take_out)):
            button = W.QPushButton(text, autoDefault=False)
            button.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(button)
            self.file_buttons.append(button)
        row.addStretch(1)
        left.addLayout(row)

        form = W.QFormLayout()
        self.kind = W.QComboBox()
        for key, text in batch.JOBS.items():
            self.kind.addItem(text, key)
        if not Document.ocr_available():
            item = self.kind.model().item(self.kind.findData("ocr"))
            item.setEnabled(False)
            item.setText("OCR (needs tesseract, not installed)")
        form.addRow("Job", self.kind)
        left.addLayout(form)
        self.pages = W.QStackedWidget()
        self.page_of = {}
        for key in batch.JOBS:
            page = W.QWidget()
            fields = W.QFormLayout(page)
            fields.setContentsMargins(0, 0, 0, 0)
            getattr(self, f"_page_{key}", lambda f: None)(fields)
            self.page_of[key] = self.pages.addWidget(page)
        left.addWidget(self.pages)

        self.where = W.QGroupBox("Where the results go")
        column = W.QVBoxLayout(self.where)
        self.beside = W.QRadioButton("Beside each file, with this added to the name")
        self.suffix = W.QLineEdit("result", maxLength=40)
        self.into = W.QRadioButton("Into a folder")
        self.replace = W.QRadioButton("Replace the original files")
        self.folder = W.QLineEdit(readOnly=True, placeholderText="No folder chosen")
        choose = W.QPushButton("Choose…", autoDefault=False)
        choose.clicked.connect(self.choose_folder)
        column.addWidget(self.beside)
        column.addWidget(self.suffix)
        column.addWidget(self.into)
        line = W.QHBoxLayout()
        line.addWidget(self.folder, 1)
        line.addWidget(choose)
        column.addLayout(line)
        column.addWidget(self.replace)
        column.addWidget(_note("An existing file is never written over; a number is added to the new name."))
        self.beside.setChecked(True)
        left.addWidget(self.where)

        right.addWidget(W.QLabel("Results"))
        self.table = t = W.QTableWidget(0, 2)
        t.setHorizontalHeaderLabels(["File", "Result"])
        t.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        t.horizontalHeader().setDefaultAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        t.verticalHeader().hide()
        t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        t.setWordWrap(True)
        t.setMinimumSize(420, 260)
        right.addWidget(t, 1)
        self.bar = W.QProgressBar()
        self.bar.setTextVisible(False)
        right.addWidget(self.bar)
        self.status = W.QLabel("", wordWrap=True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setMinimumHeight(40)
        right.addWidget(self.status)
        buttons = W.QDialogButtonBox()
        self.run_button = buttons.addButton("Run", W.QDialogButtonBox.ActionRole)
        self.cancel_button = buttons.addButton("Cancel job", W.QDialogButtonBox.ActionRole)
        close = buttons.addButton(W.QDialogButtonBox.Close)
        self.run_button.clicked.connect(lambda: self.run())
        self.cancel_button.clicked.connect(self.cancel)
        close.clicked.connect(self.reject)
        right.addWidget(buttons)

        self.timer = QtCore.QTimer(self, interval=100)
        self.timer.timeout.connect(self.poll)
        self.kind.currentIndexChanged.connect(lambda _: self._sync())
        if window.doc and window.doc.path:
            self.add_path(window.doc.path)
        self._sync()

    # ---- the choices of each job ----
    def _page_flatten(self, f):
        self.fields = W.QCheckBox("Also flatten form fields")
        f.addRow(self.fields)
        f.addRow(_note("Locked markups and redaction marks are left as they are."))

    def _page_stamp(self, f):
        from .stamp_library import StampLibrary
        self.stamp = W.QComboBox()
        self.stamp.addItems([TEXT_STAMP, *StampLibrary().names()])
        self.stamp_text = W.QLineEdit("APPROVED", maxLength=80)
        self.position = W.QComboBox()
        for key, text in POSITIONS.items():
            if key != "same":
                self.position.addItem(text, key)
        self.position.setCurrentIndex(self.position.findData("br"))
        f.addRow("Stamp", self.stamp)
        f.addRow("Text", self.stamp_text)
        f.addRow("Place", self.position)
        self.stamp.currentTextChanged.connect(lambda t: self.stamp_text.setEnabled(t == TEXT_STAMP))

    def _page_header(self, f):
        self.header, self.footer = [], []
        for label, group, values in (("Header", self.header, ("", "", "")),
                                     ("Footer", self.footer, ("", "Page {page} of {pages}", ""))):
            for side, value in zip(("left", "centre", "right"), values):
                edit = W.QLineEdit(value, maxLength=200)
                group.append(edit)
                f.addRow(f"{label} {side}", edit)
        f.addRow(_note("{page}, {pages}, {date} and {name} are filled in for each file."))

    def _page_numbers(self, f):
        self.prefix = W.QLineEdit(maxLength=20)
        self.start = W.QSpinBox(minimum=0, maximum=10 ** 8, value=1)
        self.digits = W.QSpinBox(minimum=1, maximum=12, value=6)
        f.addRow("Prefix", self.prefix)
        f.addRow("First number", self.start)
        f.addRow("Digits", self.digits)
        f.addRow(_note("The numbers go on from one file to the next, in the order of the list."))

    def _page_grayscale(self, f):
        self.gray_markups = W.QCheckBox("Markups too")
        self.gray_markups.setChecked(True)
        f.addRow(self.gray_markups)

    def _page_rotate(self, f):
        self.degrees = W.QComboBox()
        for text, value in (("Right (90°)", 90), ("Upside down (180°)", 180), ("Left (270°)", 270)):
            self.degrees.addItem(text, value)
        f.addRow("Turn", self.degrees)

    def _page_crop(self, f):
        self.trim = {}
        for key in ("left", "top", "right", "bottom"):
            spin = self.trim[key] = W.QDoubleSpinBox(minimum=0, maximum=100, decimals=2, singleStep=.25, suffix=" in")
            f.addRow(f"Trim {key}", spin)

    def _page_ocr(self, f):
        self.language = W.QLineEdit("eng", maxLength=20)
        f.addRow("Language", self.language)

    def _page_export(self, f):
        self.format = W.QComboBox()
        for key, text in batch.EXPORTS.items():
            self.format.addItem(text, key)
        self.dpi = W.QSpinBox(minimum=36, maximum=600, value=150, suffix=" dpi")
        f.addRow("Export", self.format)
        f.addRow("Picture detail", self.dpi)
        self.format.currentIndexChanged.connect(lambda _: self.dpi.setEnabled(self.format.currentData() == "png"))
        self.dpi.setEnabled(False)

    def _page_combine(self, f):
        self.name = W.QLineEdit("Combined", maxLength=60)
        f.addRow("Name of the new file", self.name)

    def _page_split(self, f):
        self.how = W.QComboBox()
        for key, text in batch.SPLITS.items():
            self.how.addItem(text, key)
        self.every = W.QSpinBox(minimum=1, maximum=100000, value=1, suffix=" page(s)")
        self.megabytes = W.QDoubleSpinBox(minimum=.1, maximum=100000, value=10, decimals=1, suffix=" MB")
        f.addRow("Split", self.how)
        f.addRow("Pages in each", self.every)
        f.addRow("Largest size", self.megabytes)
        self.how.currentIndexChanged.connect(lambda _: self._sync_split())
        self._sync_split()

    def _sync_split(self):
        self.every.setEnabled(self.how.currentData() == "pages")
        self.megabytes.setEnabled(self.how.currentData() == "size")

    # ---- files and places ----
    def paths(self):
        return [self.files.item(i).data(QtCore.Qt.UserRole) for i in range(self.files.count())]

    def add_path(self, path):
        path = os.path.abspath(path)
        if any(same_file(path, p) for p in self.paths()) or self.files.count() >= batch.MAX_FILES:
            return
        folder = os.path.basename(os.path.dirname(path))
        item = W.QListWidgetItem(f"{os.path.basename(path)}  (in {folder or os.sep})")
        item.setData(QtCore.Qt.UserRole, path)
        item.setToolTip(path)
        self.files.addItem(item)
        self._sync()

    def add_files(self):
        paths, _ = W.QFileDialog.getOpenFileNames(self, "Add PDFs", "", "PDF (*.pdf)")
        for path in paths:
            self.add_path(path)

    def add_folder(self):
        folder = W.QFileDialog.getExistingDirectory(self, "Add every PDF in a folder")
        if not folder:
            return
        try:
            for path in batch.folder_files(folder):
                self.add_path(path)
        except (OSError, ValueError) as e:
            W.QMessageBox.warning(self, "Batch", str(e))

    def take_out(self):
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self._sync()

    def choose_folder(self):
        folder = W.QFileDialog.getExistingDirectory(self, "Folder for the results")
        if folder:
            self.folder.setText(folder)
            self.folder.setToolTip(folder)
            self.folder.setCursorPosition(0)
            self.into.setChecked(True)

    def running(self):
        return self.timer.isActive()

    def _sync(self):
        if not hasattr(self, "run_button"):
            return
        job = self.kind.currentData()
        self.pages.setCurrentIndex(self.page_of[job])
        new = job in batch.NEW_FILES
        self.replace.setEnabled(not new)
        if new and self.replace.isChecked():
            self.beside.setChecked(True)
        idle = not self.running()
        for widget in (self.files, self.kind, self.pages, self.where, *self.file_buttons):
            widget.setEnabled(idle)
        self.run_button.setEnabled(idle and self.files.count() > 0)
        self.cancel_button.setEnabled(not idle)

    def options(self):
        job = self.kind.currentData()
        options = {"run": uuid.uuid4().hex[:8], "replace": self.replace.isChecked() and job not in batch.NEW_FILES,
                   "folder": self.folder.text() if self.into.isChecked() else "",
                   "suffix": self.suffix.text() if self.beside.isChecked() else ""}
        if job == "flatten":
            options.update(fields=self.fields.isChecked())
        elif job == "stamp":
            name = self.stamp.currentText()
            options.update(stamp="" if name == TEXT_STAMP else name, text=self.stamp_text.text().strip(),
                           position=self.position.currentData())
        elif job == "header":
            options.update(header=[e.text() for e in self.header], footer=[e.text() for e in self.footer])
        elif job == "numbers":
            options.update(prefix=self.prefix.text(), start=self.start.value(), digits=self.digits.value())
        elif job == "grayscale":
            options.update(markups=self.gray_markups.isChecked())
        elif job == "rotate":
            options.update(degrees=self.degrees.currentData())
        elif job == "crop":
            options.update({key: spin.value() for key, spin in self.trim.items()})
        elif job == "ocr":
            options.update(language=self.language.text().strip())
        elif job == "export":
            options.update(format=self.format.currentData(), dpi=self.dpi.value())
        elif job == "combine":
            options.update(name=self.name.text().strip())
        elif job == "split":
            options.update(how=self.how.currentData(), every=self.every.value(), megabytes=self.megabytes.value())
        return options

    def _refused(self, options):
        """Why the run cannot start, or None."""
        if self.into.isChecked() and not os.path.isdir(options["folder"]):
            return "Choose the folder for the results first."
        for cv in self.main.documents():
            doc = cv.doc
            if doc.path and any(same_file(doc.path, p) for p in self.paths()):
                if options["replace"]:
                    return f"{os.path.basename(doc.path)} is open in a tab. Close it first, or do not replace."
                if doc.modified:
                    return f"{os.path.basename(doc.path)} has changes that are not saved. Save it first."
        return None

    # ---- running ----
    def run(self):
        if self.running() or not self.files.count():
            return
        options = self.options()
        if reason := self._refused(options):
            return W.QMessageBox.information(self, "Batch", reason)
        if options["replace"]:
            question = f"Replace {self.files.count()} original file(s) with the results? This cannot be undone."
            if W.QMessageBox.question(self, "Batch", question, W.QMessageBox.Yes | W.QMessageBox.No,
                                      W.QMessageBox.No) != W.QMessageBox.Yes:
                return
        self._job, self._paths, self._options = self.kind.currentData(), self.paths(), options
        self.results = [None] * len(self._paths)
        self.table.setRowCount(len(self._paths))
        for i, path in enumerate(self._paths):
            self._row(i, os.path.basename(path), "waiting", path)
        self.bar.setRange(0, len(self._paths))
        self.bar.setValue(0)
        self.status.setText("Working…")
        self.stopping = 0
        self._spawn(0)
        self.timer.start()
        self._sync()

    def _spawn(self, first):
        context = multiprocessing.get_context("spawn")
        self.receiver, sender = context.Pipe(duplex=False)
        self.stop = context.Event()
        self.current = None
        self.job = context.Process(target=batch.worker, daemon=True,
                                   args=(sender, self.stop, self._job, self._paths, self._options, first))
        self.job.start()
        sender.close()

    def _row(self, i, name, result, tip=""):
        for col, text in enumerate((name, result)):
            item = W.QTableWidgetItem(text)
            item.setToolTip(tip if col == 0 and tip else text)
            self.table.setItem(i, col, item)
        self.table.resizeRowToContents(i)

    def _record(self, i, ok, message, made):
        self.results[i] = (ok, message, made)
        names = ", ".join(os.path.basename(p) for p in made[:3]) + ("…" if len(made) > 3 else "")
        text = message if ok else f"Not done: {message}"
        if ok and made and made != [self._paths[i]]:
            text += f"\n{names}"
        self._row(i, os.path.basename(self._paths[i]), text, self._paths[i])
        self.bar.setValue(sum(r is not None for r in self.results))

    def poll(self):
        ended = None
        alive = self.job.is_alive()
        try:
            while self.receiver.poll():
                kind, i, data = self.receiver.recv()
                if kind == "start":
                    self.current = i
                    self._row(i, os.path.basename(self._paths[i]), "working…", self._paths[i])
                elif kind == "done":
                    self.current = None
                    self._record(i, *data)
                elif kind == "state":
                    self._options["next"] = data
                elif kind == "made":
                    row = self.table.rowCount()
                    self.table.setRowCount(row + 1)
                    self._row(row, os.path.basename(data), "Made from the files above", data)
                    self.made = data
                elif kind in ("end", "error"):
                    ended = (kind, data)
        except (EOFError, OSError):
            alive = False
        if ended:
            return self._finish(ended[1])
        if self.stopping:
            self.stopping += 1
            if self.stopping > GRACE or not alive:
                return self._finish(None)
        elif not alive:
            # the process died on a file: report that one and carry on with the next
            i = self.current
            if i is None or self._job == "combine":
                return self._finish("the job stopped unexpectedly")
            self._record(i, False, "the job stopped unexpectedly on this file", [])
            self._release()
            if i + 1 < len(self._paths):
                self._spawn(i + 1)
            else:
                self._finish(None)

    def _release(self):
        if self.job is None:
            return
        self.job.join(timeout=2)
        if self.job.is_alive():
            self.job.terminate()
            self.job.join()
        self.job.close()
        self.receiver.close()
        self.job = None

    def _finish(self, error):
        self.timer.stop()
        if self.stopping and self.job is not None and self.job.is_alive():
            self.job.terminate()
        self._release()
        folders = [self._options["folder"]] if self._options["folder"] else []
        sweep(folders + [os.path.dirname(p) for p in self._paths], self._options["run"])
        for i, result in enumerate(self.results):
            if result is None:
                self.results[i] = (False, "cancelled" if self.stopping else "not reached", [])
                self._row(i, os.path.basename(self._paths[i]), f"Not done: {self.results[i][1]}", self._paths[i])
        done = sum(1 for r in self.results if r[0])
        text = f"{done} of {len(self.results)} file(s) done."
        if self.stopping:
            text = f"Cancelled. {text}"
        if error:
            text = f"{error}. {text}"
        self.status.setText(text)
        self.stopping = 0
        self._sync()

    def cancel(self):
        if self.running() and not self.stopping:
            self.stopping = 1
            self.stop.set()
            self.status.setText("Stopping…")

    def reject(self):
        if self.running():
            self.cancel()
            self._finish(None)
        super().reject()


def open_batch(window):
    dialog = BatchDialog(window)
    dialog.exec_()
    dialog.deleteLater()
