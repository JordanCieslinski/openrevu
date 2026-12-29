"""PDF layers (optional content): the tree of the Layers panel, what is on a layer, and flattening. Qt-free.

The catalog's /OCProperties is read into Python values, changed and written back, so nested trees, group labels and
alternate configurations stay. Every function that changes the document is one undo step and then reads the
document again, because MuPDF only then sees new or switched layers: object numbers and pages are new afterwards.
"""
from __future__ import annotations

from contextlib import contextmanager
from uuid import uuid4

import pymupdf as fitz

from . import contentstream as cs, markup_shapes as ms, overlay
from ._util import undo_step
from .pdfobject import Name, Ref

MAX_LAYERS, MAX_NAME = 2000, 200
WRAPPER = "OR_Layer"                        # marks the streams that put a page's content on a layer
_PAINT = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*"}
_SHOW = {"Tj", "TJ", "'", '"'}


# --- reading ---------------------------------------------------------------------------------------------------------
def _properties(pdf):
    """(the /OCProperties dictionary, the /D configuration) as Python values."""
    props = cs.parse(cs.resolved(pdf, pdf.pdf_catalog(), "OCProperties"), {})
    for key in ("OCGs",):
        if isinstance(props.get(key), Ref):
            props[key] = cs.parse(pdf.xref_object(props[key].num, compressed=True), [])
    config = props.get("D")
    if isinstance(config, Ref):
        config = cs.parse(pdf.xref_object(config.num, compressed=True), {})
    config = config if isinstance(config, dict) else {}
    for key in ("Order", "ON", "OFF", "Locked", "RBGroups", "AS"):
        if isinstance(config.get(key), Ref):
            config[key] = cs.parse(pdf.xref_object(config[key].num, compressed=True), [])
    return props, config


def _write(pdf, props, config):
    props["D"] = config
    pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties", cs.source(props))


def _nums(value):
    return [v.num for v in value if isinstance(v, Ref)] if isinstance(value, list) else []


def _groups(pdf, props):
    size = pdf.xref_length()
    return [x for x in dict.fromkeys(_nums(props.get("OCGs"))) if 0 < x < size][:MAX_LAYERS]


def _off(pdf, props, config):
    every = _groups(pdf, props)
    if config.get("BaseState") == "OFF":
        return set(every) - set(_nums(config.get("ON")))
    return set(_nums(config.get("OFF"))) & set(every)


def name_of(pdf, xref):
    kind, value = pdf.xref_get_key(xref, "Name")
    return value[:MAX_NAME] if kind == "string" else f"Layer {xref}"


def _tree(order, depth=0):
    """/Order as nodes: [xref or None, label, children]."""
    nodes = []
    for item in order if isinstance(order, list) else ():
        if isinstance(item, Ref):
            nodes.append([item.num, None, []])
        elif isinstance(item, list) and depth < 20:
            if item and isinstance(item[0], str) and not isinstance(item[0], Name):
                nodes.append([None, item[0][:MAX_NAME], _tree(item[1:], depth + 1)])
            elif nodes and nodes[-1][0] is not None and not nodes[-1][2]:
                nodes[-1][2] = _tree(item, depth + 1)
            else:
                nodes.append([None, "", _tree(item, depth + 1)])
    return nodes


def _order(nodes):
    out = []
    for xref, label, children in nodes:
        if xref is None:
            out.append(([label] if label else []) + _order(children))
        else:
            out.append(Ref(xref))
            if children:
                out.append(_order(children))
    return out


def _walk(nodes, path=()):
    for i, node in enumerate(nodes):
        yield path + (i,), node
        yield from _walk(node[2], path + (i,))


def _full_tree(pdf, props, config):
    """The tree of /Order, with the layers it leaves out at the end."""
    every = _groups(pdf, props)
    nodes = _tree(config.get("Order"))
    listed = {node[0] for _p, node in _walk(nodes)}
    return nodes + [[x, None, []] for x in every if x not in listed]


def _print_state(pdf, xref):
    kind, value = pdf.xref_get_key(xref, "Usage/Print/PrintState")
    return {"/ON": True, "/OFF": False}.get(value) if kind == "name" else None


