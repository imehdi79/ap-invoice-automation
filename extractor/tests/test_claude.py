import base64
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest

from app.claude import RECEIPTS_TOOL, SYSTEM, TOOL, TOOL_NAME, ClaudeExtractor
from app.errors import ExtractionError, TransientError
from app.printed import PrintedInvoice, PrintedLine
from app.receipts import SCHEMA as RECEIPTS_SCHEMA
from app.receipts import SYSTEM as RECEIPTS_SYSTEM
from app.receipts import Category
from app.schema import ExtractedInvoice, InvoiceLine

from .answers import purchase, receipt, receipt_batch
from .conftest import load_case, same_numbers


class FakeMessages:
    """Stands in for client.messages: records the request, answers with a canned tool call."""

    def __init__(self, answer: Any = None, error: Exception | None = None):
        self.answer = answer
        self.error = error
        self.requests: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.requests.append(kwargs)
        if self.error:
            raise self.error
        return self.answer


def tool_call(payload: dict, name: str = TOOL_NAME) -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=name, input=payload)])


def test_sends_the_pdf_and_forces_the_tool() -> None:
    pdf, truth = load_case("inv-06-polarbyte-services")
    fake = FakeMessages(tool_call(truth))
    got = ClaudeExtractor("claude-haiku-5-5", messages=fake).extract(pdf).invoice

    assert same_numbers(got.model_dump(mode="json", by_alias=True)) == same_numbers(truth)
    request = fake.requests[0]
    assert request["tool_choice"] == {"type": "tool", "name": TOOL_NAME}
    document = request["messages"][0]["content"][0]
    assert document["source"]["media_type"] == "application/pdf"
    assert base64.standard_b64decode(document["source"]["data"]) == pdf


def test_accepts_json_numbers_without_float_noise() -> None:
    _, truth = load_case("inv-04-kontor-toner")
    truth["lines"][0]["unitPrice"] = 4.99
    got = ClaudeExtractor("m", messages=FakeMessages(tool_call(truth))).extract(b"%PDF-").invoice
    assert str(got.lines[0].unit_price) == "4.99"


def test_an_answer_outside_the_contract_is_an_extraction_error() -> None:
    _, truth = load_case("inv-01-lindner-clean")
    del truth["grossTotal"]
    with pytest.raises(ExtractionError, match="grossTotal"):
        ClaudeExtractor("m", messages=FakeMessages(tool_call(truth))).extract(b"%PDF-")


def test_no_tool_call_is_an_extraction_error() -> None:
    answer = SimpleNamespace(content=[SimpleNamespace(type="text", text="I cannot read this.")])
    with pytest.raises(ExtractionError, match="did not record"):
        ClaudeExtractor("m", messages=FakeMessages(answer)).extract(b"%PDF-")


def test_connection_trouble_is_transient() -> None:
    error = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    with pytest.raises(TransientError):
        ClaudeExtractor("m", messages=FakeMessages(error=error)).extract(b"%PDF-")


def test_tool_schema_and_pydantic_model_name_the_same_fields() -> None:
    schema = TOOL["input_schema"]
    invoice_fields = {f.alias for f in PrintedInvoice.model_fields.values()}
    line_fields = {f.alias for f in PrintedLine.model_fields.values()}
    assert set(schema["required"]) == invoice_fields == set(schema["properties"])
    line_schema = schema["properties"]["lines"]["items"]
    assert set(line_schema["required"]) == line_fields == set(line_schema["properties"])
    # The printed answer holds the whole contract, plus the two fields only the model fills in.
    contract = {f.alias for f in ExtractedInvoice.model_fields.values()}
    assert invoice_fields - contract == {"pricesIncludeVat", "uncertainFields"}
    assert line_fields == {f.alias for f in InvoiceLine.model_fields.values()}


@pytest.mark.parametrize(
    ("media_type", "data"),
    [
        ("image/png", b"\x89PNG\r\n\x1a\n-png"),
        ("image/jpeg", b"\xff\xd8\xff\xe0-jpeg"),
        ("image/webp", b"RIFF\x00\x00\x00\x00WEBPVP8 "),
    ],
)
def test_sends_a_photo_as_an_image_block(media_type: str, data: bytes) -> None:
    fake = FakeMessages(tool_call(receipt()))
    ClaudeExtractor("m", messages=fake).extract(data, media_type)
    block = fake.requests[0]["messages"][0]["content"][0]
    assert block["type"] == "image"
    assert block["source"] == {
        "type": "base64",
        "media_type": media_type,
        "data": base64.standard_b64encode(data).decode("ascii"),
    }


def test_sends_the_receipt_prompt() -> None:
    fake = FakeMessages(tool_call(receipt()))
    ClaudeExtractor("m", messages=fake).extract(b"%PDF-")
    assert fake.requests[0]["system"] == SYSTEM
    assert "scontrino" in SYSTEM and "Italian" in SYSTEM


