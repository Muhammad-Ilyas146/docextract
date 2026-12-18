from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError


class PdfTextError(Exception):
    """Raised when a PDF cannot be read or has no text layer."""


def extract_text(path: str | Path) -> str:
    try:
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
    except PdfReadError as exc:
        raise PdfTextError(f"Could not read PDF: {exc}") from exc

    text = "\n".join(pages).strip()
    if not text:
        raise PdfTextError("PDF has no text layer (probably a scan). OCR is not supported yet.")
    return text
