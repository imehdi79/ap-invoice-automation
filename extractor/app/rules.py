"""Offline baseline: regular expressions over the PDF's text layer.

It knows the labels of the three sample layouts (German classic, German compact, English) and
exists so that tests, CI and the demo run without an API key. It is the bar the Claude extractor
has to beat on evals/, not something to point at real supplier mail: every new layout breaks it.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from .base import Extraction, MediaType
from .errors import ExtractionError
from .pdf_text import pdf_text
from .schema import ExtractedInvoice, InvoiceLine

MONTHS = {
    m: i
    for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)
}

SKU = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$")
AMOUNT = r"-?\d[\d.,]*"
ROW = re.compile(
    rf"^(?P<head>.+?)\s{{2,}}(?P<qty>{AMOUNT})(?:\s?(?P<unit>[A-Za-z²³.]+))?"
    rf"\s{{2,}}(?P<price>{AMOUNT})(?:\s?(?:€|EUR))?"
    rf"\s{{2,}}(?P<vat>\d{{1,2}})\s?%"
    rf"\s{{2,}}(?P<net>{AMOUNT})(?:\s?(?:€|EUR))?\s*$"
)
VAT_LINES = [
    re.compile(rf"(?:zzgl\.\s*)?\d{{1,2}}\s?%\s*MwSt\.?\s+({AMOUNT})"),
    re.compile(rf"USt\.?\s*\d{{1,2}}\s?%\s*auf\s+{AMOUNT}\s+({AMOUNT})"),
    re.compile(rf"\bVAT\s*\d{{1,2}}\s?%\s+({AMOUNT})"),
]


class RulesExtractor:
    name = "rules"
    model: str | None = None

    def extract(self, data: bytes, media_type: MediaType = "application/pdf") -> Extraction:
        if media_type != "application/pdf":
            raise ExtractionError("The rules extractor reads text PDFs only; photos need a model.")
        return Extraction(invoice=parse(pdf_text(data)))


def parse(text: str) -> ExtractedInvoice:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ExtractionError("The document is empty.")
    german = bool(re.search(r"\b(Rechnung|MwSt|USt)\b", text))
    num = _de_number if german else _en_number

    def find(*patterns: str) -> str | None:
        for pattern in patterns:
            for line in lines:
                if m := re.search(pattern, line):
                    return m.group(1).strip()
        return None

    number = find(
        r"(?:Rechnungsnummer|Rechnungs-Nr\.|Invoice No\.|Invoice number)\s*:?\s+(\S+(?: \S+)?)(?:\s{2,}|$)",
        r"^\s*Rechnung\s+([A-Z]{1,4}[ -]?\d[\w./-]*)",
    )
    issued = find(r"(?:Rechnungsdatum|Invoice date|Datum)\s*:?\s+(.+?)(?:\s{2,}|$)")
    due = find(r"(?:Fällig am|Due date)\s*:?\s+(.+?)(?:\s{2,}|$)", r"Zahlbar bis\s+(\S+)")
    po = find(r"(?:Bestellnummer|Ihre Bestellung|Your PO|PO number)\s*:?\s+(\S+)")
    vat_id = find(r"(?:USt-IdNr\.|USt-ID|VAT ID)\s*:?\s+([A-Z]{2}(?:\s?\d){8,12})")
    iban = find(r"IBAN:?\s+([A-Z]{2}\d{2}(?:\s?[A-Z0-9]{1,4}){3,8})")
    net = find(rf"(?:Nettobetrag|Summe netto|Subtotal)\s+(?:EUR\s+)?({AMOUNT})")
    gross = find(rf"(?:Rechnungsbetrag|Gesamtbetrag|Gesamt|Total due(?: EUR)?)\s+(?:EUR\s+)?({AMOUNT})")

    items = [row for line in lines if (row := _row(line, num))]
    vat_amounts = [num(m.group(1)) for line in lines for p in VAT_LINES if (m := p.search(line))]

    missing = [
        n
        for n, v in [("invoice number", number), ("invoice date", issued), ("net total", net), ("gross total", gross)]
        if not v
    ]
    if not items:
        missing.append("line items")
    if missing:
        raise ExtractionError(f"Could not find: {', '.join(missing)}. The rules only know the sample layouts.")

    return ExtractedInvoice(
        invoice_number=number,
        invoice_date=_date(issued),
        due_date=_date(due) if due else None,
        supplier_name=lines[0].strip(),
        supplier_vat_id=re.sub(r"\s", "", vat_id) if vat_id else None,
        supplier_iban=re.sub(r"\s", "", iban) if iban else None,
        po_number=po,
        currency="EUR" if ("€" in text or "EUR" in text) else _currency(text),
        lines=items,
        net_total=num(net),
        vat_total=sum(vat_amounts, Decimal("0")),
        gross_total=num(gross),
    )


def _row(line: str, num) -> InvoiceLine | None:
    m = ROW.match(line.strip())
    if not m:
        return None
    columns = re.split(r"\s{2,}", m.group("head").strip())
    if columns and columns[0].isdigit():
        columns = columns[1:]  # position number
    sku = next((c for c in columns if SKU.match(c)), None)
    description = " ".join(c for c in columns if c != sku)
    if not description:
        return None
    try:
        return InvoiceLine(
            sku=sku,
            description=description,
            quantity=num(m.group("qty")),
            unit_price=num(m.group("price")),
            vat_rate=Decimal(m.group("vat")),
            net_amount=num(m.group("net")),
        )
    except (InvalidOperation, ValueError):
        return None


def _de_number(text: str) -> Decimal:
    return Decimal(text.replace(".", "").replace(",", "."))


def _en_number(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def _date(text: str) -> date:
    text = text.strip()
    if m := re.match(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text):
        return date(int(m[3]), int(m[2]), int(m[1]))
    if m := re.match(r"(\d{4})-(\d{2})-(\d{2})", text):
        return date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.match(r"(\d{1,2})\.?\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", text):
        return date(int(m[3]), MONTHS[m[2].lower()], int(m[1]))
    if m := re.match(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})", text):
        return date(int(m[3]), MONTHS[m[1].lower()], int(m[2]))
    raise ExtractionError(f"Unrecognised date: {text!r}")


def _currency(text: str) -> str:
    m = re.search(r"\b(CHF|USD|GBP|EUR)\b", text)
    return m.group(1) if m else "EUR"
