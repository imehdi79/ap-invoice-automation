import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.base import Extraction
from app.errors import TransientError
from app.main import DEFAULT_OPENAI_MODEL, app, get_extractor
from app.openai_extractor import OpenAIExtractor
from app.rules import RulesExtractor
from app.schema import ExtractedInvoice

from .conftest import load_case, same_numbers

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


@pytest.fixture
def client():
    app.dependency_overrides[get_extractor] = RulesExtractor
    yield TestClient(app)
    app.dependency_overrides.clear()


def post(client: TestClient, data: bytes, name: str = "invoice.pdf"):
    return client.post("/extract", files={"file": (name, data, "application/pdf")})


def test_extracts_a_sample_invoice(client: TestClient) -> None:
    pdf, truth = load_case("inv-04-kontor-toner")
    res = post(client, pdf)
    assert res.status_code == 200
    body = res.json()
    assert body["extractor"] == "rules"
    assert body["model"] is None
    assert body["warnings"] == []
    assert same_numbers(body["invoice"]) == same_numbers(truth)
    assert body["invoice"]["netTotal"] == "517.70"  # decimal strings, never floats


def test_rejects_files_that_are_not_pdfs_or_photos(client: TestClient) -> None:
    res = post(client, b"hello", "note.txt")
    assert res.status_code == 415
    assert res.json()["detail"] == "Upload a PDF, PNG, JPEG or WebP file."


def test_the_rules_never_read_a_photo(client: TestClient) -> None:
    assert post(client, PNG, "receipt.png").status_code == 422


def test_a_photo_goes_to_the_model_and_usage_has_cost_and_latency(client: TestClient) -> None:
    _, truth = load_case("inv-04-kontor-toner")
    seen: list[str] = []

    class Model:
        name, model = "claude", "claude-haiku-5-5"

        def extract(self, data: bytes, media_type: str) -> Extraction:
            seen.append(media_type)
            return Extraction(invoice=ExtractedInvoice.model_validate(truth), input_tokens=1000, output_tokens=500)

    app.dependency_overrides[get_extractor] = Model
    res = post(client, PNG, "receipt.png")
    assert res.status_code == 200
    assert seen == ["image/png"]
    usage = res.json()["usage"]
    assert usage["inputTokens"] == 1000 and usage["outputTokens"] == 500
    assert usage["costUsd"] == "0.000350"
    assert isinstance(usage["latencyMs"], int) and usage["latencyMs"] >= 0


def test_rules_usage_has_latency_but_no_tokens_or_cost(client: TestClient) -> None:
    pdf, _ = load_case("inv-04-kontor-toner")
    usage = post(client, pdf).json()["usage"]
    assert (usage["inputTokens"], usage["outputTokens"], usage["costUsd"]) == (None, None, None)
    assert usage["latencyMs"] >= 0


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    for name in ("EXTRACTOR_MODE", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    get_extractor.cache_clear()
    yield monkeypatch
    get_extractor.cache_clear()


def test_openai_mode_uses_the_openai_model(env: pytest.MonkeyPatch) -> None:
    env.setenv("EXTRACTOR_MODE", "openai")
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    extractor = get_extractor()
    assert isinstance(extractor, OpenAIExtractor)
    assert extractor.model == DEFAULT_OPENAI_MODEL


def test_auto_mode_picks_openai_when_only_its_key_is_set(env: pytest.MonkeyPatch) -> None:
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    env.setenv("OPENAI_MODEL", "gpt-6.1-terra")
    extractor = get_extractor()
    assert (extractor.name, extractor.model) == ("openai", "gpt-6.1-terra")


def test_auto_mode_without_keys_is_rules(env: pytest.MonkeyPatch) -> None:
    assert get_extractor().name == "rules"


def test_a_pdf_without_text_is_unprocessable(client: TestClient, blank_pdf: bytes) -> None:
    res = post(client, blank_pdf)
    assert res.status_code == 422
    assert "no text layer" in res.json()["detail"]


def test_a_transient_failure_is_503_so_the_caller_retries(client: TestClient) -> None:
    class Down:
        name, model = "claude", "m"

        def extract(self, data: bytes, media_type: str):
            raise TransientError("overloaded")

    app.dependency_overrides[get_extractor] = Down
    assert post(client, b"%PDF-1.7").status_code == 503


def test_health_names_the_extractor(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok", "extractor": "rules", "model": None}


def test_contract_schema_is_up_to_date() -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "export_schema.py"
    result = subprocess.run([sys.executable, str(script), "--check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout
