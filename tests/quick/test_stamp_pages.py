"""Apply Stamp to Pages: the picked pages, the nine places, one undo step, and the artwork in the file once."""
import os

import pymupdf as fitz
import pytest
from PySide6.QtCore import QObject, Qt

from openrevu.core import Document
from openrevu.quick import page_ops

from conftest import RIGHT, pump
from test_page_menu import menu_row, messages
from test_page_select import CTRL, click, six               # noqa: F401  (a fixture)
from test_pages import assert_screen_shows
from test_stamp import box, folder, key, make_png, stamps, use     # noqa: F401  (a fixture)


def find(w, name):
    return w.root.findChild(QObject, name)


def inside(w, name):
    """A visible item of the open prompt."""
    return next(w.items(lambda i: i.objectName() == name and i.isVisible(),
                        find(w, "stampSheet").property("contentItem").window().contentItem()))


def press(w, name):
    w.click(w.centre(inside(w, name)))


def test_the_picked_pages_get_the_stamp_where_it_was_asked_for(six, folder):       # noqa: F811
    w, b = six, six.backend
    use(b, folder)
    said = messages(b)
    b.document.rotate_pages([3], 90)
    b.edit_pages(lambda d: None)
    click(w, 1)
    click(w, 3, CTRL)
    click(w, 3, button=RIGHT)
    w.click(w.centre(menu_row(w, "Apply stamp to these pages…")))
    ask = find(w, "stampSheet")
    pump(lambda: ask.property("opened") and not b.stamps.busy)
    w.settle()
    assert inside(w, "applyStamp").property("text") == "Apply to 2 pages"
    assert not inside(w, "applyStamp").property("enabled")              # no stamp yet
    press(w, "pages:" + key(b, "Mine"))
    for index, name in enumerate(("Top left", "Top middle", "Top right", "Middle left", "Center", "Middle right",
                                  "Bottom left", "Bottom middle", "Bottom right")):
        press(w, f"stampAt{index}")
        assert inside(w, "stampPlace").property("text") == name
    press(w, "stampAt1")
    press(w, "applyStamp")
    pump(lambda: not ask.property("visible"))
    assert [len(stamps(b, p)) for p in range(6)] == [0, 1, 0, 1, 0, 0] and said[-1] == "Stamped 2 pages."
    for page in (1, 3):
        x0, y0, x1, _ = box(stamps(b, page)[0])
        width = b.document._page(page).rect.width
        assert y0 == pytest.approx(36, abs=1) and (x0 + x1) / 2 == pytest.approx(width / 2, abs=1)
        b.view.go_to(page)
        assert_screen_shows(b.view, b.document, page)                   # upright on the turned page too
    b.run("undo")
    assert not any(stamps(b, p) for p in range(6))
    assert not b.page_tools.waiting


def test_the_whole_document_and_cancel(six, folder):                    # noqa: F811
    w, b = six, six.backend
    use(b, folder)
    ask = find(w, "stampSheet")
    b.run("stampPages")
    pump(lambda: ask.property("opened"))
    w.key(Qt.Key_Escape)
    pump(lambda: not ask.property("visible"))
    assert not b.page_tools.waiting and not b.document.markups()
    b.run("stampPages")
    pump(lambda: ask.property("opened") and not b.stamps.busy)
    w.settle()
    inside(w, "stampScope").setProperty("currentIndex", 1)
    press(w, "pages:" + key(b, "Mine"))
    press(w, "applyStamp")
    pump(lambda: not ask.property("visible"))
    assert [len(stamps(b, p)) for p in range(6)] == [1] * 6


@pytest.mark.parametrize("size", [(612, 792), (2592, 1728), (60, 40), (3000, 50)])
def test_every_place_is_on_the_page(size):
    page = fitz.Rect(0, 0, *size)
    for column in range(3):
        for row in range(3):
            at = page_ops.stamp_place(page, 200, 100, column, row)
            assert at in page and at.width / at.height == pytest.approx(2)
            middle = (at.x0 + at.x1) / 2 - size[0] / 2, (at.y0 + at.y1) / 2 - size[1] / 2
            assert [(v > .01) - (v < -.01) for v in middle][0] == column - 1 or at.width > size[0] * .74
    with pytest.raises(ValueError):
        page_ops.stamp_place(page, 200, 100, 3, 0)


def test_the_artwork_is_in_the_file_once_and_each_stamp_is_its_own(tmp_path):
    photo = tmp_path / "photo.png"
    noise = fitz.Pixmap(fitz.csRGB, 300, 200, os.urandom(300 * 200 * 3), False)
    noise.save(str(photo))
    sizes = {}
    for pages in (1, 30):
        pdf = fitz.open()
        for _ in range(pages):
            pdf.new_page()
        pdf.save(tmp_path / "plain.pdf")
        doc = Document(str(tmp_path / "plain.pdf"))
        assert page_ops.stamp_pages(doc, range(pages), f"file:{photo}", 2, 2) == pages
        doc.save(str(tmp_path / f"{pages}.pdf"))
        sizes[pages] = os.path.getsize(tmp_path / f"{pages}.pdf")
    assert sizes[30] < sizes[1] + 100_000                               # the picture alone is 180 kB
    saved = Document(str(tmp_path / "30.pdf"))
    saved.delete(saved.markups(page_no=0)[0])
    assert not saved.markups(page_no=0)
    assert len(saved.markups(page_no=29)) == 1
    page_ops.flatten(saved, [5])
    assert not saved.markups(page_no=5) and len(saved.markups(page_no=6)) == 1
    shown = saved.doc[5].get_pixmap(clip=fitz.Rect(400, 620, 570, 750))
    assert shown.color_count() > 100                                    # still drawn


def test_a_stamp_file_that_has_gone_is_said_and_nothing_changes(six, folder):      # noqa: F811
    b = six.backend
    said = messages(b)
    b.page_tools.ask("stamp", [0, 1])
    b.page_tools.stamp(False, f"file:{folder / 'gone.png'}", 0, 0)
    assert said and not b.document.markups() and not b.page_tools.waiting
