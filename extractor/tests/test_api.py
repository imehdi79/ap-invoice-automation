import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.errors import TransientError
from app.main import app, get_extractor
from app.rules import RulesExtractor

from .conftest import load_case, same_numbers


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


def test_rejects_files_that_are_not_pdfs(client: TestClient) -> None:
    assert post(client, b"hello", "note.txt").status_code == 415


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
