"""Measurement properties in the Properties panel and right-click menu, the document's units, and the
polylength and wall area tools."""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets as W

from . import quantities as q
from ._util import undo_step
from .core import UNITS, Markup, parse_length

Qt = QtCore.Qt
DOCUMENT = "Document default"
_UNIT_HINT = {("ft", "area"): " (SF)", ("yd", "area"): " (SY)", ("ft", "volume"): " (CF)", ("yd", "volume"): " (CY)"}


def _unit_combo(dimension, first):
    combo = W.QComboBox()
    combo.addItem(first, None)
    for unit in q.CHOICES[dimension]:
        combo.addItem(q.unit_text(dimension, unit) + _UNIT_HINT.get((unit, dimension), ""), unit)
    return combo


def _precision_combo(first):
    combo = W.QComboBox()
    combo.addItem(first, None)
    for n in range(q.MAX_PRECISION + 1):
        combo.addItem(f"{n} decimals", n)
    return combo


def _select(combo, data):
    combo.setCurrentIndex(max(0, combo.findData(data)))


def _length_unit(m):
    """The unit that depths, rises and drops of this measurement are shown and typed in."""
    natural = m.measurement()[2]
    return (q.props(m).get("units", {}).get("length") or q.document_units(m.d).get("length")
            or (natural if natural in UNITS else "ft"))


def _area_unit(m):
    natural = m.measurement()[2]
    return (q.props(m).get("units", {}).get("area") or q.document_units(m.d).get("area")
            or (natural if natural in UNITS else "ft"))


def _inches(text, unit):
    """A typed length as inches, or None when blank."""
    return parse_length(text, unit) / UNITS[unit] if text.strip() else None


def _square_inches(text, unit):
    t = text.strip()
    for tail in (q.unit_text("area", unit), q.unit_text("area", unit, True)):
        t = t.removesuffix(tail).strip()
    if not t:
        return None
    try:
        value = float(t.replace(",", ""))
    except ValueError:
        raise ValueError(f"type the openings as an area in {q.unit_text('area', unit)}, e.g. 21") from None
    if not 0 <= value < 1e12:
        raise ValueError("the openings are an area of zero or more")
    return value / q.per_inch(unit, 2) or None


def _depth_inches(m):
    r = m.measurement()
    if r[0] == "volume":
        stored = q.volume_depth(m)
        return stored / UNITS[r[2]] if stored and r[2] in UNITS else None
    return q.props(m).get("depth_in")


def _length_text(inches, unit):
    return "" if not inches else f"{inches * UNITS[unit]:.10g} {unit}"


