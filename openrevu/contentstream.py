"""PDF content streams as a list of operators with their places in the bytes, so that a stream can be rewritten
by replacing only some operators. Also the page-private helpers that rewriting needs. Qt-free.

Streams from files are untrusted: size and nesting are bounded, and what cannot be read raises ValueError."""
from __future__ import annotations

import re
from typing import NamedTuple

import pymupdf as fitz

from .pdfobject import Name, Reader

MAX_BYTES, MAX_OPS, MAX_NEST = 64 * 1024 * 1024, 3_000_000, 30
PATH = {"m", "l", "c", "v", "y", "h", "re"}                    # path construction operators
_REF = re.compile(r"(\d+) 0 R")
_TOKEN = re.compile(rb"""(?P<ws>[\x00\t\n\x0c\r ]+|%[^\r\n]*)|(?P<hex><(?!<)[0-9A-Fa-f\x00\t\n\x0c\r ]*>)
    |(?P<open><<|\[)|(?P<close>>>|\])|(?P<name>/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)|(?P<str>\()
    |(?P<num>[+-]?(?:\d+\.?\d*|\.\d+))(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])|(?P<word>[^\x00\t\n\x0c\r ()<>\[\]{}/%]+)""",
                    re.X)
_STRING = re.compile(rb"[\\()]")
_EI = re.compile(rb"[\x00\t\n\x0c\r ]EI(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])")


class Op(NamedTuple):
    name: str
    args: list
    start: int        # of the first operand
    end: int          # after the operator


def _string(data, i):
    """The bytes of a literal string that opens at i, and the place after it."""
    depth, at = 0, i
    while True:
        m = _STRING.search(data, at)
        if not m:
            raise ValueError("a string in the page content is not closed")
        c, at = m.group(), m.end()
        if c == b"\\":
            at += 1
        elif c == b"(":
            depth += 1
        else:
            depth -= 1
            if not depth:
                return Reader(data[i:at])._string(), at


def operations(data: bytes):
    """[Op] of a content stream. An inline image is one "BI" operator."""
    if len(data) > MAX_BYTES:
        raise ValueError("the page content is too large to edit")
    ops, stack, args, start, i, n = [], [], [], None, 0, len(data)
    while i < n:
        m = _TOKEN.match(data, i)
        if not m:
            i += 1                               # a stray ")" or ">": readers skip it
            continue
        kind, j = m.lastgroup, m.end()
        if kind == "ws":
            i = j
            continue
        if start is None:
            start = i
        if kind == "num":
            value = float(m.group())
        elif kind == "name":
            value = Name(re.sub(rb"#([0-9A-Fa-f]{2})", lambda h: bytes([int(h[1], 16)]), m.group()[1:]).decode("latin-1"))
        elif kind == "str":
            _decoded, j = _string(data, i)
            value = data[i:j]
        elif kind == "hex":
            value = data[i:j]
        elif kind == "open":
            if len(stack) >= MAX_NEST:
                raise ValueError("the page content is nested too deeply")
            stack.append((m.group(), args))
            args, i = [], j
            continue
        elif kind == "close":
            if not stack:
                i = j
                continue
            opener, outer = stack.pop()
            value = args if opener == b"[" else {str(k): v for k, v in zip(args[::2], args[1::2])}
            args = outer
        else:
            word = m.group().decode("latin-1")
            if word in ("true", "false", "null"):
                value = {"true": True, "false": False, "null": None}[word]
            elif stack:
                value = Name(word)
            else:
                if word == "BI":
                    data_at = data.find(b"ID", j)
                    end = _EI.search(data, data_at + 2) if data_at >= 0 else None
                    if not end:
                        raise ValueError("an inline image in the page content is not closed")
                    j = end.end()
                ops.append(Op(word, args, start, j))
                if len(ops) > MAX_OPS:
                    raise ValueError("the page content is too large to edit")
                args, start, i = [], None, j
                continue
        args.append(value)
        i = j
    return ops


def splice(data: bytes, changes: dict) -> bytes:
    """`data` with {(start, end): new bytes} replaced."""
    out, at = [], 0
    for (start, end), new in sorted(changes.items()):
        out += [data[at:start], new]
        at = end
    out.append(data[at:])
    return b"".join(out)


def balance(ops):
    """(q to add before, Q to add after) that make these operators leave the graphics state as they found it."""
    depth = low = 0
    for op in ops:
        depth += 1 if op.name == "q" else -1 if op.name == "Q" else 0
        low = min(low, depth)
    return -low, depth - low


def num(*values):
    return " ".join(f"{v:.4f}".rstrip("0").rstrip(".") for v in values)


# --- objects -------------------------------------------------------------------------------------------------------
def refs(text):
    return [int(x) for x in _REF.findall(text)]


