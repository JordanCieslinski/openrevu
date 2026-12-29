"""The in-place editor of a text box, with formatting for the selected words, and its small formatting bar."""
from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets as W

from . import markup_rich as mr

Qt = QtCore.Qt
_SIZE, _FAMILY = QtGui.QTextFormat.UserProperty + 1, QtGui.QTextFormat.UserProperty + 2
_QT_FAMILY = {"helvetica": ("Arial", QtGui.QFont.SansSerif), "times": ("Times New Roman", QtGui.QFont.Serif),
              "courier": ("Courier New", QtGui.QFont.TypeWriter)}
_LIST = {1: QtGui.QTextListFormat.ListDisc, 2: QtGui.QTextListFormat.ListDecimal}
_KEYS = {Qt.Key_B: "b", Qt.Key_I: "i", Qt.Key_U: "u"}


def _hex(c):
    return QtGui.QColor.fromRgbF(*c)


class RichEditor(W.QTextEdit):
    """Holds the words and what each has of its own; the box settings are in `base`."""
    styles_changed = QtCore.pyqtSignal()

    def __init__(self, parent, state):
        super().__init__(parent)
        self.base = dict(state["base"])
        self.box = {"sp": state["sp"], "va": state["va"], "m": state["m"], "align": self.base["q"]}
        self.bar, self.scale = None, 1.0
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(2)
        self.setPlainText(state["text"])
        self._load(state["r"], state["l"])
        self.setCurrentCharFormat(self.textCursor().charFormat())
        self.document().clearUndoRedoStacks()
        self.value = self.toPlainText
        self.original = self.export()
        self.cursorPositionChanged.connect(self.styles_changed)
        self.currentCharFormatChanged.connect(lambda _: self.styles_changed.emit())

    # ---------- loading and reading ----------
    def _format(self, over):
        """A character format for one run's overrides."""
        fmt = QtGui.QTextCharFormat()
        for key, value in over.items():
            if key == "b":
                fmt.setFontWeight(QtGui.QFont.Bold if value else QtGui.QFont.Normal)
            elif key == "i":
                fmt.setFontItalic(value)
            elif key == "u":
                fmt.setFontUnderline(value)
            elif key == "s":
                fmt.setFontStrikeOut(value)
            elif key == "c":
                fmt.setForeground(_hex(value))
            elif key == "z":
                fmt.setProperty(_SIZE, float(value))
                fmt.setProperty(QtGui.QTextFormat.FontPixelSize, max(int(value * self.scale), 6))
            elif key == "f":
                fmt.setProperty(_FAMILY, value)
                fmt.setFontFamily(_QT_FAMILY[value][0])
        return fmt

    def _load(self, runs, lists):
        at, cursor = 0, QtGui.QTextCursor(self.document())
        text = self.toPlainText()
        offset = lambda n: len(text[:n].encode("utf-16-le")) // 2        # Qt counts UTF-16 units
        for n, over in runs:
            if over:
                cursor.setPosition(offset(at))
                cursor.setPosition(offset(at + n), QtGui.QTextCursor.KeepAnchor)
                cursor.mergeCharFormat(self._format(over))
            at += n
        block, group, kind_before = self.document().firstBlock(), None, 0
        for kind in lists:
            if not block.isValid():
                break
            if kind:
                c = QtGui.QTextCursor(block)
                if kind == kind_before and group is not None:
                    group.add(block)
                else:
                    group = c.createList(_LIST[kind])
            kind_before, block = kind, block.next()

    def _over(self, fmt):
        """What a fragment has that the box does not."""
        out, base = {}, self.base
        if fmt.hasProperty(QtGui.QTextFormat.FontWeight):
            out["b"] = fmt.fontWeight() >= QtGui.QFont.DemiBold
        if fmt.hasProperty(QtGui.QTextFormat.FontItalic):
            out["i"] = fmt.fontItalic()
        if fmt.hasProperty(QtGui.QTextFormat.FontUnderline) or fmt.hasProperty(QtGui.QTextFormat.TextUnderlineStyle):
            out["u"] = fmt.fontUnderline()
        if fmt.hasProperty(QtGui.QTextFormat.FontStrikeOut):
            out["s"] = fmt.fontStrikeOut()
        if fmt.hasProperty(QtGui.QTextFormat.ForegroundBrush):
            c = fmt.foreground().color()
            if c.rgb() != _hex(base["c"]).rgb():
                out["c"] = [c.redF(), c.greenF(), c.blueF()]
        if fmt.hasProperty(_SIZE):
            out["z"] = fmt.doubleProperty(_SIZE)
        if fmt.hasProperty(_FAMILY):
            out["f"] = fmt.stringProperty(_FAMILY)
        return {k: v for k, v in out.items() if k == "c" or v != base[k]}

    def export(self):
        """(words, runs, list kind of each paragraph) as markup_rich stores them."""
        chars, lists = [], []
        block = self.document().firstBlock()
        while block.isValid():
            if block.blockNumber():
                chars.append(("\n", {}))
            group = block.textList()
            kind = {v: k for k, v in _LIST.items()}.get(group.format().style(), 1) if group else 0
            lists.append(kind)
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                over = self._over(fragment.charFormat())
                for ch in fragment.text():
                    if ch in "\u2028\u2029":
                        chars.append(("\n", {}))
                        lists.append(0)
                    else:
                        chars.append((" " if ch == "\xa0" else ch, over))
                it += 1
            block = block.next()
        runs = []
        for _ch, over in chars:
            if runs and runs[-1][1] == over:
                runs[-1][0] += 1
            else:
                runs.append([1, over])
        return "".join(c for c, _o in chars), runs, lists

    def changed(self):
        return self.export() != self.original or self.box != self._box0

    def changed_format(self):
        """Whether the words or the box have any formatting of their own."""
        _text, runs, lists = self.export()
        return any(s for _n, s in runs) or any(lists) or self.box != self._box0

    # ---------- look ----------
    def set_scale(self, scale):
        """Show the text at the size it has on the page."""
        self.scale = scale
        font = QtGui.QFont(_QT_FAMILY[self.base["f"]][0])
        font.setStyleHint(_QT_FAMILY[self.base["f"]][1])
        font.setPixelSize(max(int(self.base["z"] * scale), 9))
        font.setBold(self.base["b"])
        font.setItalic(self.base["i"])
        self.document().setDefaultFont(font)
        self.document().setIndentWidth(max(self.base["z"] * scale * 1.5, 12))
        colour = _hex(self.base["c"])
        paper = "#404040" if colour.lightnessF() > 0.85 else "white"       # white text must be seen while typed
        self.setStyleSheet(f"QTextEdit#markupText {{border: 1px solid palette(highlight); border-radius: 2px;"
                           f" background: {paper}; color: {colour.name()};}}")
        cursor = QtGui.QTextCursor(self.document())
        sized = []
        block = self.document().firstBlock()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                f = it.fragment()
                if f.charFormat().hasProperty(_SIZE):
                    sized.append((f.position(), f.length(), f.charFormat().doubleProperty(_SIZE)))
                it += 1
            block = block.next()
        for at, n, z in sized:
            cursor.setPosition(at)
            cursor.setPosition(at + n, QtGui.QTextCursor.KeepAnchor)
            cursor.mergeCharFormat(self._format({"z": z}))
        self.show_box()

    def show_box(self):
        align = (Qt.AlignLeft, Qt.AlignHCenter, Qt.AlignRight)[self.box["align"]]
        cursor = QtGui.QTextCursor(self.document())
        cursor.select(QtGui.QTextCursor.Document)
        fmt = QtGui.QTextBlockFormat()
        fmt.setAlignment(align)
        fmt.setLineHeight(self.box["sp"] / 1.2 * 100, QtGui.QTextBlockFormat.ProportionalHeight)
        cursor.mergeBlockFormat(fmt)

    def set_box(self, key, value):
        self.box[key] = value
        self.show_box()

    # ---------- changing ----------
    def current(self):
        """The style at the cursor: the box's with the words' own."""
        return {**self.base, **self._over(self.currentCharFormat())}

    def style_selection(self, key, value):
        self.mergeCurrentCharFormat(self._format({key: value}))
        self.styles_changed.emit()

    def toggle(self, key):
        self.style_selection(key, not self.current()[key])

    def list_kind(self):
        group = self.textCursor().currentList()
        return 0 if group is None else {v: k for k, v in _LIST.items()}.get(group.format().style(), 1)

    def set_list(self, kind):
        """Bullets (1) or numbers (2) on the selected paragraphs; the same again takes them away."""
        cursor = self.textCursor()
        off = self.list_kind() == kind
        doc = self.document()
        first, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        cursor.beginEditBlock()
        block, group = first, None
        while block.isValid():
            old = block.textList()
            if old is not None:
                old.remove(block)
            c = QtGui.QTextCursor(block)
            fmt = c.blockFormat()
            fmt.setIndent(0)
            c.setBlockFormat(fmt)
            if not off:
                if group is None:
                    group = c.createList(_LIST[kind])
                else:
                    group.add(block)
            if block == last:
                break
            block = block.next()
        cursor.endEditBlock()
        self.styles_changed.emit()

    def event(self, ev):
        if ev.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) \
                and ev.modifiers() == Qt.ControlModifier and ev.key() in _KEYS:
            if ev.type() == QtCore.QEvent.KeyPress:
                self.toggle(_KEYS[ev.key()])
            ev.accept()
            return True
        return super().event(ev)


