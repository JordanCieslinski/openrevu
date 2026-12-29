"""Markups moved between PDFs in the OpenRevu format and XFDF, and refusal of bad files."""
import json

import pymupdf as fitz
import pytest

from openrevu import markup_io as io
from openrevu import markup_meta as meta
from openrevu import markup_shapes as ms
from openrevu.core import Document, Scale
from openrevu.selection import group_id


def make(path=None, pages=2, rotate=0, crop=False):
    d = Document()
    for _ in range(pages):
        p = d.doc.new_page(width=600, height=800)
        if crop:
            p.set_cropbox(fitz.Rect(20, 30, 560, 760))
        p.set_rotation(rotate)
    return d


def full(d):
    d.set_scale(Scale.from_ratio(1, 4, "ft"))
    d.add_column("Finish", "choice", ["Paint=2", "Tile"])
    d.add_rect(0, (100, 100, 200, 160), color=(1, 0, 0), width=3)
    d.add_cloud_plus(0, [(250, 100), (330, 100), (330, 180)], "Note", (360, 200, 460, 240))
    d.add_length(1, [(50, 50), (250, 50)])
    d.add_stamp(1, (100, 300, 260, 350), "APPROVED")
    meta.add_status(d, "Ask", "#123456")
    m = d.markups()[0]
    m.set_subject("Wall")
    m.set_comment("Check é <b> & \"quotes\"")
    m = d.markups()[0]
    m.set_status("Ask")
    m.set_custom("Finish", "Paint")
    meta.set_label(m, "A1")
    meta.set_checked(m, True)
    m.annot.set_oc(d.doc.add_ocg("Electrical"))
    reply = d.add_reply(m, "On it")
    d.doc.xref_set_key(reply.xref, "T", "(Sam)")
    d.doc.xref_set_key(m.xref, "T", "(Alex)")
    ms.set_locked(d.markups()[0])
    return d


def key(m):
    return m.page_no, m.kind, m.subject, tuple(round(v) for v in m.rect)


def test_native_round_trip_keeps_everything(tmp_path):
    a = full(make())
    items = a.markups()
    path = str(tmp_path / "m.ormk")
    written, failed = io.export(a, items, path)
    assert (written, failed) == (4, 0)
    other = make()                                            # no scale set there: the length reads differently
    assert io.import_file(other, path)["remeasured"] == 1
    b = make()
    b.set_scale(Scale.from_ratio(1, 4, "ft"))
    result = io.import_file(b, path)
    assert result == {"added": 4, "no_page": 0, "failed": 0, "custom": 0, "remeasured": 0, "columns": 0}
    assert sorted(map(key, ms.without_parts(b.markups()))) == sorted(map(key, ms.without_parts(a.markups())))
    m = next(x for x in b.markups() if x.subject == "Wall")
    assert (m.comment, m.status, m.custom(), meta.label(m), meta.checked(m), ms.is_locked(m), m.author) == \
        ("Check é <b> & \"quotes\"", "Ask", {"Finish": "Paint"}, "A1", True, True, "Alex")
    assert meta.layer_of(m, meta.layer_names(b)) == "Electrical" and meta.status_colour(b, "Ask") == "#123456"
    assert meta.reply_index(b)[(0, m.xref)] == [("Sam", "On it")] and b.columns == a.columns
    assert next(x for x in b.markups() if x.measurement()).measurement() == \
        next(x for x in a.markups() if x.measurement()).measurement()
    assert len({group_id(x) for x in b.markups(page_no=0) if group_id(x)}) == 1
    b.undo()
    assert b.markups() == [] and b.columns == [] and b.status_list is None      # one step


def test_page_offset_and_missing_pages(tmp_path):
    a = full(make())
    path = str(tmp_path / "m.ormk")
    io.export(a, a.markups(), path)
    b = make(pages=2)
    result = io.import_file(b, path, 1)
    assert result["added"] == 2 and result["no_page"] == 2 and {m.page_no for m in b.markups()} == {1}


