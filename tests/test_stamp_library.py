import json
import os
import subprocess
import sys
import zipfile
from datetime import datetime

import pymupdf as fitz
import pytest
from PyQt5 import QtWidgets as W

from openrevu import stamp_library as sl
from openrevu import stamp_ui
from openrevu.core import Document
from openrevu.stamp_library import Stamp, StampLibrary, resolve_tokens

RED, BLUE = (1, 0, 0), (0, 0, 1)


@pytest.fixture
def lib(tmp_path):
    return StampLibrary(tmp_path / "lib")


@pytest.fixture
def doc():
    d = Document()
    d.doc.new_page(width=600, height=400)
    d.author = "Sam"
    return d


def text(name="ok", *lines, **kw):
    return Stamp(name, lines=lines or ("APPROVED",), **kw)


def artwork(tmp_path, kind="pdf"):
    """Asymmetric art on a transparent ground: red bar across the top, blue square bottom left."""
    path = tmp_path / f"art.{kind}"
    if kind == "svg":
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
                        '<rect x="0" y="0" width="200" height="20" fill="#f00"/>'
                        '<rect x="0" y="60" width="40" height="40" fill="#00f"/></svg>')
    elif kind == "pdf":
        with fitz.open() as src:
            page = src.new_page(width=200, height=100)
            page.draw_rect((0, 0, 200, 20), fill=RED, color=None)
            page.draw_rect((0, 60, 40, 100), fill=BLUE, color=None)
            src.save(path)
    else:
        pm = fitz.Pixmap(fitz.csRGB, (0, 0, 200, 100), True)
        pm.set_rect(pm.irect, (0, 0, 0, 0))
        pm.set_rect((0, 0, 200, 20), (255, 0, 0, 255))
        pm.set_rect((0, 60, 40, 100), (0, 0, 255, 255))
        pm.save(path)
    return path


def colour_at(doc, rect, fx, fy, pno=0):
    """Rendered colour at a fraction of a visual rectangle."""
    pm = doc.render(pno, 2)
    return pm.pixel(int((rect.x0 + rect.width * fx) * 2), int((rect.y0 + rect.height * fy) * 2))


def shown(doc, a):
    return doc._rv(0, a.rect)


def assert_art(doc, rect):
    assert colour_at(doc, rect, .5, .1) == (255, 0, 0)
    assert colour_at(doc, rect, .1, .8) == (0, 0, 255)
    for clear in ((.9, .8), (.5, .5), (.1, .4)):
        assert colour_at(doc, rect, *clear) == (255, 255, 255)


def only_annot(doc):
    (m,) = doc.markups()
    return m


def test_no_qt_and_nothing_written_until_saved(tmp_path, monkeypatch):
    code = "import sys, openrevu.stamp_library; assert not any(m.startswith('PyQt5') for m in sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True, cwd=os.path.dirname(os.path.dirname(sl.__file__)))
    monkeypatch.setenv("OPENREVU_STAMPS_DIR", str(tmp_path / "env"))
    library = StampLibrary()
    assert library.path == str(tmp_path / "env") and library.names() == []
    library.preview(text(), 100)
    assert not (tmp_path / "env").exists()
    library.add(text())
    assert (tmp_path / "env" / "stamps.json").is_file()


def test_tokens(doc, tmp_path):
    now = datetime(2026, 3, 4, 5, 6)
    s = "{author} {date} {time} {page}/{pages} {file} {nope} {0} {} {author.__class__} %s {"
    assert resolve_tokens(s, doc, 0, now=now) == (
        "Sam 2026-03-04 05:06 1/1 Untitled {nope} {0} {} {author.__class__} %s {")
    doc.author = "{page}"  # substituted values are not expanded again
    doc.path = str(tmp_path / "plan {date}.pdf")
    assert resolve_tokens("{author} {file}", doc, 0, now=now) == "{page} plan {date}.pdf"


