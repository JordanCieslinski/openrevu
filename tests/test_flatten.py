"""Flattening while something still refers to a markup, as the GUI selection does."""
import pymupdf as fitz
import pytest

from openrevu.core import Document, Scale


@pytest.mark.parametrize('password', [None, 'secret'])
def test_flatten_with_a_held_markup_keeps_translucency(tmp_path, password):
    path = tmp_path / 'plan.pdf'
    with fitz.open() as pdf:
        pdf.new_page(width=300, height=300)
        if password:
            pdf.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password)
        else:
            pdf.save(path)
    doc = Document(str(path), password)
    scale = Scale.from_ratio(0.25, 1, 'ft')
    doc.set_scale(scale)
    doc.add_rect(0, (50, 50, 250, 250), color=(0, 0, 0), fill=(0, 0, 0), opacity=.5)
    before = doc.render(0).pixel(150, 150)
    held = doc.markups()[0]
    assert held.annot is not None
    steps = len(doc._undo)
    doc.flatten()
    assert not doc.markups()
    assert doc.render(0).pixel(150, 150) == before
    assert doc.scale_for(0) == scale
    assert len(doc._undo) == steps + 1
    doc.undo()
    assert len(doc.markups()) == 1
