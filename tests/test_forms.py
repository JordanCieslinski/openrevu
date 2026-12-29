import os

import pymupdf as fitz
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5 import QtCore, QtGui  # noqa: E402
from PyQt5 import QtWidgets as W  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402

from openrevu import form_ui, forms  # noqa: E402
from openrevu.core import Document  # noqa: E402

Qt = QtCore.Qt
CHOICES = [("One", "1"), ("Two", "2"), ("Three", "3")]


@pytest.fixture(scope="module")
def app():
    return W.QApplication.instance() or W.QApplication([])


def blank(tmp_path, rotation=0, crop=False, pages=1):
    d = fitz.open()
    for _ in range(pages):
        p = d.new_page(width=400, height=600)
        if crop:
            p.set_cropbox(fitz.Rect(20, 30, 380, 570))
        p.set_rotation(rotation)
    path = str(tmp_path / f"blank{rotation}{crop}.pdf")
    d.save(path)
    return Document(path)


def full(d):
    """One of every kind, plus a second radio button and a linked text field."""
    forms.add_field(d, 0, (20, 20, 180, 40), "text", "text", "hello")
    forms.add_field(d, 0, (20, 50, 40, 70), "radio", "radio", export="A")
    forms.add_field(d, 0, (50, 50, 70, 70), "radio", "radio", export="B")
    forms.add_field(d, 0, (20, 80, 40, 100), "check", "checkbox")
    forms.add_field(d, 0, (20, 110, 180, 130), "combo", "combo", "2", choices=CHOICES)
    forms.add_field(d, 0, (20, 140, 180, 200), "list", "list", ("1", "3"), choices=CHOICES, multiselect=True)
    forms.add_field(d, 0, (20, 210, 100, 230), "button", "button", "Go")
    forms.add_field(d, 0, (20, 240, 180, 280), "sig", "signature")
    forms.add_field(d, 0, (20, 290, 180, 310), "text", "text")
    return d


def widgets(d, name):
    return [f for f in forms.fields(d) if f.name == name]


def one(d, name):
    return widgets(d, name)[0]


def values(d):
    return {f.name: f.value for f in forms.fields(d)}


def stream(d, field):
    return d.doc.xref_stream(int(d.doc.xref_get_key(field.xref, "AP/N")[1].split()[0]))


def dark(d, rect, pno=0):
    pix = d.doc[pno].get_pixmap(clip=fitz.Rect(rect), colorspace=fitz.csGRAY)
    return sum(1 for v in pix.samples if v < 100)


def reopen(d, tmp_path, name="out.pdf", password=None):
    path = str(tmp_path / name)
    d.save(path)
    return Document(path, password)


def test_every_kind_survives_save(tmp_path):
    d = full(blank(tmp_path))
    forms.set_value(d, one(d, "radio"), True)
    forms.set_value(d, "check", True)
    d = reopen(d, tmp_path)
    got = forms.fields(d)
    assert {f.kind for f in got} == set(forms.KINDS)
    assert values(d) == {"text": "hello", "radio": "A", "check": "Yes", "combo": "2", "list": ("1", "3"),
                         "button": "", "sig": ""}
    assert all(dark(d, f.rect) for f in got if f.kind != "signature")
    assert one(d, "combo").choices == tuple(CHOICES) and b"(Two)" in stream(d, one(d, "combo"))
    assert stream(d, one(d, "list")).count(b" re f Q") == 2      # both selections are shaded
    assert not d.signed and not forms.has_scripts(d)
    assert [f.tab for f in got] == list(range(len(got)))
    # a viewer sees the field values, not only our reading of them
    assert {w.field_name for w in d.doc[0].widgets()} == set(values(d))


def test_radio_group_is_exclusive(tmp_path):
    d = full(blank(tmp_path))
    a, b = widgets(d, "radio")
    parent = d.doc.xref_get_key(a.xref, "Parent")
    assert parent[0] == "xref" and parent == d.doc.xref_get_key(b.xref, "Parent")
    assert (a.on_state, b.on_state) == ("A", "B")
    forms.toggle(d, a)
    forms.toggle(d, b)
    states = [d.doc.xref_get_key(f.xref, "AS")[1] for f in widgets(d, "radio")]
    assert states == ["/Off", "/B"] and [f.checked for f in widgets(d, "radio")] == [False, True]
    n = len(d._undo)
    forms.toggle(d, b)                                           # a click never clears a radio
    assert len(d._undo) == n and one(d, "radio").value == "B"
    with pytest.raises(ValueError):
        forms.set_value(d, "radio", True)                        # which one?
    with pytest.raises(ValueError):
        forms.add_field(d, 0, (80, 50, 100, 70), "radio", "radio", export="A")
    forms.set_value(d, "radio", False)
    assert [f.checked for f in widgets(d, "radio")] == [False, False]


def test_linked_names(tmp_path):
    d = full(blank(tmp_path))
    assert forms.set_value(d, "text", "both") == 2
    assert [f.value for f in widgets(d, "text")] == ["both", "both"]
    assert all(b"(both)" in stream(d, f) for f in widgets(d, "text"))
    forms.add_field(d, 0, (50, 80, 70, 100), "check", "checkbox")
    forms.toggle(d, widgets(d, "check")[1])
    assert [f.checked for f in widgets(d, "check")] == [True, True]
    for name, kind in (("text", "checkbox"), ("button", "button"), ("sig", "signature"), ("a.b", "text")):
        with pytest.raises(ValueError):
            forms.add_field(d, 0, (1, 1, 50, 20), name, kind)
    with pytest.raises(ValueError):
        d.add_form_field(0, (1, 1, 50, 20), "text")              # the old call never links
    d = reopen(d, tmp_path)
    assert [f.value for f in widgets(d, "text")] == ["both", "both"]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotated_and_cropped_pages(tmp_path, rotation):
    d = blank(tmp_path, rotation, crop=True)
    rect = fitz.Rect(30, 40, 190, 60)
    f = forms.add_field(d, 0, rect, "t", "text", "MMMMMMMM")
    assert fitz.Rect(f.rect) == rect and forms.field_at(d, 0, (40, 50)).name == "t"
    assert forms.field_at(d, 0, (10, 10)) is None
    pix = d.doc[0].get_pixmap(clip=rect, colorspace=fitz.csGRAY)
    ink = [(x, y) for y in range(2, pix.height - 2) for x in range(2, pix.width - 2) if pix.pixel(x, y)[0] < 60]
    assert max(x for x, _ in ink) > 40 and max(y for _, y in ink) - min(y for _, y in ink) < 16   # upright
    new = fitz.Rect(50, 100, 250, 130)
    moved = forms.move_field(d, f, new)
    assert max(abs(a - b) for a, b in zip(moved.rect, new)) < 0.1
    saved = forms.fields(reopen(d, tmp_path))[0]
    assert max(abs(a - b) for a, b in zip(saved.rect, new)) < 0.1 and saved.value == "MMMMMMMM"


def test_undo_redo_and_one_step_each(tmp_path):
    d = blank(tmp_path)
    states = []

    def step(fn):
        n = len(d._undo)
        states.append(repr([(f.name, f.value, f.rect, f.flags) for f in forms.fields(d)]))
        fn()
        assert len(d._undo) == n + 1

    step(lambda: forms.add_field(d, 0, (20, 20, 180, 40), "t", "text", "a"))
    step(lambda: forms.add_field(d, 0, (20, 50, 180, 70), "t", "text"))
    step(lambda: forms.add_field(d, 0, (20, 80, 40, 100), "r", "radio"))
    step(lambda: forms.add_field(d, 0, (50, 80, 70, 100), "r", "radio"))
    step(lambda: forms.set_value(d, "t", "b"))
    step(lambda: forms.update_field(d, one(d, "t"), required=True, tooltip="x", rect=(30, 20, 190, 40)))
    step(lambda: forms.rename_field(d, one(d, "t"), "u"))
    step(lambda: forms.duplicate_field(d, one(d, "u")))
    step(lambda: forms.set_tab_order(d, 0, list(reversed(forms.fields(d)))))
    step(lambda: forms.delete_field(d, widgets(d, "r")[0]))
    step(lambda: forms.reset_form(d))
    final = repr([(f.name, f.value, f.rect, f.flags) for f in forms.fields(d)])
    for expected in reversed(states):
        assert d.undo() and repr([(f.name, f.value, f.rect, f.flags) for f in forms.fields(d)]) == expected
    while d.redo():
        pass
    assert repr([(f.name, f.value, f.rect, f.flags) for f in forms.fields(d)]) == final


