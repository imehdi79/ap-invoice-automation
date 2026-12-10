"""HTTP service: POST a PDF to /extract, get the contract's JSON back.

Status codes tell the caller whether to retry: 413/415/422 mean this file will never extract,
503 means try again later. The API's job queue relies on exactly that split.
"""

from __future__ import annotations

import os
from datetime import date
from functools import lru_cache
from typing import Annotated, Protocol

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile

from .checks import normalize, run_checks
from .claude import ClaudeExtractor
from .errors import ExtractionError, TransientError
from .rules import RulesExtractor
from .schema import ExtractedInvoice, ExtractionResult


class Extractor(Protocol):
    name: str
    model: str | None

    def extract(self, pdf: bytes) -> ExtractedInvoice: ...


DEFAULT_MODEL = "claude-haiku-5-5"
MAX_BYTES = int(float(os.environ.get("MAX_UPLOAD_MB", "10")) * 1024 * 1024)


@lru_cache
def get_extractor() -> Extractor:
    """EXTRACTOR_MODE: rules, claude, or auto (claude when ANTHROPIC_API_KEY is set)."""
    mode = os.environ.get("EXTRACTOR_MODE", "auto")
    if mode == "auto":
        mode = "claude" if os.environ.get("ANTHROPIC_API_KEY") else "rules"
    if mode == "claude":
        return ClaudeExtractor(model=os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL))
    if mode == "rules":
        return RulesExtractor()
    raise RuntimeError(f"EXTRACTOR_MODE must be auto, rules or claude, not {mode!r}")


app = FastAPI(title="Invoice extractor", version="0.1.0")


@app.get("/health")
def health(extractor: Annotated[Extractor, Depends(get_extractor)]) -> dict[str, str | None]:
    return {"status": "ok", "extractor": extractor.name, "model": extractor.model}


@app.post("/extract", response_model=ExtractionResult)
def extract(
    file: Annotated[UploadFile, File(description="The invoice as a PDF")],
    extractor: Annotated[Extractor, Depends(get_extractor)],
) -> ExtractionResult:
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(415, "Upload a PDF.")
    try:
        invoice = normalize(extractor.extract(data))
    except ExtractionError as err:
        raise HTTPException(422, str(err)) from err
    except TransientError as err:
        raise HTTPException(503, str(err)) from err
    return ExtractionResult(
        invoice=invoice,
        extractor=extractor.name,
        model=extractor.model,
        warnings=run_checks(invoice, today=date.today()),
    )
