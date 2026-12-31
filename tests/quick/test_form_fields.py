"""Filling in, placing and flattening form fields."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from openrevu import forms
from openrevu.core import Document

from conftest import PAGES, Hand, pump


def form(b):
    """Fields on the page that is open: two texts, a longer one, two boxes, a list, a locked one."""
    d = b.document
    forms.add_field(d, 0, (100, 50, 250, 70), "Vendor")
    forms.add_field(d, 0, (100, 80, 250, 100), "City", max_length=5)
    forms.add_field(d, 0, (100, 110, 250, 160), "Notes", multiline=True)
    forms.add_field(d, 0, (300, 50, 314, 64), "Checking", "checkbox")
    forms.add_field(d, 0, (300, 80, 314, 94), "Savings", "checkbox")
    forms.add_field(d, 0, (300, 110, 400, 130), "State", "combo", choices=("FL", "GA", "AL"))
    forms.add_field(d, 0, (300, 140, 400, 160), "Locked", value="fixed", readonly=True)
    d.clear_history()
    b._after_edit(None)
    return d


def value(b, name):
    return next(f for f in forms.fields(b.document) if f.name == name).value


def middle(b, name, pno=0):
    f = next(f for f in forms.fields(b.document) if f.name == name)
    return (f.rect[0] + f.rect[2]) / 2, (f.rect[1] + f.rect[3]) / 2


def click(b, name):
    Hand(b).click(middle(b, name))


@pytest.mark.parametrize("opened", PAGES, indirect=True, ids=str)
@pytest.mark.parametrize("tool", ["pan", "select"])
def test_fill_in_with_a_click(opened, tool, tmp_path):
    b = opened
    form(b)
    assert len(b.forms.boxes) == 6                             # not the locked one
    b.setTool(tool)
    click(b, "Vendor")
    assert b.forms.active["active"] and b.forms.active["kind"] == "text"
    b.forms.setText("Acme Supply")
    click(b, "Checking")                                       # the next click keeps it, and ticks this
    assert value(b, "Vendor") == "Acme Supply" and value(b, "Checking") == "Yes"
    click(b, "State")
    assert [c["label"] for c in b.forms.active["choices"]] == ["FL", "GA", "AL"]
    b.forms.choose("GA")
    assert value(b, "State") == "GA" and not b.forms.active["active"]
    b.run("undo")
    b.run("undo")
    assert value(b, "Checking") == "Off" and value(b, "Vendor") == "Acme Supply"
    path = str(tmp_path / "filled.pdf")
    click(b, "City")
    b.forms.setText("Tampa")                                   # still being typed when it is saved
    b.saveAs(path)
    assert {f.name: f.value for f in forms.fields(Document(path))}["City"] == "Tampa"


def test_a_locked_field_and_a_markup_on_top(opened):
    b = opened
    form(b)
    said = []
    b.message.connect(said.append)
    click(b, "Locked")
    assert said == ["This field is locked by the form."] and not b.forms.active["active"]
    b.setTool("highlight")
    b.setTool("rectangle")
    Hand(b).drag((120, 60), (240, 60 + 30))
    b.setTool("pan")
    b.clearSelection()
    Hand(b).click((180, 60))                                   # its edge: the markup is on top
    assert b.selection.get("count") == 1 or b.forms.active["active"]


def test_dragging_from_a_field_still_moves_the_page(opened):
    b = opened
    form(b)
    b.setTool("pan")
    b.view.set_zoom(3)
    before = b.view.sx, b.view.sy
    Hand(b).drag((180, 60), (140, 40))
    assert (b.view.sx, b.view.sy) != before and not b.forms.active["active"]


@pytest.mark.parametrize("opened", PAGES, indirect=True, ids=str)
def test_place_change_and_undo(opened):
    b = opened
    b.setTool("textField")
    Hand(b).drag((100, 100), (260, 124))
    f, = forms.fields(b.document)
    assert f.kind == "text" and f.rect == pytest.approx((100, 100, 260, 124), abs=1)
    assert b.tool == "textField" and b.forms.picked["name"] == f.name == "Text"        # the tool stays in hand
    Hand(b).drag((180, 112), (200, 142))                       # by its middle: moved
    f, = forms.fields(b.document)
    assert f.rect == pytest.approx((120, 130, 280, 154), abs=1)
    Hand(b).drag((280, 154), (300, 170))                       # by its corner: larger
    f, = forms.fields(b.document)
    assert f.rect == pytest.approx((120, 130, 300, 170), abs=1)
    b.forms.rename("Vendor name")
    b.forms.setMultiline(True)
    f, = forms.fields(b.document)
    assert f.name == "Vendor name" and f.multiline
    b.setTool("checkField")
    Hand(b).drag((320, 60), (340, 70))
    Hand(b).click((320, 220))
    boxes = [f for f in forms.fields(b.document) if f.kind == "checkbox"]
    assert [round(f.rect[2] - f.rect[0]) for f in boxes] == [20, 14]
    assert boxes[0].rect[3] - boxes[0].rect[1] == pytest.approx(20, abs=.5)
    b.setTool("listField")
    Hand(b).click((100, 300))
    b.forms.setChoices("Yes, No , Maybe,")
    f = forms.fields(b.document)[-1]
    assert [c[0] for c in f.choices] == ["Yes", "No", "Maybe"]
    b.deleteSelection()
    assert len(forms.fields(b.document)) == 3
    b.setTool("pan")
    assert not b.forms.picked["shown"]
    click(b, "Vendor name")
    b.forms.setText("Acme")
    b.forms.commit()
    assert value(b, "Vendor name") == "Acme"
    while b.canUndo:
        b.run("undo")
    assert not forms.fields(b.document)


def test_same_name_fills_together_until_renamed(opened):
    b, d = opened, opened.document
    forms.add_field(d, 0, (100, 50, 250, 70), "Name")
    forms.add_field(d, 0, (100, 150, 250, 170), "Other")
    second = forms.fields(d)[1]
    d.doc.xref_set_key(second.xref, "T", "(Name)")             # two fields with one name, as some programs write
    d.revision += 1
    b._after_edit(None)
    b.setTool("pan")
    Hand(b).click((150, 60))
    b.forms.setText("Acme")
    b.forms.commit()
    assert [f.value for f in forms.fields(d)] == ["Acme", "Acme"]
    b.setTool("textField")
    Hand(b).click((150, 160))
    b.forms.rename("Signer")
    assert [f.name for f in forms.fields(b.document)] == ["Name", "Signer"]
    b.setTool("pan")
    Hand(b).click((150, 160))
    b.forms.setText("Pat")
    b.forms.commit()
    assert [f.value for f in forms.fields(b.document)] == ["Acme", "Pat"]


@pytest.mark.parametrize("copy", [False, True])
@pytest.mark.parametrize("opened", PAGES, indirect=True, ids=str)
def test_flattened_fields_cannot_be_changed(opened, tmp_path, copy):
    b = opened
    form(b)
    click(b, "Vendor")
    b.forms.setText("Acme Supply")
    b.forms.commit()
    click(b, "Checking")
    path = str(tmp_path / "flat.pdf")
    before = b.document._page(0).get_pixmap(dpi=100)
    if copy:
        b.saveCopy(path, True)
        assert len(forms.fields(b.document)) == 7              # the open one can still be filled in
    else:
        said = []
        b.message.connect(said.append)
        b.run("flatten")
        b.pageTools.flatten(True)
        assert said[-1] == "Flattened 7 form fields."
        assert not b.forms.boxes and not forms.fields(b.document)
        b.saveAs(path)
    flat = Document(path)
    assert not forms.fields(flat) and not flat._page(0).first_widget and not flat.markups()
    assert "Acme Supply" in flat._page(0).get_text()
    after = flat._page(0).get_pixmap(dpi=100)
    a, z = before.samples, after.samples
    assert sum(abs(p - q) > 60 for p, q in zip(a[::7], z[::7])) < len(a) / 7 * .002      # it looks the same


def test_claude_waits_while_a_field_is_filled_in(opened):
    form(opened)
    click(opened, "Vendor")
    assert opened.forms.active["active"]
    from openrevu.quick.claude import QuickHost
    assert QuickHost(opened).busy(True) == "the user is filling in a form field" and not QuickHost(opened).busy(False)


def test_the_keys_in_the_window(window):
    w, b = window, window.backend
    form(b)
    w.settle()
    w.click(w.point(middle(b, "Vendor")))
    w.settle()
    for letter in "Acme":
        QTest.keyClick(w.root, letter)
    w.key(Qt.Key_Tab)
    for letter in "Orlando":
        QTest.keyClick(w.root, letter)
    w.key(Qt.Key_Tab)
    assert value(b, "Vendor") == "Acme" and value(b, "City") == "Orlan"
    for letter in "one":
        QTest.keyClick(w.root, letter)
    w.key(Qt.Key_Return)
    QTest.keyClick(w.root, "2")
    w.key(Qt.Key_Tab)
    assert value(b, "Notes").splitlines() == ["one", "2"]
    w.key(Qt.Key_Space)                                        # ticks, and does not take the page
    assert value(b, "Checking") == "Yes"
    w.key(Qt.Key_Tab)
    w.key(Qt.Key_Tab)
    assert b.forms.active["kind"] == "combo"
    w.key(Qt.Key_Down)
    w.key(Qt.Key_Return)
    assert value(b, "State") == "GA"
    w.click(w.point(middle(b, "Vendor")))
    QTest.keyClick(w.root, "x")
    w.key(Qt.Key_Escape)
    assert value(b, "Vendor") == "Acme" and not b.forms.active["active"]
    w.click(w.point(middle(b, "Savings")))
    w.click(w.point(middle(b, "Savings")))
    assert value(b, "Savings") == "Off" and not b.zoomBox["active"]


def test_the_panel_in_the_window(window):
    w, b = window, window.backend
    b.setTool("textField")
    w.drag(w.point((100, 100)), w.point((250, 125)))
    w.settle()
    name = next(w.items(lambda i: i.objectName() == "fieldName"))
    QTest.mouseDClick(w.root, Qt.LeftButton, Qt.NoModifier, w.centre(name))
    for letter in "Vendor":
        QTest.keyClick(w.root, letter)
    w.key(Qt.Key_Return)
    assert [f.name for f in forms.fields(b.document)] == ["Vendor"]
    w.key(Qt.Key_Delete)
    assert not forms.fields(b.document)
    w.key(Qt.Key_Escape)
    assert b.tool == "pan"
