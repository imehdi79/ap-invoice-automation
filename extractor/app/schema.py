"""The extraction contract: what the extractor returns and the API consumes.

Field names are camelCase on the wire. Money, quantities and rates are decimal strings
("1234.56"), never floats, so nothing is lost between Python and TypeScript. The JSON Schema in
contracts/extracted-invoice.schema.json is generated from these models (see scripts/export_schema.py).
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer
from pydantic.alias_generators import to_camel


def _to_decimal(value: object) -> object:
    # A float from a JSON number goes through str() so 4.99 stays 4.99, not 4.9900000000000002.
    if isinstance(value, float):
        return Decimal(str(value))
    return value


Dec = Annotated[
    Decimal,
    BeforeValidator(_to_decimal),
    PlainSerializer(lambda d: format(d, "f"), return_type=str),  # never scientific notation
    Field(json_schema_extra={"pattern": r"^-?\d+(\.\d+)?$"}),
]


class Model(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class InvoiceLine(Model):
    sku: str | None = Field(description="Article number as printed, or null if the line has none.")
    description: str = Field(min_length=1)
    quantity: Dec
    unit_price: Dec = Field(description="Net price per unit.")
    vat_rate: Dec = Field(description="VAT rate in percent: 19 for 19%.")
    net_amount: Dec = Field(description="Net amount of the line as printed.")


class ExtractedInvoice(Model):
    invoice_number: str = Field(min_length=1)
    invoice_date: date
    due_date: date | None
    supplier_name: str = Field(min_length=1)
    supplier_vat_id: str | None
    supplier_iban: str | None
    po_number: str | None = Field(description="The buyer's purchase order number, if the invoice names one.")
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    lines: list[InvoiceLine] = Field(min_length=1)
    net_total: Dec
    vat_total: Dec
    gross_total: Dec


class Usage(Model):
    """What one extraction cost. Tokens and cost are null when no model was called (rules)."""

    input_tokens: int | None = Field(ge=0)
    output_tokens: int | None = Field(ge=0)
    cost_usd: Dec | None = Field(description="Estimated from the price table in pricing.py; null if unknown.")
    latency_ms: int = Field(ge=0, description="Wall-clock time of the extraction, in milliseconds.")


class ExtractionResult(Model):
    invoice: ExtractedInvoice
    extractor: Literal["rules", "claude", "openai"]
    model: str | None
    warnings: list[str]
    usage: Usage
