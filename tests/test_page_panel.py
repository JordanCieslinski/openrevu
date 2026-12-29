import pymupdf as fitz
import pytest

from openrevu import forms, page_clip
from openrevu.core import Document, Scale

GROUP = "OpenRevuGroup"


def build(path=None, pages=4) -> Document:
    """Pages with text P1.., markups with a reply and a group, a form, links, bookmarks, labels and a scale."""
    d = Document()
    for i in range(pages):
        d.doc.new_page(width=612, height=792).insert_text((72, 72), f"P{i + 1}", fontsize=24)
    d.doc.set_toc([[1, "One", 1], [1, "Two", 2], [2, "Two-b", 2], [1, "Four", 4]])
    d.doc.set_page_labels([{"startpage": 0, "prefix": "A-", "style": "D", "firstpagenum": 101}])
    d.add_form_field(1, (50, 100, 200, 120), "name", "text", "hello")
    forms.add_field(d, 1, (50, 150, 70, 170), "pick", "radio", export="one")
    forms.add_field(d, 2, (50, 150, 70, 170), "pick", "radio", export="two")
    d.add_link_goto(1, (300, 300, 350, 320), 2)          # page 2 -> page 3
    d.set_scale(Scale("ft", 0.5), 1)
    page = d._page(1)
    square = page.add_rect_annot((100, 300, 200, 400))
    square.update()
    reply = page.add_text_annot((100, 300), "answer")
    d.doc.xref_set_key(reply.xref, "IRT", f"{square.xref} 0 R")
    d.doc.xref_set_key(square.xref, "OR_McpId", "(abc)")
    d.doc.xref_set_key(square.xref, GROUP, "(g1)")
    d.doc.xref_set_key(d.doc.page_xref(1), "OR_Sheet", "(eyJudW1iZXIiOiAiQS0xIn0=)")     # number A-1
    d._invalidate_pages()
    if path:
        d.save(str(path))
    return d


def blank(*names):
    d = Document()
    for name in names:
        d.doc.new_page().insert_text((72, 72), name)
    return d


def texts(d):
    return [(d.doc[i].get_text().split() or [""])[0] for i in range(d.page_count)]


def labels(d):
    return [d.doc[i].get_label() for i in range(d.page_count)]


def annots(d, pno):
    xrefs = [x for x, kind, _ in d.doc.page_annot_xrefs(pno) if kind in (fitz.PDF_ANNOT_SQUARE, fitz.PDF_ANNOT_TEXT)]
    return [{k: d.doc.xref_get_key(x, k)[1] for k in ("Subtype", "NM", "IRT", "OR_McpId", GROUP)} | {"xref": x}
            for x in xrefs]


def check_full_page(d, pno, field="name"):
    square, reply = annots(d, pno)
    assert reply["IRT"] == f"{square['xref']} 0 R"           # the reply still answers its own square
    assert d.scale_for(pno).unit == "ft"
    assert [f.value for f in forms.fields(d, pno) if f.name == field] == ["hello"]
    return square


def test_copy_paste_same_document_keeps_everything():
    d = build()
    page_clip.copy(d, [1, 2])
    assert page_clip.paste(d, 4) == [4, 5]
    assert texts(d) == ["P1", "P2", "P3", "P4", "P2", "P3"]
    assert labels(d) == ["A-101", "A-102", "A-103", "A-104", "A-102", "A-103"]
    original, pasted = check_full_page(d, 1), annots(d, 4)[0]
    assert pasted["NM"] != original["NM"] and pasted["OR_McpId"] not in ("", "abc") and pasted[GROUP] != "g1"
    assert original["OR_McpId"] == "abc" and original[GROUP] == "g1"
    assert [link["page"] for link in d.links(4)] == [5]      # the link between copied pages follows the copies
    assert [e for e in d.toc() if e[2] == 5] == [[1, "Two", 5], [2, "Two-b", 5]]
    assert d.sheet_record(1)["number"] == "A-1" and "number" not in d.sheet_record(4)
    d.undo()
    assert d.page_count == 4 and len(d.toc()) == 4 and len(forms.fields(d)) == 3


