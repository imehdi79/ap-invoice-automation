"""Extraction with Claude: the document goes in as a PDF or an image, the answer comes back as a tool call.

Forcing a single tool (`record_invoice`) makes the model answer in our schema instead of prose,
and pydantic validates the answer before anything leaves this service. The model reads the file
itself, so scans, photos of receipts and layouts the rules have never seen work too. The schema,
the prompt and the conversion to the contract live in printed.py, shared with the OpenAI extractor.
"""

from __future__ import annotations

import base64
from typing import Any, Protocol

import anthropic

from .base import Extraction, MediaType
from .errors import ExtractionError, TransientError
from .printed import SCHEMA, SYSTEM, USER_TEXT, to_extraction

TOOL_NAME = "record_invoice"

TOOL: dict[str, Any] = {
    "name": TOOL_NAME,
    "description": "Record the data of one supplier invoice or till receipt exactly as printed on it.",
    "input_schema": SCHEMA,
}

__all__ = ["SYSTEM", "TOOL", "TOOL_NAME", "ClaudeExtractor", "file_block"]


def file_block(data: bytes, media_type: MediaType) -> dict[str, Any]:
    """A PDF is a `document` block, a photo an `image` block; both carry the bytes as base64."""
    source = {
        "type": "base64",
        "media_type": media_type,
        "data": base64.standard_b64encode(data).decode("ascii"),
    }
    return {"type": "document" if media_type == "application/pdf" else "image", "source": source}


class MessagesClient(Protocol):
    def create(self, **kwargs: Any) -> Any: ...


class ClaudeExtractor:
    name = "claude"

    def __init__(self, model: str, messages: MessagesClient | None = None, max_tokens: int = 4096):
        self.model = model
        self.max_tokens = max_tokens
        self._messages = messages or anthropic.Anthropic(max_retries=2).messages

    def extract(self, data: bytes, media_type: MediaType = "application/pdf") -> Extraction:
        try:
            response = self._messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=SYSTEM,
                tools=[TOOL],
                tool_choice={"type": "tool", "name": TOOL_NAME},
                messages=[
                    {
                        "role": "user",
                        "content": [file_block(data, media_type), {"type": "text", "text": USER_TEXT}],
                    }
                ],
            )
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as err:
            raise TransientError(f"Claude is unavailable right now: {err.__class__.__name__}") from err
        except anthropic.BadRequestError as err:
            raise ExtractionError(f"Claude could not process this file: {err.message}") from err

        call = next((b for b in response.content if getattr(b, "type", None) == "tool_use"), None)
        if call is None:
            raise ExtractionError("Claude did not record the invoice.")
        usage = getattr(response, "usage", None)
        return to_extraction(
            call.input,
            "Claude",
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )
