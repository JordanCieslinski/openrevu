"""The Stamp tool: the folder's list and previews, placing by click and drag, turned pages, undo, saving."""
import os
import shutil

import numpy as np
import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, Qt

from openrevu import stamp_library
from openrevu.core import Document
from openrevu.quick import stamp_art

from conftest import Hand, make_pdf, pump
from test_pages import assert_screen_shows, drawn, page_picture

RED = (255, 0, 0)


def make_png(path, size=(200, 100), colour=RED):
    """Red, with a blue square in the top left corner: which way up it is can be seen."""
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, *size), False)
    pix.set_rect(pix.irect, colour)
    pix.set_rect(fitz.IRect(0, 0, size[0] // 4, size[1] // 2), (0, 0, 255))
    pix.save(str(path))
    return str(path)


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "stamps"
    (root / "Trades").mkdir(parents=True)
    (root / "Trades" / "Deeper").mkdir()
    make_png(root / "Mine.png")
    make_png(root / "Trades" / "Painted.png")
    make_png(root / "Trades" / "Deeper" / "Too deep.png")
    make_png(root / ".hidden.png")
    (root / "notes.txt").write_text("not a stamp")
    (root / "Broken.pdf").write_bytes(b"this is not a PDF")
    (root / "drawing.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="90" height="30">'
                                      '<rect width="90" height="30" fill="#00ff00"/></svg>')
    two = fitz.open()
    for colour in ((0, 1, 0), (1, 0, 1)):
        two.new_page(width=120, height=60).draw_rect((0, 0, 120, 60), color=colour, fill=colour)
    two.save(root / "Two pages.pdf")
    return root


def use(backend, folder):
    backend.settings.set("stampFolder", str(folder))
    backend.stamps.refresh()
    pump(lambda: not backend.stamps.busy, seconds=60)


def rows(backend):
    return backend.stamps.rows.rows


def key(backend, name):
    return next(r["key"] for r in rows(backend) if r["name"] == name)


def choose(backend, name):
    assert backend.stamps.choose(key(backend, name))
    assert backend.tool == "stamp"


def stamps(backend, pno=0):
    return [m for m in backend.document.markups(page_no=pno) if m.kind == "Stamp"]


def box(m):
    return (m.rect.x0, m.rect.y0, m.rect.x1, m.rect.y1)


def open_plan(backend, tmp_path, **options):
    backend.openFile(make_pdf(tmp_path / "plan.pdf", **options))
    backend.view.fit_page()


# ---------- the list ----------
def test_the_list(backend, folder, tmp_path):
    open_plan(backend, tmp_path)
    use(backend, folder)
    listed = [r["heading"] or r["name"] for r in rows(backend)]
    assert listed == ["Your stamps", "Broken", "drawing", "Mine", "Two pages", "Trades", "Painted", "Built in",
                      "Approved", "Reviewed", "Revise and Resubmit", "Void", "Received"]
    by_name = {r["name"]: r for r in rows(backend) if r["name"]}
    assert by_name["Broken"]["problem"] and not by_name["Broken"]["source"]
    assert not backend.stamps.choose(by_name["Broken"]["key"]) and backend.tool == "pan"
    assert all(r["source"] and not r["problem"] for name, r in by_name.items() if name != "Broken")
    picture = backend.stamps.images[by_name["Mine"]["source"].rsplit("/", 1)[1]]
    assert max(picture.width(), picture.height()) == 240 and picture.pixelColor(200, 100).name() == "#ff0000"
    # read again each time: a new file appears, a removed one goes, pictures of the others are kept
    mine = by_name["Mine"]["source"]
    shutil.copy(folder / "Mine.png", folder / "Another.png")
    os.remove(folder / "drawing.svg")
    use(backend, folder)
    names = [r["name"] for r in rows(backend)]
    assert "Another" in names and "drawing" not in names
    assert next(r for r in rows(backend) if r["name"] == "Mine")["source"] == mine


def test_a_huge_file_and_a_slow_one_are_unreadable_not_a_crash(backend, folder, tmp_path, monkeypatch):
    from openrevu.quick import stamps as module
    with open(folder / "Huge.pdf", "wb") as f:
        f.truncate(stamp_library.MAX_FILE_BYTES + 1)
    use(backend, folder)
    huge = next(r for r in rows(backend) if r["name"] == "Huge")
    assert "limited to 20 MB" in huge["problem"] and not huge["source"]
    monkeypatch.setattr(module, "PATIENCE", -1.0)           # every file takes too long
    backend.stamps._known.clear()
    use(backend, folder)
    assert all(r["problem"] for r in rows(backend) if r["name"])


def test_an_empty_folder_and_the_usual_one(backend, tmp_path, monkeypatch):
    usual = tmp_path / "data" / "stamps"
    monkeypatch.setattr(stamp_library, "stamps_dir", lambda: str(usual))
    backend.stamps.refresh()
    assert backend.stamps.folder == str(usual) and not usual.exists()       # made only when wanted
    assert "No stamps in this folder yet" in rows(backend)[0]["note"]
    assert [r["name"] for r in rows(backend) if r["name"]] == list(stamp_art.BUILT_IN)
    opened = []
    monkeypatch.setattr("openrevu.quick.stamps.QDesktopServices.openUrl", lambda url: opened.append(url))
    backend.stamps.openFolder()
    assert usual.is_dir() and opened
    backend.stamps.setFolder(str(tmp_path))
    assert backend.settings.get("stampFolder") == str(tmp_path) == backend.stamps.folder


def test_the_classic_library_folder_lists_no_copies(tmp_path):
    (tmp_path / "assets").mkdir()
    make_png(tmp_path / "assets" / "0f3a.png")
    assert stamp_art.listing(str(tmp_path))
    (tmp_path / "stamps.json").write_text("{}")
    assert not stamp_art.listing(str(tmp_path))


def test_the_command_opens_the_list(backend, tmp_path):
    open_plan(backend, tmp_path)
    asked = []
    backend.uiRequest.connect(asked.append)
    backend.run("tool:stamp")
    assert asked == ["stamps"] and backend.tool == "pan"


# ---------- placing ----------
def test_click_places_at_its_natural_size_and_returns_to_pan(backend, folder, tmp_path):
    open_plan(backend, tmp_path)
    use(backend, folder)
    choose(backend, "Mine")
    backend.pointerMoved(*Hand(backend).at((300, 200)))
    ghost = backend.stamps.ghost
    assert (ghost["w"], ghost["h"]) == (150, 75) and ghost["source"].startswith("image://stamp/")
    Hand(backend).click((300, 200))
    m, = stamps(backend)
    assert box(m) == pytest.approx((225, 162.5, 375, 237.5), abs=1)
    assert backend.tool == "pan" and backend._selection == [(0, m.xref)] and not backend.stamps.ghost
    assert backend.view.page_to_screen(0, (0, 0)) and backend.canUndo
    drawn(backend.view)
    assert_screen_shows(backend.view, backend.document, 0)
    backend.run("undo")
    assert not stamps(backend) and not backend.canUndo


def test_drag_sizes_it_in_proportion(backend, folder, tmp_path):
    open_plan(backend, tmp_path)
    use(backend, folder)
    choose(backend, "Mine")
    hand = Hand(backend)
    backend.press(*hand.at((100, 100)))
    backend.pointerMoved(*hand.at((400, 180)))
    ghost = backend.stamps.ghost
    assert (ghost["w"], ghost["h"]) == pytest.approx((160, 80), abs=1)
    backend.release(*hand.at((400, 180)))
    assert box(stamps(backend)[0]) == pytest.approx((100, 100, 260, 180), abs=1)
    choose(backend, "Mine")                                 # dragged up and to the left
    hand.drag((500, 300), (300, 250))
    assert box(stamps(backend)[1]) == pytest.approx((400, 250, 500, 300), abs=1)


def test_the_ghost_goes_with_the_tool(backend, folder, tmp_path):
    open_plan(backend, tmp_path)
    use(backend, folder)
    for leave in (lambda: backend.setTool("pan"), backend.pointerLeft, lambda: backend.run("closeTab")):
        choose(backend, "Mine")
        backend.pointerMoved(*Hand(backend).at((300, 200)))
        assert backend.stamps.ghost
        leave()
        assert not backend.stamps.ghost
        if not backend.document:
            break
        assert not stamps(backend)


def test_moved_and_resized_keeping_proportions(backend, folder, tmp_path):
    open_plan(backend, tmp_path)
    use(backend, folder)
    choose(backend, "Mine")
    hand = Hand(backend)
    hand.click((300, 200))
    backend.setTool("select")                               # moving is Select's, as for every markup
    hand.drag((300, 200), (320, 210))
    assert box(stamps(backend)[0]) == pytest.approx((245, 172.5, 395, 247.5), abs=1.5)
    hand.drag((395, 247.5), (495, 257.5))                       # the bottom right corner
    assert box(stamps(backend)[0]) == pytest.approx((245, 172.5, 495, 297.5), abs=1.5)
    hand.drag((495, 235), (345, 235))                       # the right side: the height follows
    assert box(stamps(backend)[0]) == pytest.approx((245, 210, 345, 260), abs=1.5)
    drawn(backend.view)
    assert_screen_shows(backend.view, backend.document, 0)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_upright_on_turned_pages_and_after_saving(backend, folder, tmp_path, rotation):
    open_plan(backend, tmp_path, rotation=rotation)
    use(backend, folder)
    choose(backend, "Mine")
    hand = Hand(backend)
    hand.click((200, 200))
    m, = stamps(backend)
    assert (m.rect.width, m.rect.height) == pytest.approx((150, 75), abs=1)
    out = str(tmp_path / "saved.pdf")
    backend.setTool("pan")
    hand.drag((275, 237.5), (335, 250))                     # and resized where it lies
    assert box(stamps(backend)[0]) == pytest.approx((125, 162.5, 335, 267.5), abs=1.5)
    hand.drag((335, 267.5), (275, 237.5))                   # and back, still upright
    backend.saveAs(out)
    again = Document(out)
    saved, = [m for m in again.markups() if m.kind == "Stamp"]
    assert box(saved) == pytest.approx((125, 162.5, 275, 237.5), abs=1)
    shown = page_picture(again, 0, 1)

    def colour(x, y):
        return tuple(int(v) for v in np.round(shown[y, x] / 255))

    assert colour(140, 175) == (0, 0, 1) and colour(260, 175) == (1, 0, 0) and colour(140, 228) == (1, 0, 0)
    assert again.doc[0].rotation == rotation


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_stamp_from_another_program_keeps_its_artwork(backend, tmp_path, rotation):
    d = fitz.open()
    page = d.new_page(width=600, height=600)
    a = page.add_stamp_annot((100, 100, 300, 200), stamp=0)
    form = int(d.xref_get_key(a.xref, "AP/N")[1].split()[0])
    x0, y0, x1, y1 = (float(v) for v in d.xref_get_key(form, "BBox")[1].strip("[]").split())
    d.update_stream(form, f"0 1 0 rg {x0} {y0} {x1 - x0} {y1 - y0} re f".encode())     # its own artwork: all green
    page.set_rotation(rotation)
    d.save(tmp_path / "other.pdf")
    backend.openFile(str(tmp_path / "other.pdf"))
    backend.view.fit_page()

    def green():
        m, = stamps(backend)
        shown = page_picture(backend.document, 0, 1)
        r = m.rect
        assert tuple(shown[int((r.y0 + r.y1) / 2), int((r.x0 + r.x1) / 2)]) == (0, 255, 0)
        return box(m)

    was = green()
    hand = Hand(backend)
    backend.setTool("select")
    middle = ((was[0] + was[2]) / 2, (was[1] + was[3]) / 2)
    hand.drag(middle, (middle[0] + 30, middle[1] + 40))
    moved = green()
    assert moved == pytest.approx((was[0] + 30, was[1] + 40, was[2] + 30, was[3] + 40), abs=1.5)
    hand.drag(moved[2:], (moved[2] + 60, moved[3] + 60))
    assert green()[2] > moved[2] + 30
    drawn(backend.view)
    assert_screen_shows(backend.view, backend.document, 0)
    backend.saveAs(str(tmp_path / "saved.pdf"))
    again = page_picture(Document(str(tmp_path / "saved.pdf")), 0, 1)
    r = stamps(backend)[0].rect
    assert tuple(again[int((r.y0 + r.y1) / 2), int((r.x0 + r.x1) / 2)]) == (0, 255, 0)


def test_opening_the_list_again_puts_the_stamp_down(backend, folder, tmp_path):
    open_plan(backend, tmp_path)
    use(backend, folder)
    choose(backend, "Mine")
    make_png(folder / "Mine.png", (400, 100))
    use(backend, folder)
    assert backend.tool == "pan" and not backend.stamps.ghost


def test_first_page_of_a_pdf_svg_and_text_stamps(backend, folder, tmp_path):
    open_plan(backend, tmp_path, size=(900, 700))
    use(backend, folder)
    hand = Hand(backend)
    for name, at in (("Two pages", (150, 450)), ("drawing", (450, 450)), ("Approved", (650, 450)),
                     ("Received", (650, 600))):
        choose(backend, name)
        hand.click(at)
        backend._selection = []
    made = stamps(backend)
    assert len(made) == 4
    assert [m.comment for m in made][:2] == ["Two pages", "drawing"]
    assert made[2].comment == "APPROVED" and made[3].comment.startswith("RECEIVED")
    assert (made[0].rect.width, made[0].rect.height) == pytest.approx((120, 60), abs=1)
    shown = page_picture(backend.document, 0, 1)
    assert tuple(shown[450, 150]) == (0, 255, 0)            # green: the first page


def test_a_file_that_has_gone_is_a_message(backend, folder, tmp_path):
    open_plan(backend, tmp_path)
    use(backend, folder)
    said = []
    backend.message.connect(said.append)
    choose(backend, "Mine")
    os.remove(folder / "Mine.png")
    Hand(backend).click((300, 200))
    assert said[-1].startswith("Could not place the stamp") and not stamps(backend) and not backend.modified


def test_the_button_list_and_ghost_in_the_window(window, folder):
    b = window.backend
    b.settings.set("stampFolder", str(folder))
    button = window.root.findChild(QObject, "stampButton")
    window.click(window.centre(button))
    panel = window.root.findChild(QObject, "stampPanel")
    pump(lambda: panel.property("opened") and not b.stamps.busy, seconds=60)
    window.settle()
    row = next(window.items(lambda i: i.objectName() == key(b, "Mine"), window.root.contentItem().window()
                            .contentItem()))
    window.click(window.centre(row))
    pump(lambda: not panel.property("visible"))
    assert b.tool == "stamp"
    from PySide6.QtTest import QTest
    QTest.mouseMove(window.root, window.point((300, 200)))
    pump(lambda: b.stamps.ghost)
    ghost = next(window.items(lambda i: i.objectName() == "stampGhost"))
    assert ghost.property("width") == pytest.approx(150)
    window.key(Qt.Key_Escape)
    assert b.tool == "pan" and not b.stamps.ghost
    window.key(Qt.Key_S, Qt.ShiftModifier)                  # the key opens the list
    pump(lambda: panel.property("opened"))
    window.key(Qt.Key_Escape)
    pump(lambda: not panel.property("visible"))
    assert not b.document.markups()


# --- a small stamp on a whole sheet of paper, as Bluebeam keeps them ---
def sheet(path, where=(72, 72, 360, 144), paper=False, rotation=0):
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    if paper:
        page.draw_rect(page.rect, color=(1, 1, 1), fill=(1, 1, 1))
    if where:
        annot = page.add_rect_annot(where)               # Bluebeam's artwork is markups, not page content
        annot.set_border(width=0)
        annot.set_colors(stroke=(1, 0, 0), fill=(1, 0, 0))
        annot.update()
    page.set_rotation(rotation)
    doc.save(str(path))
    return str(path)


@pytest.mark.parametrize("paper", (False, True))
@pytest.mark.parametrize("rotation", (0, 90))
def test_a_pdf_stamp_is_cut_down_to_what_is_drawn(tmp_path, paper, rotation):
    made = stamp_art.load_art(sheet(tmp_path / "small.pdf", paper=paper, rotation=rotation))
    width, height = (288, 72) if rotation == 0 else (72, 288)
    assert (made[0].rect.width, made[0].rect.height) == pytest.approx((width, height), abs=3)
    pix = made[0].get_pixmap()
    assert pix.pixel(pix.width // 2, pix.height // 2) == RED


def test_an_empty_page_and_a_full_one_are_left_as_they_are(tmp_path):
    for where in (None, (0, 0, 612, 792)):
        assert stamp_art.load_art(sheet(tmp_path / "whole.pdf", where))[0].rect == fitz.Rect(0, 0, 612, 792)


def test_the_cut_down_stamp_is_what_gets_placed(backend, tmp_path):
    root = tmp_path / "stamps"
    root.mkdir()
    sheet(root / "Small.pdf", (72, 72, 172, 122))
    open_plan(backend, tmp_path)
    use(backend, root)
    choose(backend, "Small")
    Hand(backend).click((300, 250))
    placed, = stamps(backend)
    assert (placed.rect.width, placed.rect.height) == pytest.approx((100, 50), abs=2)
    assert tuple(page_picture(backend.document, 0, 1)[250, 300]) == RED
