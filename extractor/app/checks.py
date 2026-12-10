"""Checks on what was extracted that the API's three-way match does not do.

Totals and quantities are the API's job (it knows the order and the receipts). Here we catch
things that are wrong on the document itself: a mistyped IBAN is how invoice fraud and
misdirected payments start, so it never passes silently.
"""

from __future__ import annotations

import re
from datetime import date

from .schema import ExtractedInvoice


def normalize(invoice: ExtractedInvoice) -> ExtractedInvoice:
    """Identifiers without spaces and in upper case, as master data stores them."""
    clean = lambda v: re.sub(r"\s", "", v).upper() if v else v  # noqa: E731
    return invoice.model_copy(
        update={
            "supplier_vat_id": clean(invoice.supplier_vat_id),
            "supplier_iban": clean(invoice.supplier_iban),
            "currency": invoice.currency.upper(),
            "invoice_number": invoice.invoice_number.strip(),
            "supplier_name": invoice.supplier_name.strip(),
            "po_number": invoice.po_number.strip() if invoice.po_number else None,
        }
    )


def iban_valid(iban: str) -> bool:
    """ISO 13616 check: move the first four characters to the end, letters to numbers, mod 97 = 1."""
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", iban):
        return False
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(digits) % 97 == 1


def german_vat_id_valid(vat_id: str) -> bool:
    """USt-IdNr: DE plus nine digits, the last a check digit (ISO 7064 MOD 11,10)."""
    if not re.fullmatch(r"DE\d{9}", vat_id):
        return False
    product = 10
    for ch in vat_id[2:10]:
        total = (int(ch) + product) % 10 or 10
        product = (2 * total) % 11
    check = 11 - product
    return (0 if check == 10 else check) == int(vat_id[10])


def run_checks(invoice: ExtractedInvoice, today: date) -> list[str]:
    warnings: list[str] = []
    if invoice.supplier_iban and not iban_valid(invoice.supplier_iban):
        warnings.append(
            f"IBAN {invoice.supplier_iban} fails its checksum. "
            "Confirm the bank details with the supplier before paying."
        )
    vat_id = invoice.supplier_vat_id
    if vat_id and vat_id.startswith("DE") and not german_vat_id_valid(vat_id):
        warnings.append(f"VAT ID {vat_id} is not a valid German USt-IdNr.")
    if invoice.invoice_date > today:
        warnings.append(f"The invoice is dated {invoice.invoice_date}, which is in the future.")
    if invoice.due_date and invoice.due_date < invoice.invoice_date:
        warnings.append(f"The due date {invoice.due_date} is before the invoice date {invoice.invoice_date}.")
    return warnings
