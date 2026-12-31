"""New blank documents and turning pages."""
import numpy as np
import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, Qt

from openrevu.core import Document, Scale
from openrevu.quick import textbox

from conftest import RIGHT, Hand, make_pdf, pump


def drawn(view):
    pump(lambda: not view.busy)


def screen(view, pno):
    """The whole-page picture on screen, markups composed."""
    key = ("c", pno, view._coarse_scale(pno), 0, 0)
    image = view._picture(key).convertToFormat(view._picture(key).Format.Format_RGB888)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, :image.width() * 3].reshape(image.height(), image.width(), 3).astype(int)


def page_picture(document, pno, scale):
    pix = document.doc[pno].get_pixmap(matrix=fitz.Matrix(scale, scale))
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).astype(int)


def assert_screen_shows(view, document, pno):
    drawn(view)
    want = page_picture(document, pno, view._coarse_scale(pno))
    got = screen(view, pno)
    assert got.shape == want.shape
    difference = np.abs(got - want).max(axis=2)
    assert (difference > 12).mean() < 0.002, (difference > 12).mean()


def fresh(document):
    """The document as another program would read it now."""
    out = Document()
    out.doc.close()
    out.doc = fitz.open("pdf", document.doc.tobytes())
    return out


@pytest.fixture
def two(backend, tmp_path):
    backend.openFile(make_pdf(tmp_path / "plan.pdf", pages=3))
    backend.view.fit_page()
    drawn(backend.view)
    return backend


# --- new blank PDF -------------------------------------------------------------------------------------------------
def test_a_new_document_is_blank_untitled_and_not_changed(backend):
    backend.newDocument(3, True, 3)                         # Arch D, landscape
    document = backend.document
    assert document.page_count == 3 and tuple(document.doc[0].rect) == (0, 0, 2592, 1728)
    assert backend.title == "Untitled" and not backend.modified and not backend.canUndo and not document.path
    assert backend.savePath.endswith("Untitled.pdf") and backend.savePath != "Untitled.pdf"
    backend.newDocument(0, False, 1)
    assert backend.title == "Untitled 2" and tuple(backend.document.doc[0].rect) == (0, 0, 612, 792)
    assert backend.newChoice() == {"size": 0, "landscape": False}
    drawn(backend.view)
    assert screen(backend.view, 0).min() == 255
    backend.closeTab(1)                                     # nothing drawn: nothing to ask about
    assert backend.tabs.count == 1


def test_a_new_document_saves_through_save_as(backend, tmp_path):
    asked = []
    backend.uiRequest.connect(asked.append)
    backend.run("new")
    assert asked == ["new"]
    backend.newDocument(0, False, 2)
    backend.view.fit_page()
    backend.setTool("rectangle")
    Hand(backend).drag((100, 100), (300, 250))
    assert backend.modified and backend.canUndo
    backend.run("undo")
    assert backend.document.page_count == 2 and not backend.canUndo      # never down to no pages
    backend.run("redo")
    backend.save()
    assert asked[-1] == "saveAs"
    path = tmp_path / "made.pdf"
    backend.saveAs(str(path))
    assert backend.title == "made" and not backend.modified
    with fitz.open(path) as saved:
        assert len(saved) == 2 and len(list(saved[0].annots())) == 1
    backend.newDocument(0, False, 1)                        # and the next one is offered the same folder
    assert backend.savePath == str(tmp_path / "Untitled.pdf")


def test_nothing_new_or_turned_while_a_question_is_open(two):
    two.setTool("rectangle")
    Hand(two).drag((100, 100), (200, 200))
    asked = []
    two.uiRequest.connect(asked.append)
    two.closeTab(0)                                         # "save changes?"
    two.run("new")
    two.newDocument(0, False, 1)
    two.run("rotateRight")
    assert not asked and two.tabs.count == 1 and two.document.doc[0].rotation == 0