@pytest.mark.parametrize("rotate,crop", [(0, False), (90, False), (180, True), (270, True)])
def test_xfdf_round_trip_on_turned_and_cropped_pages(tmp_path, rotate, crop):
    a = make(rotate=rotate, crop=crop)
    a.add_rect(0, (100, 100, 200, 160), color=(1, 0, 0), width=3)
    a.add_ellipse(0, (220, 100, 300, 160))
    a.add_line(0, (50, 200), (150, 260), arrow=True)
    a.add_polygon(0, [(200, 200), (260, 200), (260, 260)])
    a.add_polyline(0, [(300, 200), (360, 210), (330, 260)])
    a.add_freehand(0, [(50, 300), (80, 340), (120, 310)])
    a.add_text(1, (100, 100, 260, 140), "Hello", fontsize=14)
    a.add_note(1, (300, 300), "A note")
    a.add_highlight(1, (100, 200, 300, 214))
    m = a.markups()[0]
    m.set_status("Accepted")
    a.add_reply(a.markups()[0], "Yes")
    path = str(tmp_path / "m.xfdf")
    assert io.export(a, a.markups(), path) == (9, 0)
    text = open(path, encoding="utf-8").read()
    raw = [float(v) for v in a.doc.xref_get_key(a.markups()[0].xref, "Rect")[1].strip("[]").split()]
    assert ",".join(io._num(v) for v in raw) in text            # XFDF speaks PDF coordinates
    b = make(rotate=rotate, crop=crop)
    result = io.import_file(b, path)
    assert result["added"] == 9 and result["failed"] == 0
    for x, y in zip(a.markups(), b.markups()):
        assert (x.page_no, x.kind, x.subject) == (y.page_no, y.kind, y.subject)
        assert tuple(y.rect) == pytest.approx(tuple(x.rect), abs=2.5), x.kind
    first = b.markups()[0]
    assert first.status == "Accepted" and [t for _, t in meta.reply_index(b)[(0, first.xref)]] == ["Yes"]


def test_xfdf_reports_what_it_cannot_carry(tmp_path):
    a = full(make())
    path = str(tmp_path / "m.xfdf")
    io.export(a, a.markups(), path)
    b = make()
    result = io.import_file(b, path)
    assert result["failed"] >= 1 and result["added"] >= 3          # the stamp has no artwork in XFDF


BOMB = ('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;">]>'
        '<xfdf xmlns="http://ns.adobe.com/xfdf/"><annots><square page="0" rect="0,0,10,10"><contents>&b;</contents>'
        '</square></annots></xfdf>')


@pytest.mark.parametrize("content", [
    BOMB, BOMB.encode("utf-16"),
    '<!DOCTYPE xfdf SYSTEM "file:///c:/windows/win.ini"><xfdf/>', "<xfdf><annots>", "<html/>", "not json", "[]",
    '{"format":"openrevu-markups","version":9,"markups":[]}',
    '{"format":"openrevu-markups","version":1,"markups":[{"page":0,"data":{"kind":"Square","rect":[0,0,1e999,2]}}]}',
    '{"format":"openrevu-markups","version":1,"markups":[{"page":-1,"data":{"kind":"Square","rect":[0,0,1,2]}}]}',
    '<xfdf><annots><square page="0" rect="0,0,nan,10"/></annots></xfdf>',
    "[" * 100000])
def test_bad_files_are_refused_and_change_nothing(tmp_path, content):
    path = tmp_path / "bad.ormk"
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    d = make()
    before = d.revision
    with pytest.raises(io.BadFile):
        io.import_file(d, str(path))
    assert d.markups() == [] and d.revision == before


def test_one_damaged_entry_imports_nothing(tmp_path):
    good = {"page": 0, "data": {"kind": "Square", "subject": "", "comment": "", "rect": [10, 10, 40, 40],
                                "stroke": [1, 0, 0], "fill": None, "width": 1, "opacity": 1, "vertices": None}}
    bad = {"page": 0, "data": {"kind": "Nonsense", "rect": [1, 1, 2, 2]}}
    path = tmp_path / "m.ormk"
    path.write_text(json.dumps({"format": io.FORMAT, "version": 1, "markups": [good, bad]}))
    d = make()
    with pytest.raises(io.BadFile):
        io.import_file(d, str(path))
    assert d.markups() == []


def test_too_large_a_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(io, "MAX_BYTES", 100)
    path = tmp_path / "m.ormk"
    path.write_text("{" + " " * 200)
    with pytest.raises(io.BadFile, match="larger"):
        io.read_file(str(path))


