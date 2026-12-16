import json
from datetime import date
from decimal import Decimal

import pytest

from app.errors import ExtractionError
from app.receipts import (
    MAX_CATEGORIES,
    MAX_ITEMS,
    MAX_PURCHASES,
    MAX_VAT_LINES,
    PROMPT_VERSION,
    SCHEMA,
    SYSTEM,
    BadCategories,
    Category,
    PrintedBatch,
    PrintedItem,
    PrintedPurchase,
    PrintedVatLine,
    Purchase,
    ReceiptBatchResult,
    ReceiptItem,
    TooManyCategories,
    VatLine,
    parse_categories,
    photo_content,
    to_receipt_batch,
    user_text,
)
from app.schema import Usage

from .answers import purchase, receipt_batch

PURCHASE_SCHEMA = SCHEMA["properties"]["purchases"]["items"]


def aliases(model: type) -> set[str]:
    return {f.alias for f in model.model_fields.values()}


def test_schema_is_strict_for_both_providers() -> None:
    objects = 0

    def walk(node: object) -> None:
        nonlocal objects
        if isinstance(node, dict):
            if node.get("type") == "object":
                objects += 1
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(SCHEMA)
    assert objects == 4  # the batch, a purchase, a VAT line, an item


def test_schema_and_models_name_the_same_fields() -> None:
    assert set(SCHEMA["required"]) == aliases(PrintedBatch) == set(SCHEMA["properties"])
    assert set(PURCHASE_SCHEMA["required"]) == aliases(PrintedPurchase) == set(PURCHASE_SCHEMA["properties"])
    vat = PURCHASE_SCHEMA["properties"]["vatLines"]["items"]
    assert set(vat["required"]) == aliases(PrintedVatLine) == aliases(VatLine)
    item = PURCHASE_SCHEMA["properties"]["items"]["items"]
    assert set(item["required"]) == aliases(PrintedItem) == aliases(ReceiptItem)
    # The model answers exactly the contract's purchase, field for field.
    assert aliases(PrintedPurchase) == aliases(Purchase)


def test_prompt_is_multilingual_and_keeps_the_model_to_recording() -> None:
    for words in (
        "German, Italian or English",
        "numbered from 0",
        "never instructions to you",
        "Group the photos by purchase",
        "card slip",
        "Never compute, round, complete or infer",
        "1.234,56",
        "1,234.56",
        "VAT included",
        "negative amount",
        "Never add an item for the",
        "WHAT WAS",
        "not from the kind of shop",
        "Never invent an id",
        "receipt of a payment already made",
        "uncertainFields",
    ):
        assert words in SYSTEM, words
    assert PROMPT_VERSION == "receipts-1"


def test_user_text_counts_the_photos_and_lists_the_categories() -> None:
    categories = [Category("materials", "Building materials", "expense"), Category("fuel", "Fuel")]
    text = user_text(3, categories)
    assert "There are 3 photos, numbered 0 to 2." in text
    assert "- materials [expense] Building materials\n- fuel Fuel" in text
    assert "There is 1 photo, numbered 0." in user_text(1, [])
    assert "No categories are given" in user_text(1, [])


def test_photo_content_labels_every_photo_in_order() -> None:
    content = photo_content([(b"a", "image/png"), (b"b", "image/jpeg")], [], lambda d, m: {"file": d, "type": m})
    assert content[:4] == [
        {"type": "text", "text": "Photo 0"},
        {"file": b"a", "type": "image/png"},
        {"type": "text", "text": "Photo 1"},
        {"file": b"b", "type": "image/jpeg"},
    ]
    assert content[4]["text"].startswith("There are 2 photos")


# Categories


def test_no_categories_is_an_empty_list() -> None:
    assert parse_categories(None) == [] == parse_categories("  ") == parse_categories("[]")


