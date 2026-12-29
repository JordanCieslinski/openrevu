import zlib

import fitz
import pytest

from openrevu import attachments, flattening, markup_shapes
from openrevu.attachments import safe_name
from openrevu.core import Document


def make(rotation=0, crop=False):
    d = Document()
    p = d.doc.new_page(width=600, height=800)
    if crop:
        p.set_cropbox(fitz.Rect(30, 40, 560, 760))
    p.set_rotation(rotation)
    return d


def file(tmp_path, name, data=b"hello"):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


@pytest.mark.parametrize("bad, good", [
    ("..\\..\\x.exe", "x.exe"), ("C:/a/b.txt", "b.txt"), ("/etc/passwd", "passwd"), ("CON.txt", "_CON.txt"),
    ("lpt1", "_lpt1"), ("a\u202egpj.exe", "agpj.exe"), ("a\x00b\n.pdf", "ab.pdf"), ("evil.exe. . ", "evil.exe"),
    ('a<b>:"|?*.txt', "a_b______.txt"), ("", "attachment"), ("..", "attachment"), (None, "attachment"),
])
def test_hostile_names(bad, good):
    assert safe_name(bad) == good


def test_long_name_and_program_types():
    name = safe_name("é" * 400 + ".pdf")
    assert len(name.encode("utf-8")) <= 150 and name.endswith(".pdf")
    assert attachments.is_program("x.EXE ") and attachments.is_program("a.pdf.bat") and not attachments.is_program("a.pdf")


def test_add_delete_reopen_one_step_each(tmp_path):
    d = make()
    name = "Plän – 図面.txt"
    attachments.add(d, file(tmp_path, name, b"one"))
    attachments.add_markup(d, 0, (100, 100), file(tmp_path, name, b"two"))
    assert len(d._undo) == 2
    d.save(str(tmp_path / "o.pdf"))
    d = Document(str(tmp_path / "o.pdf"))
    got = attachments.items(d)
    assert [i.name for i in got] == [name, name]
    assert [attachments.read(d, i) for i in got] == [b"one", b"two"]
    attachments.delete(d, got[0])
    assert len(d._undo) == 1 and len(attachments.items(d)) == 1
    d.undo()
    assert len(attachments.items(d)) == 2
    with pytest.raises(ValueError, match="PDF itself"):
        attachments.save_out(d, attachments.items(d)[0], d.path)
    assert open(d.path, "rb").read(5) == b"%PDF-"


def test_bomb_is_stopped(tmp_path, monkeypatch):
    d = make()
    attachments.add(d, file(tmp_path, "a.txt"))
    stream = attachments._stream_xref(attachments._tree(d.doc)[0][0])
    d.doc.update_stream(stream, zlib.compress(b"\0" * 5_000_000), compress=False)
    d.doc.xref_set_key(stream, "Filter", "/FlateDecode")
    monkeypatch.setattr(attachments, "MAX_SIZE", 1_000_000)
    with pytest.raises(ValueError, match="larger"):
        attachments.save_out(d, attachments.items(d)[0], tmp_path / "out")
    assert not (tmp_path / "out").exists()
    with pytest.raises(ValueError, match="larger"):
        attachments.add(d, file(tmp_path, "big", b"x" * 1_000_001))


def test_name_tree_with_kids(tmp_path):
    d = make()
    attachments.add(d, file(tmp_path, "a.txt", b"A"))
    doc = d.doc
    kind, names = doc.xref_get_key(doc.pdf_catalog(), "Names/EmbeddedFiles/Names")
    leaf = doc.get_new_xref()
    doc.update_object(leaf, f"<</Names {names}/Limits[(a.txt)(a.txt)]>>")
    doc.xref_set_key(doc.pdf_catalog(), "Names/EmbeddedFiles", f"<</Kids[{leaf} 0 R]>>")
    assert [i.name for i in attachments.items(d)] == ["a.txt"]
    attachments.add(d, file(tmp_path, "b.txt", b"B"))
    assert [attachments.read(d, i) for i in attachments.items(d)] == [b"A", b"B"]
    attachments.delete(d, attachments.items(d)[0])
    assert [i.name for i in attachments.items(d)] == ["b.txt"] and attachments.read(d, attachments.items(d)[0]) == b"B"


def test_locked_paperclip(tmp_path):
    d = make()
    attachments.add_markup(d, 0, (100, 100), file(tmp_path, "a.txt"))
    markup_shapes.set_locked(d.markups()[0], True)
    steps = len(d._undo)
    with pytest.raises(ValueError, match="locked"):
        attachments.delete(d, attachments.items(d)[0])
    assert len(d._undo) == steps and len(d.markups()) == 1


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("cropped_page", [False, True])
def test_paperclip_lands_where_clicked_and_survives_a_move(tmp_path, rotation, cropped_page):
    d = make(rotation, cropped_page)
    attachments.add_markup(d, 0, (100, 150), file(tmp_path, "图.txt", b"Z"))
    m = d.markups()[0]
    assert abs(m.rect.x0 - 100) < 1.5 and abs(m.rect.y0 - 150) < 1.5, m.rect
    m.move(40, 60)
    d.save(str(tmp_path / "o.pdf"))
    d = Document(str(tmp_path / "o.pdf"))
    m, item = d.markups()[0], attachments.items(d)[0]
    assert abs(m.rect.x0 - 140) < 1.5 and abs(m.rect.y0 - 210) < 1.5, m.rect
    assert item.name == "图.txt" and attachments.read(d, item) == b"Z"


def test_other_markup_actions_keep_the_file(tmp_path):
    d = make()
    attachments.add_markup(d, 0, (100, 100), file(tmp_path, "a.txt", b"Z"))
    with pytest.raises(ValueError):
        markup_shapes.copy_markup(d.markups()[0])
    d.export_csv(str(tmp_path / "m.csv"))
    d.export_summary_csv(str(tmp_path / "s.csv"))
    d.add_rect(0, (10, 10, 40, 40))
    flattening.flatten(d)
    assert attachments.read(d, attachments.items(d)[0]) == b"Z"


def test_flattening_everything_keeps_attached_files(tmp_path):
    import pymupdf as fitz
    from openrevu import attachments
    from openrevu.core import Document
    path, held, out = str(tmp_path / "plan.pdf"), tmp_path / "note.txt", str(tmp_path / "flat.pdf")
    held.write_bytes(b"keep me")
    pdf = fitz.open()
    pdf.new_page()
    pdf.new_page()
    pdf.save(path)
    d = Document(path)
    d.add_rect(0, fitz.Rect(50, 50, 150, 150), (1, 0, 0), 2)
    attachments.add_markup(d, 0, (300, 300), str(held))
    d.add_rect(1, fitz.Rect(50, 50, 150, 150), (1, 0, 0), 2)
    d.flatten()
    d.save(out)
    d = Document(out)
    assert [(m.page_no, m.kind) for m in d.markups()] == [(0, "FileAttachment")]
    assert d.markups()[0].annot.get_file() == b"keep me"
    assert all(d.doc[i].get_drawings() for i in range(2))      # the rectangles are part of the pages now
