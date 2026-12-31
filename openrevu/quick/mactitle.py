"""macOS: the title is not drawn in the title bar, where the tabs are.

Qt has no setting for it, so the window is asked directly. It keeps its name for Mission Control and screen readers.
"""
import ctypes

from PySide6.QtGui import QGuiApplication

HIDDEN = 1                                               # NSWindowTitleHidden


def _native(window):
    """(the NSWindow, a function that sends it a message), or None where windows are not macOS ones."""
    if QGuiApplication.platformName() != "cocoa":
        return None
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]

    def send(target, message, result=None, *numbers):
        kinds = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_long] * len(numbers)
        call = ctypes.CFUNCTYPE(result, *kinds)(("objc_msgSend", objc))
        return call(target, objc.sel_registerName(message), *numbers)

    native = send(int(window.winId()), b"window", ctypes.c_void_p)       # winId is the NSView
    return (native, send) if native else None


def hide(window):
    found = _native(window)
    if found:
        native, send = found
        send(native, b"setTitleVisibility:", None, HIDDEN)


def hidden(window) -> bool:
    found = _native(window)
    return bool(found) and found[1](found[0], b"titleVisibility", ctypes.c_long) == HIDDEN
