"""The Qt binding of the running program: PySide6 in the Qt Quick interface, PyQt5 in the classic one. Modules that
serve both import Qt from here. The two must never be loaded in one process, so the one already loaded decides."""
import sys

if "PySide6" in sys.modules:
    from PySide6 import QtCore, QtGui, QtNetwork, QtPrintSupport, QtWidgets
    Signal, Slot = QtCore.Signal, QtCore.Slot
else:
    from PyQt5 import QtCore, QtGui, QtNetwork, QtPrintSupport, QtWidgets
    Signal, Slot = QtCore.pyqtSignal, QtCore.pyqtSlot

__all__ = ["QtCore", "QtGui", "QtNetwork", "QtPrintSupport", "QtWidgets", "Signal", "Slot"]