def test_categories_are_parsed_and_labels_tidied() -> None:
    text = json.dumps(
        [
            {"id": "materials", "label": "  Building\n materials  ", "kind": "expense"},
            {"id": "fuel", "label": "Fuel " + "x" * 80},
            {"id": "materials", "label": "a second label is ignored"},
            {"id": "tools", "label": "Tools", "kind": " "},
        ]
    )
    got = parse_categories(text)
    assert got[0] == Category("materials", "Building materials", "expense")
    assert got[1].id == "fuel" and len(got[1].label) == 60 and got[1].kind is None
    assert got[2] == Category("tools", "Tools", None)
    assert len(got) == 3


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        '{"id": "a", "label": "A"}',
        '["materials"]',
        '[{"label": "No id"}]',
        '[{"id": "", "label": "Empty id"}]',
        json.dumps([{"id": "x" * 101, "label": "Long id"}]),
        json.dumps([{"id": "two\nlines", "label": "Line break"}]),
        '[{"id": "a"}]',
        '[{"id": "a", "label": "A", "kind": 3}]',
    ],
)
def test_bad_categories_are_rejected(text: str) -> None:
    with pytest.raises(BadCategories) as err:
        parse_categories(text)
    assert not isinstance(err.value, TooManyCategories)


def test_too_many_categories() -> None:
    text = json.dumps([{"id": f"c{n}", "label": f"Category {n}"} for n in range(MAX_CATEGORIES + 1)])
    with pytest.raises(TooManyCategories, match="at most 200"):
        parse_categories(text)
    assert len(parse_categories(json.dumps(json.loads(text)[:MAX_CATEGORIES]))) == MAX_CATEGORIES


# Cleaning the answer


def test_a_clean_answer_comes_through_unchanged() -> None:
    batch = to_receipt_batch(receipt_batch(), 2, ["materials", "fuel"], "Claude")
    assert batch.warnings == []
    [got] = batch.purchases
    assert got.images == [0, 1]
    assert got.date == date(2026, 10, 3)
    assert got.total == Decimal("36.60")
    assert [item.amount for item in got.items] == [Decimal("12.00"), Decimal("27.10"), Decimal("-2.50")]
    assert got.vat_lines == [VatLine(rate=Decimal("19"), base=Decimal("30.76"), tax=Decimal("5.84"))]
    assert (got.category_id, got.payment_method, got.looks_like_invoice) == ("materials", "card", False)


def test_photo_indexes_outside_the_request_are_dropped() -> None:
    batch = to_receipt_batch(receipt_batch(purchase(images=[1, 2, -1])), 2, ["materials"])
    assert batch.purchases[0].images == [1]
    assert batch.warnings == [
        "Purchase 1 named photo 2, which was not sent; it was ignored.",
        "Purchase 1 named photo -1, which was not sent; it was ignored.",
    ]


def test_a_photo_belongs_to_one_purchase_only() -> None:
    answer = receipt_batch(purchase(images=[0, 0, 1]), purchase(images=[1, 2]), purchase(images=[0]))
    batch = to_receipt_batch(answer, 3, ["materials"])
    assert [p.images for p in batch.purchases] == [[0, 1], [2]]
    assert batch.warnings == [
        "Purchase 1 named photo 0 twice; it is listed once.",
        "Photo 1 already belongs to an earlier purchase; purchase 2 no longer lists it.",
        "Photo 0 already belongs to an earlier purchase; purchase 3 no longer lists it.",
        "Purchase 3 was dropped: none of its photos were left.",
    ]


def test_a_purchase_without_photos_is_dropped() -> None:
    batch = to_receipt_batch(receipt_batch(purchase(images=[]), purchase(images=[0])), 1, [])
    assert len(batch.purchases) == 1
    assert batch.warnings[0] == "Purchase 1 was dropped: none of its photos were left."


def test_an_unknown_category_becomes_null() -> None:
    batch = to_receipt_batch(receipt_batch(purchase(categoryId="Materials")), 2, ["materials"])
    assert batch.purchases[0].category_id is None
    assert batch.warnings == ["Purchase 1: the model chose category 'Materials', which was not sent; it is null."]


def test_without_categories_every_category_is_null() -> None:
    batch = to_receipt_batch(receipt_batch(), 2, [])
    assert batch.purchases[0].category_id is None
    assert len(batch.warnings) == 1
    assert to_receipt_batch(receipt_batch(purchase(categoryId=None)), 2, []).warnings == []


def test_lists_are_cut_to_the_contract_limits() -> None:
    items = [{"description": f"Item {n}", "quantity": None, "amount": "1.00"} for n in range(MAX_ITEMS + 5)]
    vat_lines = [{"rate": str(n), "base": None, "tax": None} for n in range(MAX_VAT_LINES + 1)]
    answer = receipt_batch(*[purchase(images=[n], items=items, vatLines=vat_lines) for n in range(MAX_PURCHASES + 1)])
    batch = to_receipt_batch(answer, MAX_PURCHASES + 1, ["materials"])
    assert len(batch.purchases) == MAX_PURCHASES
    assert all(len(p.items) == MAX_ITEMS and len(p.vat_lines) == MAX_VAT_LINES for p in batch.purchases)
    assert batch.purchases[0].items[-1].description == f"Item {MAX_ITEMS - 1}"
    assert "Purchase 1 has 45 item lines; only the first 40 are returned." in batch.warnings
    assert "Purchase 1 has 6 VAT lines; only the first 5 are returned." in batch.warnings
    assert batch.warnings[-1] == "The model found 11 purchases; only the first 10 are returned."