# --- turning pages -------------------------------------------------------------------------------------------------
def test_rotating_redraws_the_page_and_undo_and_redo_follow(two):
    view = two.view
    two.run("rotateRight")
    assert two.document.doc[0].rotation == 90 and view.pages[0][2:] == (400, 600) and view.pages[1][2:] == (600, 400)
    assert view.pages[1][1] == 600 + 16
    assert_screen_shows(view, two.document, 0)
    assert_screen_shows(view, two.document, 1)
    assert view.sheets.rows[0]["ph"] == 600
    two.run("undo")
    assert view.pages[0][2:] == (600, 400)
    assert_screen_shows(view, two.document, 0)
    two.run("redo")
    assert view.pages[0][2:] == (400, 600)
    assert_screen_shows(view, two.document, 0)
    two.run("rotateHalf")                                   # same size, another way round
    assert_screen_shows(view, two.document, 0)
    two.run("undo")
    assert_screen_shows(view, two.document, 0)


def test_all_pages_turn_as_one_step_and_four_turns_give_the_picture_back(two):
    view = two.view
    before = [screen(view, 0), view.pages[:]]
    two.run("rotateAllLeft")
    assert [two.document.doc[i].rotation for i in range(3)] == [270] * 3 and len(two.document._undo) == 1
    two.run("undo")
    assert [two.document.doc[i].rotation for i in range(3)] == [0] * 3 and not two.canUndo
    for _ in range(4):
        two.run("rotateRight")
    drawn(view)
    assert np.array_equal(screen(view, 0), before[0]) and view.pages == before[1]


def test_late_tiles_of_the_old_way_round_are_not_shown(two):
    view = two.view
    view.zoom_at(6.0, 500, 400)
    pump(lambda: view.service.in_flight())                  # sharp tiles of the unturned page are on the way
    two.run("rotateRight")
    drawn(view)
    level = view._level
    sharp = [k for k in view._raw if k[0] == "t" and k[1] == 0 and k[2] == level]
    assert sharp
    for _, pno, s, tx, ty in sharp:
        data, width, height, x, y = view._raw["t", pno, s, tx, ty]
        want = page_picture(two.document, pno, s)[y:y + height, x:x + width]
        got = np.frombuffer(data, np.uint8).reshape(height, width, 3).astype(int)
        assert (np.abs(got - want).max(axis=2) > 12).mean() < 0.002


def test_the_reader_stays_on_the_page_and_the_point_in_the_middle(two):
    view = two.view
    view.go_to(1)
    two.run("rotateRight")
    assert view.currentPage == 1 and two.document.doc[1].rotation == 90
    two.run("rotateRight")                                  # the same page again
    assert two.document.doc[1].rotation == 180 and two.document.doc[0].rotation == 0
    view.zoom_at(4.0, 500, 400)
    centre = view.area.center()
    pno, before = view.page_at(*view.to_world(centre.x(), centre.y()))
    zoom = view.zoom
    two.rotatePages(0, 90)                                  # a page above: the view does not move on its page
    pno_after, after = view.page_at(*view.to_world(centre.x(), centre.y()))
    assert (pno_after, view.zoom) == (pno, zoom) and after == pytest.approx(before, abs=1)
    two.rotatePages(pno, 90)                                # and turned, the same spot of the paper is there
    _, turned = view.page_at(*view.to_world(centre.x(), centre.y()))
    width, height = view.pages[pno][2:]
    assert turned == pytest.approx((width - before[1], before[0]), abs=1)
    view.fit_width()
    for _ in range(8):
        view.zoom_at(0.5, 500, 400)
    view.go_to(0)
    for expect in (90, 180, 270, 0):
        two.run("rotateRight")
        assert view.currentPage == 0
    assert two.document.doc[1].rotation == 270


def test_thumbnails_follow(two):
    view = two.view
    for pno in range(2):
        view.want_thumb(pno)
    drawn(view)
    pump(lambda: all(view.sheets.rows[i]["thumb"] for i in range(2)))
    kept = view.sheets.rows[1]["thumb"]
    two.run("rotateRight")
    view.want_thumb(0)                                      # as the sidebar does when a picture goes
    pump(lambda: view.sheets.rows[0]["thumb"])
    image = view.images[view.sheets.rows[0]["thumb"].rsplit("/", 1)[1]]
    assert image.height() > image.width() and view.sheets.rows[1]["thumb"] == kept


