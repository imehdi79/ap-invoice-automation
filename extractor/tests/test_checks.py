from datetime import date

from app.checks import german_vat_id_valid, iban_valid, normalize, run_checks
from app.schema import ExtractedInvoice

from .conftest import load_case


def invoice(**changes) -> ExtractedInvoice:
    _, truth = load_case("inv-01-lindner-clean")
    return ExtractedInvoice.model_validate({**truth, **changes})


def test_iban_checksum() -> None:
    assert iban_valid("DE89370400440532013000")  # the textbook example
    assert iban_valid("DE13720500004471230085")
    assert not iban_valid("DE13720500004471230086")  # one digit off
    assert not iban_valid("DE1372")


def test_german_vat_id_check_digit() -> None:
    assert german_vat_id_valid("DE287654324")
    assert not german_vat_id_valid("DE287654325")
    assert not german_vat_id_valid("DE28765432")


def test_clean_invoice_has_no_warnings() -> None:
    assert run_checks(invoice(), today=date(2026, 12, 10)) == []


def test_warns_about_a_wrong_iban_a_wrong_vat_id_and_odd_dates() -> None:
    warnings = run_checks(
        invoice(
            supplierIban="DE13720500004471230086",
            supplierVatId="DE287654325",
            invoiceDate="2026-12-20",
            dueDate="2026-12-01",
        ),
        today=date(2026, 12, 10),
    )
    assert warnings == [
        "IBAN DE13720500004471230086 fails its checksum. Confirm the bank details with the supplier before paying.",
        "VAT ID DE287654325 is not a valid German USt-IdNr.",
        "The invoice is dated 2026-12-20, which is in the future.",
        "The due date 2026-12-01 is before the invoice date 2026-12-20.",
    ]


def test_normalize_removes_spaces_from_identifiers() -> None:
    inv = normalize(
        invoice(
            supplierIban="de13 7205 0000 4471 2300 85", supplierVatId="DE 287 654 324", invoiceNumber=" RE-2026-1187 "
        )
    )
    assert (inv.supplier_iban, inv.supplier_vat_id, inv.invoice_number) == (
        "DE13720500004471230085",
        "DE287654324",
        "RE-2026-1187",
    )