def test_persistence_and_editing(lib):
    lib.add(text("a", "one", "two {page}", "<b>&", fill=(1, 1, 0), border="rounded", opacity=.5))
    lib.add(text("b"))
    with pytest.raises(ValueError):
        lib.add(text("a"))
    again = StampLibrary(lib.path)
    assert again.names() == ["a", "b"] and again.get("a") == lib.get("a")
    assert again.duplicate("a") == "a (2)" and again.names() == ["a", "a (2)", "b"]
    again.rename("a (2)", "c")
    with pytest.raises(ValueError):
        again.rename("c", "b")
    again.move("b", -5)
    assert again.names() == ["b", "a", "c"]
    again.reorder(["c", "a", "b"])
    again.update("a", text("a", "changed"))
    again.remove("c")
    lib.reload()
    assert lib.names() == ["a", "b"] and lib.get("a").lines == ("changed",)


@pytest.mark.parametrize("bad", [dict(lines=("",)), dict(lines=("a",) * 4), dict(opacity=float("nan")),
                                 dict(color=(2, 0, 0)), dict(border="wavy"), dict(kind="exe")])
def test_invalid_stamps(lib, bad):
    with pytest.raises(ValueError):
        lib.add(Stamp(**{"name": "x", "lines": ("a",), **bad}))
    assert not os.path.exists(lib.path)


@pytest.mark.parametrize("content", [b"{not json", b"[]", b'{"stamps": 4}', b"\xff\xfe"])
def test_corrupt_file_is_moved_aside_not_overwritten(tmp_path, content):
    folder = tmp_path / "lib"
    folder.mkdir()
    (folder / "stamps.json").write_bytes(content)
    lib = StampLibrary(folder)
    assert lib.damaged and lib.names() == []
    assert (folder / "stamps.json").read_bytes() == content
    lib.add(text())
    (aside,) = folder.glob("stamps.json.corrupt-*")
    assert aside.read_bytes() == content and StampLibrary(folder).names() == ["ok"]


def test_partly_invalid_file_and_traversal_in_stamps_json(tmp_path):
    folder = tmp_path / "lib"
    (folder / "assets").mkdir(parents=True)
    victim = tmp_path / "victim.png"
    victim.write_bytes(artwork(tmp_path, "png").read_bytes())
    entries = [{"name": f"e{i}", "kind": "file", "asset": bad} for i, bad in enumerate(
        ["../../victim.png", str(victim), "..\\..\\victim.png", "a" * 32 + ".png:x", "C:x.png"])]
    entries.append({"name": "good", "lines": ["hi"]})
    (folder / "stamps.json").write_text(json.dumps({"version": 1, "stamps": entries}))
    lib = StampLibrary(folder)
    assert lib.names() == ["good"] and lib.damaged
    with pytest.raises(ValueError):
        lib.asset_path(Stamp("x", "file", asset="../../victim.png"))
    lib.remove("good")
    assert victim.exists() and list(folder.glob("stamps.json.corrupt-*"))


def test_import_copies_and_cleans_up(lib, tmp_path):
    source = artwork(tmp_path, "png")
    s = lib.import_file(source)
    source.unlink()
    assert s.name == "art" and lib.preview("art", 100).alpha
    lib.duplicate("art")
    lib.remove("art")
    assert os.path.exists(lib.asset_path(s))  # still used by the copy
    lib.remove("art (2)")
    assert not os.path.exists(lib.asset_path(s))


def test_import_rejects_bad_files(lib, tmp_path, monkeypatch):
    for name, data in [("a.png", b"nonsense"), ("b.pdf", b"nonsense"), ("c.jpg", b"\x89PNG\r\n\x1a\n"),
                       ("d.svg", b"<svg"), ("e.exe", b"MZ")]:
        (tmp_path / name).write_bytes(data)
        with pytest.raises(ValueError):
            lib.import_file(tmp_path / name)
    with pytest.raises(ValueError):
        lib.import_file(artwork(tmp_path, "pdf"), page=3)
    monkeypatch.setattr(sl, "MAX_FILE_BYTES", 10)
    with pytest.raises(ValueError):
        lib.import_file(artwork(tmp_path, "png"))
    assert not os.path.exists(lib.path)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_pdf_import_applies_rotation_crop_and_annotations(lib, doc, tmp_path, rotation):
    path = tmp_path / "src.pdf"
    with fitz.open() as src:
        src.new_page()
        page = src.new_page(width=300, height=200)
        page.draw_rect((60, 40, 120, 60), fill=BLUE, color=None)
        note = page.add_rect_annot((180, 120, 230, 150))
        note.set_colors(stroke=RED, fill=RED)
        note.update()
        page.set_cropbox((50, 30, 250, 180))
        page.set_rotation(rotation)
        want = page.get_pixmap()
        src.save(path)
    s = lib.import_file(path, page=1)
    got = lib.preview(s, want.width)
    assert (got.width, got.height) == (want.width, want.height)
    for x in range(5, want.width, 7):
        for y in range(5, want.height, 7):
            seen = got.pixel(x, y)
            seen = seen[:3] if seen[3] else (255, 255, 255)
            expected = want.pixel(x, y)
            if expected in ((255, 0, 0), (0, 0, 255)):
                assert max(abs(a - b) for a, b in zip(seen, expected)) < 90, (x, y)