def test_a_gross_receipt_comes_back_net_with_usage() -> None:
    answer = tool_call(receipt())
    answer.usage = SimpleNamespace(input_tokens=1500, output_tokens=400)
    got = ClaudeExtractor("m", messages=FakeMessages(answer)).extract(b"\x89PNG\r\n\x1a\n", "image/png")
    assert [str(line.net_amount) for line in got.invoice.lines] == ["3.72", "2.33", "10.00", "2.50"]
    assert str(got.invoice.lines[0].unit_price) == "1.8598"
    assert str(got.invoice.net_total) == "18.55"
    assert (got.input_tokens, got.output_tokens, got.notes) == (1500, 400, ())


def test_uncertain_fields_send_the_invoice_to_a_person() -> None:
    fake = FakeMessages(tool_call(receipt(uncertainFields=["grossTotal"])))
    notes = ClaudeExtractor("m", messages=fake).extract(b"%PDF-").notes
    assert notes == (
        "The model could not read these fields with certainty: grossTotal. Check them against the document.",
    )


def test_a_rejected_file_is_an_extraction_error() -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.BadRequestError("bad image", response=httpx.Response(400, request=request), body=None)
    with pytest.raises(ExtractionError, match="could not process this file"):
        ClaudeExtractor("m", messages=FakeMessages(error=error)).extract(b"%PDF-")


# Receipt batches

PHOTOS = [
    (b"\x89PNG\r\n\x1a\n-0", "image/png"),
    (b"\xff\xd8\xff\xe0-1", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n-2", "image/png"),
]


def receipts_call(payload: dict) -> SimpleNamespace:
    answer = tool_call(payload, "record_receipts")
    answer.usage = SimpleNamespace(input_tokens=2100, output_tokens=380)
    return answer


def test_reads_several_photos_in_one_message_with_the_receipts_tool() -> None:
    answer = receipt_batch(purchase(images=[0, 1]), purchase(images=[2], categoryId="fuel"))
    fake = FakeMessages(receipts_call(answer))
    categories = [Category("materials", "Building materials", "expense"), Category("fuel", "Fuel")]
    got = ClaudeExtractor("claude-haiku-5-5", messages=fake).read_receipts(PHOTOS, categories)

    assert [p.images for p in got.batch.purchases] == [[0, 1], [2]]
    assert [p.category_id for p in got.batch.purchases] == ["materials", "fuel"]
    assert (got.input_tokens, got.output_tokens, got.batch.warnings) == (2100, 380, [])
    request = fake.requests[0]
    assert request["system"] == RECEIPTS_SYSTEM
    assert request["tools"] == [RECEIPTS_TOOL]
    assert RECEIPTS_TOOL["input_schema"] is RECEIPTS_SCHEMA
    assert request["tool_choice"] == {"type": "tool", "name": "record_receipts"}
    assert request["max_tokens"] == 8192
    content = request["messages"][0]["content"]
    assert [block["type"] for block in content] == ["text", "image", "text", "image", "text", "image", "text"]
    assert [content[i]["text"] for i in (0, 2, 4)] == ["Photo 0", "Photo 1", "Photo 2"]
    for i, (data, media_type) in enumerate(PHOTOS):
        source = content[2 * i + 1]["source"]
        assert source["media_type"] == media_type
        assert base64.standard_b64decode(source["data"]) == data
    assert "- materials [expense] Building materials" in content[-1]["text"]


def test_the_invoice_request_is_unchanged_by_receipts() -> None:
    fake = FakeMessages(tool_call(receipt()))
    ClaudeExtractor("m", messages=fake).extract(b"%PDF-")
    request = fake.requests[0]
    assert request["tools"] == [TOOL] and request["max_tokens"] == 4096
    assert len(request["messages"][0]["content"]) == 2


def test_receipts_without_a_tool_call_are_an_extraction_error() -> None:
    answer = SimpleNamespace(content=[SimpleNamespace(type="text", text="No receipts here.")])
    with pytest.raises(ExtractionError, match="did not record the receipts"):
        ClaudeExtractor("m", messages=FakeMessages(answer)).read_receipts(PHOTOS[:1])


def test_a_cut_off_answer_is_an_extraction_error() -> None:
    answer = receipts_call({"purchases": []})
    answer.stop_reason = "max_tokens"
    with pytest.raises(ExtractionError, match="cut off"):
        ClaudeExtractor("m", messages=FakeMessages(answer)).read_receipts(PHOTOS[:1])


def test_receipts_connection_trouble_is_transient() -> None:
    error = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    with pytest.raises(TransientError):
        ClaudeExtractor("m", messages=FakeMessages(error=error)).read_receipts(PHOTOS[:1])


def test_a_receipts_answer_outside_the_schema_is_an_extraction_error() -> None:
    fake = FakeMessages(receipts_call({"purchases": [{"images": [0]}]}))
    with pytest.raises(ExtractionError, match="Claude's answer does not fit the receipt schema"):
        ClaudeExtractor("m", messages=fake).read_receipts(PHOTOS[:1])
