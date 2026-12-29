"""How the panes and windows are laid out, to be put back later.

A profile keeps the shape alone and arranges whatever is open in it. The session keeps the files too: it is
written on quitting a split or detached arrangement and read at the next start that names no file. Both are plain
JSON, checked when they are read: a profile file is someone else's."""
from __future__ import annotations

import json
import os

from PyQt5 import QtCore, sip

from .split_view import MAX_PANES, leaves

PREF = "session"
MAX_TABS = 50                   # of one pane


def describe(window, *, files) -> dict:
    """The arrangement as it is now."""
    def leaf(pane):
        out = {"sync": pane.synced}
        if not files:
            return out
        tabs = [cv for cv in pane.canvases() if cv.doc.path]        # a PDF that was never saved cannot come back
        out["tabs"] = [{"path": cv.doc.path, "page": cv.current_page(), "zoom": cv.zoom,
                        "fit": window._is_fitted(cv), "layout": cv.page_layout} for cv in tabs]
        out["current"] = tabs.index(pane.canvas()) if pane.canvas() in tabs else 0
        return out

    def node(splitter):
        across = splitter.orientation() == QtCore.Qt.Horizontal
        parts, sizes = [], []
        for i, size in enumerate(splitter.sizes()):
            child = splitter.widget(i)
            if hasattr(child, "sizes"):
                inner = node(child)
                if inner.get("split") == ("h" if across else "v"):      # turned to run the same way: one row
                    total = sum(inner["sizes"]) or 1
                    parts += inner["panes"]
                    sizes += [size * s / total for s in inner["sizes"]]
                    continue
                parts.append(inner)
            else:
                parts.append(leaf(child))
            sizes.append(size)
        if len(parts) == 1:
            return parts[0]
        total = sum(sizes) or 1
        return {"split": "h" if across else "v", "sizes": [round(s / total, 4) for s in sizes], "panes": parts}

    def geometry(host):
        g = host.normalGeometry() if host.isMaximized() or host.isFullScreen() else host.geometry()
        return [g.x(), g.y(), g.width(), g.height()]

    return {"sync": window.view_link.enabled, "panes": node(window.splitter),
            "windows": [{"geometry": geometry(w), "maximized": w.isMaximized(), "panes": node(w.splitter)}
                        for w in window._windows]}


def check(data) -> dict:
    """A clean copy of an arrangement read from a file or the settings. ValueError if it is not one."""
    bad = ValueError("that is not an arrangement of panes")
    count = 0

    def number(value, low, high):
        if type(value) not in (int, float) or not low <= value <= high:
            raise bad
        return value

    def node(n, depth):
        nonlocal count
        if not isinstance(n, dict) or depth > MAX_PANES:
            raise bad
        if "split" in n:
            parts, sizes = n.get("panes"), n.get("sizes")
            if n["split"] not in ("h", "v") or not isinstance(parts, list) or not isinstance(sizes, list) \
                    or not 2 <= len(parts) <= MAX_PANES or len(sizes) != len(parts):
                raise bad
            return {"split": n["split"], "sizes": [float(number(s, 0, 1)) for s in sizes],
                    "panes": [node(p, depth + 1) for p in parts]}
        count += 1
        if count > MAX_PANES:
            raise bad
        out = {"sync": n.get("sync") is True}
        tabs = n.get("tabs", [])
        if not isinstance(tabs, list) or len(tabs) > MAX_TABS:
            raise bad
        out["tabs"] = []
        for t in tabs:
            if not isinstance(t, dict) or not isinstance(t.get("path"), str) or len(t["path"]) > 4096 \
                    or t.get("layout") not in ("single", "two", "cover"):
                raise bad
            out["tabs"].append({"path": t["path"], "page": int(number(t.get("page"), 0, 1_000_000)),
                                "zoom": float(number(t.get("zoom"), .01, 100)), "fit": t.get("fit") is True,
                                "layout": t["layout"]})
        out["current"] = int(number(n.get("current", 0), 0, MAX_TABS))
        return out

    if not isinstance(data, dict):
        raise bad
    windows = data.get("windows", [])
    if not isinstance(windows, list) or len(windows) >= MAX_PANES:
        raise bad
    out = {"sync": data.get("sync") is not False, "panes": node(data.get("panes"), 0), "windows": []}
    for w in windows:
        g = w.get("geometry") if isinstance(w, dict) else None
        if not isinstance(g, list) or len(g) != 4:
            raise bad
        out["windows"].append({"geometry": [int(number(v, -100_000, 100_000)) for v in g],
                               "maximized": w.get("maximized") is True, "panes": node(w.get("panes"), 0)})
    return out