def test_edit_properties_and_delete(tmp_path):
    d = full(blank(tmp_path))
    n = len(d._undo)
    f = one(d, "combo")
    forms.update_field(d, f)
    forms.update_field(d, f, name="combo", tooltip="", rect=f.rect)
    assert len(d._undo) == n                                     # nothing changed, no step
    f = forms.update_field(d, f, choices=["x", "y"], editable=True, font_size=9, align=2)
    assert f.value == "2" and f.font_size == 9 and f.align == 2
    f = forms.update_field(d, f, editable=False)
    assert f.value == ""                                         # no longer a choice
    with pytest.raises(ValueError):
        forms.rename_field(d, f, "check")
    with pytest.raises(ValueError):
        forms.update_field(d, one(d, "text"), comb=True)         # needs a length
    t = forms.update_field(d, one(d, "text"), max_length=3)
    assert t.value == "hel" and [x.value for x in widgets(d, "text")] == ["hel", "hel"]
    for f in list(forms.fields(d)):
        forms.delete_field(d, f)
    assert forms.fields(d) == [] and not list(d.doc[0].widgets())
    assert reopen(d, tmp_path).form_fields() == []


def test_read_only_max_length_and_choices(tmp_path):
    d = full(blank(tmp_path))
    forms.update_field(d, one(d, "text"), readonly=True)
    forms.add_field(d, 0, (200, 20, 300, 40), "short", "text", max_length=4)
    n = len(d._undo)
    for name, value in (("text", "x"), ("short", "abcde"), ("combo", "nine"), ("list", ("1", "9")),
                        ("button", "x"), ("check", "Maybe")):
        with pytest.raises(ValueError):
            forms.set_value(d, name, value)
    with pytest.raises(KeyError):
        forms.set_value(d, "missing", "x")
    assert len(d._undo) == n
    forms.set_value(d, "combo", "Three")                         # a label stores its export value
    assert values(d)["combo"] == "3"
    forms.update_field(d, one(d, "combo"), editable=True)
    forms.set_value(d, "combo", "custom")
    assert values(d)["combo"] == "custom"


def test_password_and_scrolled_list_appearance(tmp_path):
    d = blank(tmp_path)
    p = forms.add_field(d, 0, (20, 20, 180, 40), "p", "text", "secret", password=True)
    assert b"secret" not in stream(d, p) and b"******" in stream(d, p) and values(d)["p"] == "secret"
    lst = forms.add_field(d, 0, (20, 50, 180, 80), "l", "list", "g", choices=list("abcdefg"))
    assert b"(g)" in stream(d, lst) and b"(a)" not in stream(d, lst) and b" re f Q" in stream(d, lst)
    assert [c[1] for c in one(d, "l").choices] == list("abcdefg")
    assert forms.field_data(d) == {"l": "g"}


def test_reset(tmp_path):
    d = full(blank(tmp_path))
    forms.update_field(d, one(d, "text"), default="start")
    forms.update_field(d, one(d, "check"), default="Yes")
    n = len(d._undo)
    assert forms.reset_form(d) == 4 and len(d._undo) == n + 1
    assert values(d) == {"text": "start", "radio": "Off", "check": "Yes", "combo": "", "list": (),
                         "button": "", "sig": ""}
    assert forms.reset_form(d) == 0 and len(d._undo) == n + 1


