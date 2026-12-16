import pytest

from app.errors import ExtractionError
from app.rules import RulesExtractor, _date, parse

from .conftest import CASE_IDS, load_case, same_numbers


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_reads_every_sample_layout_exactly(case_id: str) -> None:
    pdf, truth = load_case(case_id)
    got = RulesExtractor().extract(pdf).invoice.model_dump(mode="json", by_alias=True)
    assert same_numbers(got) == same_numbers(truth)


def test_has_twelve_samples_in_three_layouts() -> None:
    assert len(CASE_IDS) == 12


@pytest.mark.parametrize(
    ("text", "iso"),
    [
        ("08.12.2026", "2026-12-08"),
        ("2026-12-10", "2026-12-10"),
        ("9 Dec 2026", "2026-12-09"),
        ("December 15, 2026", "2026-12-15"),
        ("3. Jan 2027", "2027-01-03"),
    ],
)
def test_reads_german_iso_and_english_dates(text: str, iso: str) -> None:
    assert _date(text).isoformat() == iso


def test_says_what_it_could_not_find() -> None:
    with pytest.raises(ExtractionError, match="invoice number, invoice date, net total, gross total, line items"):
        parse("Some Company GmbH\nDear customer, thank you for your order.")


def test_refuses_a_pdf_without_text(blank_pdf: bytes) -> None:
    with pytest.raises(ExtractionError, match="no text layer"):
        RulesExtractor().extract(blank_pdf)