def native(tmp_path, **body):
    square = {"page": 0, "data": {"kind": "Square", "subject": "", "comment": "", "rect": [10, 10, 40, 40],
                                  "stroke": [1, 0, 0], "fill": None, "width": 1, "opacity": 1, "vertices": None}}
    path = tmp_path / "n.ormk"
    path.write_text(json.dumps({"format": io.FORMAT, "version": 1, "markups": [square], **body}))
    return str(path)


@pytest.mark.parametrize("column", [
    {"name": "Bad", "type": "formula", "formula": "__import__('os')"},
    {"name": "Loop", "type": "formula", "formula": "Loop + 1"},
    {"name": "Odd", "type": "foo"}, {"name": "Subject", "type": "text"}, {"name": "C", "type": "choice"},
    {"name": "A[1]", "type": "formula", "formula": "1"}])
def test_bad_columns_of_a_file_are_left_out(tmp_path, column):
    d = make()
    result = io.import_file(d, native(tmp_path, columns=[column]))
    assert result["columns"] == 1 and result["added"] == 1 and d.columns == []


def test_formulas_that_use_a_later_one_still_arrive(tmp_path):
    d = make()
    columns = [{"name": "Twice", "type": "formula", "formula": "Base * 2"},
               {"name": "Base", "type": "formula", "formula": "Qty + 1"}, {"name": "Qty", "type": "number"}]
    assert io.import_file(d, native(tmp_path, columns=columns))["columns"] == 0
    assert sorted(c["name"] for c in d.columns) == ["Base", "Qty", "Twice"]


# written by hand the way Acrobat writes it
ACROBAT = """<?xml version="1.0" encoding="UTF-8"?>
<xfdf xmlns="http://ns.adobe.com/xfdf/" xml:space="preserve"><annots>
<freetext page="0" rect="100,600,300,650" color="#FFFF00" name="t1" title="Ann" flags="print"
  date="D:20260102030405-05'00'" subject="Text Box">
  <contents-richtext><body xmlns="http://www.w3.org/1999/xhtml"><p>Rich <span>only</span></p></body></contents-richtext>
  <defaultappearance>0 0 1 rg /Helv 16 Tf</defaultappearance></freetext>
<square page="0" rect="100,400,200,500" color="#FF0000" name="s1" width="2" style="dash" dashes="4,2" fringe="1,1,1,1"/>
<circle page="0" rect="220,400,320,500" color="#FF0000" name="c1" inreplyto="s1" replyType="group"/>
<text page="0" rect="200,500,220,520" name="r1" inreplyto="s1" title="Bo" state="Completed" statemodel="Review">
  <contents>Completed set by Bo</contents></text>
<text page="0" rect="200,500,220,520" name="r2" inreplyto="s1" title="Bo"><contents>Done today</contents></text>
</annots></xfdf>"""


def test_acrobat_style_xfdf(tmp_path):
    path = tmp_path / "a.xfdf"
    path.write_text(ACROBAT, encoding="utf-8")
    d = make()
    assert io.import_file(d, str(path))["added"] == 3
    box, square, circle = d.markups()
    assert box.comment == "Rich only" and box.author == "Ann"
    size, colour = ms._da(d.doc, box.xref)
    assert size == 16 and list(colour) == [0, 0, 1] and box.annot.colors["stroke"] == pytest.approx([1, 1, 0])
    assert list(square.annot.border["dashes"]) == [4, 2] and square.status == "Completed"
    assert group_id(square) and group_id(square) == group_id(circle)
    assert meta.reply_index(d)[(0, square.xref)] == [("Bo", "Done today")]
    out = str(tmp_path / "back.xfdf")
    io.export(d, d.markups(), out)
    again = io.read_file(out)["markups"]
    assert again[0]["data"]["stroke"] == [0, 0, 1] and again[0]["data"]["size"] == 16
    assert again[1]["data"]["dashes"] == [4, 2]


def test_a_filtered_report_keeps_the_space_of_a_room_outside_it():
    from openrevu import markup_rows as R
    d = make()
    d.add_rect(0, (100, 100, 120, 120))
    full_rows = R.build(d)[1]
    assert R.build(d, d.markups()[:1])[1] == full_rows