@pytest.mark.parametrize("fmt", ["fdf", "xfdf", "csv"])
def test_data_round_trip(tmp_path, fmt):
    d = full(blank(tmp_path))
    forms.update_field(d, one(d, "text"), multiline=True)
    forms.set_value(d, "text", "=1+1 <&> (é Ω)\n\\ -x")
    forms.add_field(d, 0, (200, 20, 300, 40), "dde", "text", "-2+3+cmd|'/c calc'!A0")
    forms.add_field(d, 0, (200, 50, 300, 70), "num", "text", "-2.5")
    forms.set_value(d, one(d, "radio"), True)
    forms.set_value(d, "check", True)
    want = forms.field_data(d)
    path = str(tmp_path / f"data.{fmt}")
    assert forms.export_data(d, path) == 7
    forms.reset_form(d)
    n = len(d._undo)
    got = forms.import_data(d, path)
    assert not got["unknown"] and not got["rejected"] and forms.field_data(d) == want and len(d._undo) == n + 1
    assert forms.import_data(d, path)["applied"] == [] and len(d._undo) == n + 1
    if fmt == "csv":
        text = open(path, encoding="utf-8-sig").read()
        assert "'=1+1" in text and "'-2+3+cmd" in text and "num,-2.5" in text


def test_hostile_data(tmp_path):
    d = full(blank(tmp_path))
    forms.update_field(d, one(d, "check"), readonly=True)

    def load(name, blob):
        path = tmp_path / name
        path.write_bytes(blob)
        return forms.import_data(d, str(path))

    got = load("a.csv", b"name,value\nnobody,1\ncheck,Yes\ncombo,9\nradio,A\nbutton,x\ncombo2,1\n")
    assert got["unknown"] == ["nobody", "combo2"] and set(got["rejected"]) == {"check", "combo", "button"}
    assert got["applied"] == ["radio"]
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP")
    xxe = (f'<?xml version="1.0"?><!DOCTYPE xfdf [<!ENTITY x SYSTEM "{secret.as_uri()}">]>'
           '<xfdf><fields><field name="text"><value>&x;</value></field></fields></xfdf>')
    n = len(d._undo)
    for name, blob in (("x.xfdf", xxe.encode()), ("u.xfdf", xxe.encode("utf-16")), ("b.xfdf", b"<xfdf"),
                       ("c.fdf", b"not fdf"), ("d.fdf", b"%FDF-1.2\ngarbage"), ("e.csv", b"\xff\xfe\x00"),
                       ("big.csv", b"a,b\n" * 2_000_000), ("many.csv", b"".join(b"n%d,1\n" % i for i in range(10001)))):
        with pytest.raises(ValueError):
            load(name, blob)
    with pytest.raises(ValueError):
        forms.import_data(d, str(tmp_path / "data.txt"))
    assert len(d._undo) == n and values(d)["text"] == "hello"
    script = (b"%FDF-1.2\n1 0 obj<</FDF<</Fields[<</T(text)/V(ok)/A<</S/JavaScript/JS(app.alert\\(1\\))>>>>]"
              b">>>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF")
    assert load("s.fdf", script)["applied"] == ["text"] and not forms.has_scripts(d)


@pytest.mark.parametrize("action", ["flatten", "grayscale", "both"])
@pytest.mark.parametrize("rotation", [0, 90])
def test_flatten_and_grayscale_keep_values(tmp_path, action, rotation):
    d = full(blank(tmp_path, rotation))
    forms.set_value(d, one(d, "radio"), True)
    forms.set_value(d, "check", True)
    d = reopen(d, tmp_path)
    shown = [f for f in forms.fields(d) if f.kind != "signature"]
    before = [dark(d, f.rect) for f in shown]
    if action != "flatten":
        d.grayscale()
    if action != "grayscale":
        d.flatten()
        assert not list(d.doc[0].widgets()) and "hello" in d.doc[0].get_text() and "Two" in d.doc[0].get_text()
    d = reopen(d, tmp_path, "after.pdf")
    for f, n in zip(shown, before):
        assert abs(dark(d, f.rect) - n) <= n * 0.25 + 4, f.name