def test_markups_turn_with_the_page_and_new_ones_land_where_drawn(two, tmp_path):
    view, hand = two.view, Hand(two)
    two.setTool("rectangle")
    hand.drag((100, 100), (200, 160))
    two.run("rotateRight")
    (rect,) = [m for m in hand.markups() if m.kind == "Square"]
    assert tuple(rect.rect) == pytest.approx((400 - 160, 100, 400 - 100, 200), abs=2)
    assert_screen_shows(view, two.document, 0)

    two.setTool("rectangle")
    hand.drag((50, 400), (150, 450))
    new = hand.markups()[-1]
    assert tuple(new.rect) == pytest.approx((50, 400, 150, 450), abs=2)

    two.setTool("text")
    hand.drag((200, 300), (340, 340))
    two.commitText("upright")
    (box,) = [m for m in hand.markups() if m.kind == "FreeText"]
    assert tuple(box.rect)[:2] == pytest.approx((200, 300), abs=2) and box.rect.width > box.rect.height

    two.document.set_scale(Scale("ft", 1.0))               # a label long enough to tell which way it is written
    two.setTool("length")
    hand.click((60, 500))
    hand.click((300, 500))
    (label,) = [m for m in two.document.markups(page_no=0, include_children=True) if m.subject == "Label"]
    assert label.rect.width > label.rect.height
    assert label.annot.rotation == 90                      # written along the page as it is now shown
    two.setTool("select")
    hand.click((120, 500))
    hand.drag((300, 500), (350, 500))                      # an end of the measurement: the label is redrawn
    (label,) = [m for m in two.document.markups(page_no=0, include_children=True) if m.subject == "Label"]
    assert label.rect.width > label.rect.height and label.annot.rotation == 90
    assert_screen_shows(view, two.document, 0)

    # resize handles of the old rectangle are on its corners and work
    hand.click((250, 100))
    assert two._handles and view.to_world(*hand.at((240, 100))) == pytest.approx(two._handles[0], abs=2)
    hand.drag((240, 100), (220, 80))
    rect = next(m for m in hand.markups() if m.kind == "Square")
    assert tuple(rect.rect) == pytest.approx((220, 80, 300, 200), abs=3)

    two.setTool("textSelect")
    pump(lambda: two._page_text(0) is not None)
    word = two.document.doc[0].search_for("Alpha")[0] * two.document.doc[0].rotation_matrix
    middle = ((word.x0 + word.x1) / 2, (word.y0 + word.y1) / 2)
    two.doubleClick(*hand.at(middle))
    assert two.selectedText == "Alpha"
    two.markText("highlight")
    mark = next(m for m in hand.markups() if m.kind == "Highlight")
    assert tuple(mark.rect) == pytest.approx(tuple(word), abs=6)      # the mark is a little longer than the word
    assert_screen_shows(view, two.document, 0)

    path = tmp_path / "turned.pdf"
    two.saveAs(str(path))
    want = screen(view, 0)
    two.closeTab(0)
    two.openFile(str(path))
    two.view.fit_page()
    drawn(two.view)
    assert two.view.pages[0][2:] == (400, 600)
    assert (np.abs(screen(two.view, 0) - want).max(axis=2) > 12).mean() < 0.002


@pytest.mark.parametrize("degrees", [90, 180, 270])
def test_a_highlight_of_bare_paper_looks_the_same_on_a_turned_page(backend, tmp_path, degrees):
    blank = fitz.open()
    blank.new_page(width=600, height=600)
    blank.save(str(tmp_path / "blank.pdf"))
    pictures = []
    for turn in (0, degrees):
        backend.openFile(str(tmp_path / "blank.pdf"))
        backend.view.fit_page()
        if turn:
            backend.rotatePages(0, turn)
        backend.setTool("highlight")
        Hand(backend).drag((100, 200), (400, 230))
        pictures.append(page_picture(backend.document, 0, 1.0))
        backend.document.modified = False
        backend.closeTab(0)
    assert (np.abs(pictures[0] - pictures[1]).max(axis=2) > 12).mean() < 0.001