def rows(d):
    """The layers as the panel lists them: {path, xref (None for a group label), name, depth, on, locked, print}."""
    pdf = d.doc
    props, config = _properties(pdf)
    off, locked, every = _off(pdf, props, config), set(_nums(config.get("Locked"))), set(_groups(pdf, props))
    out = []
    for path, (xref, label, _children) in _walk(_full_tree(pdf, props, config)):
        if xref is not None and xref not in every:
            continue
        out.append({"path": path, "xref": xref, "depth": len(path) - 1,
                    "name": label if xref is None else name_of(pdf, xref),
                    "on": xref not in off, "locked": xref in locked,
                    "print": None if xref is None else _print_state(pdf, xref)})
        if len(out) >= MAX_LAYERS:
            break
    return out


# --- changing the tree -----------------------------------------------------------------------------------------------
@contextmanager
def _edit(d, label):
    """Change the properties inside; one undo step, then MuPDF reads the document again."""
    with undo_step(d, label=label):
        props, config = _properties(d.doc)
        yield props, config
        _write(d.doc, props, config)
    overlay.reload(d)


def _known(d, xref):
    props, config = _properties(d.doc)
    if xref not in _groups(d.doc, props):
        raise ValueError("That layer is no longer there.")
    if xref in _nums(config.get("Locked")):
        raise ValueError("This layer is locked. Unlock it first.")


def _clean_name(name):
    name = " ".join(str(name).split())[:MAX_NAME]
    if not name:
        raise ValueError("A layer needs a name.")
    return name


def _siblings(tree, path):
    nodes = tree
    for i in path[:-1]:
        nodes = nodes[i][2]
    return nodes


def create(d, name, under=None):
    """A new layer at the end of the list, or under the row at path `under`. Returns its name's row path."""
    name = _clean_name(name)
    if len(rows(d)) >= MAX_LAYERS:
        raise ValueError("This PDF has too many layers.")
    with undo_step(d, label="Add layer"):
        xref = d.doc.add_ocg(name)
        props, config = _properties(d.doc)
        nodes = [n for n in _full_tree(d.doc, props, config) if n[0] != xref]
        for _path, node in _walk(nodes):
            node[2] = [c for c in node[2] if c[0] != xref]
        target = nodes
        for i in under or ():
            target = target[i][2]
        target.append([xref, None, []])
        config["Order"] = _order(nodes)
        _write(d.doc, props, config)
    overlay.reload(d)
    return next(r["xref"] for r in rows(d) if r["name"] == name and r["path"][:-1] == tuple(under or ()))


def rename(d, xref, name):
    _known(d, xref)
    with undo_step(d, label="Rename layer"):
        d.doc.xref_set_key(xref, "Name", fitz.get_pdf_str(_clean_name(name)))
    overlay.reload(d)


def move(d, path, delta):
    """Move a row up (-1) or down (1) among its neighbours, with what is under it."""
    props, config = _properties(d.doc)
    nodes = _full_tree(d.doc, props, config)
    siblings = _siblings(nodes, path)
    i, j = path[-1], path[-1] + delta
    if not 0 <= j < len(siblings):
        return False
    siblings[i], siblings[j] = siblings[j], siblings[i]
    with _edit(d, "Move layer") as (props, config):
        config["Order"] = _order(nodes)
    return True


def _toggle(config, key, xref, on):
    kept = [v for v in config.get(key, []) if not (isinstance(v, Ref) and v.num == xref)]
    config[key] = kept + ([Ref(xref)] if on else [])


def set_visible(d, xref, on):
    """Show or hide a layer when the file is opened (and here)."""
    _known(d, xref)
    with _edit(d, "Show or hide layer") as (props, config):
        _toggle(config, "OFF", xref, not on)
        _toggle(config, "ON", xref, on)


def set_locked(d, xref, locked):
    props, _config = _properties(d.doc)
    if xref not in _groups(d.doc, props):
        raise ValueError("That layer is no longer there.")
    with _edit(d, "Lock layer" if locked else "Unlock layer") as (props, config):
        _toggle(config, "Locked", xref, locked)


