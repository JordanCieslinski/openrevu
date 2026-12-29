import fitz
import pytest

from openrevu import pagemarks
from openrevu.core import Document


def make(tmp_path, pages=3):
    d = fitz.open()
    for i in range(pages):
        p = d.new_page(width=600, height=800)
        p.insert_text((100, 400), f"body {i}")
    d[1].set_rotation(90)
    d[2].set_cropbox(fitz.Rect(40, 50, 560, 750))
    path = str(tmp_path / "a.pdf")
    d.save(path)
    return path


def pixels(path, password=None):
    with open(path, "rb") as f:
        d = fitz.open("pdf", f.read())
    return [pg.get_pixmap(dpi=40).samples for pg in d]


def text(d):
    return [pg.get_text() for pg in d.doc]


def image(tmp_path, colour=80, name="w.png"):
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 20), False)
    pm.clear_with(colour)
    path = str(tmp_path / name)
    pm.save(path)
    return path


def test_add_save_reopen_edit_remove(tmp_path):
    path = make(tmp_path)
    plain = pixels(path)
    d = Document(path)
    d.header_footer(header=("HEAD", "", ""), footer=("", "Page {page} of {pages}", ""))
    d.watermark("SECRETMARK")
    d.bates("AB-", start=5, pages=[1, 2])
    d.watermark_image(image(tmp_path), pages=[0])
    assert len(d._undo) == 4
    d.save()
    d = Document(path)
    kinds = {e["kind"]: e for e in pagemarks.found(d)}
    assert set(kinds) == set(pagemarks.KINDS) and list(kinds["bates"]["pages"]) == [1, 2]
    pagemarks.edit(d, kinds["header_footer"]["group"], header=["NEW", "", ""])
    assert len(d._undo) == 1 and all("NEW" in t and "HEAD" not in t for t in text(d))
    assert "Page 3 of 3" in text(d)[2]
    pagemarks.edit(d, kinds["bates"]["group"], number=20, prefix="Z")
    assert "Z000020" in text(d)[1] and "Z000021" in text(d)[2] and "AB-" not in "".join(text(d))
    pagemarks.edit(d, kinds["watermark_image"]["group"], scale=0.2)
    d.undo()
    d.redo()
    d.save()
    d = Document(path)
    assert {e["kind"] for e in pagemarks.found(d)} == set(pagemarks.KINDS)
    d.move_page(0, 2)
    for e in pagemarks.found(d):
        pagemarks.remove(d, e["group"])
    d.move_page(2, 0)
    d.save()
    assert pixels(path) == plain
    out = fitz.open("pdf", open(path, "rb").read())
    assert not any(out.xref_is_image(x) for x in range(1, out.xref_length()))


def test_untagged_and_copied_pages(tmp_path):
    path = make(tmp_path)
    d = Document(path)
    d.doc[0].insert_text((100, 30), "OLD HEADER")        # made without a tag
    assert pagemarks.found(d) == []
    d.watermark("WM", pages=[0])
    out = str(tmp_path / "x.pdf")
    d.extract_pages([0], out)
    e = Document(out)
    pagemarks.remove(e, pagemarks.found(e)[0]["group"])
    assert "WM" not in text(e)[0] and "OLD HEADER" in text(e)[0]
    with pytest.raises(ValueError):
        pagemarks.remove(e, "nothing")
    assert len(e._undo) == 1


def test_flatten_optimize_grayscale_redaction(tmp_path):
    from openrevu import flattening
    path = make(tmp_path)
    d = Document(path)
    d.watermark("KEEPME")
    d.add_rect(0, (10, 10, 60, 60))
    flattening.flatten(d, recoverable=True)
    flattening.unflatten(d)
    d.optimize(str(tmp_path / "small.pdf"))
    small = Document(str(tmp_path / "small.pdf"))
    pagemarks.remove(small, pagemarks.found(small)[0]["group"])
    assert "KEEPME" not in "".join(text(small))
    pagemarks.remove(d, pagemarks.found(d)[0]["group"])
    assert "KEEPME" not in "".join(text(d)) and len(d.markups()) == 1
    d.undo()
    d.grayscale()
    assert pagemarks.found(d) == [] and "KEEPME" in text(d)[0]
    d.undo()
    d.mark_redaction_text("KEEPME")
    d.apply_redactions()
    assert pagemarks.found(d) == []
    d.save()
    raw = fitz.open("pdf", open(path, "rb").read())
    for x in range(1, raw.xref_length()):
        assert "OR_StampData" not in raw.xref_object(x)


def test_hostile_settings_are_ignored(tmp_path):
    d = Document(make(tmp_path))
    d.watermark("WM")
    for x in d.doc[0].get_contents():
        if d.doc.xref_get_key(x, "OR_Stamp")[0] == "string":
            d.doc.xref_set_key(x, "OR_StampData", "(bm90IGpzb24=)")
    assert [list(e["pages"]) for e in pagemarks.found(d)] == [[1, 2]]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_watermark_is_centred_on_cropped_turned_pages(rotation):
    d = Document()
    p = d.doc.new_page(width=600, height=800)
    p.set_cropbox(fitz.Rect(40, 50, 500, 500))
    p.set_rotation(rotation)
    d.watermark("WIDEWORD")
    pm = d.doc[0].get_pixmap(dpi=36, colorspace=fitz.csGRAY)
    dark = [(x, y) for y in range(pm.height) for x in range(pm.width) if pm.pixel(x, y)[0] < 250]
    xs, ys = zip(*dark)
    assert abs((min(xs) + max(xs)) / 2 - pm.width / 2) < 4 and abs((min(ys) + max(ys)) / 2 - pm.height / 2) < 4