def test_cut_survives_close_and_pastes_into_another_document(tmp_path):
    d = build(tmp_path / "a.pdf")
    clip = page_clip.cut(d, [1, 2])
    assert texts(d) == ["P1", "P4"] and labels(d) == ["A-101", "A-104"] and forms.fields(d) == []
    assert [e[1] for e in d.toc()] == ["One", "Four"]
    d.undo()
    assert texts(d) == ["P1", "P2", "P3", "P4"] and len(forms.fields(d)) == 3      # one undo step
    d.redo()
    d.doc.close()
    other = blank("Y", "Z")
    page_clip.paste(other, 1, clip)
    assert texts(other) == ["Y", "P2", "P3", "Z"]
    check_full_page(other, 1)
    assert [f.name for f in forms.fields(other, 1)] == ["name", "pick"]


def test_cut_then_paste_keeps_field_names():
    d = build()
    page_clip.cut(d, [1, 2])
    page_clip.paste(d, 2)
    assert texts(d) == ["P1", "P4", "P2", "P3"]
    assert [f.name for f in forms.fields(d)] == ["name", "pick", "pick"]
    check_full_page(d, 2)
    assert d.sheet_record(2)["number"] == "A-1"


def test_cannot_remove_every_page_and_clipboard_is_kept():
    d = build()
    before = page_clip.copy(d, [0])
    for op in (page_clip.cut, page_clip.delete):
        with pytest.raises(ValueError):
            op(d, range(4))
    with pytest.raises(ValueError):
        page_clip.extract(d, range(4), "unused.pdf", delete_after=True)
    assert page_clip.clipboard is before and d.page_count == 4


def test_move_several_pages_is_one_undo_step():
    d = build(pages=5)
    steps = len(d._undo)
    assert page_clip.move(d, [1, 2], 5) == [3, 4]
    assert texts(d) == ["P1", "P4", "P5", "P2", "P3"] and len(d._undo) == steps + 1
    assert labels(d) == ["A-101", "A-104", "A-105", "A-102", "A-103"]
    check_full_page(d, 3)
    assert [f.page for f in forms.fields(d)] == [3, 3, 4]
    assert [e[2] for e in d.toc()] == [1, 4, 4, 2]
    assert page_clip.move(d, [3, 4], 1) == [1, 2] and texts(d) == ["P1", "P2", "P3", "P4", "P5"]
    assert page_clip.move(d, [0], 0) == [0] and len(d._undo) == steps + 2      # nothing to do, no undo step
    d.undo()
    d.undo()
    assert texts(d) == ["P1", "P2", "P3", "P4", "P5"] and len(forms.fields(d)) == 3


def test_duplicate_leaves_the_clipboard():
    d = build()
    clip = page_clip.copy(d, [0])
    assert page_clip.duplicate(d, [1]) == [2]
    assert texts(d) == ["P1", "P2", "P2", "P3", "P4"] and page_clip.clipboard is clip
    check_full_page(d, 2, field=[f.name for f in forms.fields(d, 2)][0])


def test_extract_then_remove(tmp_path):
    d = build(tmp_path / "a.pdf")
    with pytest.raises(ValueError, match="open document"):
        page_clip.extract(d, [1], tmp_path / "a.pdf", delete_after=True)
    assert d.page_count == 4
    out, = page_clip.extract(d, [1], tmp_path / "out.pdf", delete_after=True)
    assert texts(d) == ["P1", "P3", "P4"]
    got = Document(out)
    assert got.page_count == 1 and texts(got) == ["P2"] and labels(got) == ["A-102"]
    check_full_page(got, 0)
    pages = sum(got.doc.xref_get_key(x, "Type")[1] == "/Page" for x in range(1, got.doc.xref_length()))
    assert pages == 1                                        # nothing of the other pages came along
    paths = page_clip.extract(d, [0, 2], tmp_path / "each.pdf", one_per_page=True)
    assert [p.replace("\\", "/").rsplit("/", 1)[1] for p in paths] == ["each_p001.pdf", "each_p003.pdf"]
    with pytest.raises(FileExistsError):
        page_clip.extract(d, [0], tmp_path / "each.pdf", one_per_page=True)


def test_failed_extract_removes_nothing(tmp_path):
    d = build()
    with pytest.raises(OSError):
        page_clip.extract(d, [1], tmp_path / "missing" / "out.pdf", delete_after=True)
    assert d.page_count == 4


def test_protected_pages_stay_encrypted(tmp_path):
    plain = build()
    path = str(tmp_path / "locked.pdf")
    plain.save_encrypted(path, "secret")
    d = Document(path, "secret")
    clip = page_clip.copy(d, [1])
    assert clip.protected
    raw = fitz.open("pdf", clip.data)
    assert raw.needs_pass
    out, = page_clip.extract(d, [1], tmp_path / "part.pdf")
    assert fitz.open(out).needs_pass and Document(out, "secret").page_count == 1
    other = blank("Y")
    page_clip.paste(other, 1, clip)
    assert texts(other) == ["Y", "P2"]