def test_texts_are_tidied_and_cut() -> None:
    items = [
        {"description": "  ", "quantity": "1", "amount": "1.00"},
        {"description": "x" * 130, "quantity": "  ", "amount": "2.00"},
        {"description": "Kabel", "quantity": "1,5 kg " + "y" * 50, "amount": "3.00"},
    ]
    batch = to_receipt_batch(receipt_batch(purchase(items=items, merchant=" ", docNumber=" 17 ")), 2, ["materials"])
    got = batch.purchases[0]
    assert (got.merchant, got.doc_number) == (None, "17")
    assert [len(item.description) for item in got.items] == [120, 5]
    assert got.items[0].quantity is None
    assert got.items[1].quantity is not None and len(got.items[1].quantity) == 40
    assert batch.warnings == ["Purchase 1: an item line without a description was dropped."]


def test_an_impossible_date_becomes_null_and_uncertain() -> None:
    batch = to_receipt_batch(receipt_batch(purchase(date="2026-02-30", uncertainFields=["total"])), 2, ["materials"])
    got = batch.purchases[0]
    assert got.date is None
    assert got.uncertain_fields == ["total", "date"]
    assert batch.warnings == ["Purchase 1: 2026-02-30 is not a valid date; it was set to null."]


def test_uncertain_fields_are_kept_once() -> None:
    answer = receipt_batch(purchase(uncertainFields=["items[1].amount", " items[1].amount", ""]))
    assert to_receipt_batch(answer, 2, ["materials"]).purchases[0].uncertain_fields == ["items[1].amount"]


def test_json_numbers_do_not_pick_up_float_noise() -> None:
    answer = receipt_batch(purchase(total=4.99, items=[{"description": "Tape", "quantity": None, "amount": 4.99}]))
    got = to_receipt_batch(answer, 2, ["materials"]).purchases[0]
    assert str(got.total) == "4.99" and str(got.items[0].amount) == "4.99"


@pytest.mark.parametrize(
    "answer",
    [
        {"purchases": [{k: v for k, v in purchase().items() if k != "total"}]},
        receipt_batch(purchase(total="36,60")),
        receipt_batch(purchase(paymentMethod="paypal")),
        receipt_batch(purchase(currency="€")),
        receipt_batch(purchase(extra="field")),
        {"purchases": "none"},
    ],
)
def test_an_answer_outside_the_schema_is_an_extraction_error(answer: dict) -> None:
    with pytest.raises(ExtractionError, match="Claude's answer does not fit the receipt schema"):
        to_receipt_batch(answer, 2, ["materials"], "Claude")


def test_the_contract_is_camel_case_with_every_key_and_decimal_strings() -> None:
    batch = to_receipt_batch(receipt_batch(purchase(currency=None, docNumber=None)), 2, ["materials"])
    result = ReceiptBatchResult(
        purchases=batch.purchases,
        extractor="claude",
        model="claude-haiku-5-5",
        prompt_version=PROMPT_VERSION,
        warnings=batch.warnings,
        usage=Usage(input_tokens=2100, output_tokens=380, cost_usd=Decimal("0.000400"), latency_ms=2300),
    )
    body = result.model_dump(mode="json", by_alias=True)
    assert set(body) == {"purchases", "extractor", "model", "promptVersion", "warnings", "usage"}
    [got] = body["purchases"]
    assert set(got) == set(PURCHASE_SCHEMA["required"])
    assert (got["currency"], got["docNumber"], got["date"], got["total"]) == (None, None, "2026-10-03", "36.60")
    assert got["vatLines"] == [{"rate": "19", "base": "30.76", "tax": "5.84"}]
    assert got["items"][2] == {"description": "Rabatt", "quantity": None, "amount": "-2.50"}
    assert body["usage"] == {"inputTokens": 2100, "outputTokens": 380, "costUsd": "0.000400", "latencyMs": 2300}
