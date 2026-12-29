"""Own hatch patterns."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pymupdf as fitz
import pytest

pytest.importorskip("PyQt5")

from openrevu import hatches, markup_shapes as ms  # noqa: E402
from openrevu.core import Document  # noqa: E402

PAT = """; a sample
*Zig, zig lines
45, 0,0, 0,.25
135, 0,0, 0,.5, .25,-.125, 0,-.125
*Gap, starts with a gap
0, 0,0, .1,.2, -.1,.3
"""


@pytest.fixture(autouse=True)
def own_memory():
    hatches._memory = None
    yield
    hatches._memory = None


def test_reading_pat_text():
    found = hatches.parse(PAT)
    assert list(found) == ["Zig", "Gap"] and found["Zig"][0] == [45, 0, 0, 0, 1]
    assert found["Zig"][1] == [135, 0, 0, 0, 2, 1, -0.5, 0, -0.5]
    assert hatches.parse("*x\n" + hatches.text_of(found["Zig"]))["x"] == found["Zig"]


@pytest.mark.parametrize("text", ["", "45,0,0,0,1", "*a\n", "*a\n1,2,3", "*a\n0,0,0,0,0", "*a\n0,0,0,0,nan",
                                  "*a\n0,0,0,0,1e99", "*a\nx,y", "*a\n0,0,0,0,1,1,1,1,1,1,1,1",
                                  "*a\n" + "0,0,0,0,1\n" * 17, "*a\n0,0,0,0,1\n*a\n0,0,0,0,1", "*\n0,0,0,0,1",
                                  "x" * 70_000])
def test_hostile_files_are_refused(text):
    with pytest.raises(ValueError):
        hatches.parse(text)


def test_hostile_stored_patterns_are_left_out(tmp_path, monkeypatch):
    file = tmp_path / "h.json"
    file.write_text('{"ok": [[0,0,0,0,1]], "bad": [[1]], "worse": 5}')
    monkeypatch.setattr(hatches, "path", lambda: str(file))
    assert list(hatches.load()) == ["ok"]
    hatches._memory = None
    file.write_text("[" * 100_000)
    assert hatches.load() == {}


def test_a_shape_takes_a_pattern_and_keeps_it_without_the_library(tmp_path):
    hatches.save(hatches.parse(PAT))
    pdf = fitz.open()
    pdf.new_page(width=300, height=300)
    path = str(tmp_path / "a.pdf")
    pdf.save(path)
    d = Document(path)
    d.add_rect(0, (50, 50, 250, 250), width=1)
    plain = d.doc[0].get_pixmap().samples
    for name in ("Zig", "Gap"):
        steps = len(d._undo)
        ms.set_hatch(d.markups()[0], name, spacing=12)
        assert len(d._undo) == steps + 1
        got = ms.hatch_of(d.markups()[0])
        assert got["pattern"] == name and got["families"] == hatches.load()[name]
        assert d.doc[0].get_pixmap().samples != plain
    d.save(str(tmp_path / "b.pdf"))
    hatches.save({})
    d2 = Document(str(tmp_path / "b.pdf"))
    m = d2.markups()[0]
    assert ms.hatch_of(m)["pattern"] == "Gap"
    d2.add_rect(0, (10, 10, 40, 40))
    ms.paint_format(m, [d2.markups()[-1]])
    assert ms.hatch_of(d2.markups()[-1])["pattern"] == "Gap"
    with pytest.raises(ValueError):
        ms.set_hatch(d2.markups()[0], "Zig")


def test_the_dialog(tmp_path):
    from PyQt5 import QtWidgets as W
    from openrevu import hatch_ui
    app = W.QApplication.instance() or W.QApplication([])
    dialog = hatch_ui.HatchDialog(None)
    dialog.name.setText("Mine")
    dialog.text.setPlainText("30, 0, 0, 0, 1")
    dialog.save()
    assert list(hatches.load()) == ["Mine"] and dialog.list.count() == 1
    dialog.text.setPlainText("oops")
    assert "numbers" in dialog.note.text()
    dialog.delete()
    assert hatches.load() == {} and app
    combo = W.QComboBox()
    hatch_ui.fill_combo(combo)
    assert combo.count() == len(ms.HATCHES) + 2