def set_print(d, xref, state):
    """Whether a layer prints: True, False, or None for "as it is shown"."""
    _known(d, xref)
    with _edit(d, "Layer printing") as (props, config):
        pdf = d.doc
        usage = cs.parse(cs.resolved(pdf, xref, "Usage"), {})
        usage.pop("Print", None)
        if state is not None:
            usage["Print"] = {"PrintState": Name("ON" if state else "OFF")}
        pdf.xref_set_key(xref, "Usage", cs.source(usage) if usage else "null")
        listed = [x for x in _groups(pdf, props) if _print_state(pdf, x) is not None]
        kept = [a for a in config.get("AS", []) if not (isinstance(a, dict) and a.get("Event") == "Print")]
        if listed:
            kept.append({"Event": Name("Print"), "OCGs": [Ref(x) for x in listed], "Category": [Name("Print")]})
        if kept:
            config["AS"] = kept
        else:
            config.pop("AS", None)


def _without(value, xref):
    """A copy of nested arrays (Order, RBGroups, /VE) without one layer."""
    if isinstance(value, list):
        return [_without(v, xref) for v in value if not (isinstance(v, Ref) and v.num == xref)]
    if isinstance(value, dict):
        return {k: _without(v, xref) for k, v in value.items()}
    return value


def _all_nums(value, depth=0):
    if isinstance(value, Ref):
        return {value.num}
    if isinstance(value, list) and depth < 20:
        return set().union(*(_all_nums(v, depth + 1) for v in value))
    return set()


def delete(d, xref):
    """Remove a layer. What was on it stays and is always shown; layers under it move up."""
    _known(d, xref)
    with _edit(d, "Delete layer") as (props, config):
        pdf = d.doc
        nodes = _full_tree(pdf, props, config)

        def prune(nodes):
            out = []
            for node in nodes:
                node[2] = prune(node[2])
                out += node[2] if node[0] == xref else [node]
            return out
        config["Order"] = _order(prune(nodes))
        props["OCGs"] = _without(props.get("OCGs", []), xref)
        for key in ("ON", "OFF", "Locked", "RBGroups", "AS"):
            if key in config:
                config[key] = _without(config[key], xref)
        if "Configs" in props:
            props["Configs"] = _without(props["Configs"], xref)
        for x in range(1, pdf.xref_length()):              # annotations, forms and memberships that name it
            try:
                if pdf.xref_get_key(x, "OC") == ("xref", f"{xref} 0 R"):
                    pdf.xref_set_key(x, "OC", "null")
                if pdf.xref_get_key(x, "Type") == ("name", "/OCMD"):
                    member = cs.parse(pdf.xref_object(x, compressed=True), {})
                    group = member.get("OCGs")
                    if isinstance(group, Ref):
                        listed = pdf.xref_object(group.num, compressed=True)
                        if listed.lstrip().startswith("["):
                            group = cs.parse(listed, [])
                    changed = False
                    if isinstance(group, Ref) and group.num == xref:
                        member.pop("OCGs")
                        changed = True
                    elif isinstance(group, list) and xref in _nums(group):
                        member["OCGs"] = _without(group, xref)
                        changed = True
                    if xref in _all_nums(member.get("VE")):
                        member.pop("VE")
                        changed = True
                    if changed:
                        pdf.update_object(x, cs.source(member))
            except (ValueError, RuntimeError):
                continue                                    # a damaged object is left as it is


# --- what is on a layer ----------------------------------------------------------------------------------------------
def assign(d, markups, xref):
    """Put markups on a layer (0 or None takes them off). Cloud+ parts and measurement labels go along."""
    if xref:
        _known(d, xref)
    markups = list(markups)
    if not markups:
        raise ValueError("Select the markups first.")
    for m in markups:
        m.check_unlocked()
    pdf = d.doc
    with undo_step(d, label="Move to layer"):
        for m in markups:
            page = d._page(m.page_no)
            wanted = {m.xref, *(a.xref for a in ms._parts(page, m.annot).values())}
            wanted |= {a.xref for a in page.annots()
                       if pdf.xref_get_key(a.xref, "OR_Parent")[1].split(" ")[0] == str(m.xref)}
            for x in wanted:
                pdf.xref_set_key(x, "OC", f"{xref} 0 R" if xref else "null")
    overlay.reload(d)


