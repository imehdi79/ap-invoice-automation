import base64
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest

from app.claude import TOOL, TOOL_NAME, ClaudeExtractor
from app.errors import ExtractionError, TransientError
from app.schema import ExtractedInvoice, InvoiceLine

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


def tool_call(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=TOOL_NAME, input=payload)])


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
    invoice_fields = {f.alias for f in ExtractedInvoice.model_fields.values()}
    line_fields = {f.alias for f in InvoiceLine.model_fields.values()}
    assert set(schema["required"]) == invoice_fields == set(schema["properties"])
    line_schema = schema["properties"]["lines"]["items"]
    assert set(line_schema["required"]) == line_fields == set(line_schema["properties"])
