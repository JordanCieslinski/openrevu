import fitz
import pytest

from openrevu import markup_shapes, pictures
from openrevu.core import Document


def quarters(path):
    """A 200 x 100 picture: red top left, green top right, blue bottom left, black bottom right."""
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 200, 100), False)
    for rect, colour in (((0, 0, 100, 50), (255, 0, 0)), ((100, 0, 200, 50), (0, 255, 0)),
                         ((0, 50, 100, 100), (0, 0, 255)), ((100, 50, 200, 100), (0, 0, 0))):
        pm.set_rect(fitz.IRect(rect), colour)
    pm.save(path)
    with open(path, "rb") as f:
        return f.read()


def make(rotation, crop=False):
    d = Document()
    p = d.doc.new_page(width=600, height=800)
    if crop:
        p.set_cropbox(fitz.Rect(30, 40, 560, 760))
    p.set_rotation(rotation)
    return d


def colours(d, rect):
    """The colour at the middle of each quarter of `rect`, from a fresh copy of the file."""
    copy = fitz.open("pdf", d.doc.tobytes())
    pm = copy[0].get_pixmap(dpi=72)
    r = fitz.Rect(rect)
    return [pm.pixel(int(r.x0 + r.width * fx), int(r.y0 + r.height * fy))
            for fy in (.25, .75) for fx in (.25, .75)]


RED, GREEN, BLUE, BLACK = (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 0, 0)


def near(got, want):
    return all(max(abs(a - b) for a, b in zip(g, w)) < 40 for g, w in zip(got, want))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("cropped_page", [False, True])
def test_upright_crop_restore(tmp_path, rotation, cropped_page):
    d = make(rotation, cropped_page)
    data = quarters(str(tmp_path / "q.png"))
    box = fitz.Rect(100, 120, 300, 220)
    xref = pictures.add(d, 0, data, box)
    m = d.markups()[0]
    assert m.xref == xref and all(abs(a - b) < 1 for a, b in zip(m.rect, box))
    assert near(colours(d, box), [RED, GREEN, BLUE, BLACK])
    pictures.crop(m, left=.5)
    m = d.markups()[0]
    assert abs(m.rect.x0 - 200) < 1 and abs(m.rect.width - 100) < 1 and pictures.is_cropped(m)
    assert near(colours(d, m.rect), [GREEN, GREEN, BLACK, BLACK])
    pictures.crop(m, bottom=.5)
    m = d.markups()[0]
    assert near(colours(d, m.rect), [GREEN] * 4) and len(d._undo) == 3
    m.move(20, 30)
    m = d.markups()[0]
    assert pictures.is_cropped(m) and near(colours(d, m.rect), [GREEN] * 4)
    pictures.restore(m)
    m = d.markups()[0]
    assert near(colours(d, m.rect), [RED, GREEN, BLUE, BLACK]) and not pictures.is_cropped(m)
    assert all(abs(a - b) < 1 for a, b in zip(m.rect, box + (20, 30, 20, 30)))
    with pytest.raises(ValueError):
        pictures.restore(m)


def test_image_tool_is_upright_on_turned_pages(tmp_path):
    d = make(90)
    quarters(str(tmp_path / "q.png"))
    d.add_image_stamp(0, (100, 100, 300, 200), str(tmp_path / "q.png"))
    assert near(colours(d, (100, 100, 300, 200)), [RED, GREEN, BLUE, BLACK])


def test_save_copy_resize_replace_and_locked(tmp_path):
    d = make(0)
    data = quarters(str(tmp_path / "q.png"))
    pictures.add(d, 0, data, fitz.Rect(100, 100, 300, 200))
    pictures.crop(d.markups()[0], left=.5)
    d.save(str(tmp_path / "o.pdf"))
    d = Document(str(tmp_path / "o.pdf"))
    m = d.markups()[0]
    assert pictures.is_cropped(m)
    m.resize((200, 100, 400, 300))
    assert near(colours(d, (200, 100, 400, 300)), [GREEN, GREEN, BLACK, BLACK])
    copy = markup_shapes.paste_markup(d, 0, markup_shapes.copy_markup(d.markups()[0]), (0, 250))
    assert near(colours(d, copy.rect), [GREEN, GREEN, BLACK, BLACK])
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 10, 10), False)
    pm.set_rect(pm.irect, BLUE)
    pictures.replace(d.markups()[0], pm.tobytes("png"))
    m = d.markups()[0]
    assert near(colours(d, m.rect), [BLUE] * 4) and abs(m.rect.width - m.rect.height) < 1
    with pytest.raises(ValueError):
        pictures.replace(m, b"junk")
    markup_shapes.set_locked(m, True)
    m = d.markups()[0]
    steps = len(d._undo)
    for call in (lambda: pictures.crop(m, left=.1), lambda: pictures.restore(m), lambda: pictures.replace(m, data)):
        with pytest.raises(ValueError, match="locked"):
            call()
    assert len(d._undo) == steps