def test_replace_and_insert_file(tmp_path):
    source = blank("N1", "N2")
    source.save(str(tmp_path / "new.pdf"))
    d = build()
    assert page_clip.replace(d, [1], tmp_path / "new.pdf") == [1, 2]
    assert texts(d) == ["P1", "N1", "N2", "P3", "P4"]
    assert len(annots(d, 1)) == 2 and d.scale_for(1).unit == "ft" and labels(d)[1] == "A-102"
    assert [e[2] for e in d.toc() if e[1] == "Two"] == [2]      # the bookmark now shows the replacement
    d.undo()
    assert texts(d) == ["P1", "P2", "P3", "P4"]
    page_clip.insert_file(d, tmp_path / "new.pdf", 0)
    assert texts(d)[:3] == ["N1", "N2", "P1"] and d.scale_for(3).unit == "ft"


def test_page_labels():
    d = build()
    page_clip.set_labels(d, [1, 2], "S-009")
    assert labels(d) == ["A-101", "S-009", "S-010", "A-104"]
    page_clip.set_labels(d, [0], "Cover (rev)")
    assert labels(d)[0] == "Cover [rev]"
    page_clip.set_labels(d, [0], "")
    assert labels(d)[0] == "1"


# ---- the panel ----
from PyQt5 import QtCore, QtGui, QtWidgets as W          # noqa: E402
from PyQt5.QtTest import QTest                           # noqa: E402

from openrevu import page_panel                          # noqa: E402


class Host(W.QMainWindow):
    """What the window has to provide: the list, a runner that refills it, and markup shortcuts to collide with."""

    def __init__(self, d):
        super().__init__()
        self.d, self.errors, self.markup_keys = d, [], []
        self.list = page_panel.PageList(viewMode=W.QListView.IconMode, iconSize=QtCore.QSize(100, 100),
                                        gridSize=QtCore.QSize(124, 128), resizeMode=W.QListView.Adjust,
                                        movement=W.QListView.Static)
        self.other = W.QLineEdit()
        box = W.QWidget()
        layout = W.QHBoxLayout(box)
        layout.addWidget(self.list)
        layout.addWidget(self.other)
        self.setCentralWidget(box)
        for keys in ("Ctrl+X", "Ctrl+C", "Ctrl+V", "Ctrl+D", "Delete"):
            action = W.QAction(self, shortcut=QtGui.QKeySequence(keys))
            action.triggered.connect(lambda _=False, k=keys: self.markup_keys.append(k))
            self.addAction(action)
        self.ops = page_panel.PageOpsUi(self.list, lambda: self.d, self.run, lambda: 0)
        self.refill()
        self.resize(500, 600)
        self.show()
        self.activateWindow()
        QtCore.QCoreApplication.processEvents()

    def refill(self):
        self.list.clear()
        for i in range(self.d.page_count):
            item = W.QListWidgetItem(self.d.page_label(i) or str(i + 1))
            item.setSizeHint(QtCore.QSize(122, 126))
            self.list.addItem(item)

    def run(self, fn, *a, **kw):
        try:
            r = fn(*a, **kw)
        except ValueError as exc:
            self.errors.append(str(exc))
            return None
        self.refill()
        return True if r is None else r

    def key(self, widget, key, mods=QtCore.Qt.ControlModifier):
        widget.setFocus()
        QTest.keyClick(widget, key, mods)
        QtCore.QCoreApplication.processEvents()


@pytest.fixture
def host():
    h = Host(build(pages=5))
    page_clip.clipboard = None
    yield h
    h.close()
    h.deleteLater()


def test_shortcuts_act_on_pages_only_with_focus(host):
    host.list.select_rows([0])
    host.key(host.list, QtCore.Qt.Key_C)
    assert page_clip.clipboard.count == 1 and host.markup_keys == []
    host.key(host.list, QtCore.Qt.Key_V)
    assert texts(host.d) == ["P1", "P1", "P2", "P3", "P4", "P5"] and host.list.rows() == [1]
    host.key(host.list, QtCore.Qt.Key_Delete, QtCore.Qt.NoModifier)          # no markups: no question
    assert texts(host.d) == ["P1", "P2", "P3", "P4", "P5"]
    host.key(host.list, QtCore.Qt.Key_D)
    assert host.d.page_count == 6
    host.list.select_rows([0, 1])
    host.key(host.list, QtCore.Qt.Key_X)
    assert host.d.page_count == 4 and page_clip.clipboard.count == 2 and host.markup_keys == []
    host.key(host.other, QtCore.Qt.Key_D)
    assert host.markup_keys == ["Ctrl+D"] and host.d.page_count == 4


