import fitz
import pytest
from PyQt5 import QtGui

from openrevu import image_export
from openrevu.core import Document


def make():
    d = Document()
    d.doc.new_page(width=200, height=100).insert_text((20, 40), "one")
    d.doc.new_page(width=200, height=100)
    d.doc[1].set_rotation(90)
    d.doc.new_page(width=2592, height=3456)          # ARCH E
    return d


@pytest.mark.parametrize("kind", ["png", "jpg", "tif"])
def test_formats(tmp_path, kind):
    d = make()
    files = image_export.export(d, [0, 1], str(tmp_path / f"a.{kind}"), 72)
    assert [f[-9:-4] for f in files] == ["-p001", "-p002"]
    sizes = [(i.width(), i.height(), round(i.dotsPerMeterX() * .0254)) for i in map(QtGui.QImage, files)]
    assert sizes == [(200, 100, 72), (100, 200, 72)]
    assert not [n for n in tmp_path.iterdir() if n.name.startswith(".openrevu")]


def test_limit_is_checked_before_anything_is_written(tmp_path):
    d = make()
    big = d.doc[2].rect
    with pytest.raises(ValueError, match="dpi or less"):
        image_export.export(d, [0, 2], str(tmp_path / "a.png"), 300)
    assert not list(tmp_path.iterdir())
    best = image_export.best_dpi(big)
    image_export.check(d, [2], best)
    with pytest.raises(ValueError):
        image_export.check(d, [2], best + 1)
    with pytest.raises(ValueError):
        image_export.export(d, [0], str(tmp_path / "a.gif"), 72)
    with pytest.raises(IndexError):
        image_export.check(d, [7], 72)