class FormatBar(W.QFrame):
    """Two rows of small controls above the editor. None of the buttons takes the keyboard from the text."""

    def __init__(self, parent, editor):
        super().__init__(parent)
        self.ed, editor.bar = editor, self
        self.setObjectName("formatBar")
        self.setFocusPolicy(Qt.ClickFocus)                # a click on a button leaves the keyboard in the text
        self.setFocusProxy(editor)
        self.setStyleSheet("#formatBar {background: palette(window); border: 1px solid palette(mid); border-radius: 4px;}"
                           " QToolButton {min-width: 20px; padding: 2px 3px;}")
        rows = W.QVBoxLayout(self)
        rows.setContentsMargins(4, 3, 4, 3)
        rows.setSpacing(3)
        one, two = W.QHBoxLayout(), W.QHBoxLayout()
        for row in (one, two):
            row.setSpacing(2)
            rows.addLayout(row)
        self.toggles = {}
        for key, label, tip in (("b", "B", "Bold (Ctrl+B)"), ("i", "I", "Italic (Ctrl+I)"),
                                ("u", "U", "Underline (Ctrl+U)"), ("s", "S", "Strikeout")):
            b = self._button(one, label, tip, lambda _=False, k=key: editor.toggle(k), check=True)
            f = b.font()
            f.setBold(key == "b")
            f.setItalic(key == "i")
            f.setUnderline(key == "u")
            f.setStrikeOut(key == "s")
            b.setFont(f)
            self.toggles[key] = b
        self.colour = self._button(one, "Colour", "Colour of the selected words", self._pick_colour)
        self.size = W.QDoubleSpinBox()
        self.size.setRange(1, 288)
        self.size.setDecimals(1)
        self.size.setSuffix(" pt")
        self.size.setKeyboardTracking(False)
        self.size.setToolTip("Size of the selected words")
        self.size.valueChanged.connect(lambda v: editor.style_selection("z", v))
        self.font_box = W.QComboBox()
        for key in ("helvetica", "times", "courier"):
            self.font_box.addItem(key.title(), key)
        self.font_box.setToolTip("Font of the selected words")
        self.font_box.activated.connect(lambda i: editor.style_selection("f", self.font_box.itemData(i)))
        one.addWidget(self.size)
        one.addWidget(self.font_box)
        one.addStretch()
        self.bullets = self._button(two, "• List", "Bulleted list", lambda: editor.set_list(1), check=True)
        self.numbers = self._button(two, "1. List", "Numbered list", lambda: editor.set_list(2), check=True)
        self.align = self._choice(two, "align", ("Left", "Center", "Right"), "Alignment")
        self.spacing = self._choice(two, "sp", ("1.0 lines", "1.2 lines", "1.5 lines", "2.0 lines"),
                                    "Line spacing", (1.0, 1.2, 1.5, 2.0))
        self.valign = self._choice(two, "va", ("Top", "Middle", "Bottom"), "Vertical alignment")
        self.margin = W.QSpinBox()
        self.margin.setRange(0, 72)
        self.margin.setPrefix("Margin ")
        self.margin.setKeyboardTracking(False)
        self.margin.setToolTip("Space inside the edge of the box, in points")
        self.margin.setValue(round(editor.box["m"]))
        self.margin.valueChanged.connect(lambda v: editor.set_box("m", float(v)))
        two.addWidget(self.margin)
        two.addStretch()
        editor.styles_changed.connect(self.sync)
        self.sync()
        self.adjustSize()

    def _button(self, row, label, tip, fn, *, check=False):
        b = W.QToolButton(text=label)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        b.setFocusPolicy(Qt.NoFocus)
        b.setCheckable(check)
        b.clicked.connect(fn)
        row.addWidget(b)
        return b

    def _choice(self, row, key, labels, tip, values=None):
        box = W.QComboBox()
        values = values or range(len(labels))
        for label, value in zip(labels, values):
            box.addItem(label, value)
        if box.findData(self.ed.box[key]) < 0:
            box.addItem(f"{self.ed.box[key]:g} lines", self.ed.box[key])
        box.setCurrentIndex(box.findData(self.ed.box[key]))
        box.setToolTip(tip)
        box.setAccessibleName(tip)
        box.activated.connect(lambda i: (self.ed.set_box(key, box.itemData(i)), self.ed.setFocus()))
        row.addWidget(box)
        return box

    def _pick_colour(self):
        was = self.ed.current()["c"]
        colour = W.QColorDialog.getColor(_hex(was), self, "Text colour")
        if colour.isValid():
            self.ed.style_selection("c", [colour.redF(), colour.greenF(), colour.blueF()])
        self.ed.setFocus()

    def sync(self):
        """Show what the words at the cursor have."""
        s = self.ed.current()
        for key, button in self.toggles.items():
            button.setChecked(s[key])
        for box, value in ((self.size, s["z"]),):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.font_box.setCurrentIndex(self.font_box.findData(s["f"]))
        kind = self.ed.list_kind()
        self.bullets.setChecked(kind == 1)
        self.numbers.setChecked(kind == 2)
        swatch = QtGui.QPixmap(12, 12)
        swatch.fill(_hex(s["c"]))
        self.colour.setIcon(QtGui.QIcon(swatch))
        self.colour.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

    def mousePressEvent(self, ev):
        ev.accept()                      # a press between the controls is not a press on the page

    def mouseReleaseEvent(self, ev):
        ev.accept()

    def holds(self, widget):
        return widget is not None and (widget in (self, self.ed) or self.isAncestorOf(widget))


def editor(parent, state):
    ed = RichEditor(parent, state)
    ed._box0 = dict(ed.box)
    return ed


def commit(markup, ed):
    """Write what the editor holds to the markup."""
    text, runs, lists = ed.export()
    mr.apply(markup, text, runs, lists, ed.box["sp"], ed.box["va"], ed.box["m"],
             align=("left", "center", "right")[ed.box["align"]] if ed.box["align"] != ed._box0["align"] else None)