@pytest.mark.parametrize("kind", ["png", "svg", "pdf"])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_upright_transparent_on_rotated_pages(lib, doc, tmp_path, kind, rotation):
    lib.import_file(artwork(tmp_path, kind), name="art")
    doc.doc[0].set_rotation(rotation)
    a = lib.place(doc, "art", 0, (100, 100, 300, 200))
    assert shown(doc, a) == fitz.Rect(100, 100, 300, 200)
    assert_art(doc, shown(doc, a))
    doc.flatten()
    assert not doc.markups()
    assert_art(doc, fitz.Rect(100, 100, 300, 200))


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_text_matches_upright_rendering(lib, doc, rotation):
    s = text("t", "LEFT heavy text", "x", fill=(1, 1, 0), border="rounded")
    doc.doc.new_page(width=600, height=400)
    doc.doc[1].set_rotation(rotation)
    rect = fitz.Rect(50, 50, 266, 122)
    for pno in (0, 1):
        lib.place(doc, s, pno, rect)
    clip = lambda pno: doc.render(pno, 2, clip=rect if pno == 0 else doc._ru(1, rect) * doc.doc[1].rotation_matrix)  # noqa: E731
    a, b = clip(0), clip(1)
    assert (a.width, a.height) == (b.width, b.height)
    different = sum(abs(x - y) > 60 for x, y in zip(a.samples, b.samples))
    assert different / len(a.samples) < .01


def test_annotation_properties(lib, doc):
    lib.add(text("t", "HELLO", "{author} p{page}"))
    a = lib.place(doc, "t", 0, (300, 200))
    assert a.type[1] == "Stamp"
    info = a.info
    assert (info["title"], info["subject"], info["content"]) == ("Sam", "Stamp", "HELLO\nSam p1")
    assert shown(doc, a) == fitz.Rect(192, 164, 408, 236)
    m = only_annot(doc)
    assert (m.kind, m.subject, m.author) == ("Stamp", "Stamp", "Sam")


@pytest.mark.parametrize("kind", ["text", "svg", "pdf"])
def test_stays_vector_through_editing_and_saving(lib, doc, tmp_path, kind):
    if kind == "text":
        lib.add(text("s", "HELLO"))
    else:
        lib.import_file(artwork(tmp_path, kind), name="s")
    lib.place(doc, "s", 0, (300, 200))
    before = doc.render(0, 3, clip=only_annot(doc).rect).samples
    only_annot(doc).move(10, 20)
    only_annot(doc).set_comment("note")
    assert doc.render(0, 3, clip=only_annot(doc).rect).samples == before
    only_annot(doc).resize((20, 20, 420, 220))
    saved = fitz.open("pdf", doc.doc.tobytes(garbage=4))
    objects = [saved.xref_object(x, compressed=True) for x in range(1, saved.xref_length())]
    assert not any("/Subtype/Image" in o for o in objects)
    assert any("/Type/Font" in o for o in objects) == (kind == "text")