def test_delete_asks_when_pages_have_markups(host, monkeypatch):
    asked = []
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a: asked.append(a[2]) or W.QMessageBox.Cancel)
    host.list.select_rows([1])
    host.ops.delete()
    assert host.d.page_count == 5 and "markup" in asked[0] and "undo" in asked[0]
    monkeypatch.setattr(W.QMessageBox, "question", lambda *a: W.QMessageBox.Yes)
    host.ops.delete()
    assert host.d.page_count == 4


def test_selection_and_scroll_survive_a_refill(host):
    host.list.select_rows([2, 4])
    bar = host.list.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    at = bar.value()
    host.refill()
    host.refill()                      # the window can refill twice for one change
    QtCore.QCoreApplication.processEvents()
    assert at > 0 and host.list.rows() == [2, 4] and bar.value() == at
    host.d = build(pages=5)            # another document: nothing carries over
    host.refill()
    QtCore.QCoreApplication.processEvents()
    assert host.list.rows() == []


def _drag(host, data, at_row, source, below=False):
    """Deliver a drop on the list as Qt would, just before (or after) item `at_row`."""
    rect = host.list.visualItemRect(host.list.item(at_row))
    pos = QtCore.QPoint(rect.center().x(), rect.center().y() + (5 if below else -5))

    class Event(QtGui.QDropEvent):
        def source(self):
            return source

    event = Event(pos, QtCore.Qt.CopyAction | QtCore.Qt.MoveAction, data, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
    host.list.dropEvent(event)
    QtCore.QCoreApplication.processEvents()
    QtCore.QCoreApplication.processEvents()                  # the change, then the selection
    return event


def test_drag_reorders_several_pages(host):
    data = QtCore.QMimeData()
    data.setData(page_panel.MIME, b"0,1")
    host.list.select_rows([0, 1])
    event = _drag(host, data, 3, host.list)
    assert texts(host.d) == ["P3", "P1", "P2", "P4", "P5"] and host.list.rows() == [1, 2]
    assert event.dropAction() == QtCore.Qt.CopyAction
    host.d.undo()
    assert texts(host.d) == ["P1", "P2", "P3", "P4", "P5"]
    assert not _drag(host, data, 3, host.other).isAccepted()         # a drag from elsewhere changes nothing
    assert host.d.page_count == 5


def test_drop_a_pdf_and_drag_never_deletes(host, tmp_path, monkeypatch):
    blank("Z").save(str(tmp_path / "z.pdf"))
    data = QtCore.QMimeData()
    data.setUrls([QtCore.QUrl.fromLocalFile(str(tmp_path / "z.pdf"))])
    _drag(host, data, 1, None)
    assert texts(host.d) == ["P1", "Z", "P2", "P3", "P4", "P5"]
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")
    warned = []
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *a: warned.append(a[2]))
    data.setUrls([QtCore.QUrl.fromLocalFile(str(tmp_path / "bad.pdf"))])
    _drag(host, data, 1, None)
    assert warned and host.d.page_count == 6
    monkeypatch.setattr(QtGui.QDrag, "exec_", lambda self, *a: QtCore.Qt.MoveAction)     # even a "move" result
    host.list.select_rows([0, 2])
    host.list.startDrag(QtCore.Qt.MoveAction)
    assert host.list.count() == host.d.page_count == 6


