from collections.abc import Iterable, Iterator
from pathlib import Path

import pymupdf
from PIL import Image

from contract_search.ocr import LoadedDocument, mean_confidence, ocr_page, page_text

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def read_pdf_text(path: Path) -> str:
    """Vytáhne textovou vrstvu z PDF. U naskenovaného PDF vrátí (skoro) prázdný řetězec."""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def load_document(path: Path) -> LoadedDocument:
    """Vrátí text dokumentu bez ohledu na formát."""
    suffix = path.suffix.lower()
    if suffix == ".txt":
        return LoadedDocument(path.read_text(encoding="utf-8"))
    if suffix in IMAGE_EXT:
        with Image.open(path) as img:
            return _ocr_images([img])
    if suffix == ".pdf":
        text = read_pdf_text(path)
        if len("".join(text.split())) >= 50:
            return LoadedDocument(text)
        with pymupdf.open(path) as doc:
            return _ocr_images(_render_pages(doc))

    raise ValueError(f"Nepodporovaný formát: {path}")


def _ocr_images(images: Iterable[Image.Image]) -> LoadedDocument:
    """OCR každého obrázku; text stránek spojí "\\n", jistota je průměr přes všechna slova."""
    pages = [ocr_page(img) for img in images]
    text = "\n".join(page_text(data) for data in pages)
    return LoadedDocument(text, mean_confidence(pages))


def _render_pages(doc: pymupdf.Document) -> Iterator[Image.Image]:
    for page in doc:
        pix = page.get_pixmap(dpi=300)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        yield img
