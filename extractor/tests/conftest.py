import json
from decimal import Decimal
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
SAMPLES = EVALS / "invoices"
MANIFEST = {case["id"]: case for case in json.loads((EVALS / "manifest.json").read_text("utf-8"))}
CASE_IDS = sorted(case_id for case_id, case in MANIFEST.items() if case["rules"])
"""The cases the rules baseline is built to read (text PDFs in German or English)."""


def load_case(case_id: str) -> tuple[bytes, dict]:
    """The sample file (PDF or PNG, see evals/manifest.json) and its ground truth."""
    file = MANIFEST[case_id]["file"] if case_id in MANIFEST else f"{case_id}.pdf"
    return (SAMPLES / file).read_bytes(), json.loads((SAMPLES / f"{case_id}.json").read_text("utf-8"))


def same_numbers(data: dict) -> dict:
    """Decimal strings to Decimals, so "40" equals "40.000" when comparing."""
    keys = {"quantity", "unitPrice", "vatRate", "netAmount", "netTotal", "vatTotal", "grossTotal"}
    out = {k: (Decimal(v) if k in keys else v) for k, v in data.items() if k != "lines"}
    if "lines" in data:
        out["lines"] = [same_numbers(line) for line in data["lines"]]
    return out


@pytest.fixture
def blank_pdf() -> bytes:
    from io import BytesIO

    from reportlab.pdfgen.canvas import Canvas

    buf = BytesIO()
    c = Canvas(buf)
    c.showPage()
    c.save()
    return buf.getvalue()
