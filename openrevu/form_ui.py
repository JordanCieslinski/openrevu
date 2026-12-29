"""Qt pieces for filling and editing forms. A canvas drives one FormController per document.

    ctl = FormController(doc, viewport, to_widget, zoom=lambda: canvas.zoom, parent=canvas)
        to_widget(pno, fitz.Rect) -> QRect maps a visual page rect into `viewport` coordinates
    ctl.changed.connect(redraw)        the document changed: render the page again, refresh undo/modified
    ctl.error.connect(show_message)    a value was refused; the editor stays open
    ctl.navigated.connect(scroll_to)   Field about to be edited by Tab: make it visible now
    ctl.activated.connect(...)         a button or signature field was clicked

In the canvas:
    mousePressEvent (hand/select tool)  if ctl.click(pno, page_point): return
    after zoom, scroll or re-render     ctl.reposition()
    paintEvent, after the page          paint_highlights(painter, ctl.fields(pno), rect_of, self.palette())
Before save, export, print, undo, redo, tab switch, close and outside (Claude) writes:
    if not ctl.commit(): abort          True when nothing is pending; False if the value was refused
    ctl.editing                         True while a value is being typed
A pending edit is dropped, never written, if the document was reloaded under it (undo, redo, save).
"""
from __future__ import annotations

import pymupdf as fitz  # PyMuPDF
from PyQt5 import QtCore, QtGui
from PyQt5 import QtWidgets as W

from . import forms

Qt = QtCore.Qt
_STYLE = ("QLineEdit, QPlainTextEdit, QListWidget, QComboBox {border: 1px solid palette(highlight);"
          " border-radius: 2px; padding: 0 1px; background: white; color: black;}")   # paper, in either theme


class EditorSignals(QtCore.QObject):
    """Keys and focus of an in-place editor, as `editor.signals`."""
    commit = QtCore.pyqtSignal()
    cancel = QtCore.pyqtSignal()
    next = QtCore.pyqtSignal()
    previous = QtCore.pyqtSignal()

    def __init__(self, editor, multiline=False):
        super().__init__(editor)
        self.multiline = multiline
        self.holds = lambda widget: False          # controls that belong to the editor
        editor.installEventFilter(self)
        if isinstance(editor, W.QComboBox) and editor.isEditable():
            editor.lineEdit().installEventFilter(self)

    def eventFilter(self, obj, e):
        t = e.type()
        if t in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride):
            key = e.key()
            enter = key in (Qt.Key_Return, Qt.Key_Enter)
            if enter and self.multiline and not e.modifiers() & Qt.ControlModifier:
                return False
            sig = (self.cancel if key == Qt.Key_Escape else self.commit if enter else
                   self.next if key == Qt.Key_Tab else self.previous if key == Qt.Key_Backtab else None)
            if sig is None:
                # a list or dropdown does not claim letters itself, so "R" would pick the Rectangle tool
                if t == QtCore.QEvent.ShortcutOverride and e.text().isprintable() and e.text() \
                        and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
                    e.accept()
                    return True
                return False
            if t == QtCore.QEvent.ShortcutOverride:  # keep window shortcuts from taking the key
                e.accept()
            else:
                sig.emit()
            return True
        # a popup (combo list, context menu) or another window taking over is not leaving the field
        if t == QtCore.QEvent.FocusOut and e.reason() not in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason) \
                and not self.holds(W.QApplication.focusWidget()):
            self.commit.emit()
        return False