def test_scale_stays_right_on_a_turned_page(two):
    two.usePreset('1/4" = 1\'-0"')
    scale = two.document.scale_for(0).unit_per_pt
    two.run("rotateRight")
    assert two.document.scale_for(0).unit_per_pt == scale
    two.setTool("length")
    hand = Hand(two)
    hand.click((100, 100))
    hand.click((100, 172))
    (line,) = [m for m in hand.markups() if m.measurement()]
    assert line.measurement()[1] == pytest.approx(72 * scale)


def test_half_done_things_are_finished_or_dropped(two):
    hand = Hand(two)
    two.setTool("text")
    hand.drag((100, 100), (240, 140))
    two.setDraftText("kept")
    two.run("rotateRight")
    assert not two.textEdit["active"] and [m.comment for m in hand.markups()] == ["kept"]
    two.setTool("polygon")
    hand.click((50, 50))
    hand.click((150, 50))
    two.run("rotateRight")
    assert two._draft is None and not two.overlay["preview"]
    two.setTool("select")
    hand.click((300, 260))
    two.setTool("pan")
    two.press(500, 400)
    two.run("rotateLeft")                                   # in the middle of a drag
    two.pointerMoved(520, 420)
    two.release(520, 420)
    assert not two.selectionBounds


def test_search_and_text_are_read_again(two):
    two.setTool("textSelect")
    pump(lambda: two._page_text(0) is not None)
    two.search("Alpha")
    pump(lambda: len(two._hits) == 3)
    old = dict(two._hits)
    two.run("rotateRight")
    pump(lambda: two._page_text(0) is not None and len(two._hits) == 3)
    assert list(two._hits.values())[0] != list(old.values())[0]


def test_a_turned_page_stays_turned_through_tabs_eviction_and_a_crash(two, tmp_path):
    view = two.view
    two.run("rotateRight")                                  # while nothing has been drawn of it yet
    two.openFile(make_pdf(tmp_path / "second.pdf"))
    drawn(view)
    two.selectTab(0)
    assert view.pages[0][2:] == (400, 600)
    assert_screen_shows(view, two.document, 0)
    for n in range(4):                                      # enough that the helper drops the first
        two.openFile(make_pdf(tmp_path / f"more{n}.pdf"))
        drawn(view)
    assert two._tabs[0].id not in view.service._held
    view._stash.clear()                                     # so that it must draw again
    two.selectTab(0)
    assert_screen_shows(view, two.document, 0)
    view.service._process.kill()
    pump(lambda: view.service._restarts == 1)
    view._raw.clear()
    view._raw_bytes = 0
    view.images.clear()
    view._shown.clear()
    view.update_tiles()
    assert_screen_shows(view, two.document, 0)


def test_pages_added_or_removed_send_the_file_again(two):
    view = two.view
    two.document.insert_blank(0, 300, 300)
    two._renew_pages()
    two._after_edit({})
    assert len(view.pages) == 4 and view.pages[0][2:] == (300, 300)
    assert_screen_shows(view, two.document, 0)
    assert_screen_shows(view, two.document, 1)
    two.run("undo")
    assert len(view.pages) == 3
    assert_screen_shows(view, two.document, 0)


# --- through the window --------------------------------------------------------------------------------------------
def sheet(window):
    return window.root.findChild(QObject, "newSheet")


def open_sheet(window, how):
    how()
    pump(lambda: sheet(window).property("opened"))
    window.settle()


def test_ctrl_n_and_enter_make_a_document(window):
    w, b = window, window.backend
    open_sheet(w, lambda: w.key(Qt.Key_N, Qt.ControlModifier))
    w.key(Qt.Key_R)                                         # tool keys are off under the question
    assert b.tool == "pan"
    w.key(Qt.Key_Return)
    assert b.title == "Untitled" and b.pageCount == 1
    pump(lambda: not sheet(w).property("visible"))


