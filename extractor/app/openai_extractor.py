"""Extraction with OpenAI, to show the pipeline does not depend on one provider.

It uses Chat Completions with a strict JSON schema (structured outputs): the same schema, prompt
and conversion as Claude's tool (printed.py), so evals compare the models and nothing else. A photo
goes in as an `image_url` data URL, a PDF as a `file` part with base64 data and a filename.
Receipt batches (receipts.py) send several photos in one message with their own strict schema.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Sequence
from typing import Any

import openai

from .base import Extraction, MediaType
from .errors import ExtractionError, TransientError
from .printed import SCHEMA, SYSTEM, USER_TEXT, to_extraction
from .receipts import SCHEMA as RECEIPTS_SCHEMA
from .receipts import SYSTEM as RECEIPTS_SYSTEM
from .receipts import TOOL_NAME as RECEIPTS_SCHEMA_NAME
from .receipts import Category, ReceiptsReading, photo_content, to_receipt_batch

SCHEMA_NAME = "record_invoice"

RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": SCHEMA},
}

RECEIPTS_RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {"name": RECEIPTS_SCHEMA_NAME, "strict": True, "schema": RECEIPTS_SCHEMA},
}


def file_part(data: bytes, media_type: MediaType) -> dict[str, Any]:
    url = f"data:{media_type};base64,{base64.standard_b64encode(data).decode('ascii')}"
    if media_type == "application/pdf":
        return {"type": "file", "file": {"filename": "document.pdf", "file_data": url}}
    return {"type": "image_url", "image_url": {"url": url}}


class OpenAIExtractor:
    name = "openai"

    def __init__(self, model: str, client: Any = None, max_tokens: int = 4096, receipts_max_tokens: int = 8192):
        self.model = model
        self.max_tokens = max_tokens
        self.receipts_max_tokens = receipts_max_tokens
        self._client = client or openai.OpenAI(max_retries=2)

    def extract(self, data: bytes, media_type: MediaType = "application/pdf") -> Extraction:
        content = [file_part(data, media_type), {"type": "text", "text": USER_TEXT}]
        answer, usage = self._complete(RESPONSE_FORMAT, SYSTEM, content, self.max_tokens, "invoice")
        return to_extraction(
            answer,
            "OpenAI",
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
        )

    def read_receipts(
        self, images: list[tuple[bytes, MediaType]], categories: Sequence[Category] = ()
    ) -> ReceiptsReading:
        content = photo_content(images, categories, file_part)
        answer, usage = self._complete(
            RECEIPTS_RESPONSE_FORMAT, RECEIPTS_SYSTEM, content, self.receipts_max_tokens, "receipts"
        )
        return ReceiptsReading(
            batch=to_receipt_batch(answer, len(images), [c.id for c in categories], "OpenAI"),
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
        )

    def _complete(
        self,
        response_format: dict[str, Any],
        system: str,
        content: list[dict[str, Any]],
        max_tokens: int,
        what: str,
    ) -> tuple[Any, Any]:
        """One request with a strict JSON schema; returns the parsed answer and the usage."""
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                max_completion_tokens=max_tokens,
                response_format=response_format,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": content}],
            )
        except (openai.RateLimitError, openai.InternalServerError, openai.APIConnectionError) as err:
            raise TransientError(f"OpenAI is unavailable right now: {err.__class__.__name__}") from err
        except (openai.BadRequestError, openai.UnprocessableEntityError) as err:
            raise ExtractionError(f"OpenAI could not process this file: {err.message}") from err

        choice = response.choices[0]
        message = choice.message
        if getattr(message, "refusal", None):
            raise ExtractionError(f"OpenAI refused to record the {what}: {message.refusal}")
        if choice.finish_reason == "length":
            raise ExtractionError("OpenAI's answer was cut off before it was complete.")
        try:
            answer = json.loads(message.content or "")
        except json.JSONDecodeError as err:
            raise ExtractionError("OpenAI's answer is not valid JSON.") from err
        return answer, getattr(response, "usage", None)