class MeasureProps(W.QWidget):
    """The rows of the Properties panel for the selected measurement. Each change is one undo step."""

    def __init__(self, window):
        super().__init__()
        self.window, self.xref = window, None
        form = self.form = W.QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.values = W.QLabel()
        self.values.setWordWrap(True)
        self.values.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow(self.values)
        self.texts = {}
        for key, label, hint in (("depth", "Depth / height", "e.g. 8' or 4\""), ("slope", "Slope", "6:12, 25% or 30°"),
                                 ("rise", "Rise", "added to the length"), ("drop", "Drop", "added to the length"),
                                 ("openings", "Openings", "area, each side")):
            edit = self.texts[key] = W.QLineEdit(placeholderText=hint)
            edit.setAccessibleName(label)
            edit.editingFinished.connect(lambda key=key: self._typed(key))
            form.addRow(label, edit)
        self.sides = W.QComboBox()
        self.sides.addItem("One side", 1)
        self.sides.addItem("Both sides", 2)
        self.sides.activated.connect(lambda i: self._apply(sides=self.sides.itemData(i)))
        self.main = W.QComboBox()
        self.main.activated.connect(lambda i: self._apply(main=self.main.itemData(i)))
        form.addRow("Wall sides", self.sides)
        form.addRow("Total as", self.main)
        self.units = {}
        for dimension in q.CHOICES:
            combo = self.units[dimension] = _unit_combo(dimension, DOCUMENT)
            combo.activated.connect(lambda i, k=dimension: self._apply(units={k: self.units[k].itemData(i)}))
            form.addRow(f"{dimension.capitalize()} unit", combo)
        self.precision = _precision_combo(DOCUMENT)
        self.precision.activated.connect(lambda i: self._apply(precision=self.precision.itemData(i)))
        form.addRow("Precision", self.precision)
        self.label = W.QCheckBox("Show label")
        self.label.clicked.connect(lambda on: self._apply(label=on))
        form.addRow("", self.label)
        self.show_button = W.QToolButton(text="Label shows", popupMode=W.QToolButton.InstantPopup)
        self.show_menu = W.QMenu(self.show_button)
        self.show_button.setMenu(self.show_menu)
        form.addRow("", self.show_button)
        self.load(None)

    def _row(self, widget, on):
        widget.setVisible(on)
        label = self.form.labelForField(widget)
        if label:
            label.setVisible(on)

    def load(self, m):
        r = m.measurement() if m is not None else None
        if not r or r[0] not in q.DIMS:
            self.xref = None
            return self.setVisible(False)
        kind = r[0]
        self.xref = m.xref
        p = q.props(m)
        values = q.quantities(m)
        editable = kind in q.EDITABLE
        unit = _length_unit(m)
        area_unit = _area_unit(m)
        openings = p.get("openings_sq_in")
        texts = {"depth": _length_text(_depth_inches(m), unit) if editable else "",
                 "slope": q.slope_text(p), "rise": _length_text(p.get("rise_in"), unit),
                 "drop": _length_text(p.get("drop_in"), unit),
                 "openings": f"{openings * q.per_inch(area_unit, 2):.10g}" if openings else ""}
        for key, edit in self.texts.items():
            edit.setText(texts[key])
            edit.setProperty("loaded", texts[key])
        self.values.setText("<br>".join(
            f"{name.capitalize()}: {q.fmt(m.d, name, v, u, q.precision(m, u))}" for name, (v, u) in values.items()))
        self._row(self.texts["depth"], editable)
        self._row(self.texts["slope"], kind in ("length", "perimeter", "area"))
        self._row(self.texts["rise"], kind == "length")
        self._row(self.texts["drop"], kind == "length")
        walls = editable and _depth_inches(m) is not None
        self._row(self.texts["openings"], walls)
        self.form.labelForField(self.texts["openings"]).setText(f"Openings ({q.unit_text('area', area_unit, q.names(m.d))})")
        self._row(self.sides, walls)
        _select(self.sides, p.get("sides", 1))
        self.main.clear()
        for name in values:
            self.main.addItem(name.capitalize(), name)
        _select(self.main, next(iter(values)))
        self._row(self.main, len(values) > 1)
        dims = {q.DIMS[name] for name in values}
        for dimension, combo in self.units.items():
            self._row(combo, q.DIMENSION_NAMES[1] == dimension and 1 in dims or
                      dimension == "area" and 2 in dims or dimension == "volume" and 3 in dims)
            _select(combo, p.get("units", {}).get(dimension))
        _select(self.precision, p.get("precision"))
        self.label.setChecked(any(c.subject == "Label" for c in m._children_markups()))
        self.show_menu.clear()
        shown = [n for n in p.get("show", ()) if n in values] or [next(iter(values))]
        for name in values:
            action = self.show_menu.addAction(name.capitalize())
            action.setCheckable(True)
            action.setChecked(name in shown)
            action.setData(name)
            action.triggered.connect(self._show_changed)
        self._row(self.show_button, len(values) > 1 and self.label.isChecked())
        self.setVisible(True)

    def _markup(self):
        m = self.window._selected()
        return m if m is not None and m.xref == self.xref else None

    def _apply(self, **changes):
        if self._markup() is None:
            return
        self.window._prop(lambda m: q.set_properties(m, **changes))

    def _show_changed(self):
        self._apply(show=[a.data() for a in self.show_menu.actions() if a.isChecked()])

    def _typed(self, key):
        edit, m = self.texts[key], self._markup()
        text = edit.text()
        if m is None or text == edit.property("loaded"):
            return                      # editingFinished also fires when the field only loses the focus
        edit.setProperty("loaded", text)
        try:
            if key == "slope":
                changes = {"slope": text}
            elif key == "openings":
                changes = {"openings_sq_in": _square_inches(text, _area_unit(m))}
            else:
                changes = {{"depth": "depth_in", "rise": "rise_in", "drop": "drop_in"}[key]:
                           _inches(text, _length_unit(m))}
        except ValueError as e:
            self.window.statusBar().showMessage(str(e))
            return self.load(m)
        self._apply(**changes)