def test_encrypted(tmp_path):
    path = str(tmp_path / "enc.pdf")
    full(blank(tmp_path)).save_encrypted(path, "pw", allow_modify=True)
    d = Document(path, "pw")
    forms.set_value(d, "text", "hidden")
    forms.add_field(d, 0, (200, 20, 300, 40), "more", "text", "x")
    assert d.undo() and d.redo()
    d = reopen(d, tmp_path, "enc2.pdf", "pw")
    assert d.doc.is_encrypted is False and values(d)["text"] == "hidden" and values(d)["more"] == "x"
    assert b"hidden" not in open(tmp_path / "enc2.pdf", "rb").read()


def test_foreign_file(tmp_path):
    """Inherited keys, indirect arrays, odd on-states, scripts: made by hand, not by us."""
    d = fitz.open()
    page = d.new_page()

    def obj(src):
        x = d.get_new_xref()
        d.update_object(x, src)
        return x

    def stream_obj():
        x = obj("<</Type/XObject/Subtype/Form/BBox[0 0 20 20]>>")
        d.update_stream(x, b"0 g 5 5 10 10 re f")
        return x

    s = stream_obj()
    text, radios = obj("<<>>"), obj("<<>>")
    js = "<</S/JavaScript/JS(event.value = 1;)>>"
    kid = obj(f"<</Type/Annot/Subtype/Widget/Rect[20 700 200 720]/Parent {text} 0 R>>")
    on = [obj(f"<</Type/Annot/Subtype/Widget/Rect[{20 + i * 30} 660 {40 + i * 30} 680]/Parent {radios} 0 R/AS/Off"
              f"/AP<</N<</Off {s} 0 R/{state} {s} 0 R>>>>>>") for i, state in enumerate(("Big#20One", "2"))]
    outer = obj(f"<</T(form)/Kids {obj(f'[{text} 0 R]')} 0 R/FT/Tx/MaxLen 5/DA(0 g /TiRo 9 Tf)/Q 1>>")
    d.update_object(text, f"<</T(name)/Parent {outer} 0 R/Kids[{kid} 0 R]/AA<</C {js}/F {js}>>>>")
    d.update_object(radios, f"<</FT/Btn/Ff 49152/T(pick)/Kids {obj(f'[{on[0]} 0 R {on[1]} 0 R]')} 0 R>>")
    d.xref_set_key(page.xref, "Annots", f"{obj(f'[{kid} 0 R {on[0]} 0 R {on[1]} 0 R]')} 0 R")
    form = obj(f"<</Fields[{outer} 0 R {radios} 0 R]/CO[{text} 0 R]/NeedAppearances true>>")
    d.xref_set_key(d.pdf_catalog(), "AcroForm", f"{form} 0 R")
    d.save(str(tmp_path / "foreign.pdf"))

    d = Document(str(tmp_path / "foreign.pdf"))
    f = one(d, "form.name")
    assert (f.kind, f.max_length, f.font_size, f.align) == ("text", 5, 9, 1) and forms.has_scripts(d)
    assert [w.on_state for w in widgets(d, "pick")] == ["Big One", "2"]
    with pytest.raises(ValueError):
        forms.set_value(d, f, "toolong")
    forms.set_value(d, f, "hi")
    forms.set_value(d, widgets(d, "pick")[0], True)
    d = reopen(d, tmp_path)
    assert values(d) == {"form.name": "hi", "pick": "Big One"} and forms.has_scripts(d)
    node = d.doc.xref_get_key(one(d, "form.name").xref, "Parent")[1].split()[0]
    assert d.doc.xref_get_key(int(node), "AA/C/JS")[1] == "event.value = 1;"
    assert b"(hi)" in stream(d, one(d, "form.name"))
    assert forms.rename_field(d, one(d, "form.name"), "form.other").name == "form.other"
    forms.add_field(d, 0, (10, 10, 100, 30), "new", "text")
    forms.delete_field(d, one(d, "form.other"))
    assert set(values(d)) == {"pick", "new"}


