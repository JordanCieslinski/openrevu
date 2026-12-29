"""The Rotation field of the Properties panel."""
from __future__ import annotations

from PyQt5 import QtWidgets as W

from . import arrange, turn


def field(window) -> W.QDoubleSpinBox:
    spin = W.QDoubleSpinBox(minimum=-360, maximum=360, decimals=2, suffix="°")
    spin.setKeyboardTracking(False)
    spin.setAccessibleName("Rotation")
    spin.setToolTip("Degrees clockwise")
    spin.valueChanged.connect(lambda v: apply(window, v))
    return spin


def apply(window, degrees):
    window._prop(lambda m: arrange.set_rotation(m.d, m, degrees))
    if len(window.units()) == 1:
        load(window, window.units())                 # -90 reads as 270; a refused value goes back


def offered(m) -> bool:
    """Whether the field is shown. A markup that refuses to turn keeps it, so that the reason can be said."""
    if m.kind not in turn.BOXED and m.kind not in ("Line", "PolyLine", "Polygon", "Ink"):
        return False
    found = m.measurement()
    return not (m.is_cutout or found and (found[0] == "count" or m.kind == "Circle" and found[0] != "area"))


def load(window, units):
    spin = window.p_turn
    spin.blockSignals(True)
    values = [arrange.rotation(m) for m in units]
    if len(units) > 1:
        window._mixed_spin(spin, values)
    else:
        if spin.property("low") is not None:
            spin.setSpecialValueText("")
            spin.setMinimum(spin.property("low"))
        spin.setValue(values[0])
    spin.blockSignals(False)