def _build(window, pane, node) -> list:
    """Split the one pane `pane` into the shape of `node`. Returns [(pane, its description)]."""
    if "split" not in node:
        return [(pane, node)]
    way = QtCore.Qt.Horizontal if node["split"] == "h" else QtCore.Qt.Vertical
    made = [pane]
    for _ in node["panes"][1:]:
        made.append(window._split_leaf(made[-1], way))
    holder = made[0].parentWidget()
    across = way == QtCore.Qt.Horizontal
    extent = holder.width() if across else holder.height()
    holder.setSizes([max(1, int(extent * s)) for s in node["sizes"]])
    return [pair for p, child in zip(made, node["panes"]) for pair in _build(window, p, child)]


def _shape(window, data) -> list:
    """Make the panes and windows of `data`. The main window has one pane to begin with."""
    out = _build(window, window.tabs, data["panes"])
    for w in data["windows"]:
        host = window._new_window(QtCore.QRect(*w["geometry"]))
        out += _build(window, host.current, w["panes"])
        if w["maximized"]:
            host.showMaximized()
    window._after_layout()
    return out


def _ticks(window, data, made):
    for pane, leaf in made:
        pane.synced = leaf["sync"]
    if len(made) <= 2 and not data["windows"]:
        window.view_link.enabled = data["sync"]
        for pane, _leaf in made:
            pane.synced = True
    else:
        window.view_link.enabled = True
    window._classic = not window._windows and len(leaves(window.splitter)) <= 2
    window._after_layout()


def _one_pane(window) -> bool:
    """Bring every tab back into the one first pane. False if a value being typed was refused."""
    for host in list(window._windows):
        pane = host.current
        window.move_back(pane)
        if host in window._windows:
            return False
    if window.split_open:
        window.set_active_pane(window.tabs)
        return window.close_split()
    return True


def apply_layout(window, data):
    """Arrange the open PDFs in the shape of a profile. Nothing is closed."""
    if not window.canvases() or not _one_pane(window):
        return
    window.set_active_pane(window.tabs)
    views = window.tabs.canvases()
    current = window.cv
    made = _shape(window, data)
    for i, (pane, _leaf) in enumerate(made[1:], 1):
        if i < len(views):                          # a tab for each pane; further panes show the current PDF
            window._move_tab(views[i], window.tabs, pane)
            pane.setCurrentWidget(views[i])
            window._pane_tab_changed(pane)
        else:
            view = window._make_view(current.doc)
            window._add_view(pane, view)
    if window.tabs.canvas() is None:
        window.tabs.setCurrentIndex(0)
    window.tabs.shown = window.tabs.canvas()
    _ticks(window, data, made)
    window._views_removed()                         # a pane for which there was nothing
    window._sync_central()
    window.refresh_all()
    window.active_canvas_changed.emit()
    window._refit_later(window.canvases())


def save_session(window):
    keep = window.many_panes or window._windows
    window.prefs.set(PREF, json.dumps(describe(window, files=True)) if keep else "")


def restore_session(window) -> int:
    """Open the files of the last split or detached arrangement where they were. Returns how many are missing."""
    try:
        text = window.prefs.get(PREF, "")
        data = check(json.loads(text)) if text else None
    except (ValueError, TypeError, RecursionError):
        data = None
    if data is None or window.many_panes or any(cv.doc.path for cv in window.canvases()):
        return 0                    # a file was opened already, from the Finder say: leave the screen as it is
    recovered = {os.path.normcase(cv.doc.suggested_path) for cv in window.canvases() if cv.doc.suggested_path}
    missing = set()

    def there(tab):
        if not os.path.isfile(tab["path"]):
            missing.add(tab["path"])
            return False
        return os.path.normcase(tab["path"]) not in recovered      # the recovered one stands for it

    made = _shape(window, data)
    shown = []
    for pane, leaf in made:
        for i, tab in enumerate(leaf["tabs"]):
            if not there(tab) or not window.set_active_pane(pane):
                continue
            window.open(tab["path"])
            cv = pane.canvas()
            if cv is None or not cv.doc.path or os.path.basename(cv.doc.path) != os.path.basename(tab["path"]):
                continue                                            # it could not be opened
            shown.append((cv, tab, i == leaf["current"]))
    for pane, leaf in made:
        current = next((cv for cv, _t, front in shown if front and pane.indexOf(cv) >= 0), None)
        if current is not None:
            pane.setCurrentWidget(current)
    _ticks(window, data, made)
    window.set_active_pane(window.tabs)
    window._views_removed()
    window._sync_central()

    def place():
        window.view_link.busy = True
        try:
            for cv, tab, _front in shown:
                if sip.isdeleted(cv):
                    continue
                cv.set_page_layout(tab["layout"])
                cv._quiet += 1
                try:
                    cv.fit_width() if tab["fit"] else cv.set_zoom(tab["zoom"])
                    cv.goto_page(tab["page"])
                finally:
                    cv._quiet -= 1
        finally:
            window.view_link.busy = False
        window.view_link.rebase()

    QtCore.QTimer.singleShot(0, place)
    if missing:
        window.statusBar().showMessage(f"{len(missing)} file(s) of the last layout have moved or are gone: "
                                       + ", ".join(sorted(os.path.basename(p) for p in missing)), 15000)
    return len(missing)