def test_xfa_is_refused(tmp_path):
    d = full(blank(tmp_path))
    cat = d.doc.pdf_catalog()
    d.doc.xref_set_key(cat, "AcroForm/XFA", "(x)")
    assert forms.fields(d) and not forms.is_dynamic_xfa(d)       # a hybrid form still fills
    d.doc.xref_set_key(cat, "NeedsRendering", "true")
    assert forms.is_dynamic_xfa(d) and forms.fields(d) == []
    n = len(d._undo)
    with pytest.raises(forms.FormError, match="XFA"):
        forms.set_value(d, "text", "x")
    assert len(d._undo) == n


def test_held_page_sees_delete_move_and_reorder(tmp_path):
    d = blank(tmp_path)
    d.add_rect(0, fitz.Rect(300, 300, 350, 350))
    forms.add_field(d, 0, (20, 20, 180, 40), "a", "text", "AAAA")
    forms.add_field(d, 0, (20, 50, 180, 70), "b", "text", "BBBB")
    held = d.markups()[0]                                       # keeps the page object alive
    a, b = forms.fields(d)
    forms.delete_field(d, a)

    def ink(rect):
        return sum(v < 100 for v in d.render(0, clip=fitz.Rect(rect)).samples)

    assert ink(a.rect) == 0 and [w.field_name for w in d._page(0).widgets()] == ["b"]
    b = forms.move_field(d, one(d, "b"), (200, 100, 360, 120))
    assert ink((20, 50, 180, 70)) == 0 and ink(b.rect) and held.rect.width > 0
    forms.add_field(d, 0, (20, 20, 180, 40), "c", "text")
    forms.set_tab_order(d, 0, list(reversed(forms.fields(d))))
    assert [f.name for f in forms.fields(d)] == ["c", "b"]


def test_hidden_fields_and_shared_radio_states(app, tmp_path):
    d = blank(tmp_path)
    forms.add_field(d, 0, (20, 20, 180, 40), "h", "text", "x")
    forms.add_field(d, 0, (20, 50, 40, 70), "r", "radio", export="A")
    forms.add_field(d, 0, (50, 50, 70, 70), "r", "radio", export="B")
    d.doc.xref_set_key(one(d, "h").xref, "F", "6")              # hidden and printed
    second = widgets(d, "r")[1].xref
    states = d.doc.xref_get_key(second, "AP/N/B")[1]
    d.doc.xref_set_key(second, "AP/N", f"<</A {states}/Off {states}>>")      # both buttons are now "A"
    assert forms.field_at(d, 0, (30, 30)) is None and values(d)["h"] == "x"
    c = Canvas(d)
    assert not c.ctl.click(0, (30, 30))
    c.click("r", 1)
    assert [f.checked for f in widgets(d, "r")] == [False, True]
    c.click("r", 0)
    assert [f.checked for f in widgets(d, "r")] == [True, False]
    c.ctl.next()
    assert c.ctl.field.name == "r"
    forms.delete_field(d, widgets(d, "r")[0])
    assert one(d, "r").on_state == "A" and not one(d, "r").checked


def test_delete_selected_radio_duplicate_button_and_signed_flags(tmp_path):
    d = full(blank(tmp_path))
    forms.set_value(d, widgets(d, "radio")[0], True)
    forms.delete_field(d, widgets(d, "radio")[0])
    assert one(d, "radio").value == "Off"
    copy = forms.duplicate_field(d, one(d, "button"))
    assert d.doc.xref_get_key(copy.xref, "MK/CA")[1] == "Go"
    d.doc.xref_set_key(d.doc.pdf_catalog(), "AcroForm/SigFlags", "3")
    forms.add_field(d, 0, (200, 20, 300, 60), "sig2", "signature")
    assert d.doc.get_sigflags() == 3
    with pytest.raises(ValueError):
        forms.add_field(d, 0, (1, 1, 50, 20), "comb", "text", comb=True)


@pytest.mark.parametrize("rect", ["null", "[1 2]", "[/a /b /c /d]", "(x)"])
def test_damaged_widget_is_left_out(tmp_path, rect):
    d = full(blank(tmp_path))
    before, bad = [f.xref for f in forms.fields(d)], one(d, "text").xref
    d.doc.xref_set_key(bad, "Rect", rect)
    assert [f.xref for f in forms.fields(d)] == [x for x in before if x != bad]


