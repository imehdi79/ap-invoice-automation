"""HTTP service: POST a PDF or a photo to /extract, get the contract's JSON back. POST up to ten
photos to /receipts, get the purchases they show.

Status codes tell the caller whether to retry: 413/415/422 mean this file will never extract,
503 means try again later. The API's job queue relies on exactly that split.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from datetime import date
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile

from .base import Extractor, sniff
from .checks import normalize, run_checks
from .claude import ClaudeExtractor
from .errors import ExtractionError, TransientError
from .openai_extractor import OpenAIExtractor
from .pricing import PRICES, cost_usd
from .receipts import (
    MAX_IMAGES,
    PROMPT_VERSION,
    BadCategories,
    ReceiptBatchResult,
    ReceiptReader,
    TooManyCategories,
    parse_categories,
)
from .rules import RulesExtractor
from .schema import ExtractionResult, Usage

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_OPENAI_MODEL = "gpt-6-luna"
MAX_BYTES = int(float(os.environ.get("MAX_UPLOAD_MB", "10")) * 1024 * 1024)
PHOTO_TYPES = ("image/png", "image/jpeg", "image/webp")


Provider = Literal["claude", "openai"]
PROVIDERS: tuple[Provider, ...] = ("claude", "openai")
API_KEY = {"claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
MODEL_ENV = {"claude": "ANTHROPIC_MODEL", "openai": "OPENAI_MODEL"}
DEFAULT_MODELS = {"claude": DEFAULT_MODEL, "openai": DEFAULT_OPENAI_MODEL}
MODEL_PREFIX = {"claude": "claude-", "openai": "gpt-"}


def configured_mode() -> str:
    """EXTRACTOR_MODE: rules, claude, openai, or auto (Claude, else OpenAI, by which API key is set)."""
    mode = os.environ.get("EXTRACTOR_MODE", "auto")
    if mode == "auto":
        if os.environ.get("ANTHROPIC_API_KEY"):
            return "claude"
        if os.environ.get("OPENAI_API_KEY"):
            return "openai"
        return "rules"
    if mode not in ("rules", *PROVIDERS):
        raise RuntimeError(f"EXTRACTOR_MODE must be auto, rules, claude or openai, not {mode!r}")
    return mode


def configured_model(provider: Provider) -> str:
    return os.environ.get(MODEL_ENV[provider], DEFAULT_MODELS[provider])


@lru_cache
def model_extractor(provider: Provider, model: str) -> ClaudeExtractor | OpenAIExtractor:
    """One extractor per provider and model, built on first use and kept (it holds an HTTP client)."""
    if provider == "claude":
        return ClaudeExtractor(model=model)
    return OpenAIExtractor(model=model)


@lru_cache
def get_extractor() -> Extractor:
    """The extractor /extract and /health use, chosen by EXTRACTOR_MODE (see configured_mode)."""
    mode = configured_mode()
    if mode == "rules":
        return RulesExtractor()
    return model_extractor(mode, configured_model(mode))


ReaderFactory = Callable[[Provider, str], ReceiptReader]


def get_reader_factory() -> ReaderFactory:
    """How /receipts builds a reader for a provider and model; tests replace it with fakes."""
    return model_extractor


def choose_reader(provider: str | None, model: str | None) -> tuple[Provider, str]:
    """The provider and model a /receipts request asks for, or the configured ones.
    400 for a provider or model this service does not know, 503 when no key is set for it."""
    if provider is not None and provider not in PROVIDERS:
        raise HTTPException(400, "provider must be claude or openai.")
    chosen = provider or configured_mode()
    if chosen == "rules":
        raise HTTPException(503, "No model is configured to read receipts.")
    if model is not None and (model not in PRICES or not model.startswith(MODEL_PREFIX[chosen])):
        known = ", ".join(m for m in PRICES if m.startswith(MODEL_PREFIX[chosen]))
        raise HTTPException(400, f"model must be one of {known} for {chosen}.")
    if not os.environ.get(API_KEY[chosen]):
        raise HTTPException(503, f"{chosen} is not configured: {API_KEY[chosen]} is not set.")
    return chosen, model or configured_model(chosen)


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


@app.post("/receipts", response_model=ReceiptBatchResult)
def receipts(
    files: Annotated[list[UploadFile], File(description="1 to 10 photos of purchases, in order: PNG, JPEG or WebP")],
    build: Annotated[ReaderFactory, Depends(get_reader_factory)],
    categories: Annotated[
        str | None, Form(description='JSON list of {"id", "label", "kind"?}; the model picks one id per purchase')
    ] = None,
    provider: Annotated[str | None, Form(description="claude or openai; default: the configured one")] = None,
    model: Annotated[
        str | None, Form(description="A model id from the price table; default: the configured one")
    ] = None,
) -> ReceiptBatchResult:
    if len(files) > MAX_IMAGES:
        raise HTTPException(422, f"Send at most {MAX_IMAGES} photos, not {len(files)}.")
    try:
        category_list = parse_categories(categories)
    except TooManyCategories as err:
        raise HTTPException(422, str(err)) from err
    except BadCategories as err:
        raise HTTPException(400, str(err)) from err

    images = []
    for index, upload in enumerate(files):
        data = upload.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, f"Photo {index} is larger than {MAX_BYTES // (1024 * 1024)} MB.")
        media_type = sniff(data)
        if media_type not in PHOTO_TYPES:
            raise HTTPException(415, f"Photo {index} is not a PNG, JPEG or WebP file.")
        images.append((data, media_type))

    chosen, model_id = choose_reader(provider or None, model or None)
    reader = build(chosen, model_id)
    started = time.perf_counter()
    try:
        reading = reader.read_receipts(images, category_list)
    except ExtractionError as err:
        raise HTTPException(422, str(err)) from err
    except TransientError as err:
        raise HTTPException(503, str(err)) from err
    return ReceiptBatchResult(
        purchases=reading.batch.purchases,
        extractor=chosen,
        model=model_id,
        prompt_version=PROMPT_VERSION,
        warnings=reading.batch.warnings,
        usage=Usage(
            input_tokens=reading.input_tokens,
            output_tokens=reading.output_tokens,
            cost_usd=cost_usd(model_id, reading.input_tokens, reading.output_tokens),
            latency_ms=round((time.perf_counter() - started) * 1000),
        ),
    )
