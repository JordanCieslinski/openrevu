"""The Layers panel: the tree with its check boxes, and what can be done with the chosen layer."""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets as W

from . import layers

Qt = QtCore.Qt
ROW = Qt.UserRole + 1


def confirm_signed(win, what):
    """True when page content may be changed: the file is unsigned, or the user says so."""
    if not win.doc.signed:
        return True
    return W.QMessageBox.question(
        win, what, "This PDF is digitally signed. Changing its page content breaks the signature.\n\nContinue?",
        W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No) == W.QMessageBox.Yes


def build(win, layout):
    """Fill the panel: win.layer_list and the buttons under it."""
    layout.addWidget(W.QLabel("Tick a layer to show it."))
    win.layer_list = W.QListWidget()
    win.layer_list.itemChanged.connect(win._layer_toggled)
    layout.addWidget(win.layer_list)
    grid = W.QGridLayout()
    win.layer_buttons = {}
    for i, (name, tip, fn) in enumerate((
            ("New", "Add a layer", lambda: new_layer(win)), ("Rename", "Rename the chosen layer", lambda: rename(win)),
            ("Delete", "Delete the chosen layer; its content stays", lambda: delete(win)),
            ("Up", "Move up", lambda: move(win, -1)), ("Down", "Move down", lambda: move(win, 1)),
            ("More", "Lock, printing, putting things on layers, flattening", None))):
        button = W.QPushButton(name)
        button.setToolTip(tip)
        button.setAutoDefault(False)
        button.setMinimumWidth(button.fontMetrics().horizontalAdvance(name) + 20)
        if fn:
            button.clicked.connect(lambda _=False, f=fn: f())
        grid.addWidget(button, i // 3, i % 3)
        win.layer_buttons[name] = button
    menu = W.QMenu(win.layer_buttons["More"])
    menu.aboutToShow.connect(lambda: fill_menu(win, menu))
    win.layer_buttons["More"].setMenu(menu)
    layout.addLayout(grid)


def refresh(win):
    listing = win.layer_list
    chosen = current(win)
    listing.blockSignals(True)
    d = win.doc
    try:
        found = layers.rows(d) if d else []
    except (ValueError, RuntimeError):
        found = []
    # the items are kept while the rows stay the same: this can run while one of them is being ticked
    same = found and listing.count() == len(found) and all(
        (listing.item(i).data(ROW) or {}).get("path") == row["path"] for i, row in enumerate(found))
    if not same:
        listing.clear()
    if d and not found:
        item = W.QListWidgetItem("This PDF has no layers.")
        item.setFlags(Qt.NoItemFlags)
        listing.addItem(item)
    for i, row in enumerate(found):
        notes = [t for on, t in ((row["locked"], "locked"), (row["print"] is True, "always prints"),
                                 (row["print"] is False, "never prints")) if on]
        item = listing.item(i) if same else W.QListWidgetItem()
        item.setText("    " * row["depth"] + row["name"] + (f"  ({', '.join(notes)})" if notes else ""))
        item.setData(ROW, row)
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if row["xref"] is not None:
            item.setData(Qt.UserRole, row["xref"])
            item.setCheckState(Qt.Checked if row["on"] else Qt.Unchecked)
            flags |= Qt.NoItemFlags if row["locked"] else Qt.ItemIsUserCheckable
        item.setFlags(flags)
        if not same:
            listing.addItem(item)
        if chosen and row["path"] == chosen["path"]:
            listing.setCurrentItem(item)
    listing.blockSignals(False)
    for name, button in win.layer_buttons.items():
        button.setEnabled(d is not None)


def current(win):
    """The chosen row, or None."""
    item = win.layer_list.currentItem()
    return item.data(ROW) if item is not None else None


def _chosen(win, group_too=False):
    if not win._need_doc():
        return None
    row = current(win)
    if row is None or (row["xref"] is None and not group_too):
        win.statusBar().showMessage("Choose a layer in the Layers panel first.")
        return None
    return row


def _name(win, title, text=""):
    name, ok = W.QInputDialog.getText(win, title, "Name:", text=text)
    return name.strip() if ok and name.strip() else None


def new_layer(win, inside=False):
    if not win._need_doc():
        return
    under = None
    if inside:
        row = _chosen(win, True)
        if row is None:
            return
        under = row["path"]
    name = _name(win, "New layer")
    if name:
        win._run(layers.create, win.doc, name, under, structural=True)


def rename(win):
    row = _chosen(win)
    name = row and _name(win, "Rename layer", row["name"])
    if name:
        win._run(layers.rename, win.doc, row["xref"], name, structural=True)


def delete(win):
    row = _chosen(win)
    if row and W.QMessageBox.question(
            win, "Delete layer", f"Delete the layer “{row['name']}”?\n\nWhat is on it stays in the PDF and is then "
            "always shown.") == W.QMessageBox.Yes:
        win._run(layers.delete, win.doc, row["xref"], structural=True)


def move(win, delta):
    row = _chosen(win, True)
    if row is None:
        return
    win._run(layers.move, win.doc, row["path"], delta, structural=True)
    target = row["path"][:-1] + (row["path"][-1] + delta,)
    for i in range(win.layer_list.count()):                    # keep the moved layer chosen
        found = win.layer_list.item(i).data(ROW)
        if found and found["path"] == target and found["xref"] == row["xref"]:
            win.layer_list.setCurrentRow(i)


def assign(win, on=True):
    row = _chosen(win) if on else None
    if (on and row is None) or not win._need_doc():
        return
    markups = list(win.cv.selection)
    if win._run(layers.assign, win.doc, markups, row["xref"] if on else 0, structural=True):
        win.statusBar().showMessage(f"Markups put on “{row['name']}”." if on else "Markups taken off their layers.")


def assign_pages(win, on=True, every=False):
    row = _chosen(win) if on else None
    if (on and row is None) or not win._need_doc() or not confirm_signed(win, "Page content and layers"):
        return
    pages = range(win.doc.page_count) if every else [win.cv.current_page()]
    win._run(layers.assign_pages, win.doc, pages, row["xref"] if on else 0, force=True, structural=True)


def flatten(win):
    if not win._need_doc():
        return
    if W.QMessageBox.question(
            win, "Flatten layers", "Flatten all layers?\n\nContent and markups on hidden layers are removed from the "
            "file. What is shown stays, and the PDF has no layers afterwards.") != W.QMessageBox.Yes:
        return
    if not confirm_signed(win, "Flatten layers"):
        return
    done = win._run(layers.flatten, win.doc, force=True, structural=True)
    if done:
        win.statusBar().showMessage(f"Layers flattened; {done['markups']} hidden markup(s) removed.")
        if done["kept"]:
            W.QMessageBox.information(
                win, "Flatten layers", f"{done['kept']} piece(s) of hidden text could not be taken out without moving "
                "other text. They are now invisible but still in the file.")


def fill_menu(win, menu):
    menu.clear()
    row = current(win)
    layer = row if row and row["xref"] is not None else None
    selected = bool(win.cv and win.cv.selection)

    def add(text, fn, enabled=True, checked=None, into=menu):
        action = into.addAction(text)
        action.setEnabled(bool(enabled))
        if checked is not None:
            action.setCheckable(True)
            action.setChecked(checked)
        action.triggered.connect(lambda _=False: fn())
        return action

    add("New layer inside this one…", lambda: new_layer(win, True), row)
    add("Locked", lambda: win._run(layers.set_locked, win.doc, layer["xref"], not layer["locked"], structural=True),
        layer, bool(layer and layer["locked"]))
    printing = menu.addMenu("Printing")
    printing.setEnabled(bool(layer))
    for text, state in (("As shown", None), ("Always", True), ("Never", False)):
        add(text, lambda s=state: win._run(layers.set_print, win.doc, layer["xref"], s, structural=True),
            checked=bool(layer) and layer["print"] is state, into=printing)
    menu.addSeparator()
    add("Put selected markups on this layer", lambda: assign(win), layer and selected)
    add("Take selected markups off layers", lambda: assign(win, False), selected)
    add("Put this page's content on this layer", lambda: assign_pages(win), layer)
    add("Put every page's content on this layer", lambda: assign_pages(win, every=True), layer)
    add("Take this page's content off the layer", lambda: assign_pages(win, False), win.cv)
    menu.addSeparator()
    add("Flatten layers…", lambda: flatten(win), win.cv)