def test_choosing_in_the_sheet_and_enter_in_each_control(window):
    w, b = window, window.backend
    def item(name):
        return w.root.findChild(QObject, name)
    if w.root.property("menuBar") is not None:              # without a screen it is drawn in the window, over the button
        w.root.property("menuBar").setProperty("visible", False)
    open_sheet(w, lambda: w.click(w.centre(w.button("New blank PDF"))))
    w.click(w.centre(item("landscape")))
    field = item("pageTotal")
    w.click(w.centre(field))
    w.key(Qt.Key_3)
    w.key(Qt.Key_Return)
    assert b.pageCount == 3 and b.view.pages[0][2:] == (792, 612)
    pump(lambda: not sheet(w).property("visible"))

    open_sheet(w, lambda: b.run("new"))
    assert b.newChoice()["landscape"]                       # remembered
    paper = item("paperSize")
    paper.forceActiveFocus()
    w.settle()
    w.key(Qt.Key_Return)
    assert b.title == "Untitled 2" and b.pageCount == 1
    pump(lambda: not sheet(w).property("visible"))

    open_sheet(w, lambda: b.run("new"))
    w.click(w.centre(item("paperSize")))                    # Enter in the open list picks, and does not create
    w.settle()
    w.key(Qt.Key_Down)
    w.key(Qt.Key_Return)
    assert sheet(w).property("visible") and item("paperSize").property("currentIndex") == 1
    w.click(w.centre(item("create")))
    assert b.view.pages[0][2:] == (1224, 792)
    pump(lambda: not sheet(w).property("visible"))
    open_sheet(w, lambda: b.run("new"))
    w.key(Qt.Key_Escape)
    assert b.tabs.count == 4
    pump(lambda: not sheet(w).property("visible"))


def test_the_start_screen_offers_a_new_document(window):
    w, b = window, window.backend
    b.closeTab(0)
    w.settle()
    button = next(w.items(lambda i: i.property("text") == "New blank PDF" and "Button" in i.metaObject().className()))
    open_sheet(w, lambda: w.click(w.centre(button)))
    w.key(Qt.Key_Return)
    assert b.title == "Untitled" and b.hasDocument


def test_keys_and_the_sidebar_rotate(window):
    w, b = window, window.backend
    w.key(Qt.Key_R, Qt.ControlModifier)
    assert b.document.doc[0].rotation == 90
    w.key(Qt.Key_L, Qt.ControlModifier)
    assert b.document.doc[0].rotation == 0
    w.click(w.centre(w.button("Rotate page left")))
    assert b.document.doc[0].rotation == 270
    w.click(w.centre(w.button("Rotate page right")))
    assert b.document.doc[0].rotation == 0
    second = next(w.items(lambda i: str(i.property("thumb")).startswith("image") and i.property("index") == 1))
    w.click(w.centre(second), RIGHT)
    menu = w.root.findChild(QObject, "pageMenu")
    pump(lambda: menu.property("opened"))
    assert menu.property("page") == 1 and b.view.currentPage == 0      # a right click does not go there
    row = next(w.items(lambda i: i.property("text") == "Rotate this page right", menu.property("contentItem")))
    w.click(w.centre(row))
    assert [b.document.doc[i].rotation for i in range(2)] == [0, 90] and b.view.currentPage == 0


# --- markups edited after a turn -----------------------------------------------------------------------------------
def labels(backend):
    return [m for m in backend.document.markups(page_no=0, include_children=True) if m.subject == "Label"]


def box_and_leader(backend):
    boxes = [m for m in Hand(backend).markups() if m.kind == "FreeText" and m.subject != "Label"]
    lines = [m for m in Hand(backend).markups() if m.subject not in ("Length",) and m.kind == "Line"]
    assert len(boxes) == 1 and len(lines) == 1
    return boxes[0], lines[0]


def attached(box, leader):
    """The leader leaves from the side of its box that faces the tip."""
    start, tip = leader.points()
    return start == pytest.approx(textbox.anchor(box, tip), abs=1)