def editor_for(field: forms.Field, parent=None, zoom: float = 1.0):
    """An in-place editor sized for the field at this zoom, or None (checkbox, radio, button, signature).
    It has `signals` (EditorSignals) and `value()`."""
    if field.kind not in ("text", "combo", "list"):
        return None
    align = (Qt.AlignLeft, Qt.AlignHCenter, Qt.AlignRight)[field.align if field.align in (0, 1, 2) else 0]
    multiline = field.kind == "text" and field.multiline
    if multiline:
        ed = W.QPlainTextEdit(parent)
        ed.setPlainText(field.value)
        option = ed.document().defaultTextOption()
        option.setAlignment(align)
        ed.document().setDefaultTextOption(option)
        ed.setFrameShape(W.QFrame.NoFrame)
        ed.document().setDocumentMargin(1)

        def limit():
            if field.max_length and len(ed.toPlainText()) > field.max_length:
                cursor = ed.textCursor()
                pos = cursor.position()
                ed.setPlainText(ed.toPlainText()[:field.max_length])
                cursor.setPosition(min(pos, field.max_length))
                ed.setTextCursor(cursor)

        ed.textChanged.connect(limit)
        ed.value = ed.toPlainText
    elif field.kind == "text":
        ed = W.QLineEdit(parent)
        if field.max_length:
            ed.setMaxLength(field.max_length)
        if field.password:
            ed.setEchoMode(W.QLineEdit.Password)
        ed.setAlignment(align | Qt.AlignVCenter)
        ed.setText(field.value)
        ed.selectAll()
        ed.value = ed.text
    elif field.kind == "combo":
        ed = W.QComboBox(parent)
        for label, export in field.choices:
            ed.addItem(label, export)
        ed.setEditable(field.editable)
        i = ed.findData(field.value)
        ed.setCurrentIndex(i)
        if field.editable:
            ed.setInsertPolicy(W.QComboBox.NoInsert)
            if i < 0:
                ed.setEditText(field.value)

        def value():
            i = ed.currentIndex()
            if field.editable and (i < 0 or ed.currentText() != ed.itemText(i)):
                return ed.currentText()
            return ed.itemData(i) if i >= 0 else ""

        ed.value = value
    else:
        ed = W.QListWidget(parent)
        chosen = field.value if isinstance(field.value, tuple) else (field.value,)
        ed.setSelectionMode(W.QAbstractItemView.MultiSelection if field.multiselect
                            else W.QAbstractItemView.SingleSelection)
        for label, export in field.choices:
            item = W.QListWidgetItem(label, ed)
            item.setData(Qt.UserRole, export)
            if export in chosen:
                item.setSelected(True)
                if not field.multiselect:
                    ed.setCurrentItem(item)

        def value():
            picked = [ed.item(i).data(Qt.UserRole) for i in range(ed.count()) if ed.item(i).isSelected()]
            return tuple(picked) if field.multiselect else picked[0] if picked else ""

        ed.value = value
    ed.setStyleSheet(_STYLE)
    if field.tooltip:
        ed.setToolTip(Qt.convertFromPlainText(field.tooltip))  # text from the PDF is never markup
    ed.signals = EditorSignals(ed, multiline)
    _size(ed, field, zoom)
    return ed


def _size(ed, field, zoom):
    r = fitz.Rect(field.rect)
    pt = field.font_size or (12 if field.kind == "list" or field.kind == "text" and field.multiline
                             else min(24, r.height * 0.8))     # about what the page rendering does with "auto"
    font = ed.font()
    font.setPixelSize(max(int(pt * zoom), 6))
    ed.setFont(font)
    ed.resize(max(int(r.width * zoom), 12), max(int(r.height * zoom), 12))


class _Marker(W.QWidget):
    """Keyboard focus on a checkbox or radio button reached with Tab: Space toggles it."""
    toggled = QtCore.pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.signals = EditorSignals(self)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Space:
            self.toggled.emit()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):
        self.toggled.emit()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setPen(QtGui.QPen(self.palette().color(QtGui.QPalette.Highlight), 2))
        p.drawRect(self.rect().adjusted(1, 1, -1, -1))