def test_menu_and_commands(host, monkeypatch, tmp_path):
    host.list.select_rows([1])
    menu = page_panel.build_menu(host.ops)
    labels_ = [a.text().split("\t")[0] for a in menu.actions() if a.text()]
    assert labels_ == ["Cut", "Copy", "Paste after", "Duplicate", "Delete", "Extract…", "Replace…", "Insert", "Rotate",
                       "Crop…", "Move to…", "Page label…", "Export as image…", "Print selected pages…", "Select"]
    host.ops.rotate(90)
    assert host.d.doc[1].rotation == 90
    host.ops.insert_blank()
    assert host.d.page_count == 6 and tuple(host.d.doc[2].rect) == tuple(host.d.doc[1].rect)
    monkeypatch.setattr(W.QInputDialog, "getInt", lambda *a: (1, True))
    host.list.select_rows([3])
    host.ops.move_to()
    assert texts(host.d)[0] == "P3" and host.ops.rows() == [0]
    monkeypatch.setattr(host.ops, "_crop_margins", lambda: (1, 0, 0, 0))
    host.ops.crop()
    assert host.d.doc[0].rect.width == 612 - 72
    monkeypatch.setattr(host.ops, "_extract_options", lambda n: (True, False))
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "x.pdf"), ""))
    host.ops.extract()
    assert host.d.page_count == 5 and Document(str(tmp_path / "x.pdf")).page_count == 1
    host.ops.select(1, 2)
    assert host.list.rows() == [1, 3]
    monkeypatch.setattr(W.QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    host.ops.export_images()
    assert (tmp_path / "page_002.png").exists() and (tmp_path / "page_004.png").exists()


def test_drag_is_enabled_and_shows_where_the_pages_go(host):
    assert host.list.dragEnabled() and host.list.viewport().acceptDrops()
    data = QtCore.QMimeData()
    data.setData(page_panel.MIME, b"0")
    rect = host.list.visualItemRect(host.list.item(2))
    host.list._payload = lambda ev: ("pages", [0])           # a synthetic event has no drag source
    for y, edge in ((rect.center().y() - 5, rect.top()), (rect.center().y() + 5, rect.bottom())):
        event = QtGui.QDragMoveEvent(QtCore.QPoint(rect.center().x(), y), QtCore.Qt.CopyAction, data,
                                     QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        host.list.dragMoveEvent(event)
        assert event.isAccepted() and host.list._marker.isVisible()
        assert abs(host.list._marker.geometry().center().y() - edge) <= 4
    host.list.dragLeaveEvent(QtGui.QDragLeaveEvent())
    assert not host.list._marker.isVisible()


def test_a_command_right_after_a_change_uses_the_selection(host):
    host.list.select_rows([3])
    host.ops.duplicate()                                     # no events processed in between
    host.ops.delete()
    assert texts(host.d) == ["P1", "P2", "P3", "P4", "P5"]


def test_replace_pages_that_are_apart(tmp_path):
    blank("N1", "N2", "N3").save(str(tmp_path / "three.pdf"))
    blank("N1").save(str(tmp_path / "one.pdf"))
    d = build(pages=6)
    blank("N1", "N2").save(str(tmp_path / "two.pdf"))
    assert page_clip.replace(d, [1, 4], tmp_path / "two.pdf") == [1, 4]
    assert texts(d) == ["P1", "N1", "P3", "P4", "N2", "P6"] and labels(d)[4] == "A-105"
    d.undo()
    assert page_clip.replace(d, [1, 4], tmp_path / "three.pdf") == [1, 4, 5]
    assert texts(d) == ["P1", "N1", "P3", "P4", "N2", "N3", "P6"]
    d.undo()
    assert page_clip.replace(d, [1, 4], tmp_path / "one.pdf") == [1]
    assert texts(d) == ["P1", "N1", "P3", "P4", "P6"]


def test_inserted_pages_leave_other_labels_alone():
    d = build()
    d.doc.set_page_labels([{"startpage": 0, "prefix": "A-", "style": "D", "firstpagenum": 101},
                           {"startpage": 2, "prefix": "S-", "style": "D", "firstpagenum": 201}])
    page_clip.insert_blank(d, 1)
    assert labels(d) == ["A-101", "", "A-102", "S-201", "S-202"]


def test_move_keeps_inherited_page_size():
    d = blank("a", "b", "c", "d")
    pdf = d.doc
    root = int(pdf.xref_get_key(pdf.pdf_catalog(), "Pages")[1].split()[0])
    pages = [pdf.page_xref(i) for i in range(4)]
    branches = []
    for kids, width in ((pages[:2], 300), (pages[2:], 700)):
        x = pdf.get_new_xref()
        pdf.update_object(x, f"<</Type/Pages/Parent {root} 0 R/Count 2/Kids[{kids[0]} 0 R {kids[1]} 0 R]"
                             f"/MediaBox[0 0 {width} 900]>>")
        for c in kids:
            pdf.xref_set_key(c, "Parent", f"{x} 0 R")
            pdf.xref_set_key(c, "MediaBox", "null")
        branches.append(x)
    pdf.xref_set_key(root, "Kids", f"[{branches[0]} 0 R {branches[1]} 0 R]")
    d.doc = fitz.open("pdf", pdf.tobytes())
    page_clip.move(d, [3], 0)
    assert [d.doc[i].rect.width for i in range(4)] == [700, 300, 300, 700]
    assert d.doc[0].get_text().strip() == "d"