def make_callout(backend, tip, start, end, text):
    hand = Hand(backend)
    backend.setTool("callout")
    hand.click(tip)
    hand.drag(start, end)
    backend.commitText(text)


@pytest.mark.parametrize("degrees", [90, 180, 270])
def test_a_callout_made_on_a_turned_page(two, degrees):
    two.rotatePages(0, degrees)
    make_callout(two, (60, 60), (150, 150), (300, 200), "callout words")
    box, leader = box_and_leader(two)
    assert tuple(box.rect)[:2] == pytest.approx((150, 150), abs=2) and box.rect.width > box.rect.height
    assert attached(box, leader) and leader.points()[1] == pytest.approx((60, 60), abs=2)
    assert box.annot.rotation % 360 == degrees                     # written the way the page is shown
    assert_screen_shows(two.view, two.document, 0)


@pytest.mark.parametrize("degrees", [90, 180, 270])
def test_a_callout_made_before_the_turn_is_edited_after_it(two, degrees):
    make_callout(two, (60, 60), (150, 150), (300, 200), "callout words here")
    two.rotatePages(0, degrees)
    box, leader = box_and_leader(two)
    assert attached(box, leader)
    two.setTool("select")
    hand = Hand(two)
    centre = lambda r: ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)      # noqa: E731
    hand.click(centre(box.rect))
    assert two._handle_kind == "textbox"
    was = fitz.Rect(box.rect)
    hand.drag((was.x1, was.y1), (was.x1 + 40, was.y1 + 30))        # a corner scales box and text
    box, leader = box_and_leader(two)
    assert box.rect.width > was.width and box.rect.height > was.height and attached(box, leader)
    assert tuple(box.rect)[:2] == pytest.approx(tuple(was)[:2], abs=3)
    was = fitz.Rect(box.rect)
    hand.drag((was.x1, (was.y0 + was.y1) / 2), (was.x1 + 50, (was.y0 + was.y1) / 2))      # a side rewraps
    box, leader = box_and_leader(two)
    assert box.rect.width == pytest.approx(was.width + 50, abs=3) and attached(box, leader)
    two.setSelectionProperty("comment", "other words, and rather more of them than there were before")
    box, leader = box_and_leader(two)
    assert attached(box, leader) and box.comment.startswith("other words")
    assert_screen_shows(two.view, two.document, 0)


@pytest.mark.parametrize("degrees", [90, 180, 270])
def test_a_length_made_before_the_turn_is_moved_after_it(two, degrees):
    hand = Hand(two)
    two.setTool("length")
    hand.click((100, 150))
    hand.click((300, 150))
    two.rotatePages(0, degrees)
    (line,) = [m for m in hand.markups() if m.measurement()]
    a, b = line.points()
    two.setTool("select")
    hand.click(((a[0] * 3 + b[0]) / 4, (a[1] * 3 + b[1]) / 4))
    assert two._handle_kind == "points"
    end = (b[0] + (30 if b[0] < 200 else -30), b[1] + (30 if b[1] < 200 else -30))
    hand.drag(b, end)
    (line,) = [m for m in hand.markups() if m.measurement()]
    assert line.points()[1] == pytest.approx(end, abs=2)
    (label,) = labels(two)
    assert label.annot.rotation % 360 == degrees and label.rect.width > label.rect.height
    mid = ((line.points()[0][0] + line.points()[1][0]) / 2, (line.points()[0][1] + line.points()[1][1]) / 2)
    dx, dy = (line.points()[1][i] - line.points()[0][i] for i in (0, 1))
    off = ((label.rect.x0 + label.rect.x1) / 2 - mid[0], (label.rect.y0 + label.rect.y1) / 2 - mid[1])
    long = (dx * dx + dy * dy) ** 0.5
    assert abs(off[0] * dx + off[1] * dy) / long < 3        # half way along, and just off the line
    assert 4 < abs(off[0] * dy - off[1] * dx) / long < 25
    assert_screen_shows(two.view, two.document, 0)