class FormController(QtCore.QObject):
    changed = QtCore.pyqtSignal()
    error = QtCore.pyqtSignal(str)
    navigated = QtCore.pyqtSignal(object)
    activated = QtCore.pyqtSignal(object)

    def __init__(self, document, viewport, to_widget, zoom=lambda: 1.0, parent=None):
        super().__init__(parent)
        self.doc, self.viewport, self.to_widget, self.zoom = document, viewport, to_widget, zoom
        self.editor = None
        self.field = None  # the field being edited or focused
        self._gen = self._start = None
        self._listed = (None, [])

    def fields(self, pno=None):
        """forms.fields, listed once per document change: cheap enough to call while painting."""
        stamp = self.doc.generation, self.doc.revision
        if self._listed[0] != stamp:
            self._listed = stamp, forms.fields(self.doc)
        return [f for f in self._listed[1] if pno is None or f.page == pno]

    @property
    def editing(self) -> bool:
        self._drop_stale()
        return self.editor is not None and not isinstance(self.editor, _Marker)

    def hit(self, pno, point):
        inside = [f for f in self.fields(pno) if not f.hidden and fitz.Point(point) in fitz.Rect(f.rect)]
        return inside[-1] if inside else None

    def click(self, pno, point) -> bool:
        """A click on the page. False if there is no field there (a pending edit is committed first)."""
        field = self.hit(pno, point)
        if not self.commit():
            return True
        if field is None:
            self.cancel()
            return False
        if field.kind in ("button", "signature"):
            self.activated.emit(field)
        elif not field.readonly:
            field = self._current(field)  # the commit may have changed it
            if field is None:
                return True
            if field.kind in forms.TOGGLES:
                self._apply(lambda: forms.toggle(self.doc, field))
            else:
                self.begin(field)
        return True

    def begin(self, field) -> bool:
        if not self.commit():
            return False
        self.cancel()
        field = self._current(field)
        if field is None or field.readonly or field.kind in ("button", "signature"):
            return False
        if field.kind in forms.TOGGLES:
            ed = _Marker(self.viewport)
            ed.toggled.connect(self._toggle_current)
        else:
            ed = editor_for(field, self.viewport, self.zoom())
            self._start = ed.value()
        s = ed.signals
        s.commit.connect(self.commit)
        s.cancel.connect(self.cancel)
        s.next.connect(self.next)
        s.previous.connect(self.previous)
        self.editor, self.field, self._gen = ed, field, self.doc.generation
        self.reposition()
        ed.show()
        ed.setFocus(Qt.OtherFocusReason)
        return True

    def reposition(self):
        """Call after zoom, scroll or a new page render."""
        self._drop_stale()
        if self.editor is None:
            return
        rect = self.to_widget(self.field.page, fitz.Rect(self.field.rect))
        if not isinstance(self.editor, _Marker):
            _size(self.editor, self.field, self.zoom())
            if self.field.kind == "list":
                rect.setHeight(max(rect.height(), 60))
        self.editor.setGeometry(rect)

    def commit(self) -> bool:
        """Write the pending value. True if nothing is left pending; False if it was refused."""
        self._drop_stale()
        if not self.editing:
            return True
        value = self.editor.value()
        if value == self._start:  # untouched: never overwrite a value someone else set meanwhile
            self.cancel()
            return True
        field = self._current(self.field)
        if field is None:
            self.cancel()
            return True
        editor = self.editor
        self.editor = None  # hiding the editor sends FocusOut, which must not commit again
        try:
            changed = self._apply(lambda: forms.set_value(self.doc, field, value))
        finally:
            self.editor = editor
        if changed is None:
            return False
        self.cancel()
        return True

    def cancel(self):
        ed, self.editor, self.field = self.editor, None, None
        if ed is not None:
            ed.signals.blockSignals(True)  # its late FocusOut must not commit the next editor
            if ed.isAncestorOf(W.QApplication.focusWidget()) or ed is W.QApplication.focusWidget():
                self.viewport.setFocus(Qt.OtherFocusReason)
            ed.hide()
            ed.deleteLater()

    def next(self):
        self._step(1)

    def previous(self):
        self._step(-1)

    def _step(self, delta):
        here = self.field
        if not self.commit():
            return
        order = [f for f in self.fields() if f.kind not in ("button", "signature") and not f.hidden
                 and (not f.readonly or here and f.key == here.key)]
        if not order:
            return self.cancel()
        at = next((i for i, f in enumerate(order) if here and f.key == here.key), -1 if delta > 0 else 0)
        for n in range(1, len(order) + 1):
            f = order[(at + delta * n) % len(order)]
            if not f.readonly:
                self.cancel()
                self.navigated.emit(f)
                self.begin(f)
                return

    def _toggle_current(self):
        field = self._current(self.field)
        if field is not None:
            self._apply(lambda: forms.toggle(self.doc, field))

    def _current(self, field):
        try:
            return forms.resolve(self.doc, field) if field is not None else None
        except KeyError:
            return None

    def _apply(self, change):
        """Run a change. None if it was refused."""
        revision = self.doc.revision
        try:
            change()
        except (ValueError, KeyError, RuntimeError, PermissionError) as e:
            self.error.emit(str(e))
            return None
        if self.doc.revision != revision:
            self.changed.emit()
        return True

    def _drop_stale(self):
        if self.editor is not None and self._gen != self.doc.generation:
            self.cancel()


def paint_highlights(painter, fields, rect_of, palette):
    """Tint fillable fields; required ones also get an outline. rect_of(field) -> QRect or QRectF."""
    colour = QtGui.QColor(palette.color(QtGui.QPalette.Highlight))
    painter.save()
    for f in fields:
        if f.readonly or f.hidden:
            continue
        r = QtCore.QRectF(rect_of(f))
        colour.setAlpha(55 if f.required else 28)
        painter.fillRect(r, colour)
        if f.required:
            colour.setAlpha(255)
            painter.setPen(QtGui.QPen(colour, 1.5))
            painter.drawRect(r.adjusted(0.75, 0.75, -0.75, -0.75))
    painter.restore()