def test_annotation_opacity_is_editable(lib, doc, tmp_path):
    def shade(d):
        return colour_at(d, only_annot(d).rect, .05, .5)[0]

    lib.place(doc, text("t", "I", fill=(0, 0, 0), border="none", opacity=.5), 0, (100, 100, 316, 154))
    assert only_annot(doc).annot.opacity == .5 and 120 < shade(doc) < 136
    only_annot(doc).set_opacity(1)
    assert shade(doc) == 0
    only_annot(doc).set_opacity(.25)
    assert 180 < shade(doc) < 200
    only_annot(doc).move(5, 5)
    doc.save(tmp_path / "o.pdf", garbage=4)
    again = Document(str(tmp_path / "o.pdf"))
    assert 180 < shade(again) < 200
    only_annot(again).set_opacity(1)
    assert shade(again) == 0
    only_annot(again).set_opacity(.5)
    again.flatten()
    assert 120 < colour_at(again, fitz.Rect(105, 105, 321, 159), .05, .5)[0] < 136


def test_move_resize_save_reopen_flatten(lib, doc, tmp_path):
    lib.import_file(artwork(tmp_path), name="art")
    doc.doc[0].set_rotation(90)
    lib.place(doc, "art", 0, (10, 10, 210, 110))
    only_annot(doc).move(30, 40)
    assert only_annot(doc).rect == fitz.Rect(40, 50, 240, 150)
    assert_art(doc, only_annot(doc).rect)
    only_annot(doc).resize((100, 100, 340, 340))  # taller shape stretches with the box
    assert_art(doc, only_annot(doc).rect)
    only_annot(doc).set_opacity(1)
    only_annot(doc).set_colors(stroke=(0, 1, 0))
    assert_art(doc, only_annot(doc).rect)
    out = tmp_path / "out.pdf"
    doc.save(out, garbage=4)
    doc = Document(str(out))
    assert_art(doc, only_annot(doc).rect)
    only_annot(doc).set_subject("Stamp")
    only_annot(doc).resize((20, 20, 220, 120))
    assert_art(doc, only_annot(doc).rect)
    doc.flatten()
    assert not doc.markups()
    assert_art(doc, fitz.Rect(20, 20, 220, 120))


def test_one_undo_step(lib, doc, tmp_path):
    lib.import_file(artwork(tmp_path), name="art")
    lib.place(doc, "art", 0, (10, 10, 210, 110))
    assert len(doc._undo) == 1
    assert doc.undo() and not doc.markups()
    assert doc.redo()
    assert_art(doc, only_annot(doc).rect)


def test_failed_place_changes_nothing(lib, doc, tmp_path):
    s = lib.import_file(artwork(tmp_path), name="art")
    os.unlink(lib.asset_path(s))
    for bad in [("art", 0, (10, 10)), (text(), 5, (10, 10)), (text(), 0, (10, 10, 10, 10)),
                (text(), 0, (float("nan"), 0))]:
        with pytest.raises(ValueError):
            lib.place(doc, *bad)
    assert not doc.markups() and not doc._undo


def test_fit_and_clamp(lib, doc, tmp_path):
    lib.import_file(artwork(tmp_path), name="art")
    assert shown(doc, lib.place(doc, "art", 0, (100, 100, 200, 300))) == fitz.Rect(100, 175, 200, 225)
    assert shown(doc, lib.place(doc, "art", 0, (599, 0))) == fitz.Rect(400, 0, 600, 100)
    assert shown(doc, lib.place(doc, "art", 0, (-500, -500, 2000, 2000))) == fitz.Rect(0, 100, 600, 400)


def test_preview_opacity_and_transparency(lib):
    assert lib.preview(text("t", "I", fill=(0, 0, 0), opacity=.5, border="none"), 216).pixel(10, 27)[3] in range(120, 136)
    assert lib.preview(text("u", "I", border="none"), 216).pixel(3, 3)[3] == 0


