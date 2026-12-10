"""Render the sample invoices in evals/cases.py to PDF, with a ground-truth JSON next to each.

    python evals/generate.py

Three layouts, the way real suppliers differ: German classic with positions, German compact with
units and per-rate VAT lines, English with the description first. The PDFs are committed, so the
evals do not depend on this script; rerun it only after changing a case.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from cases import BUYER, CASES, SUPPLIERS, Case

OUT = Path(__file__).parent / "invoices"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LONG_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def de_num(value: Decimal, places: int = 2) -> str:
    """1234.5 -> '1.234,50'"""
    text = f"{value:,.{places}f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def en_num(value: Decimal, places: int = 2) -> str:
    return f"{value:,.{places}f}"


def qty_text(q: str, german: bool) -> str:
    return q.replace(".", ",") if german else q


def price_places(price: str) -> int:
    return max(2, len(price.split(".")[1]) if "." in price else 0)


def de_date(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def en_date(d: date, style: int) -> str:
    if style == 0:
        return f"{d.day} {MONTHS[d.month - 1]} {d.year}"
    if style == 1:
        return d.isoformat()
    return f"{LONG_MONTHS[d.month - 1]} {d.day}, {d.year}"


def grouped_iban(iban: str) -> str:
    return " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))


def spaced_vat_id(vat_id: str) -> str:
    """DE287654324 -> 'DE 287 654 324', the way some suppliers print it."""
    return f"{vat_id[:2]} {vat_id[2:5]} {vat_id[5:8]} {vat_id[8:]}"


def letterhead(c: Canvas, case: Case) -> float:
    s = SUPPLIERS[case.supplier]
    c.setFont("Helvetica-Bold", 15)
    c.drawString(50, 790, s["name"])
    c.setFont("Helvetica", 9)
    c.drawString(50, 776, f"{s['street']} · {s['city']}")
    c.setFont("Helvetica", 10)
    for i, text in enumerate(BUYER):
        c.drawString(50, 735 - i * 13, text)
    return 680


def de_classic(c: Canvas, case: Case) -> None:
    s = SUPPLIERS[case.supplier]
    y = letterhead(c, case)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, y, "Rechnung")
    c.setFont("Helvetica", 10)
    meta = [("Rechnungsnummer:", case.number), ("Rechnungsdatum:", de_date(case.invoice_date))]
    if case.po_number:
        meta.append(("Bestellnummer:", case.po_number))
    if case.due_date:
        meta.append(("Fällig am:", de_date(case.due_date)))
    meta.append(("USt-IdNr.:", s["vat_id"]))
    for i, (label, value) in enumerate(meta):
        c.drawString(330, 735 - i * 13, label)
        c.drawString(430, 735 - i * 13, value)

    y -= 30
    c.setFont("Helvetica-Bold", 9)
    for x, h in [
        (50, "Pos."),
        (80, "Art.-Nr."),
        (145, "Bezeichnung"),
        (360, "Menge"),
        (410, "Einzelpreis"),
        (470, "MwSt."),
        (510, "Betrag"),
    ]:
        c.drawString(x, y, h)
    c.setFont("Helvetica", 9)
    for i, line in enumerate(case.lines, start=1):
        y -= 16
        qty = qty_text(line.quantity, True) + (f" {line.unit}" if line.unit else "")
        c.drawString(50, y, str(i))
        c.drawString(80, y, line.sku or "")
        c.drawString(145, y, line.description)
        c.drawRightString(395, y, qty)
        c.drawRightString(458, y, de_num(Decimal(line.unit_price), price_places(line.unit_price)) + " €")
        c.drawRightString(495, y, f"{line.vat_rate} %")
        c.drawRightString(550, y, de_num(line.net) + " €")

    y -= 30
    rows = [("Nettobetrag", de_num(case.net_total) + " €")]
    for rate, (_, vat) in case.vat_by_rate.items():
        rows.append((f"zzgl. {rate} % MwSt.", de_num(vat) + " €"))
    rows.append(("Rechnungsbetrag", de_num(case.gross_total) + " €"))
    for label, value in rows:
        c.setFont("Helvetica-Bold" if label == "Rechnungsbetrag" else "Helvetica", 10)
        c.drawString(360, y, label)
        c.drawRightString(550, y, value)
        y -= 15
    c.setFont("Helvetica", 9)
    c.drawString(50, 90, "Bitte überweisen Sie den Betrag bis zum Fälligkeitsdatum unter Angabe der Rechnungsnummer.")
    c.drawString(50, 76, f"IBAN: {grouped_iban(s['iban'])}")


def de_compact(c: Canvas, case: Case) -> None:
    s = SUPPLIERS[case.supplier]
    y = letterhead(c, case)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, y, f"Rechnung {case.number}")
    c.setFont("Helvetica", 10)
    meta = [f"Datum: {de_date(case.invoice_date)}"]
    if case.po_number:
        meta.append(f"Ihre Bestellung: {case.po_number}")
    if case.due_date:
        meta.append(f"Zahlbar bis {de_date(case.due_date)} ohne Abzug")
    for i, text in enumerate(meta):
        c.drawString(330, 735 - i * 13, text)

    y -= 30
    c.setFont("Helvetica-Bold", 9)
    for x, h in [
        (50, "Artikel"),
        (125, "Beschreibung"),
        (350, "Anzahl"),
        (405, "Preis"),
        (455, "USt."),
        (500, "Summe"),
    ]:
        c.drawString(x, y, h)
    c.setFont("Helvetica", 9)
    for line in case.lines:
        y -= 16
        c.drawString(50, y, line.sku or "")
        c.drawString(125, y, line.description)
        c.drawRightString(390, y, qty_text(line.quantity, True) + (f" {line.unit}" if line.unit else ""))
        c.drawRightString(440, y, de_num(Decimal(line.unit_price), price_places(line.unit_price)))
        c.drawRightString(475, y, f"{line.vat_rate}%")
        c.drawRightString(550, y, de_num(line.net) + " EUR")

    y -= 30
    c.setFont("Helvetica", 10)
    c.drawString(330, y, "Summe netto")
    c.drawRightString(550, y, de_num(case.net_total) + " EUR")
    for rate, (base, vat) in case.vat_by_rate.items():
        y -= 15
        c.drawString(330, y, f"USt. {rate}% auf {de_num(base)}")
        c.drawRightString(550, y, de_num(vat) + " EUR")
    y -= 15
    c.setFont("Helvetica-Bold", 10)
    c.drawString(330, y, "Gesamt")
    c.drawRightString(550, y, de_num(case.gross_total) + " EUR")
    c.setFont("Helvetica", 8)
    c.drawString(
        50,
        76,
        f"{s['name']} · USt-ID {spaced_vat_id(s['vat_id'])} · IBAN {grouped_iban(s['iban'])}",
    )


def en_modern(c: Canvas, case: Case, style: int) -> None:
    s = SUPPLIERS[case.supplier]
    y = letterhead(c, case)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, y, "INVOICE")
    c.setFont("Helvetica", 10)
    meta = [("Invoice No.", case.number), ("Invoice date", en_date(case.invoice_date, style))]
    if case.due_date:
        meta.append(("Due date", en_date(case.due_date, style)))
    if case.po_number:
        meta.append(("Your PO", case.po_number))
    meta.append(("VAT ID", s["vat_id"]))
    for i, (label, value) in enumerate(meta):
        c.drawString(330, 735 - i * 13, f"{label}: {value}")

    y -= 30
    c.setFont("Helvetica-Bold", 9)
    for x, h in [(50, "Description"), (290, "SKU"), (365, "Qty"), (400, "Unit price"), (465, "VAT"), (505, "Amount")]:
        c.drawString(x, y, h)
    c.setFont("Helvetica", 9)
    for line in case.lines:
        y -= 16
        c.drawString(50, y, line.description)
        c.drawString(290, y, line.sku or "")
        c.drawRightString(385, y, line.quantity)
        c.drawRightString(450, y, en_num(Decimal(line.unit_price), price_places(line.unit_price)))
        c.drawRightString(485, y, f"{line.vat_rate}%")
        c.drawRightString(550, y, en_num(line.net))

    y -= 30
    c.setFont("Helvetica", 10)
    c.drawString(360, y, "Subtotal")
    c.drawRightString(550, y, en_num(case.net_total))
    for rate, (_, vat) in case.vat_by_rate.items():
        y -= 15
        c.drawString(360, y, f"VAT {rate}%")
        c.drawRightString(550, y, en_num(vat))
    y -= 15
    c.setFont("Helvetica-Bold", 10)
    c.drawString(360, y, "Total due EUR")
    c.drawRightString(550, y, en_num(case.gross_total))
    c.setFont("Helvetica", 9)
    c.drawString(50, 90, "Please pay by bank transfer and quote the invoice number.")
    c.drawString(50, 76, f"IBAN {grouped_iban(s['iban'])}")


def render(case: Case, path: Path, style: int) -> None:
    c = Canvas(str(path), pagesize=A4, invariant=1)  # invariant: byte-identical output on rerun
    c.setTitle(f"{case.number}")
    if case.layout == "de-classic":
        de_classic(c, case)
    elif case.layout == "de-compact":
        de_compact(c, case)
    else:
        en_modern(c, case, style)
    c.showPage()
    c.save()


def main() -> None:
    OUT.mkdir(exist_ok=True)
    en_style = 0
    for case in CASES:
        render(case, OUT / f"{case.id}.pdf", en_style)
        if case.layout == "en-modern":
            en_style = (en_style + 1) % 3
        (OUT / f"{case.id}.json").write_text(
            json.dumps(case.truth(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(f"Wrote {len(CASES)} invoices to {OUT}")


if __name__ == "__main__":
    main()
