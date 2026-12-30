"""What is drawn on a page changes, or another page takes its place: the screen must follow, and after undo too."""
import numpy as np

from openrevu import flattening, page_clip

from test_pages import assert_screen_shows, drawn, screen, two  # noqa: F401  (a fixture)


def renewed(b):
    b._renew_pages()
    b._after_edit(None)
    drawn(b.view)


def coloured(b, pno=0):
    p = screen(b.view, pno)
    return int((np.ptp(p, axis=2) > 10).sum())


def test_grayscale_and_its_undo_are_seen(two):              # noqa: F811
    b = two
    drawn(b.view)
    assert coloured(b)
    b.document.grayscale()
    renewed(b)
    assert not coloured(b)
    b.run("undo")
    drawn(b.view)
    assert coloured(b)
    assert_screen_shows(b.view, b.document, 0)
    b.run("redo")
    drawn(b.view)
    assert not coloured(b)


def test_a_flattened_markup_stays_on_screen(two):           # noqa: F811
    b = two
    b.document.add_rect(0, (50, 50, 200, 120), fill=(1, 0, 0))
    b._after_edit(None)
    drawn(b.view)
    flattening.flatten(b.document, [0])
    renewed(b)
    assert not b.document.markups()
    assert_screen_shows(b.view, b.document, 0)
    b.run("undo")
    drawn(b.view)
    assert len(b.document.markups()) == 1
    assert_screen_shows(b.view, b.document, 0)


def test_pages_of_one_size_change_places(two):              # noqa: F811
    b = two
    b.document.add_rect(1, (50, 50, 300, 220), fill=(1, 0, 0))
    b._after_edit(None)
    drawn(b.view)
    page_clip.move(b.document, [1], 0)
    renewed(b)
    for pno in range(b.document.page_count):
        b.view.go_to(pno)
        assert_screen_shows(b.view, b.document, pno)
    page_clip.paste(b.document, 1, page_clip.copy(b.document, [0]))
    renewed(b)
    assert len(b.view.pages) == 4
    for pno in range(4):
        b.view.go_to(pno)
        assert_screen_shows(b.view, b.document, pno)


def test_saving_does_not_send_the_file_again(two, tmp_path):   # noqa: F811
    b = two
    drawn(b.view)
    b.saveAs(str(tmp_path / "again.pdf"))
    b.run("rotateRight")
    drawn(b.view)
    assert not b.view.reshaped(b._current.id)
    assert_screen_shows(b.view, b.document, 0)
