"""Extraction with Claude: the document goes in as a PDF or an image, the answer comes back as a tool call.

Forcing a single tool (`record_invoice`) makes the model answer in our schema instead of prose,
and pydantic validates the answer before anything leaves this service. The model reads the file
itself, so scans, photos of receipts and layouts the rules have never seen work too. The schema,
the prompt and the conversion to the contract live in printed.py, shared with the OpenAI extractor.
Receipt batches (receipts.py) take the same path with several photos in one message and their own
tool, `record_receipts`.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from typing import Any, Protocol

import anthropic

from .base import Extraction, MediaType
from .errors import ExtractionError, TransientError
from .printed import SCHEMA, SYSTEM, USER_TEXT, to_extraction
from .receipts import SCHEMA as RECEIPTS_SCHEMA
from .receipts import SYSTEM as RECEIPTS_SYSTEM
from .receipts import TOOL_NAME as RECEIPTS_TOOL_NAME
from .receipts import Category, ReceiptsReading, photo_content, to_receipt_batch

TOOL_NAME = "record_invoice"

TOOL: dict[str, Any] = {
    "name": TOOL_NAME,
    "description": "Record the data of one supplier invoice or till receipt exactly as printed on it.",
    "input_schema": SCHEMA,
}

RECEIPTS_TOOL: dict[str, Any] = {
    "name": RECEIPTS_TOOL_NAME,
    "description": "Record the purchases shown in the photos, each exactly as printed.",
    "input_schema": RECEIPTS_SCHEMA,
}

__all__ = ["RECEIPTS_TOOL", "SYSTEM", "TOOL", "TOOL_NAME", "ClaudeExtractor", "file_block"]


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

    def __init__(
        self,
        model: str,
        messages: MessagesClient | None = None,
        max_tokens: int = 4096,
        receipts_max_tokens: int = 8192,
    ):
        self.model = model
        self.max_tokens = max_tokens
        self.receipts_max_tokens = receipts_max_tokens
        self._messages = messages or anthropic.Anthropic(max_retries=2).messages

    def extract(self, data: bytes, media_type: MediaType = "application/pdf") -> Extraction:
        content = [file_block(data, media_type), {"type": "text", "text": USER_TEXT}]
        answer, usage = self._record(TOOL, SYSTEM, content, self.max_tokens, "invoice")
        return to_extraction(
            answer,
            "Claude",
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )

    def read_receipts(
        self, images: list[tuple[bytes, MediaType]], categories: Sequence[Category] = ()
    ) -> ReceiptsReading:
        content = photo_content(images, categories, file_block)
        answer, usage = self._record(RECEIPTS_TOOL, RECEIPTS_SYSTEM, content, self.receipts_max_tokens, "receipts")
        return ReceiptsReading(
            batch=to_receipt_batch(answer, len(images), [c.id for c in categories], "Claude"),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )

    def _record(
        self, tool: dict[str, Any], system: str, content: list[dict[str, Any]], max_tokens: int, what: str
    ) -> tuple[Any, Any]:
        """One request that forces `tool`; returns the tool's input and the usage."""
        try:
            response = self._messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                tools=[tool],
                tool_choice={"type": "tool", "name": tool["name"]},
                messages=[{"role": "user", "content": content}],
            )
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as err:
            raise TransientError(f"Claude is unavailable right now: {err.__class__.__name__}") from err
        except anthropic.BadRequestError as err:
            raise ExtractionError(f"Claude could not process this file: {err.message}") from err

        if getattr(response, "stop_reason", None) == "max_tokens":
            raise ExtractionError("Claude's answer was cut off before it was complete.")
        call = next((b for b in response.content if getattr(b, "type", None) == "tool_use"), None)
        if call is None:
            raise ExtractionError(f"Claude did not record the {what}.")
        return call.input, getattr(response, "usage", None)
