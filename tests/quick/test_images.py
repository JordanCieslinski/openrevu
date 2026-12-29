"""Pictures opened as documents."""
import struct

import pymupdf as fitz
import pytest
from PySide6.QtCore import QBuffer, QByteArray
from PySide6.QtGui import QColor, QImage, QImageWriter

from openrevu.core import Document
from openrevu.quick import images

from conftest import Hand, pump

RED, WHITE = (255, 0, 0), (255, 255, 255)


def picture(width=120, height=80, mode=QImage.Format_RGB32, ground="white"):
    """A red patch in the top left corner."""
    image = QImage(width, height, mode)
    image.fill(QColor(ground) if ground else QColor(0, 0, 0, 0))
    for x in range(width // 4):
        for y in range(height // 4):
            image.setPixelColor(x, y, QColor(*RED))
    return image


def write(path, image=None, dpi=None, orientation=None):
    image = image or picture()
    if dpi:
        image.setDotsPerMeterX(round(dpi / .0254))
        image.setDotsPerMeterY(round(dpi / .0254))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    writer = QImageWriter(buffer, path.suffix[1:].encode())
    writer.setQuality(95)
    assert writer.write(image), writer.errorString()
    data = bytes(data)
    if orientation:                                       # an EXIF block, as a phone writes it
        exif = (b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01"
                + struct.pack(">HH", orientation, 0) + b"\0\0\0\0")
        data = data[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + data[2:]
    path.write_bytes(data)
    return str(path)


def two_page_tiff(path):
    """Two uncompressed grey pages, 40 x 30 and 20 x 50."""
    out = bytearray(b"II*\0\0\0\0\0")
    link = 4
    for width, height, grey in ((40, 30, 0), (20, 50, 128)):
        strip = len(out)
        out += bytes([grey]) * (width * height)
        struct.pack_into("<I", out, link, len(out))
        tags = [(256, width), (257, height), (258, 8), (259, 1), (262, 1), (273, strip), (277, 1), (278, height),
                (279, width * height)]
        out += struct.pack("<H", len(tags))
        for tag, value in tags:
            out += struct.pack("<HHII", tag, 4, 1, value)
        link = len(out)
        out += b"\0\0\0\0"
    path.write_bytes(bytes(out))
    return str(path)


def page(path, number=0):
    with fitz.open("pdf", images.to_pdf(path)) as doc:
        pix = doc[number].get_pixmap()
        return doc.page_count, doc[number].rect, pix


@pytest.mark.parametrize("suffix", ["png", "jpg", "jpeg", "bmp", "tif", "webp"])
def test_every_format_becomes_one_page(tmp_path, suffix):
    count, rect, pix = page(write(tmp_path / f"a.{suffix}"))
    assert count == 1 and rect.width / rect.height == pytest.approx(1.5, rel=.01)
    assert pix.pixel(2, 2)[0] > 200 and pix.pixel(2, 2)[1] < 60 and min(pix.pixel(pix.width - 3, 2)) > 240


def test_a_gif_is_read(tmp_path):
    path = tmp_path / "a.gif"                              # 1 x 1, white
    path.write_bytes(b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
                     b"\x00\x02\x02D\x01\x00;")
    assert page(str(path))[0] == 1


def test_all_pages_of_a_tiff(tmp_path):
    path = two_page_tiff(tmp_path / "scan.tif")
    count, first, _ = page(path)
    _, second, pix = page(path, 1)
    assert count == 2 and first.width > first.height and second.height > second.width
    assert abs(pix.pixel(5, 5)[0] - 128) < 8


@pytest.mark.parametrize("orientation, size, corner", [
    (1, (120, 80), (0, 0)), (2, (120, 80), (1, 0)), (3, (120, 80), (1, 1)), (4, (120, 80), (0, 1)),
    (5, (80, 120), (0, 0)), (6, (80, 120), (1, 0)), (7, (80, 120), (1, 1)), (8, (80, 120), (0, 1))])
def test_a_photo_is_turned_as_its_exif_data_says(tmp_path, orientation, size, corner):
    _, rect, pix = page(write(tmp_path / "a.jpg", orientation=orientation))
    assert (round(rect.width), round(rect.height)) == (round(size[0] * .75), round(size[1] * .75))
    for cx in (0, 1):
        for cy in (0, 1):
            colour = pix.pixel((pix.width - 4) * cx + 2, (pix.height - 4) * cy + 2)
            assert (colour[1] < 80) == ((cx, cy) == corner), (orientation, cx, cy, colour)


@pytest.mark.parametrize("dpi, width", [
    (None, 90), (72, 90), (96, 90), (144, 60), (300, 28.8)])
def test_the_page_size_comes_from_a_meaningful_resolution(tmp_path, dpi, width):
    for suffix in ("png", "jpg"):
        assert page(write(tmp_path / f"a.{suffix}", dpi=dpi))[1].width == pytest.approx(width, rel=.01)


def test_a_phone_photo_is_not_a_huge_page_and_a_scan_keeps_its_size(tmp_path):
    photo = write(tmp_path / "phone.jpg", picture(4032, 3024), dpi=72)
    _, rect, _ = page(photo)
    assert (round(rect.width), round(rect.height)) == (792, 594)
    assert images.page_size(10800, 7200, 300) == pytest.approx((2592, 1728))
    assert max(images.page_size(90000, 100, 100)) == 14400
    assert len(images.to_pdf(photo)) < len((tmp_path / "phone.jpg").read_bytes()) + 4000       # the same JPEG


def test_white_behind_transparency(tmp_path):
    _, _, pix = page(write(tmp_path / "a.png", picture(mode=QImage.Format_ARGB32, ground=None)))
    assert pix.pixel(pix.width - 3, pix.height - 3) == WHITE and pix.pixel(2, 2)[1] < 60


def test_an_unreadable_picture_says_so(backend, tmp_path):
    said = []
    backend.message.connect(said.append)
    for name in ("x.heic", "x.png", "x.webp"):
        (tmp_path / name).write_bytes(b"nothing like a picture")
        backend.openFile(str(tmp_path / name))
    assert len(said) == 3 and "x.heic" in said[0] and "HEIC" in said[0] and not backend.hasDocument


def test_a_picture_is_saved_as_a_pdf_and_never_written_over(backend, tmp_path):
    path = write(tmp_path / "site photo.png")
    other = write(tmp_path / "other.jpg")
    original = (tmp_path / "site photo.png").read_bytes(), (tmp_path / "other.jpg").read_bytes()
    ui, said = [], []
    backend.uiRequest.connect(ui.append)
    backend.message.connect(said.append)
    backend.openFile(path)
    assert backend.title == "site photo" and backend.modified and backend.tabRows.rows[0]["modified"]
    assert backend.document.path is None and backend.savePath == str(tmp_path / "site photo.pdf")
    backend.save()                                        # Ctrl+S opens Save As
    assert ui == ["saveAs"]
    for target in (path, other, str(tmp_path / "new.png")):
        backend.saveAs(target)
        backend.saveCopy(target, False)
    assert len(said) == 6 and backend.modified and not (tmp_path / "new.png").exists()
    pdf = tmp_path / "site photo.pdf"
    backend.saveAs(str(pdf))
    assert not backend.modified and backend.title == "site photo" and Document(str(pdf)).page_count == 1
    assert ((tmp_path / "site photo.png").read_bytes(), (tmp_path / "other.jpg").read_bytes()) == original
    backend.openFile(path)                                # the picture itself is no longer what the tab shows
    assert backend.tabRows.count == 2


def test_markups_on_a_picture(backend, tmp_path):
    backend.openFile(write(tmp_path / "a.png", picture(600, 400)))
    backend.view.fit_page()
    pump(lambda: not backend.view.busy)
    backend.setTool("rectangle")
    Hand(backend).drag((100, 100), (200, 180))
    backend.run("undo")
    backend.run("redo")
    backend.saveAs(str(tmp_path / "a.pdf"))
    assert [m.subject for m in Document(str(tmp_path / "a.pdf")).markups()] == ["Rectangle"]


def test_closing_a_picture_tab_saves_or_gives_up(backend, tmp_path):
    path = write(tmp_path / "a.png")
    asked, ui = [], []
    backend.unsavedQuestion.connect(asked.append)
    backend.uiRequest.connect(ui.append)
    backend.openFile(path)
    backend.closeTab(0)
    backend.answerUnsaved("save")
    assert asked == ["a"] and ui == ["saveAs"]
    backend.cancelSaveAs()                                # the file dialog was closed: nothing is pending
    backend.saveAs(str(tmp_path / "later.pdf"))
    assert backend.tabRows.count == 1 and backend.title == "later"
    backend.openFile(write(tmp_path / "b.png"))
    assert not backend.requestClose()                     # the changed picture is asked about
    backend.answerUnsaved("save")
    backend.saveAs(str(tmp_path / "b.pdf"))
    assert ui[-1] == "close" and (tmp_path / "b.pdf").exists()