def test_long_line_shrinks_to_fit(lib):
    pm = lib.preview(text("t", "W" * 150, border="none"), 432)
    assert pm.pixel(2, pm.height // 2)[3] == 0 and any(pm.samples)


def test_set_round_trip(lib, tmp_path):
    lib.add(text("a", "one"))
    lib.import_file(artwork(tmp_path, "png"), name="pic", opacity=.7)
    lib.duplicate("pic")
    path = lib.export_set(tmp_path / "mine")
    assert path.endswith(".orstamps")
    other = StampLibrary(tmp_path / "other")
    other.add(text("a", "theirs"))
    assert other.import_set(path) == ["a (2)", "pic", "pic (2)"]
    assert other.get("a").lines == ("theirs",) and other.get("pic").opacity == .7
    assert len(os.listdir(other.assets)) == 1
    assert bytes(other.preview("pic", 80).samples) == bytes(lib.preview("pic", 80).samples)


ASSET = "a" * 32 + ".png"


@pytest.mark.parametrize("members, entry", [
    ({"../evil.txt": b"x"}, None),
    ({"assets/../../evil.png": b"x"}, None),
    ({"/evil": b"x"}, None),
    ({"assets\\evil.png": b"x"}, None),
    ({"assets/evil.png": b"x"}, None),
    ({"assets/" + ASSET: b"not an image"}, {"name": "p", "kind": "file", "asset": ASSET}),
    ({}, {"name": "p", "kind": "file", "asset": ASSET}),
    ({}, {"name": "p", "kind": "file", "asset": "../../x.png"}),
    ({"assets/" + ASSET: b"x"}, {"name": "p", "lines": ["x"]}),
])
def test_hostile_sets_import_nothing(tmp_path, members, entry):
    path = tmp_path / "bad.orstamps"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("stamps.json", json.dumps({"stamps": [entry or {"name": "p", "lines": ["x"]}]}))
        for name, data in members.items():
            info = zipfile.ZipInfo("placeholder")
            info.filename = name  # keep separators exactly as written
            z.writestr(info, data)
    lib = StampLibrary(tmp_path / "a" / "lib")
    with pytest.raises(ValueError):
        lib.import_set(path)
    assert not (tmp_path / "a").exists() and not list(tmp_path.rglob("evil*"))


def test_oversized_and_broken_sets(tmp_path, lib, monkeypatch):
    lib.add(text())
    path = lib.export_set(tmp_path / "s")
    monkeypatch.setattr(sl, "MAX_MANIFEST_BYTES", 10)
    with pytest.raises(ValueError):
        lib.import_set(path)
    broken = tmp_path / "b.orstamps"
    broken.write_bytes(b"PK nonsense")
    with pytest.raises(ValueError):
        lib.import_set(broken)
    assert lib.names() == ["ok"]


def test_dialogs(lib, tmp_path, monkeypatch):
    lib.add(text("a"))
    changes = []
    manager = stamp_ui.StampManager(None, lib)
    manager.library_changed.connect(lambda: changes.append(1))
    assert manager.current() == "a" and not manager.list.item(0).icon().isNull()
    manager.duplicate()
    manager.move(-1)
    assert lib.names() == ["a (2)", "a"]
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a: W.QMessageBox.Yes)
    manager.delete()
    assert lib.names() == ["a"] and len(changes) == 3
    picture = artwork(tmp_path, "png")
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *a: (str(picture), ""))
    manager.import_file()
    out = tmp_path / "set.orstamps"
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    manager.export_set()
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *a: (str(out), ""))
    manager.import_set()
    assert lib.names() == ["a", "art", "a (2)", "art (2)"]

    editor = stamp_ui.StampEditor(None, lib, "a")
    editor.lines[1].setText("{date}")
    editor.filled.setChecked(True)
    editor.opacity.setValue(40)
    assert editor.ok.isEnabled() and not editor.view.pixmap().isNull()
    editor.title.setText("")
    assert not editor.ok.isEnabled()
    editor.title.setText("renamed")
    editor.accept()
    assert lib.get("renamed").opacity == .4 and lib.get("renamed").fill
    picture_editor = stamp_ui.StampEditor(None, lib, "art")
    assert not picture_editor.lines and picture_editor.ok.isEnabled()


def test_manage_stamps_arms_and_notifies(lib, monkeypatch):
    lib.add(text("a"))

    class Window(W.QWidget):
        doc = None
        armed = None
        changed = 0

        def arm_custom_stamp(self, name):
            self.armed = name

        def library_changed(self):
            self.changed += 1

    def run(dialog):
        dialog.duplicate()
        dialog.place()
        return 1

    window = Window()
    window.stamp_library = lib
    monkeypatch.setattr(stamp_ui.StampManager, "exec_", run)
    assert stamp_ui.manage_stamps(window) == "a (2)"
    assert (window.armed, window.changed) == ("a (2)", 1)
