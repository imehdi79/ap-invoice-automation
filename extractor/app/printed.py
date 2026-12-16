"""What a model is asked to record: the document as printed, before any arithmetic.

Claude (as a tool call) and OpenAI (as structured output) answer the same JSON schema and get the
same system prompt, so the two providers are compared on equal terms. The answer differs from the
contract in two ways: `pricesIncludeVat` says whether line prices are gross (till receipts), and
`uncertainFields` lists what the model could not read. `to_extraction` validates the answer,
converts gross to net in code (gross.py) and turns the uncertain fields into one note, so such an
invoice goes to a person instead of being booked on a guess.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import Field, ValidationError

from .base import Extraction
from .errors import ExtractionError
from .gross import GrossLine, net_lines, net_total
from .schema import Dec, ExtractedInvoice, InvoiceLine, Model

DECIMAL = {"type": "string", "pattern": r"^-?\d+(\.\d+)?$", "description": 'Plain decimal with a dot, e.g. "1234.56".'}
DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$", "description": "YYYY-MM-DD"}


def nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


# Every property is required and nothing else is allowed: Claude's strict tools and OpenAI's strict
# structured outputs both need that. "Not printed" is null, never a missing key.
SCHEMA: dict[str, Any] = {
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
        "pricesIncludeVat",
        "uncertainFields",
    ],
    "properties": {
        "invoiceNumber": {
            "type": "string",
            "description": "The invoice number, or on a receipt the receipt or document number, as printed.",
        },
        "invoiceDate": DATE,
        "dueDate": nullable(DATE),
        "supplierName": {
            "type": "string",
            "description": "The company that issued the document, not the recipient.",
        },
        "supplierVatId": nullable(
            {
                "type": "string",
                "description": 'VAT ID of the issuer (USt-IdNr., Partita IVA as "IT" plus 11 digits).',
            }
        ),
        "supplierIban": nullable({"type": "string", "description": "The issuer's IBAN for payment."}),
        "poNumber": nullable(
            {
                "type": "string",
                "description": "The recipient's purchase order number, if the document refers to one.",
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
                    "unitPrice": {
                        **DECIMAL,
                        "description": "Price per unit as printed: net, or gross when pricesIncludeVat is true.",
                    },
                    "vatRate": {**DECIMAL, "description": 'VAT percent for this line, e.g. "19", "7" or "22".'},
                    "netAmount": {
                        **DECIMAL,
                        "description": "Line amount as printed: net, or gross when pricesIncludeVat is true.",
                    },
                },
            },
        },
        "netTotal": nullable({**DECIMAL, "description": "Net total as printed; null if the document prints none."}),
        "vatTotal": {**DECIMAL, "description": "Sum of all VAT amounts on the document."},
        "grossTotal": DECIMAL,
        "pricesIncludeVat": {
            "type": "boolean",
            "description": "True when the line prices printed on the document include VAT (typical for till receipts).",
        },
        "uncertainFields": {
            "type": "array",
            "items": {"type": "string"},
            "description": 'Fields you could not read with certainty, e.g. "grossTotal" or "lines[2].quantity".',
        },
    },
}

SYSTEM = """You read supplier invoices and till receipts (Kassenbon, scontrino, receipt) for the accounts
payable team of a small company. Documents are in German, Italian or English.

Record what the document says, exactly as printed. Do not correct, complete or recalculate anything:
if a total looks wrong, record it as printed, because a person compares it with the order. Use null for
anything the document does not print. Receipts usually print no IBAN, no purchase order number and no
due date.

Numbers: German and Italian documents use a decimal comma and dot thousands separators (1.234,56 is
1234.56); English documents use the reverse (1,234.56). Always answer plain decimals with a dot.

Italian documents: the Partita IVA (P.IVA) is the VAT ID. It is "IT" followed by 11 digits; record it
with the IT prefix even if the document prints only the 11 digits. IVA is VAT. A "Documento commerciale"
or "scontrino" is a receipt.

Prices: if the line prices include VAT (usual on till receipts), set pricesIncludeVat to true and record
unit prices and line amounts as printed, including VAT; record netTotal only if the document prints one.
Otherwise set pricesIncludeVat to false and record the net prices.

If you cannot read a field with certainty (blurred, cut off, handwritten), still record your best reading
and list the field in uncertainFields, using the field names of this schema, e.g. "grossTotal" or
"lines[2].quantity". Leave uncertainFields empty when everything is legible."""

USER_TEXT = "Record this document."


class PrintedLine(Model):
    sku: str | None
    description: str = Field(min_length=1)
    quantity: Dec
    unit_price: Dec
    vat_rate: Dec
    net_amount: Dec = Field(description="Net, or gross when the document's prices include VAT.")


class PrintedInvoice(Model):
    """The model's answer, validated before any conversion. Mirrors SCHEMA field for field."""

    invoice_number: str = Field(min_length=1)
    invoice_date: date
    due_date: date | None
    supplier_name: str = Field(min_length=1)
    supplier_vat_id: str | None
    supplier_iban: str | None
    po_number: str | None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    lines: list[PrintedLine] = Field(min_length=1)
    net_total: Dec | None
    vat_total: Dec
    gross_total: Dec
    # Defaults keep a model that forgets these from failing: no claim of gross prices, no doubts.
    prices_include_vat: bool = False
    uncertain_fields: list[str] = Field(default_factory=list)


def to_invoice(printed: PrintedInvoice) -> ExtractedInvoice:
    """The contract's invoice: net prices, computed in code when the document prints gross ones."""
    if printed.prices_include_vat:
        nets = net_lines([GrossLine(line.unit_price, line.net_amount, line.vat_rate) for line in printed.lines])
        prices = [(n.unit_price, n.amount) for n in nets]
    elif printed.net_total is None:
        raise ExtractionError("The document prints net prices but no net total.")
    else:
        prices = [(line.unit_price, line.net_amount) for line in printed.lines]
    lines = [
        InvoiceLine(
            sku=line.sku,
            description=line.description,
            quantity=line.quantity,
            unit_price=unit_price,
            vat_rate=line.vat_rate,
            net_amount=amount,
        )
        for line, (unit_price, amount) in zip(printed.lines, prices, strict=True)
    ]
    return ExtractedInvoice(
        invoice_number=printed.invoice_number,
        invoice_date=printed.invoice_date,
        due_date=printed.due_date,
        supplier_name=printed.supplier_name,
        supplier_vat_id=printed.supplier_vat_id,
        supplier_iban=printed.supplier_iban,
        po_number=printed.po_number,
        currency=printed.currency,
        lines=lines,
        net_total=net_total(printed.gross_total, printed.vat_total, printed.net_total),
        vat_total=printed.vat_total,
        gross_total=printed.gross_total,
    )


def uncertain_note(fields: list[str]) -> str | None:
    if not fields:
        return None
    return (
        f"The model could not read these fields with certainty: {', '.join(fields)}. Check them against the document."
    )


def to_extraction(
    answer: Any, provider: str, input_tokens: int | None = None, output_tokens: int | None = None
) -> Extraction:
    """Validate a model's answer and convert it; anything outside the schema is an ExtractionError."""
    try:
        printed = PrintedInvoice.model_validate(answer)
    except ValidationError as err:
        fields = ", ".join(".".join(str(p) for p in e["loc"]) or "(answer)" for e in err.errors()[:5])
        raise ExtractionError(f"{provider}'s answer does not fit the contract ({fields}).") from err
    note = uncertain_note(printed.uncertain_fields)
    return Extraction(
        invoice=to_invoice(printed),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        notes=(note,) if note else (),
    )