def _unwrapped(pdf, page_xref):
    return [x for x in cs.contents_of(pdf, page_xref) if pdf.xref_get_key(x, WRAPPER)[0] == "null"]


def assign_pages(d, pages, xref, *, force=False):
    """Put the content of whole pages on a layer (0 or None takes it off again). Content that was already on a
    layer of its own stays on that one too."""
    cs.check_signed(d, force)
    if xref:
        _known(d, xref)
    pages = sorted(set(pages))
    d._check(pages)
    pdf = d.doc
    with undo_step(d, label="Put page content on a layer"):
        for pno in pages:
            page_xref = pdf.page_xref(pno)
            streams = _unwrapped(pdf, page_xref)
            if xref:
                name = "OR" + uuid4().hex[:8]
                cs.own_resources(pdf, page_xref, Properties={name: Ref(xref)})
                before, after = cs.balance(cs.operations(b"\n".join(pdf.xref_stream(x) or b"" for x in streams)))
                first = cs.new_stream(pdf, f"/OC /{name} BDC\nq\n{'q ' * before}\n".encode(), f"<</{WRAPPER} {xref} 0 R>>")
                last = cs.new_stream(pdf, f"\n{'Q ' * after}\nQ\nEMC\n".encode(), f"<</{WRAPPER} {xref} 0 R>>")
                streams = [first, *streams, last]
            cs.set_contents(pdf, page_xref, streams)
    overlay.reload(d)


# --- flattening ------------------------------------------------------------------------------------------------------
class _Hidden:
    """Whether an object number that content is marked with (a layer or a membership) is hidden now."""

    def __init__(self, pdf, off):
        self.pdf, self.off, self.memo = pdf, off, {}

    def __call__(self, x):
        if x not in self.memo:
            self.memo[x] = self._member(x) if self.pdf.xref_get_key(x, "Type")[1] == "/OCMD" else x in self.off
        return self.memo[x]

    def _member(self, x):
        member = cs.parse(self.pdf.xref_object(x, compressed=True), {})

        def shown(v, depth=0):
            if isinstance(v, Ref):
                return v.num not in self.off
            if not isinstance(v, list) or not v or depth > 10:
                return True
            parts = [shown(p, depth + 1) for p in v[1:]]
            return not parts[0] if v[0] == "Not" and parts else all(parts) if v[0] == "And" else any(parts) if parts else True

        if isinstance(member.get("VE"), list):
            return not shown(member["VE"])
        group = member.get("OCGs")
        if isinstance(group, Ref):
            src = self.pdf.xref_object(group.num, compressed=True)
            group = cs.parse(src, []) if src.lstrip().startswith("[") else [group]
        states = [v.num not in self.off for v in group or () if isinstance(v, Ref)]
        if not states:
            return False
        policy = member.get("P", "AnyOn")
        return not {"AllOn": all(states), "AnyOff": not all(states), "AllOff": not any(states)}.get(policy, any(states))


