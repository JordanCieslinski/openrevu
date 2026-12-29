"""Red underlines and suggestions in the boxes where text is typed, and the spelling check of a document."""
from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import markup_rich, markup_shapes as ms, spellcheck
from .page_tools_ui import _Dialog, _note

Qt = QtCore.Qt
RED = "#d93025"


def _units(text, n):
    """A Python index as Qt counts it (UTF-16)."""
    return len(text[:n].encode("utf-16-le", "surrogatepass")) // 2


class _Underline(QtGui.QSyntaxHighlighter):
    def highlightBlock(self, text):
        fmt = QtGui.QTextCharFormat()
        fmt.setUnderlineStyle(QtGui.QTextCharFormat.WaveUnderline)
        fmt.setUnderlineColor(QtGui.QColor(RED))
        for start, length, _word in spellcheck.checker().misspelled(text):
            at = _units(text, start)
            self.setFormat(at, _units(text, start + length) - at, fmt)


class _Menu(QtCore.QObject):
    """The right-click menu of a text box, with suggestions for the word under the pointer."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.underline = _Underline(editor.document())
        editor.viewport().installEventFilter(self)

    def word_at(self, pos):
        cursor = self.editor.cursorForPosition(pos)
        block, at = cursor.block(), cursor.positionInBlock()
        text = block.text()
        for start, length, word in spellcheck.checker().misspelled(text):
            a, b = _units(text, start), _units(text, start + length)
            if a <= at <= b:
                picked = QtGui.QTextCursor(block)
                picked.setPosition(block.position() + a)
                picked.setPosition(block.position() + b, QtGui.QTextCursor.KeepAnchor)
                return picked, word
        return None, None

    def menu(self, pos):
        menu = self.editor.createStandardContextMenu()
        picked, word = self.word_at(pos)
        if word is None:
            return menu
        check = spellcheck.checker()
        first = menu.actions()[0] if menu.actions() else None
        found = []
        for text in check.suggestions(word):
            action = W.QAction(text, menu)
            action.triggered.connect(lambda _=False, t=text: picked.insertText(t, picked.charFormat()))
            found.append(action)
        if not found:
            found = [W.QAction("No suggestions", menu)]
            found[0].setEnabled(False)
        for text, fn in (("Add to dictionary", check.add), ("Ignore", check.ignore)):
            action = W.QAction(text, menu)
            action.triggered.connect(lambda _=False, f=fn: (f(word), self.underline.rehighlight()))
            found.append(action)
        menu.insertActions(first, found)
        menu.insertSeparator(found[-2])
        menu.insertSeparator(first)
        return menu

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.ContextMenu:
            menu = self.menu(ev.pos())
            self.editor.spell_menu = True            # an open menu is not the end of typing
            try:
                menu.exec_(ev.globalPos())
            finally:
                self.editor.spell_menu = False
                menu.deleteLater()
            return True
        return False


def attach(editor):
    """Check the spelling of what is typed in a QTextEdit or QPlainTextEdit."""
    editor.spell_menu = False
    if spellcheck.checker().available:
        editor.spelling = _Menu(editor)


# --- the whole document -------------------------------------------------------------------------------------------------
def texts(doc):
    """(page, markup) of everything whose words can be checked: comments, text boxes and replies."""
    found = ms.without_parts(doc.markups(include_children=True))
    return [(m.page_no, m) for m in found
            if m.comment.strip() and m.subject != "Label" and doc.doc.xref_get_key(m.xref, "OR_Parent")[0] == "null"]


def replace_word(m, start, length, new):
    """Replace one word of a markup's text as one undo step; a text box keeps what its words had."""
    text = markup_rich.normal(m.comment)
    changed = text[:start] + new + text[start + length:]
    try:
        state = markup_rich.state(m)
    except ValueError:
        state = None
    if not state or markup_rich.normal(state["text"]) != text or not (state["r"] or state["l"]):
        return m.set_comment(changed)
    styles = [style for n, style in state["r"] for _ in range(n)] or [{}] * len(text)
    styles[start:start + length] = [styles[start]] * len(new)
    runs = []
    for style in styles:
        if runs and runs[-1][1] == style:
            runs[-1][0] += 1
        else:
            runs.append([1, style])
    markup_rich.apply(m, changed, runs, state["l"], state["sp"], state["va"], state["m"])


