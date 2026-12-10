import json
from decimal import Decimal
from pathlib import Path

import pytest

SAMPLES = Path(__file__).resolve().parents[2] / "evals" / "invoices"
CASE_IDS = sorted(p.stem for p in SAMPLES.glob("*.pdf"))


def load_case(case_id: str) -> tuple[bytes, dict]:
    return (SAMPLES / f"{case_id}.pdf").read_bytes(), json.loads((SAMPLES / f"{case_id}.json").read_text("utf-8"))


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
