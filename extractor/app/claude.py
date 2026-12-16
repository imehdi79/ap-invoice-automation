"""Extraction with Claude: the PDF goes in as a document, the answer comes back as a tool call.

Forcing a single tool (`record_invoice`) makes the model answer in our schema instead of prose,
and pydantic validates the answer before anything leaves this service. The model reads the PDF
itself, so scans and layouts the rules have never seen work too.
"""

from __future__ import annotations

import base64
from typing import Any, Protocol

import anthropic
from pydantic import ValidationError

from .base import Extraction, MediaType
from .errors import ExtractionError, TransientError
from .schema import ExtractedInvoice

TOOL_NAME = "record_invoice"

DECIMAL = {"type": "string", "pattern": r"^-?\d+(\.\d+)?$", "description": 'Plain decimal with a dot, e.g. "1234.56".'}
DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$", "description": "YYYY-MM-DD"}


def nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


TOOL: dict[str, Any] = {
    "name": TOOL_NAME,
    "description": "Record the data of one supplier invoice exactly as printed on it.",
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "invoiceNumber",
            "invoiceDate",
            "dueDate",
            "supplierName",
            "supplierVatId",
            "supplierIban",
            "poNumber",
            "currency",
            "lines",
            "netTotal",
            "vatTotal",
            "grossTotal",
        ],
        "properties": {
            "invoiceNumber": {"type": "string", "description": "The supplier's invoice number, as printed."},
            "invoiceDate": DATE,
            "dueDate": nullable(DATE),
            "supplierName": {
                "type": "string",
                "description": "The company that issued the invoice, not the recipient.",
            },
            "supplierVatId": nullable({"type": "string", "description": "VAT ID (USt-IdNr.) of the issuer."}),
            "supplierIban": nullable({"type": "string", "description": "The issuer's IBAN for payment."}),
            "poNumber": nullable(
                {
                    "type": "string",
                    "description": "The recipient's purchase order number, if the invoice refers to one.",
                }
            ),
            "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
            "lines": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["sku", "description", "quantity", "unitPrice", "vatRate", "netAmount"],
                    "properties": {
                        "sku": nullable({"type": "string", "description": "Article number, if the line has one."}),
                        "description": {"type": "string"},
                        "quantity": DECIMAL,
                        "unitPrice": {**DECIMAL, "description": "Net price per unit, as a plain decimal."},
                        "vatRate": {**DECIMAL, "description": 'VAT percent for this line, e.g. "19" or "7".'},
                        "netAmount": {**DECIMAL, "description": "Net amount of the line, as printed."},
                    },
                },
            },
            "netTotal": DECIMAL,
            "vatTotal": {**DECIMAL, "description": "Sum of all VAT amounts on the invoice."},
            "grossTotal": DECIMAL,
        },
    },
}

SYSTEM = """You read supplier invoices for the accounts payable team of a company in Germany.
Record what the document says, exactly as printed. Do not correct, complete or recalculate anything:
if a total looks wrong, record it as printed, because the reviewers compare it with the order.
Numbers on German invoices use a decimal comma and dot separators (1.234,56 is 1234.56); write all
numbers as plain decimals with a dot. Use null for anything the invoice does not show."""


class MessagesClient(Protocol):
    def create(self, **kwargs: Any) -> Any: ...


class ClaudeExtractor:
    name = "claude"

    def __init__(self, model: str, messages: MessagesClient | None = None, max_tokens: int = 4096):
        self.model = model
        self.max_tokens = max_tokens
        self._messages = messages or anthropic.Anthropic(max_retries=2).messages

    def extract(self, data: bytes, media_type: MediaType = "application/pdf") -> Extraction:
        pdf = data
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
                        "content": [
                            {
                                "type": "document",
                                "source": {
                                    "type": "base64",
                                    "media_type": "application/pdf",
                                    "data": base64.standard_b64encode(pdf).decode("ascii"),
                                },
                            },
                            {"type": "text", "text": "Record this invoice."},
                        ],
                    }
                ],
            )
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as err:
            raise TransientError(f"Claude is unavailable right now: {err.__class__.__name__}") from err
        except anthropic.BadRequestError as err:
            raise ExtractionError(f"Claude could not process this PDF: {err.message}") from err

        call = next((b for b in response.content if getattr(b, "type", None) == "tool_use"), None)
        if call is None:
            raise ExtractionError("Claude did not record the invoice.")
        usage = getattr(response, "usage", None)
        try:
            invoice = ExtractedInvoice.model_validate(call.input)
        except ValidationError as err:
            fields = ", ".join(".".join(str(p) for p in e["loc"]) for e in err.errors()[:5])
            raise ExtractionError(f"Claude's answer does not fit the contract ({fields}).") from err
        return Extraction(
            invoice=invoice,
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )
