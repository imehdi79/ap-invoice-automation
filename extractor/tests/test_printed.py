from decimal import Decimal

import pytest

from app.errors import ExtractionError
from app.printed import SCHEMA, SYSTEM, PrintedInvoice, PrintedLine, to_extraction

from .answers import receipt


def test_schema_and_printed_model_name_the_same_fields() -> None:
    invoice_fields = {f.alias for f in PrintedInvoice.model_fields.values()}
    line_fields = {f.alias for f in PrintedLine.model_fields.values()}
    assert set(SCHEMA["required"]) == invoice_fields == set(SCHEMA["properties"])
    line_schema = SCHEMA["properties"]["lines"]["items"]
    assert set(line_schema["required"]) == line_fields == set(line_schema["properties"])


def test_schema_is_strict_for_both_providers() -> None:
    def walk(node: object) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(SCHEMA)


def test_prompt_covers_receipts_italian_and_number_formats() -> None:
    for words in (
        "receipt",
        "Kassenbon",
        "scontrino",
        "Italian",
        "Partita IVA",
        '"IT" followed by 11 digits',
        "1.234,56",
        "1,234.56",
        "null",
    ):
        assert words in SYSTEM


def test_gross_receipt_becomes_net_lines_and_a_net_total() -> None:
    invoice = to_extraction(receipt(), "Claude").invoice
    assert [(line.unit_price, line.net_amount) for line in invoice.lines] == [
        (Decimal("1.8598"), Decimal("3.72")),
        (Decimal("2.3271"), Decimal("2.33")),
        (Decimal("10"), Decimal("10.00")),
        (Decimal("0.8319"), Decimal("2.50")),
    ]
    assert (invoice.net_total, invoice.vat_total, invoice.gross_total) == (
        Decimal("18.55"),
        Decimal("2.79"),
        Decimal("21.34"),
    )


def test_uncertain_fields_become_one_note() -> None:
    extraction = to_extraction(receipt(uncertainFields=["grossTotal", "lines[2].quantity"]), "Claude")
    assert extraction.notes == (
        "The model could not read these fields with certainty: grossTotal, lines[2].quantity. "
        "Check them against the document.",
    )
    assert to_extraction(receipt(), "Claude").notes == ()


def test_net_prices_without_a_net_total_are_an_extraction_error() -> None:
    with pytest.raises(ExtractionError, match="no net total"):
        to_extraction(receipt(pricesIncludeVat=False), "Claude")
