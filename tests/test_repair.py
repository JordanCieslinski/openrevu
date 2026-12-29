import os

import fitz
import pytest

from openrevu import repair
from openrevu.core import Document
from openrevu.filesafety import PasswordRequired


def read(path):
    with open(path, "rb") as f:
        return f.read()


@pytest.fixture
def good(tmp_path):
    d = Document()
    for i in range(4):
        d.doc.new_page().insert_text((72, 72), f"page {i + 1}")
    d.add_rect(0, (10, 10, 50, 50))
    d.doc.set_toc([[1, "One", 1]])
    path = str(tmp_path / "good.pdf")
    d.save(path)
    return path


def damaged(tmp_path, data, name="bad.pdf"):
    path = str(tmp_path / name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def test_broken_xref(good, tmp_path):
    data = read(good)
    path = damaged(tmp_path, data[:data.rfind(b"xref")] + b"garbage")
    before = read(path)
    report = repair.repair(path, str(tmp_path / "out.pdf"))
    assert report.damaged and report.pages == 4 and report.counts["markups"] == 1
    assert read(path) == before
    assert not fitz.open("pdf", read(report.output)).is_repaired
    assert "4 page(s)" in report.text()


def test_truncated_reports_loss(good, tmp_path):
    data = read(good)
    path = damaged(tmp_path, data[:len(data) * 2 // 3])
    try:
        report = repair.repair(path, str(tmp_path / "out.pdf"))
    except ValueError:
        return
    assert report.damaged and report.lost


def test_refusals(good, tmp_path):
    with pytest.raises(ValueError):
        repair.repair(good, good)
    with pytest.raises(ValueError):
        repair.repair(damaged(tmp_path, b"not a pdf at all"), str(tmp_path / "o.pdf"))
    with pytest.raises(ValueError):
        repair.repair(damaged(tmp_path, b""), str(tmp_path / "o.pdf"))
    assert not os.path.exists(tmp_path / "o.pdf")
    assert not [n for n in os.listdir(tmp_path) if n.startswith(".openrevu")]


def test_protected(good, tmp_path):
    from openrevu import protect
    d = Document(good)
    enc = str(tmp_path / "enc.pdf")
    protect.protect(d, enc, "pw", "boss", ["print"])
    for wrong in (None, "no"):
        with pytest.raises(PasswordRequired):
            repair.repair(enc, str(tmp_path / "o.pdf"), wrong)
    data = read(enc)
    bad = damaged(tmp_path, data[:data.rfind(b"startxref")])
    report = repair.repair(bad, str(tmp_path / "o.pdf"), "pw")
    out = fitz.open("pdf", read(report.output))
    assert out.needs_pass and out.authenticate("pw") and report.pages == 4