class SpellDialog(_Dialog):
    """Walk through the unknown words of every markup."""

    def __init__(self, win):
        super().__init__(win)
        self.win, self.skipped, self.found = win, set(), None
        self.setWindowTitle("Check spelling")
        form = W.QVBoxLayout(self)
        check = spellcheck.checker()
        if not check.available:
            form.addWidget(_note(spellcheck.NONE_FOUND))
        self.where = W.QLabel()
        self.context = W.QLabel(wordWrap=True)
        self.context.setTextFormat(Qt.RichText)
        self.context.setMinimumWidth(420)
        self.context.setMinimumHeight(60)
        self.word = W.QLineEdit()
        self.word.setAccessibleName("Replace with")
        self.list = W.QListWidget()
        self.list.itemClicked.connect(lambda item: self.word.setText(item.text()))
        self.list.itemDoubleClicked.connect(lambda _: self.replace())
        for widget in (self.where, self.context, W.QLabel("Replace with:"), self.word, self.list):
            form.addWidget(widget)
            widget.setVisible(check.available)
        row = W.QGridLayout()
        self.buttons = {}
        for i, (name, fn) in enumerate((("Replace", self.replace), ("Next", self.skip), ("Ignore all", self.ignore),
                                        ("Add to dictionary", self.add), ("Show on page", self.show_page),
                                        ("Close", self.accept))):
            button = W.QPushButton(name, autoDefault=name == "Replace")
            button.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(button, i // 3, i % 3)
            self.buttons[name] = button
        form.addLayout(row)
        self.next()

    def _next_word(self):
        doc, check = self.win.doc, spellcheck.checker()
        for pno, m in texts(doc):
            text = markup_rich.normal(m.comment)
            for start, length, word in check.misspelled(text):
                if (m.xref, start, word) not in self.skipped:
                    return {"page": pno, "xref": m.xref, "start": start, "length": length, "word": word, "text": text,
                            "kind": m.subject or m.kind, "generation": doc.generation}
        return None

    def next(self):
        self.found = f = self._next_word() if spellcheck.checker().available else None
        for name, button in self.buttons.items():
            button.setEnabled(f is not None or name == "Close")
        self.list.clear()
        self.word.clear()
        self.word.setEnabled(f is not None)
        if f is None:
            self.where.setText("No more unknown words.")
            self.context.clear()
            return
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace("\n", " ")
        text, a, b = f["text"], f["start"], f["start"] + f["length"]
        self.where.setText(f"Page {f['page'] + 1}, {f['kind']}")
        self.context.setText(f"{esc(text[max(a - 80, 0):a])}<b><span style='color:{RED}'>{esc(text[a:b])}</span></b>"
                             f"{esc(text[b:b + 80])}")
        suggestions = spellcheck.checker().suggestions(f["word"])
        self.list.addItems(suggestions)
        self.word.setText(suggestions[0] if suggestions else f["word"])

    def _markup(self):
        f, doc = self.found, self.win.doc
        if f is None:
            return None
        for _pno, m in texts(doc):
            if m.xref == f["xref"] and m.page_no == f["page"] and markup_rich.normal(m.comment) == f["text"]:
                return m
        return None                                    # changed or deleted meanwhile

    def replace(self):
        m, new, f = self._markup(), self.word.text(), self.found
        if m is not None and new and new != f["word"]:
            if ms.is_locked(m):
                W.QMessageBox.information(self, "Check spelling", "This markup is locked. Unlock it to change its words.")
                return self.skip()
            self.win._run(replace_word, m, f["start"], f["length"], new)
            self.win.cv.invalidate([f["page"]])
            self.win._after_change()
        self.next()

    def skip(self):
        if self.found:
            self.skipped.add((self.found["xref"], self.found["start"], self.found["word"]))
        self.next()

    def ignore(self):
        spellcheck.checker().ignore(self.found["word"])
        self.next()

    def add(self):
        try:
            spellcheck.checker().add(self.found["word"])
        except OSError as e:
            W.QMessageBox.warning(self, "Check spelling", f"The dictionary could not be written: {e}")
        self.next()

    def show_page(self):
        if self.found:
            self.win.cv.goto_page(self.found["page"])


def check_spelling(win):
    if win._need_doc():
        dialog = SpellDialog(win)
        dialog.exec_()
        dialog.deleteLater()
