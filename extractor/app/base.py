"""What every extractor shares: the file types it reads, and what one extraction returns.

The HTTP layer (main.py) sniffs the file type from its first bytes, times the call and turns
`Extraction` into the wire contract (`ExtractionResult`), so extractors only read documents.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from .schema import ExtractedInvoice

MediaType = Literal["application/pdf", "image/png", "image/jpeg", "image/webp"]

MEDIA_TYPES: tuple[MediaType, ...] = ("application/pdf", "image/png", "image/jpeg", "image/webp")


def sniff(data: bytes) -> MediaType | None:
    """The file type from its magic bytes; the name and the declared type are not trusted."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass(frozen=True)
class Extraction:
    """One extractor answer. Token counts are None for extractors that call no model."""

    invoice: ExtractedInvoice
    input_tokens: int | None = None
    output_tokens: int | None = None
    notes: tuple[str, ...] = ()
    """Warnings the extractor itself raises, e.g. fields the model could not read with certainty."""


class Extractor(Protocol):
    name: str
    model: str | None

    def extract(self, data: bytes, media_type: MediaType) -> Extraction: ...