def _clean_stream(data, hidden, marked, xobject, done):
    """`data` without what is on hidden layers. `marked` maps property names to object numbers, `xobject(name)`
    answers whether an XObject is hidden. State changes stay, so that what follows looks as before."""
    ops = cs.operations(data)
    changes, stack, inside, render = {}, [], 0, 0
    path, clip = [], False
    for i, op in enumerate(ops):
        name = op.name
        if name in cs.PATH:
            path.append(op)
        elif name in ("W", "W*"):
            clip = True
        elif name in _PAINT or name == "n":
            if inside and path and not clip and name != "n":        # the shape goes, not only its painting
                for part in (*path, op):
                    changes[part.start, part.end] = b""
                path = []
                continue
            path, clip = [], False
        if name == "BDC" and len(op.args) == 2 and op.args[0] == "OC":
            x = marked.get(str(op.args[1])) if isinstance(op.args[1], Name) else None
            stack.append(bool(x and hidden(x)))
            inside += stack[-1]
        elif name in ("BMC", "BDC"):
            stack.append(False)
        elif name == "EMC" and stack:
            inside -= stack.pop()
        elif name == "Tr" and op.args:
            render = int(op.args[-1]) if isinstance(op.args[-1], float) else render
        elif name == "Do" and op.args and isinstance(op.args[-1], Name):
            if xobject(str(op.args[-1])) or inside:
                changes[op.start, op.end] = b""
        elif inside:
            if name in _PAINT:
                changes[op.start, op.end] = b"n"
            elif name in ("BI", "sh"):
                changes[op.start, op.end] = b""
            elif name in _SHOW:
                quoted = {"'": b"T*", '"': b"%s Tw %s Tc T*" % tuple(cs.num(v).encode() for v in op.args[:2])
                          if name == '"' and len(op.args) == 3 else b"T*"}.get(name, b"")
                if _moves_on(ops, i, hidden, marked):      # later text is placed by the width of this one
                    done["kept"] += 1
                    changes[op.start, op.end] = b"3 Tr " + data[op.start:op.end] + b" %d Tr" % render
                else:
                    changes[op.start, op.end] = quoted
    return cs.splice(data, changes) if changes else None


def _moves_on(ops, i, hidden, marked):
    """Whether visible text follows the one at `i` without being placed anew."""
    for op in ops[i + 1:]:
        if op.name in ("ET", "BT", "Td", "TD", "Tm", "T*", "'", '"'):
            return False
        if op.name in ("Tj", "TJ"):
            return True
        if op.name == "BDC" and len(op.args) == 2 and op.args[0] == "OC" and hidden(marked.get(str(op.args[1]), 0)):
            return False
    return False


def _flatten_resources(pdf, res, data, hidden, done, memo, depth):
    """Clean one content stream and the forms it draws. Returns (new data or None, {form name: its private copy})."""
    marked = {k: v.num for k, v in cs.category(pdf, res, "Properties").items() if isinstance(v, Ref)}
    forms, replaced, gone = cs.category(pdf, res, "XObject"), {}, set()
    for name, ref in forms.items():
        if not isinstance(ref, Ref):
            continue
        kind, value = pdf.xref_get_key(ref.num, "OC")
        if kind == "xref" and hidden(cs.refs(value)[0]):
            gone.add(name)
        elif pdf.xref_get_key(ref.num, "Subtype")[1] == "/Form" and depth < 12:
            if ref.num not in memo:
                memo[ref.num] = None                     # also stops a form that draws itself
                memo[ref.num] = _flatten_form(pdf, ref.num, res, hidden, done, memo, depth)
            if memo[ref.num]:
                replaced[name] = Ref(memo[ref.num])
    return _clean_stream(data, hidden, marked, gone.__contains__, done), replaced, set(replaced) | gone


def _applied(pdf, res, data, replaced, old):
    """The stream drawing the cleaned forms under new names, and resources without what it no longer draws."""
    if replaced:
        changes = {(op.start, op.end): f"/ORFl{replaced[str(op.args[-1])].num} Do".encode()
                   for op in cs.operations(data)
                   if op.name == "Do" and op.args and str(op.args[-1]) in replaced}
        data = cs.splice(data, changes)
        fresh = {f"ORFl{ref.num}": ref for ref in replaced.values()}
        res = dict(res, XObject={**cs.category(pdf, res, "XObject"), **fresh})
    return data, cs.prune(pdf, res, data, old)


def _flatten_form(pdf, x, outer, hidden, done, memo, depth):
    """A cleaned private copy of a form XObject, or None when it holds nothing hidden."""
    own = cs.resolved(pdf, x, "Resources")
    res = cs.parse(own, {}) if own else outer
    stream = pdf.xref_stream(x) or b""
    data, replaced, old = _flatten_resources(pdf, res, stream, hidden, done, memo, depth + 1)
    if data is None and not replaced:
        return None
    new = pdf.get_new_xref()
    pdf.update_object(new, pdf.xref_object(x, compressed=True))
    stream, res = _applied(pdf, res, data if data is not None else stream, replaced, old)
    pdf.update_stream(new, stream or b" ", new=1)
    pdf.xref_set_key(new, "Resources", cs.source(res))
    return new


