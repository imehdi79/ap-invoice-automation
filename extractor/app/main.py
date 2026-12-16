"""HTTP service: POST a PDF or a photo to /extract, get the contract's JSON back.

Status codes tell the caller whether to retry: 413/415/422 mean this file will never extract,
503 means try again later. The API's job queue relies on exactly that split.
"""

from __future__ import annotations

import os
import time
from datetime import date
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile

from .base import Extractor, sniff
from .checks import normalize, run_checks
from .claude import ClaudeExtractor
from .errors import ExtractionError, TransientError
from .openai_extractor import OpenAIExtractor
from .pricing import cost_usd
from .rules import RulesExtractor
from .schema import ExtractionResult, Usage

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_OPENAI_MODEL = "gpt-6-luna"
MAX_BYTES = int(float(os.environ.get("MAX_UPLOAD_MB", "10")) * 1024 * 1024)


@lru_cache
def get_extractor() -> Extractor:
    """EXTRACTOR_MODE: rules, claude, openai, or auto (Claude, else OpenAI, by which API key is set)."""
    mode = os.environ.get("EXTRACTOR_MODE", "auto")
    if mode == "auto":
        if os.environ.get("ANTHROPIC_API_KEY"):
            mode = "claude"
        elif os.environ.get("OPENAI_API_KEY"):
            mode = "openai"
        else:
            mode = "rules"
    if mode == "claude":
        return ClaudeExtractor(model=os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL))
    if mode == "openai":
        return OpenAIExtractor(model=os.environ.get("OPENAI_MODEL", DEFAULT_OPENAI_MODEL))
    if mode == "rules":
        return RulesExtractor()
    raise RuntimeError(f"EXTRACTOR_MODE must be auto, rules, claude or openai, not {mode!r}")


app = FastAPI(title="Invoice extractor", version="0.1.0")


@app.get("/health")
def health(extractor: Annotated[Extractor, Depends(get_extractor)]) -> dict[str, str | None]:
    return {"status": "ok", "extractor": extractor.name, "model": extractor.model}


@app.post("/extract", response_model=ExtractionResult)
def extract(
    file: Annotated[UploadFile, File(description="The invoice or receipt as a PDF, PNG, JPEG or WebP")],
    extractor: Annotated[Extractor, Depends(get_extractor)],
) -> ExtractionResult:
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    media_type = sniff(data)
    if media_type is None:
        raise HTTPException(415, "Upload a PDF, PNG, JPEG or WebP file.")
    started = time.perf_counter()
    try:
        extraction = extractor.extract(data, media_type)
        invoice = normalize(extraction.invoice)
    except ExtractionError as err:
        raise HTTPException(422, str(err)) from err
    except TransientError as err:
        raise HTTPException(503, str(err)) from err
    return ExtractionResult(
        invoice=invoice,
        extractor=extractor.name,
        model=extractor.model,
        warnings=[*extraction.notes, *run_checks(invoice, today=date.today())],
        usage=Usage(
            input_tokens=extraction.input_tokens,
            output_tokens=extraction.output_tokens,
            cost_usd=cost_usd(extractor.model, extraction.input_tokens, extraction.output_tokens),
            latency_ms=round((time.perf_counter() - started) * 1000),
        ),
    )