_FLAG_LABELS = (("readonly", "Read only", forms.KINDS), ("required", "Required", forms.KINDS),
                ("multiline", "Multiple lines", ("text",)), ("password", "Password", ("text",)),
                ("comb", "Comb (one box per character)", ("text",)),
                ("editable", "Allow custom text", ("combo",)), ("multiselect", "Select several", ("list",)))


class FieldPropertiesDialog(W.QDialog):
    """Properties of one field. `changes()` is what to pass to forms.update_field; with a document,
    OK applies it and stays open if it is refused."""

    def __init__(self, field: forms.Field, parent=None, doc=None):
        super().__init__(parent)
        self.field, self.doc = field, doc
        self.setWindowTitle(f"{forms.TYPE_NAMES[field.kind]} field properties")
        form = W.QFormLayout(self)
        self.name = W.QLineEdit(field.name)
        self.tooltip = W.QLineEdit(field.tooltip)
        form.addRow("Name", self.name)
        form.addRow("Tooltip", self.tooltip)
        self.flags = {}
        for key, label, kinds in _FLAG_LABELS:
            if field.kind in kinds:
                self.flags[key] = box = W.QCheckBox(label)
                box.setChecked(getattr(field, key))
                form.addRow("", box)
        self.max_length = self.font_size = self.align = self.choices = self.default = None
        if field.kind == "text":
            self.max_length = W.QSpinBox()
            self.max_length.setRange(0, 100000)
            self.max_length.setSpecialValueText("No limit")
            self.max_length.setValue(field.max_length)
            form.addRow("Max length", self.max_length)
        if field.kind in ("text", "combo", "list"):
            self.font_size = W.QDoubleSpinBox()
            self.font_size.setRange(0, 144)
            self.font_size.setSpecialValueText("Auto")
            self.font_size.setValue(field.font_size)
            form.addRow("Font size", self.font_size)
        if field.kind == "text":
            self.align = W.QComboBox()
            self.align.addItems(["Left", "Center", "Right"])
            self.align.setCurrentIndex(field.align)
            form.addRow("Alignment", self.align)
        if field.kind in ("combo", "list"):
            self.choices = W.QPlainTextEdit("\n".join(a if a == b else f"{a} | {b}" for a, b in field.choices))
            self.choices.setTabChangesFocus(True)
            self.choices.setPlaceholderText("One choice per line, or: label | exported value")
            form.addRow("Choices", self.choices)
        if field.kind in forms.TOGGLES:
            self.default = W.QCheckBox("Checked by default")
            self.default.setChecked(field.default == field.on_state)
            form.addRow("", self.default)
        elif field.kind not in ("button", "signature"):
            text = "; ".join(field.default) if isinstance(field.default, tuple) else field.default
            self.default = W.QLineEdit(text)
            form.addRow("Default value", self.default)
        self._initial = self._read()
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _read(self):
        out = {"name": self.name.text().strip(), "tooltip": self.tooltip.text()}
        out.update({k: b.isChecked() for k, b in self.flags.items()})
        if self.max_length is not None:
            out["max_length"] = self.max_length.value()
        if self.font_size is not None:
            out["font_size"] = self.font_size.value()
        if self.align is not None:
            out["align"] = self.align.currentIndex()
        if self.choices is not None:
            pairs = []
            for line in self.choices.toPlainText().splitlines():
                label, sep, export = (s.strip() for s in line.partition("|"))
                if label:
                    pairs.append((label, export if sep and export else label))
            out["choices"] = tuple(pairs)
        if self.field.kind in forms.TOGGLES:
            out["default"] = self.field.on_state if self.default.isChecked() else "Off"
        elif self.default is not None:
            text = self.default.text()
            out["default"] = tuple(s.strip() for s in text.split(";") if s.strip()) \
                if self.field.kind == "list" and self.field.multiselect else text
        return out

    def changes(self) -> dict:
        return {k: v for k, v in self._read().items() if v != self._initial[k]}

    def accept(self):
        if self.doc is not None:
            try:
                self.field = forms.update_field(self.doc, self.field, **self.changes())
            except (ValueError, KeyError) as e:
                W.QMessageBox.warning(self, "Field properties", str(e))
                return
        super().accept()


def edit_properties(doc, field, parent=None):
    """Show the dialog and apply it. Returns the updated Field, or None if cancelled."""
    dlg = FieldPropertiesDialog(field, parent, doc)
    result = dlg.field if dlg.exec_() == W.QDialog.Accepted else None
    dlg.deleteLater()
    return result
