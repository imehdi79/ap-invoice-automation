from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .errors import ExtractionError


def pdf_text(data: bytes) -> str:
    """The PDF's text layer with each table row kept on one line (pypdf layout mode)."""
    try:
        reader = PdfReader(BytesIO(data))
        pages = [page.extract_text(extraction_mode="layout") for page in reader.pages]
    except (PdfReadError, ValueError) as err:
        raise ExtractionError(f"The PDF could not be read: {err}") from err
    text = "\n".join(pages)
    if not text.strip():
        raise ExtractionError(
            "The PDF has no text layer (a scan?). The Claude extractor reads scans; the rules extractor cannot."
        )
    return text