def test_no_form_does_not_load_pages(tmp_path):
    d = blank(tmp_path, pages=200)
    assert forms.fields(d) == [] and d.form_fields() == [] and d._pcache == {}


# ---- editors ----
@pytest.fixture(autouse=True)
def close_views():
    """A dropped view that is still shown can be garbage collected in the middle of its own paintEvent."""
    yield
    while Canvas.live:
        Canvas.live.pop().view.close()


class Canvas:
    """The least a canvas does: map page points to a widget and forward clicks."""
    live = []

    def __init__(self, d, zoom=2.0):
        self.live.append(self)
        self.zoom, self.view = zoom, W.QWidget()
        self.view.resize(800, 1200)
        self.view.show()
        self.view.activateWindow()
        W.QApplication.setActiveWindow(self.view)
        self.changes, self.errors = [], []
        self.ctl = form_ui.FormController(d, self.view, self.to_widget, zoom=lambda: self.zoom)
        self.ctl.changed.connect(lambda: self.changes.append(1))
        self.ctl.error.connect(self.errors.append)
        self.d = d

    def to_widget(self, pno, r):
        z = self.zoom
        return QtCore.QRect(round(r.x0 * z), round(r.y0 * z), round(r.width * z), round(r.height * z))

    def click(self, name, i=0):
        f = widgets(self.d, name)[i]
        c = fitz.Rect(f.rect)
        return self.ctl.click(f.page, ((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2))


def test_line_editor_keys(app, tmp_path):
    d = full(blank(tmp_path))
    c = Canvas(d)
    n = len(d._undo)
    assert c.click("text") and c.ctl.editing and c.ctl.editor.geometry() == QtCore.QRect(40, 40, 320, 40)
    QTest.keyClicks(c.ctl.editor, "typed")
    QTest.keyClick(c.ctl.editor, Qt.Key_Escape)
    assert not c.ctl.editing and values(d)["text"] == "hello" and len(d._undo) == n
    c.click("text")
    QTest.keyClick(c.ctl.editor, Qt.Key_Return)
    assert not c.ctl.editing and len(d._undo) == n               # unchanged
    c.click("text")
    QTest.keyClicks(c.ctl.editor, "typed")
    QTest.keyClick(c.ctl.editor, Qt.Key_Return)
    assert values(d)["text"] == "typed" and len(d._undo) == n + 1 and c.changes == [1]
    assert not c.ctl.click(0, (390, 590))                        # empty page
    c.click("text")
    c.ctl.editor.setText("blurred")
    other = W.QLineEdit(c.view)
    other.show()
    other.setFocus(Qt.MouseFocusReason)
    app.processEvents()
    assert not c.ctl.editing and values(d)["text"] == "blurred" and len(d._undo) == n + 2


def test_tab_moves_between_fields(app, tmp_path):
    d = full(blank(tmp_path))
    c = Canvas(d)
    seen = []
    c.ctl.navigated.connect(lambda f: seen.append(f.name))
    c.click("text")
    c.ctl.editor.setText("one")
    QTest.keyClick(c.ctl.editor, Qt.Key_Tab)
    assert seen == ["radio"] and not c.ctl.editing and values(d)["text"] == "one"
    QTest.keyClick(c.ctl.editor, Qt.Key_Space)
    assert values(d)["radio"] == "A"
    QTest.keyClick(c.ctl.editor, Qt.Key_Backtab, Qt.ShiftModifier)
    assert c.ctl.field.name == "text" and c.ctl.editing
    QTest.keyClick(c.ctl.editor, Qt.Key_Backtab, Qt.ShiftModifier)
    assert c.ctl.field.name == "text" and c.ctl.field.index == 1   # wrapped to the last


def test_toggle_combo_list_and_multiline(app, tmp_path):
    d = full(blank(tmp_path))
    c = Canvas(d)
    c.click("check")
    assert values(d)["check"] == "Yes" and c.ctl.editor is None
    c.click("check")
    assert values(d)["check"] == "Off"

    c.click("combo")
    QTest.keyClick(c.ctl.editor, Qt.Key_Down)
    QTest.keyClick(c.ctl.editor, Qt.Key_Return)
    assert values(d)["combo"] == "3"

    c.click("list")
    ed = c.ctl.editor
    QTest.mouseClick(ed.viewport(), Qt.LeftButton, pos=ed.visualItemRect(ed.item(1)).center())
    QTest.keyClick(ed, Qt.Key_Return)
    assert values(d)["list"] == ("1", "2", "3")

    forms.update_field(d, one(d, "text"), multiline=True, max_length=8)
    c.click("text")
    ed = c.ctl.editor
    ed.selectAll()
    QTest.keyClicks(ed, "ab")
    QTest.keyClick(ed, Qt.Key_Return)
    QTest.keyClicks(ed, "cdefghij")
    assert c.ctl.editing and len(ed.toPlainText()) == 8
    QTest.keyClick(ed, Qt.Key_Return, Qt.ControlModifier)
    assert values(d)["text"] == "ab\ncdefg"
    n = len(d._undo)
    assert c.click("button") and len(d._undo) == n


def test_stale_and_refused(app, tmp_path):
    d = full(blank(tmp_path))
    c = Canvas(d)
    forms.set_value(d, "text", "second")
    c.click("text")
    c.ctl.editor.setText("pending")
    d.undo()
    assert not c.ctl.editing and c.ctl.commit() and values(d)["text"] == "hello"
    c.click("text")
    c.ctl.editor.setText("pending")
    reopen(d, tmp_path)                                          # saving reloads the document
    assert c.ctl.commit() and values(d)["text"] == "hello"
    c.click("text")
    forms.set_value(d, "text", "by someone else")
    assert c.ctl.commit() and values(d)["text"] == "by someone else"
    c.click("text")
    c.ctl.editor.setText("mine")
    forms.update_field(d, one(d, "text"), readonly=True)
    assert not c.ctl.commit() and c.ctl.editing and "read-only" in c.errors[-1]
    c.ctl.cancel()
    c.click("combo")
    forms.delete_field(d, one(d, "combo"))
    QTest.keyClick(c.ctl.editor, Qt.Key_Down)
    assert c.ctl.commit() and not c.ctl.editing and "combo" not in values(d)


def test_properties_dialog(app, tmp_path):
    d = full(blank(tmp_path))
    dlg = form_ui.FieldPropertiesDialog(one(d, "combo"), doc=d)
    assert dlg.changes() == {}
    dlg.show()
    QTest.keyClicks(dlg.name, "2")
    dlg.flags["required"].click()          # where the box itself is depends on the style of the system
    dlg.choices.setPlainText("Red | r\nTwo | 2")
    n = len(d._undo)
    QTest.mouseClick(dlg.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.Ok), Qt.LeftButton)
    assert dlg.result() == W.QDialog.Accepted and len(d._undo) == n + 1
    f = one(d, "combo2")
    assert f.required and f.choices == (("Red", "r"), ("Two", "2")) and f.value == "2"
    for field in forms.fields(d):
        assert form_ui.FieldPropertiesDialog(field).changes() == {}, field.kind


def test_highlights_use_the_palette(app, tmp_path):
    d = full(blank(tmp_path))
    forms.update_field(d, one(d, "check"), required=True)
    img = QtGui.QImage(400, 600, QtGui.QImage.Format_ARGB32)
    img.fill(Qt.white)
    pal = QtGui.QPalette()
    pal.setColor(QtGui.QPalette.Highlight, QtGui.QColor(0, 0, 255))
    p = QtGui.QPainter(img)
    form_ui.paint_highlights(p, forms.fields(d), lambda f: QtCore.QRectF(*f.rect[:2], fitz.Rect(f.rect).width,
                                                                         fitz.Rect(f.rect).height), pal)
    p.end()
    plain, required = img.pixelColor(100, 30), img.pixelColor(30, 90)
    assert plain.blue() == 255 and 200 < plain.red() < 255 and required.red() < plain.red()
    assert img.pixelColor(20, 90).red() < 40