def flatten(d, *, force=False):
    """Merge the layers: what is hidden now is removed from the file, what is shown stays, and no layers remain.
    Returns {"markups": removed, "pages": pages whose content changed, "kept": hidden text kept invisible}."""
    cs.check_signed(d, force)
    pdf = d.doc
    props, config = _properties(pdf)
    if not _groups(pdf, props):
        raise ValueError("This PDF has no layers.")
    if _nums(config.get("Locked")):
        raise ValueError("Unlock the locked layers first.")
    hidden = _Hidden(pdf, _off(pdf, props, config))
    doomed = []
    for pno in range(len(pdf)):
        for x in cs.refs(cs.resolved(pdf, pdf.page_xref(pno), "Annots")):
            kind, value = pdf.xref_get_key(x, "OC")
            if kind == "xref" and hidden(cs.refs(value)[0]):
                if int(pdf.xref_get_key(x, "F")[1]) & ms.LOCK_FLAGS if pdf.xref_get_key(x, "F")[0] == "int" else False:
                    raise ValueError("A locked markup is on a hidden layer. Unlock it or show the layer first.")
                doomed.append((pno, x))
    done = {"markups": 0, "pages": 0, "kept": 0}
    with undo_step(d, label="Flatten layers"):
        memo, changed = {}, {}
        for pno in range(len(pdf)):
            page_xref = pdf.page_xref(pno)
            res = cs.parse(cs.page_resources(pdf, page_xref), {})
            content = cs.read_contents(pdf, page_xref)
            data, replaced, old = _flatten_resources(pdf, res, content, hidden, done, memo, 0)
            if data is not None or replaced or old:
                changed[pno] = (data if data is not None else content, res, replaced, old)
        for pno, (data, res, replaced, old) in changed.items():
            page_xref = pdf.page_xref(pno)
            data, res = _applied(pdf, res, data, replaced, old)
            cs.set_contents(pdf, page_xref, [cs.new_stream(pdf, data)])
            pdf.xref_set_key(page_xref, "Resources", cs.source(res))
        done["pages"] = len(changed)
        for pno, x in doomed:
            page = d._page(pno)
            for a in list(page.annots()) + list(page.widgets()):
                if a.xref == x:
                    page.delete_annot(a) if isinstance(a, fitz.Annot) else page.delete_widget(a)
                    done["markups"] += 1
                    break
        for pno in range(len(pdf)):
            for x in cs.refs(cs.resolved(pdf, pdf.page_xref(pno), "Annots")):
                if pdf.xref_get_key(x, "OC")[0] != "null":
                    pdf.xref_set_key(x, "OC", "null")
        pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties", "null")
    overlay.reload(d)
    return done


# --- printing --------------------------------------------------------------------------------------------------------
def printed_page(d, pno):
    """The page to draw for printing when a layer prints differently from how it is shown, else None."""
    key = (d.revision, id(d.doc))
    cached = d.__dict__.get("_printed_layers")
    if not cached or cached[0] != key:
        cached = d._printed_layers = (key, print_view(d))
    return None if cached[1] is None else cached[1][pno]


def print_view(d):
    """A copy of the document with each layer as it prints, or None when that is how it is shown."""
    pdf = d.doc
    props, config = _properties(pdf)
    off = _off(pdf, props, config)
    states = {x: _print_state(pdf, x) for x in _groups(pdf, props)}
    if all(state is None or state == (x not in off) for x, state in states.items()):
        return None
    copy = fitz.open("pdf", pdf.tobytes())
    if copy.needs_pass:
        copy.authenticate(d._owner_pw or d._password or "")
    printed = {x for x, state in states.items() if state is False or (state is None and x in off)}
    config["OFF"] = [Ref(x) for x in sorted(printed)]
    config["ON"] = [Ref(x) for x in states if x not in printed]
    config.pop("AS", None)
    _write(copy, props, config)
    shown = fitz.open("pdf", copy.tobytes())
    if shown.needs_pass:
        shown.authenticate(d._owner_pw or d._password or "")
    return shown
