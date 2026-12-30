"""The print helper process: renders the bands of a print job from a copy of the document, one at a time, each
when the last one has been painted."""
from __future__ import annotations

import pymupdf as fitz


def run(pipe):
    try:
        import PySide6.QtCore  # noqa: F401  (openrevu.printing takes the Qt binding that is loaded)

        from openrevu import printing
        from openrevu.core import Document

        data, password, content, bands = pipe.recv()
        document = Document()
        document.doc.close()
        document.doc = fitz.open("pdf", data)
        if password:
            document.doc.authenticate(password)
        document._invalidate_pages()
        for page, zoom, band in bands:
            pix = printing.render(document, page, zoom, fitz.Rect(band), content)
            pipe.send(("band", pix.width, pix.height, pix.stride, pix.x, pix.y, bytes(pix.samples)))
            if pipe.recv() != "next":
                return
        pipe.send(("done",))
    except (EOFError, OSError):
        return                              # the app is gone, or gave up
    except Exception as error:
        try:
            pipe.send(("error", str(error)))
        except OSError:
            pass