def resolved(doc, xref, key):
    """The source of a dictionary entry, following one reference. "" when there is none."""
    kind, value = doc.xref_get_key(xref, key)
    if kind == "xref":
        return doc.xref_object(refs(value)[0], compressed=True)
    return value if kind != "null" else ""


def parse(src, fallback):
    """PDF source as Python values, references kept."""
    if not src:
        return fallback
    value = Reader(src.encode("utf-8", "surrogateescape"), refs=True).parse()
    return value if isinstance(value, type(fallback)) else fallback


def source(value) -> str:
    """Python values as PDF source."""
    from .pdfobject import Ref
    if isinstance(value, Ref):
        return f"{value.num} 0 R"
    if isinstance(value, Name):
        return "/" + "".join(c if c.isalnum() or c in "._-+" else f"#{ord(c) & 255:02X}" for c in value)
    if isinstance(value, str):
        return fitz.get_pdf_str(value)
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return num(value) if isinstance(value, float) else str(value)
    if isinstance(value, list):
        return "[" + " ".join(map(source, value)) + "]"
    return "<<" + "".join(source(Name(k)) + " " + source(v) for k, v in value.items()) + ">>"


def page_resources(doc, page_xref) -> str:
    """The effective (possibly inherited) resource dictionary of a page, as source."""
    xref, seen = page_xref, set()
    while xref not in seen:
        seen.add(xref)
        src = resolved(doc, xref, "Resources")
        if src:
            return src
        kind, value = doc.xref_get_key(xref, "Parent")
        if kind != "xref":
            break
        xref = refs(value)[0]
    return "<<>>"


def category(doc, resources: dict, name: str) -> dict:
    """A copy of one category of a resource dictionary (XObject, Properties, Font...), as {name: value}."""
    from .pdfobject import Ref
    value = resources.get(name)
    if isinstance(value, Ref):
        value = parse(doc.xref_object(value.num, compressed=True), {})
    return dict(value) if isinstance(value, dict) else {}


def own_resources(doc, page_xref, **added) -> dict:
    """Give a page its own resource dictionary, so that changing it changes no other page. `added` holds entries to
    put in each category, as Properties={name: value}. Returns the dictionary."""
    res = parse(page_resources(doc, page_xref), {})
    for kind, entries in added.items():
        res[kind] = {**category(doc, res, kind), **entries}
    doc.xref_set_key(page_xref, "Resources", source(res))
    return res


def new_stream(doc, data: bytes, dictionary="<<>>") -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, data or b" ", new=1)
    return xref


def contents_of(doc, page_xref):
    """Object numbers of a page's content streams."""
    kind, value = doc.xref_get_key(page_xref, "Contents")
    if kind == "xref":
        x = refs(value)[0]
        return [x] if doc.xref_is_stream(x) else refs(doc.xref_object(x, compressed=True))
    return refs(value) if kind == "array" else []


def read_contents(doc, page_xref) -> bytes:
    parts, total = [], 0
    for x in contents_of(doc, page_xref):
        parts.append(doc.xref_stream(x) or b"")
        total += len(parts[-1])
        if total > MAX_BYTES:
            raise ValueError("the page content is too large to edit")
    return b"\n".join(parts)


def set_contents(doc, page_xref, streams):
    doc.xref_set_key(page_xref, "Contents", "[%s]" % " ".join(f"{x} 0 R" for x in streams))


def pdf_matrix(page):
    """From MuPDF's unrotated page coordinates to the coordinates of the content stream. (page.transformation_matrix
    leaves out the crop box when the page is rotated.)"""
    scale = abs(page.transformation_matrix.a) or 1
    crop = page.cropbox
    return fitz.Matrix(1 / scale, 0, 0, -1 / scale, crop.x0, page.mediabox.y1 - crop.y0)


def prune(doc, resources: dict, data: bytes, names) -> dict:
    """`resources` without the XObjects of `names` that nothing draws any more, so that saving really drops them.
    A form without resources of its own draws from these too."""
    if not names:
        return resources
    forms = category(doc, resources, "XObject")
    drawn, seen, todo = set(), set(), [data]
    while todo:
        for op in operations(todo.pop()):
            if op.name == "Do" and op.args and isinstance(op.args[-1], Name):
                name = str(op.args[-1])
                drawn.add(name)
                ref = forms.get(name)
                x = getattr(ref, "num", None)
                if (x and x not in seen and doc.xref_get_key(x, "Subtype")[1] == "/Form"
                        and doc.xref_get_key(x, "Resources")[0] == "null"):
                    seen.add(x)
                    todo.append(doc.xref_stream(x) or b"")
    return dict(resources, XObject={k: v for k, v in forms.items() if k not in names or k in drawn})


class SignedError(PermissionError):
    pass


def check_signed(d, force):
    """Changing page content breaks a signature: only with the caller's confirmation."""
    if d.signed and not force:
        raise SignedError("This PDF is digitally signed, and changing its page content breaks the signature.")
