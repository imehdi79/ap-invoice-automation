import base64
import json
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest

from app.errors import ExtractionError, TransientError
from app.openai_extractor import RECEIPTS_RESPONSE_FORMAT, SCHEMA_NAME, OpenAIExtractor
from app.printed import SCHEMA, SYSTEM
from app.receipts import SCHEMA as RECEIPTS_SCHEMA
from app.receipts import SYSTEM as RECEIPTS_SYSTEM
from app.receipts import Category

from .answers import printed, purchase, receipt, receipt_batch
from .conftest import load_case, same_numbers

REQUEST = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


class FakeClient:
    """Stands in for openai.OpenAI(): records the request, answers with canned JSON."""

    def __init__(self, answer: Any = None, error: Exception | None = None):
        self.answer = answer
        self.error = error
        self.requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs: Any) -> Any:
        self.requests.append(kwargs)
        if self.error:
            raise self.error
        return self.answer


def completion(content: str | None, finish_reason: str = "stop", refusal: str | None = None) -> SimpleNamespace:
    message = SimpleNamespace(content=content, refusal=refusal)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)],
        usage=SimpleNamespace(prompt_tokens=1200, completion_tokens=300),
    )


def answer(payload: dict) -> SimpleNamespace:
    return completion(json.dumps(payload))


def status_error(cls: type[openai.APIStatusError], code: int) -> openai.APIStatusError:
    return cls("nope", response=httpx.Response(code, request=REQUEST), body=None)


def test_sends_a_pdf_as_a_file_with_the_strict_schema() -> None:
    pdf, truth = load_case("inv-06-polarbyte-services")
    fake = FakeClient(answer(printed(truth)))
    got = OpenAIExtractor("gpt-6-luna", client=fake).extract(pdf, "application/pdf")

    assert same_numbers(got.invoice.model_dump(mode="json", by_alias=True)) == same_numbers(truth)
    assert (got.input_tokens, got.output_tokens) == (1200, 300)
    request = fake.requests[0]
    assert request["model"] == "gpt-6-luna"
    assert request["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": SCHEMA},
    }
    assert request["messages"][0] == {"role": "system", "content": SYSTEM}
    part = request["messages"][1]["content"][0]
    assert part["type"] == "file"
    assert part["file"]["filename"] == "document.pdf"
    prefix = "data:application/pdf;base64,"
    assert part["file"]["file_data"].startswith(prefix)
    assert base64.standard_b64decode(part["file"]["file_data"][len(prefix) :]) == pdf


def test_sends_a_photo_as_an_image_url() -> None:
    fake = FakeClient(answer(receipt()))
    got = OpenAIExtractor("m", client=fake).extract(b"\xff\xd8\xff\xe0", "image/jpeg")
    part = fake.requests[0]["messages"][1]["content"][0]
    assert part == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j/4A=="}}
    assert str(got.invoice.net_total) == "18.55"  # gross converted in code, as for Claude


def test_uncertain_fields_become_a_note() -> None:
    fake = FakeClient(answer(receipt(uncertainFields=["lines[0].quantity"])))
    assert OpenAIExtractor("m", client=fake).extract(b"%PDF-").notes == (
        "The model could not read these fields with certainty: lines[0].quantity. Check them against the document.",
    )


@pytest.mark.parametrize(
    "error",
    [
        status_error(openai.RateLimitError, 429),
        status_error(openai.InternalServerError, 500),
        openai.APIConnectionError(request=REQUEST),
        openai.APITimeoutError(request=REQUEST),
    ],
)
def test_overload_and_network_trouble_are_transient(error: Exception) -> None:
    with pytest.raises(TransientError):
        OpenAIExtractor("m", client=FakeClient(error=error)).extract(b"%PDF-")


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (completion(None, refusal="I can't help with that."), "refused"),
        (completion('{"invoiceNumber": "1"', finish_reason="length"), "cut off"),
        (completion("not json"), "not valid JSON"),
        (answer({"invoiceNumber": "1"}), "does not fit the contract"),
    ],
)
def test_unusable_answers_are_extraction_errors(response: Any, message: str) -> None:
    with pytest.raises(ExtractionError, match=message):
        OpenAIExtractor("m", client=FakeClient(response)).extract(b"%PDF-")


def test_a_rejected_file_is_an_extraction_error() -> None:
    fake = FakeClient(error=status_error(openai.BadRequestError, 400))
    with pytest.raises(ExtractionError, match="could not process this file"):
        OpenAIExtractor("m", client=fake).extract(b"%PDF-")


# Receipt batches

PHOTOS = [(b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff\xe0", "image/jpeg")]


def test_reads_several_photos_with_the_strict_receipts_schema() -> None:
    fake = FakeClient(answer(receipt_batch(purchase(images=[1, 0]))))
    got = OpenAIExtractor("gpt-6-luna", client=fake).read_receipts(PHOTOS, [Category("materials", "Materials")])

    assert got.batch.purchases[0].images == [1, 0]
    assert (got.input_tokens, got.output_tokens) == (1200, 300)
    request = fake.requests[0]
    assert (
        request["response_format"]
        == RECEIPTS_RESPONSE_FORMAT
        == {
            "type": "json_schema",
            "json_schema": {"name": "record_receipts", "strict": True, "schema": RECEIPTS_SCHEMA},
        }
    )
    assert request["max_completion_tokens"] == 8192
    assert request["messages"][0] == {"role": "system", "content": RECEIPTS_SYSTEM}
    content = request["messages"][1]["content"]
    assert content[:4] == [
        {"type": "text", "text": "Photo 0"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}},
        {"type": "text", "text": "Photo 1"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j/4A=="}},
    ]
    assert "There are 2 photos, numbered 0 to 1." in content[4]["text"]


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (completion(None, refusal="I can't help with that."), "refused to record the receipts"),
        (completion('{"purchases": [', finish_reason="length"), "cut off"),
        (completion("not json"), "not valid JSON"),
        (answer({"purchases": [{"images": [0]}]}), "does not fit the receipt schema"),
    ],
)
def test_unusable_receipts_answers_are_extraction_errors(response: Any, message: str) -> None:
    with pytest.raises(ExtractionError, match=message):
        OpenAIExtractor("m", client=FakeClient(response)).read_receipts(PHOTOS)


def test_receipts_overload_is_transient() -> None:
    with pytest.raises(TransientError):
        OpenAIExtractor("m", client=FakeClient(error=status_error(openai.RateLimitError, 429))).read_receipts(PHOTOS)
