"""Extraction with OpenAI, to show the pipeline does not depend on one provider.

It uses Chat Completions with a strict JSON schema (structured outputs): the same schema, prompt
and conversion as Claude's tool (printed.py), so evals compare the models and nothing else. A photo
goes in as an `image_url` data URL, a PDF as a `file` part with base64 data and a filename.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import openai

from .base import Extraction, MediaType
from .errors import ExtractionError, TransientError
from .printed import SCHEMA, SYSTEM, USER_TEXT, to_extraction

SCHEMA_NAME = "record_invoice"

RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": SCHEMA},
}


def file_part(data: bytes, media_type: MediaType) -> dict[str, Any]:
    url = f"data:{media_type};base64,{base64.standard_b64encode(data).decode('ascii')}"
    if media_type == "application/pdf":
        return {"type": "file", "file": {"filename": "document.pdf", "file_data": url}}
    return {"type": "image_url", "image_url": {"url": url}}


class OpenAIExtractor:
    name = "openai"

    def __init__(self, model: str, client: Any = None, max_tokens: int = 4096):
        self.model = model
        self.max_tokens = max_tokens
        self._client = client or openai.OpenAI(max_retries=2)

    def extract(self, data: bytes, media_type: MediaType = "application/pdf") -> Extraction:
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                max_completion_tokens=self.max_tokens,
                response_format=RESPONSE_FORMAT,
                messages=[
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": [file_part(data, media_type), {"type": "text", "text": USER_TEXT}]},
                ],
            )
        except (openai.RateLimitError, openai.InternalServerError, openai.APIConnectionError) as err:
            raise TransientError(f"OpenAI is unavailable right now: {err.__class__.__name__}") from err
        except (openai.BadRequestError, openai.UnprocessableEntityError) as err:
            raise ExtractionError(f"OpenAI could not process this file: {err.message}") from err

        choice = response.choices[0]
        message = choice.message
        if getattr(message, "refusal", None):
            raise ExtractionError(f"OpenAI refused to record the invoice: {message.refusal}")
        if choice.finish_reason == "length":
            raise ExtractionError("OpenAI's answer was cut off before it was complete.")
        try:
            answer = json.loads(message.content or "")
        except json.JSONDecodeError as err:
            raise ExtractionError("OpenAI's answer is not valid JSON.") from err
        usage = getattr(response, "usage", None)
        return to_extraction(
            answer,
            "OpenAI",
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
        )
