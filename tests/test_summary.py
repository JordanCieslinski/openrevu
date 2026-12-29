"""The summary report: chosen columns, sorting and grouping, to PDF, CSV, Excel, XML and into the document."""
import csv
import zipfile
from xml.etree import ElementTree as ET

import pymupdf as fitz
import pytest

from openrevu.core import Document
from openrevu.summary import Report


@pytest.fixture
def doc(tmp_path):
    d = Document()
    d.doc.new_page()
    d.doc.new_page()
    d.add_column("Cost", "number")
    for pno, subject, cost in ((0, "Wall", 10), (0, "=Door", 20), (1, "Wall", 5.5)):
        a = d.add_rect(pno, (100, 100 + cost, 200, 160 + cost))
        a.set_info(subject=subject)
        a.update()
        d.markups(page_no=pno)[-1].set_custom("Cost", cost)
    d.add_length(1, [(10, 300), (110, 300)])
    d.add_reply(d.markups()[0], "Fine")
    return d


COLUMNS = ["page", "subject", "value", "c:Cost"]


def report(d, **kw):
    return Report(d, columns=COLUMNS, **kw)


def test_csv_has_the_columns_order_groups_and_totals(doc, tmp_path):
    path = tmp_path / "r.csv"
    assert report(doc, sort="c:Cost", descending=True, group="subject").write(path) == 4
    lines = list(csv.reader(open(path, encoding="utf-8-sig")))
    assert lines[0] == ["Page", "Subject", "Value", "Unit", "Cost"]
    assert ["Subject: Wall"] in lines and [r[4] for r in lines if r[1:2] == ["Wall"]] == ["10.0", "5.5"]
    assert any(r[1:2] == ["'=Door"] for r in lines)                        # not a formula in a spreadsheet
    assert lines[-1][0] == "Total" and lines[-1][4] == "35.5"


def test_excel_and_xml(doc, tmp_path):
    report(doc, group="page").write(tmp_path / "r.xlsx")
    with zipfile.ZipFile(tmp_path / "r.xlsx") as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
    ET.fromstring(sheet)
    assert "Page: 1" in sheet and "<v>35.5</v>" in sheet and ">=Door<" in sheet and "<f>" not in sheet
    report(doc, group="page").write(tmp_path / "r.xml")
    root = ET.parse(tmp_path / "r.xml").getroot()
    assert [g.get("name") for g in root.findall("group")] == ["Page: 1", "Page: 2"] and root.get("count") == "4"
    assert root.find("group/markup/field[@name='Subject']").text == "Wall"
    with pytest.raises(ValueError):
        report(doc).write(tmp_path / "r.doc")
    with pytest.raises(ValueError):
        Report(doc, columns=[])


def test_pdf_with_and_without_pictures_and_chosen_markups(doc, tmp_path):
    for pictures in (True, False):
        path = str(tmp_path / f"{pictures}.pdf")
        Report(doc, markups=doc.markups()[:2], columns=COLUMNS, group="subject").write(path, pictures=pictures)
        with fitz.open(path) as out:
            text = "".join(p.get_text() for p in out)
            assert bool(out[0].get_images()) is pictures
        assert "2 markup(s)" in text and "Subject: Wall" in text and "Cost: 30" in text
        assert "Reply from" not in text and "Author" not in text          # only the chosen columns


def test_append_is_one_undo_step(doc):
    before = doc.page_count
    report(doc).append(pictures=False)
    assert doc.page_count > before and "Markup Summary" in doc.doc[before].get_text()
    assert len(doc.markups()) == 4
    doc.undo()
    assert doc.page_count == before


def test_the_dialog_writes_and_appends(tmp_path, monkeypatch, qapp_window):
    from PyQt5 import QtWidgets as W
    from openrevu.list_ui import ReportDialog
    w = qapp_window
    monkeypatch.setattr(ReportDialog, "exec_", lambda self: (self.format.setCurrentIndex(1), W.QDialog.Accepted)[1])
    out = tmp_path / "out.csv"
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "")))
    w.summary_report()
    assert out.read_text(encoding="utf-8-sig").startswith("Page,Subject,Type")
    monkeypatch.setattr(ReportDialog, "exec_", lambda self: (self.append.setChecked(True), W.QDialog.Accepted)[1])
    w.summary_report()
    assert w.doc.page_count == 2 and "added to the PDF" in w.statusBar().currentMessage()


@pytest.fixture
def qapp_window(tmp_path):
    from PyQt5 import QtWidgets as W
    from openrevu.gui import Main
    W.QApplication.instance() or W.QApplication([])
    d = fitz.open()
    d.new_page()
    d[0].add_rect_annot((10, 10, 60, 60))
    d.save(tmp_path / "w.pdf")
    w = Main(str(tmp_path / "w.pdf"))
    yield w
    for cv in list(w.canvases()):
        cv.doc.modified = False
    w.close()