def context_actions(window, menu, markup):
    """The Measurement submenu of a measurement's right-click menu."""
    r = markup.measurement()
    if not r or r[0] not in q.DIMS:
        return
    sub = menu.addMenu("Measurement")

    def change(**changes):
        kinds = q.DIMS if changes.keys() <= {"units", "precision", "label"} else q.EDITABLE
        window._prop(lambda m: q.set_properties(m, **changes),
                     applies=lambda m: (m.measurement() or ("",))[0] in kinds)

    def ask(title, key, current, convert):
        text, ok = W.QInputDialog.getText(window, title, f"{title}:", text=current)
        if not ok:
            return
        try:
            value = convert(text)
        except ValueError as e:
            return window.statusBar().showMessage(str(e))
        change(**{key: value})

    if r[0] in q.EDITABLE:
        unit = _length_unit(markup)
        sub.addAction("Depth / height…").triggered.connect(lambda: ask(
            "Depth or height", "depth_in", _length_text(_depth_inches(markup), unit), lambda t: _inches(t, unit)))
        if r[0] != "volume":
            sub.addAction("Slope…").triggered.connect(lambda: ask(
                "Slope (6:12, 25% or 30°)", "slope", q.slope_text(q.props(markup)), str))
    values = q.quantities(markup)
    if len(values) > 1:
        totals = sub.addMenu("Total as")
        current = next(iter(values))
        for name in values:
            a = totals.addAction(name.capitalize())
            a.setCheckable(True)
            a.setChecked(name == current)
            a.triggered.connect(lambda _=False, n=name: change(main=n))
    label = sub.addAction("Show label")
    label.setCheckable(True)
    label.setChecked(any(c.subject == "Label" for c in markup._children_markups()))
    label.triggered.connect(lambda on: change(label=on))
    sub.addSeparator()
    sub.addAction("Units and precision…").triggered.connect(lambda: units_dialog(window))


class UnitsDialog(W.QDialog):
    def __init__(self, window, doc):
        super().__init__(window, windowTitle="Units and precision")
        current = q.document_units(doc)
        form = W.QFormLayout(self)
        note = W.QLabel("How quantities are shown in this document. The measured quantities do not change. "
                        "A measurement with its own unit keeps it.")
        note.setWordWrap(True)
        form.addRow(note)
        self.units = {}
        for dimension in q.CHOICES:
            combo = self.units[dimension] = _unit_combo(dimension, "Same as the drawing scale")
            _select(combo, current.get(dimension))
            form.addRow(dimension.capitalize(), combo)
        self.precision = _precision_combo("2 decimals (acres 4)")
        _select(self.precision, current.get("precision"))
        form.addRow("Precision", self.precision)
        self.names = W.QCheckBox("Write SF, SY, CF and CY instead of ft², yd², ft³ and yd³",
                                 checked=current.get("names", False))
        self.columns = W.QCheckBox("List every quantity of a measurement as a column",
                                   checked=current.get("columns", False))
        form.addRow(self.names)
        form.addRow(self.columns)
        bar = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        bar.accepted.connect(self.accept)
        bar.rejected.connect(self.reject)
        form.addRow(bar)

    def chosen(self) -> dict:
        return dict({k: c.currentData() for k, c in self.units.items()}, precision=self.precision.currentData(),
                    names=self.names.isChecked(), columns=self.columns.isChecked())


def units_dialog(window):
    if not window._need_doc():
        return
    doc = window.doc
    dialog = UnitsDialog(window, doc)
    if dialog.exec_() == W.QDialog.Accepted and window.doc is doc:
        window._run(q.set_document_units, doc, **dialog.chosen())
    dialog.deleteLater()


# ---------- the polylength and wall area tools ----------
RUN_TOOLS = {"Polylength", "WallArea"}


def add_run(doc, tool, pno, pts, height=None):
    """An open run of two or more points: a polylength, or a wall of `height` (in the unit of the scale)."""
    wall = tool == "WallArea"
    with undo_step(doc):
        annot, _ = doc.add_length(pno, pts, subject="Wall area" if wall else "Polylength")
        xref = annot.xref
        if wall:
            m = Markup(annot, pno, doc._page(pno), doc)
            unit = m.measurement()[2]
            q.set_properties(m, depth_in=height / UNITS[unit], main="wall area")
    return next(m for m in doc.markups(page_no=pno) if m.xref == xref)
