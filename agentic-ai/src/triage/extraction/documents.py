"""Load a PDF/image once; every engine gets the same LoadedDocument."""
from __future__ import annotations

import base64
import mimetypes
import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:  # older PyMuPDF
    import fitz  # type: ignore

MIN_TEXT_CHARS = 50


@dataclass
class LoadedDocument:
    path: Path
    name: str
    mime: str
    raw: bytes
    text: str = ""                                            # all pages
    images: list[tuple[str, str]] = field(default_factory=list)  # (mime, base64 PNG), first N pages

    @property
    def has_text_layer(self) -> bool:
        return len(self.text.strip()) >= MIN_TEXT_CHARS


def load_document(file_path, dpi: int = 150, max_image_pages: int | None = None) -> LoadedDocument:
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Document file not found: {path}")
    max_image_pages = max_image_pages or int(os.getenv("EXTRACTION_MAX_PAGES", "3"))
    raw = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    ext = path.suffix.lower().lstrip(".") or "pdf"
    doc = LoadedDocument(path=path, name=path.name, mime=mime, raw=raw)
    pdf = fitz.open(stream=raw, filetype="pdf" if mime == "application/pdf" else ext)
    for i, page in enumerate(pdf):
        doc.text += page.get_text() + "\n"
        if i < max_image_pages:
            png = page.get_pixmap(dpi=dpi).tobytes("png")
            doc.images.append(("image/png", base64.b64encode(png).decode()))
    return doc
