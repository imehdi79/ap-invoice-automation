import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main
from app.claude import ClaudeExtractor
from app.errors import TransientError
from app.main import app, get_extractor, get_reader_factory, model_extractor
from app.openai_extractor import OpenAIExtractor

from .answers import purchase, receipt_batch
from .test_claude import FakeMessages, tool_call
from .test_openai import FakeClient, answer

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
CATEGORIES = json.dumps(
    [{"id": "materials", "label": "Building materials", "kind": "expense"}, {"id": "fuel", "label": "Fuel"}]
)


class Readers:
    """Stands in for model_extractor: real extractors around fake clients, and a record of what was built."""

    def __init__(self, claude_answer: Any = None, openai_answer: Any = None):
        self.built: list[tuple[str, str]] = []
        self.claude = FakeMessages(claude_answer)
        self.openai = FakeClient(openai_answer)

    def __call__(self, provider: str, model: str) -> ClaudeExtractor | OpenAIExtractor:
        self.built.append((provider, model))
        if provider == "claude":
            return ClaudeExtractor(model, messages=self.claude)
        return OpenAIExtractor(model, client=self.openai)


def claude_answer(payload: dict) -> SimpleNamespace:
    call = tool_call(payload, "record_receipts")
    call.usage = SimpleNamespace(input_tokens=2100, output_tokens=380)
    return call


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    for name in ("EXTRACTOR_MODE", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_MODEL", "OPENAI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    get_extractor.cache_clear()
    model_extractor.cache_clear()
    yield monkeypatch
    app.dependency_overrides.clear()
    get_extractor.cache_clear()
    model_extractor.cache_clear()


@pytest.fixture
def readers(env: pytest.MonkeyPatch) -> Readers:
    fakes = Readers(claude_answer(receipt_batch()), answer(receipt_batch()))
    app.dependency_overrides[get_reader_factory] = lambda: fakes
    return fakes


@pytest.fixture
def client(readers: Readers) -> TestClient:
    return TestClient(app)


def post(client: TestClient, photos: list[bytes] | None = None, **data: str):
    photos = [PNG, JPEG] if photos is None else photos
    files = [("files", (f"photo-{n}.jpg", photo, "image/jpeg")) for n, photo in enumerate(photos)]
    return client.post("/receipts", files=files, data=data)


def test_claude_reads_a_batch(client: TestClient, readers: Readers, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    res = post(client, categories=CATEGORIES)
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["extractor"], body["model"], body["promptVersion"]) == ("claude", "claude-haiku-5-5", "receipts-1")
    assert body["warnings"] == []
    [got] = body["purchases"]
    assert got["images"] == [0, 1]
    assert (got["total"], got["date"], got["categoryId"]) == ("36.60", "2026-10-03", "materials")
    assert got["vatLines"] == [{"rate": "19", "base": "30.76", "tax": "5.84"}]
    usage = body["usage"]
    assert (usage["inputTokens"], usage["outputTokens"], usage["costUsd"]) == (2100, 380, "0.000400")
    assert isinstance(usage["latencyMs"], int)
    assert readers.built == [("claude", "claude-haiku-5-5")]
    content = readers.claude.requests[0]["messages"][0]["content"]
    assert [block["source"]["media_type"] for block in content if block["type"] == "image"] == [
        "image/png",
        "image/jpeg",
    ]
    assert "- materials [expense] Building materials\n- fuel Fuel" in content[-1]["text"]


def test_openai_with_a_chosen_model(client: TestClient, readers: Readers, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    res = post(client, provider="openai", model="gpt-6.1-terra", categories=CATEGORIES)
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["extractor"], body["model"]) == ("openai", "gpt-6.1-terra")
    assert body["usage"]["costUsd"] == "0.002700"
    assert readers.built == [("openai", "gpt-6.1-terra")]
    assert readers.claude.requests == []


def test_auto_mode_uses_openai_when_only_its_key_is_set(
    client: TestClient, readers: Readers, env: pytest.MonkeyPatch
) -> None:
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    env.setenv("OPENAI_MODEL", "gpt-6.2-sol")
    assert post(client).json()["model"] == "gpt-6.2-sol"
    assert readers.built == [("openai", "gpt-6.2-sol")]


def test_several_photos_and_the_cleaning_reach_the_caller(
    client: TestClient, readers: Readers, env: pytest.MonkeyPatch
) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    readers.claude.answer = claude_answer(
        receipt_batch(
            purchase(images=[0, 2]),
            purchase(images=[2, 3], categoryId="office"),
            purchase(images=[7]),
        )
    )
    res = post(client, [PNG, JPEG, PNG, JPEG], categories=CATEGORIES)
    assert res.status_code == 200, res.text
    body = res.json()
    assert [p["images"] for p in body["purchases"]] == [[0, 2], [3]]
    assert body["purchases"][1]["categoryId"] is None
    assert len(body["warnings"]) == 4
    content = readers.claude.requests[0]["messages"][0]["content"]
    assert [b["text"] for b in content if b["type"] == "text"][:4] == ["Photo 0", "Photo 1", "Photo 2", "Photo 3"]


def test_without_categories_no_category_is_returned(client: TestClient, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    body = post(client).json()
    assert body["purchases"][0]["categoryId"] is None


def test_the_rules_extractor_cannot_read_receipts(client: TestClient, readers: Readers) -> None:
    res = post(client)
    assert res.status_code == 503
    assert res.json()["detail"] == "No model is configured to read receipts."
    assert readers.built == []


def test_rules_mode_is_503_even_with_a_key(client: TestClient, env: pytest.MonkeyPatch) -> None:
    env.setenv("EXTRACTOR_MODE", "rules")
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    assert post(client).status_code == 503
    assert post(client, provider="claude").status_code == 200  # asking for a provider by name still works


@pytest.mark.parametrize("provider", ["claude", "openai"])
def test_a_provider_without_a_key_is_503(client: TestClient, env: pytest.MonkeyPatch, provider: str) -> None:
    env.setenv("ANTHROPIC_API_KEY" if provider == "openai" else "OPENAI_API_KEY", "sk-test-not-real")
    res = post(client, provider=provider)
    assert res.status_code == 503
    assert "is not set" in res.json()["detail"]


@pytest.mark.parametrize(
    "data",
    [
        {"provider": "gemini"},
        {"provider": "rules"},
        {"provider": "claude", "model": "gpt-6-luna"},
        {"provider": "openai", "model": "claude-haiku-5-5"},
        {"provider": "claude", "model": "claude-unknown-1"},
        {"model": "gpt-6-luna"},  # the configured provider is Claude
    ],
)
def test_an_unknown_provider_or_model_is_400(client: TestClient, env: pytest.MonkeyPatch, data: dict) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    assert post(client, **data).status_code == 400


@pytest.mark.parametrize("photo", [b"%PDF-1.7 a pdf", b"hello", b""])
def test_anything_but_a_photo_is_415(client: TestClient, env: pytest.MonkeyPatch, photo: bytes) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    res = post(client, [PNG, photo])
    assert res.status_code == 415
    assert res.json()["detail"] == "Photo 1 is not a PNG, JPEG or WebP file."


def test_a_photo_over_the_limit_is_413(client: TestClient, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    env.setattr(main, "MAX_BYTES", len(PNG) - 1)
    assert post(client, [PNG]).status_code == 413


def test_more_than_ten_photos_is_422(client: TestClient, readers: Readers, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    res = post(client, [PNG] * 11)
    assert res.status_code == 422
    assert res.json()["detail"] == "Send at most 10 photos, not 11."
    assert post(client, [PNG] * 10).status_code == 200


def test_no_photo_is_422(client: TestClient, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    assert client.post("/receipts", data={"provider": "claude"}).status_code == 422


@pytest.mark.parametrize(
    ("categories", "status"),
    [
        ("not json", 400),
        ('[{"id": "", "label": "x"}]', 400),
        (json.dumps([{"id": f"c{n}", "label": "x"} for n in range(201)]), 422),
    ],
)
def test_bad_categories(client: TestClient, env: pytest.MonkeyPatch, categories: str, status: int) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    assert post(client, categories=categories).status_code == status


def test_an_answer_that_does_not_fit_is_422(client: TestClient, readers: Readers, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    readers.claude.answer = claude_answer({"purchases": [{"images": [0]}]})
    res = post(client)
    assert res.status_code == 422
    assert "does not fit the receipt schema" in res.json()["detail"]


def test_a_transient_failure_is_503(client: TestClient, readers: Readers, env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    readers.claude.error = TransientError("overloaded")
    assert post(client).status_code == 503


def test_extract_still_uses_the_configured_extractor(env: pytest.MonkeyPatch) -> None:
    env.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    env.setenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    extractor = get_extractor()
    assert isinstance(extractor, ClaudeExtractor) and extractor.model == "claude-sonnet-5-5"
    assert model_extractor("claude", "claude-sonnet-5-5") is extractor  # one client per provider and model
