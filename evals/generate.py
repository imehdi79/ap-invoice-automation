"""Render the samples to files, with a ground-truth JSON next to each, and write the manifest.

    python evals/generate.py

Invoices (evals/cases.py) become PDFs in four layouts, the way real suppliers differ: German
classic with positions, German compact with units and per-rate VAT lines, English with the
description first, and an Italian fattura. Receipts (evals/receipts.py) become phone photos of
till receipts: PNGs rendered with Pillow, slightly rotated, noisy and soft, from a fixed seed so a
rerun gives the same bytes. evals/manifest.json lists every case with its kind and language and
whether the rules baseline is expected to read it.

Before writing anything the script checks itself: every VAT ID and IBAN has valid check digits,
every receipt adds up, and every truth file passes the API's totals check. The files are
committed, so the evals do not depend on this script; rerun it only after changing a case.
"""

from __future__ import annotations

import json
import random
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path

from fiscal_ids import german_vat_id_valid, iban_valid, italian_iban_valid, partita_iva_valid
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from receipts import RECEIPTS, SHOPS, Receipt
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from cases import BUYER, CASES, IT_BUYER, SUPPLIERS, Case

ROOT = Path(__file__).parent
OUT = ROOT / "invoices"
MANIFEST = ROOT / "manifest.json"
LANGUAGE = {"de-classic": "de", "de-compact": "de", "en-modern": "en", "it-fattura": "it"}
RULES_LAYOUTS = {"de-classic", "de-compact", "en-modern"}  # what the rules baseline is built to read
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


def it_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def it_fattura(c: Canvas, case: Case) -> None:
    s = SUPPLIERS[case.supplier]
    c.setFont("Helvetica-Bold", 15)
    c.drawString(50, 790, s["name"])
    c.setFont("Helvetica", 9)
    c.drawString(50, 776, f"{s['street']} · {s['city']}")
    c.drawString(50, 764, f"Partita IVA {s['vat_id']} · Cap. soc. € 50.000,00 i.v.")
    c.setFont("Helvetica", 10)
    c.drawString(330, 748, "Spett.le")
    *address, buyer_vat = IT_BUYER
    for i, text in enumerate([*address, f"P.IVA {buyer_vat}"]):
        c.drawString(330, 735 - i * 13, text)

    y = 680
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, y, "FATTURA")
    c.setFont("Helvetica", 10)
    meta = [("Fattura n.", case.number), ("Data", it_date(case.invoice_date))]
    if case.po_number:
        meta.append(("Vs. ordine n.", case.po_number))
    for i, (label, value) in enumerate(meta):
        c.drawString(50, y - 20 - i * 13, label)
        c.drawString(130, y - 20 - i * 13, value)

    y -= 30 + 13 * len(meta)
    c.setFont("Helvetica-Bold", 9)
    for x, h in [
        (50, "Codice"),
        (110, "Descrizione"),
        (320, "U.M."),
        (350, "Q.tà"),
        (400, "Prezzo unit."),
        (470, "Importo"),
        (525, "IVA"),
    ]:
        c.drawString(x, y, h)
    c.setFont("Helvetica", 9)
    for line in case.lines:
        y -= 16
        c.drawString(50, y, line.sku or "")
        c.drawString(110, y, line.description)
        c.drawString(320, y, line.unit)
        c.drawRightString(385, y, qty_text(line.quantity, True))
        c.drawRightString(455, y, de_num(Decimal(line.unit_price), price_places(line.unit_price)))
        c.drawRightString(512, y, de_num(line.net))
        c.drawRightString(545, y, f"{line.vat_rate}%")

    y -= 34
    c.setFont("Helvetica-Bold", 9)
    for x, h in [(300, "Aliquota"), (380, "Imponibile"), (480, "Imposta")]:
        c.drawString(x, y, h)
    c.setFont("Helvetica", 10)
    for rate, (base, vat) in case.vat_by_rate.items():
        y -= 15
        c.drawString(300, y, f"IVA {rate}%")
        c.drawRightString(450, y, de_num(base))
        c.drawRightString(545, y, de_num(vat))
    y -= 25
    for label, value, bold in [
        ("Totale imponibile", case.net_total, False),
        ("Totale IVA", case.vat_total, False),
        ("Totale documento €", case.gross_total, True),
    ]:
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 10)
        c.drawString(300, y, label)
        c.drawRightString(545, y, de_num(value))
        y -= 15

    c.setFont("Helvetica", 9)
    if case.due_date:
        c.drawString(50, 104, f"Pagamento: bonifico bancario 30 gg d.f. · Scadenza {it_date(case.due_date)}")
    c.drawString(50, 90, f"IBAN {grouped_iban(s['iban'])}")
    c.drawString(50, 76, "Operazione soggetta a IVA ai sensi del D.P.R. 633/72.")


def render(case: Case, path: Path, style: int) -> None:
    c = Canvas(str(path), pagesize=A4, invariant=1)  # invariant: byte-identical output on rerun
    c.setTitle(f"{case.number}")
    if case.layout == "de-classic":
        de_classic(c, case)
    elif case.layout == "de-compact":
        de_compact(c, case)
    elif case.layout == "it-fattura":
        it_fattura(c, case)
    else:
        en_modern(c, case, style)
    c.showPage()
    c.save()


# --- receipt photos ---------------------------------------------------------------------------

FONT_DIRS = [Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts/dejavu"), Path("/Library/Fonts")]
WIDTH = 38  # characters per till-roll line
FONT_SIZE = 27
LINE_HEIGHT = 34
PHOTO_WIDTH = 900
PAPER = (247, 246, 240)
INK = (38, 38, 44)
BACKGROUND = (128, 129, 126)


def font(bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
    for folder in FONT_DIRS:
        if (folder / name).exists():
            return ImageFont.truetype(str(folder / name), FONT_SIZE)
    raise SystemExit(f"{name} not found; install the DejaVu fonts (fonts-dejavu-core) to render receipts")


def cols(left: str, right: str) -> str:
    """Left text and a right-aligned value on one till-roll line."""
    gap = WIDTH - len(left) - len(right)
    assert gap >= 1, f"too long for the receipt: {left!r} {right!r}"
    return left + " " * gap + right


def cash_given(total: Decimal) -> Decimal:
    """What a customer hands over in cash: the total rounded up to the next 10 euros."""
    return (total / 10).quantize(Decimal("1"), rounding=ROUND_CEILING) * 10


def de_receipt_rows(r: Receipt) -> list[tuple[str, str]]:
    shop = SHOPS[r.shop]
    tags = {rate: "AB"[i] for i, rate in enumerate(r.vat_groups)}
    rows = [("center-bold", shop["name"])] + [("center", text) for text in shop["lines"]]
    rows += [("center", f"USt-IdNr. {shop['vat_id']}"), ("", "-" * WIDTH), ("", cols("", "EUR"))]
    for line in r.lines:
        tag = tags[Decimal(line.vat_rate)]
        amount = f"{de_num(line.gross)} {tag}"
        if line.quantity == "1" and not line.unit:
            rows.append(("", cols(line.description, amount)))
            continue
        rows.append(("", line.description))
        price = de_num(Decimal(line.unit_price), price_places(line.unit_price))
        if line.unit:
            detail = f"  {qty_text(line.quantity, True)} {line.unit} x {price} EUR/{line.unit}"
        else:
            detail = f"  {line.quantity} x {price}"
        rows.append(("", cols(detail, amount)))
    rows += [("", "-" * WIDTH), ("bold", cols("SUMME EUR", de_num(r.gross_total))), ("", "=" * WIDTH)]
    if r.payment == "BAR":
        given = cash_given(r.gross_total)
        rows += [("", cols("Gegeben BAR", de_num(given))), ("", cols("Rückgeld", de_num(given - r.gross_total)))]
    else:
        rows.append(("", cols(f"Gegeben {r.payment}", de_num(r.gross_total))))
    rows += [("", ""), ("", f"{'MwSt':<9}{'Netto':>9}{'MwSt':>9}{'Brutto':>9}")]
    for rate, (gross, net, vat) in r.vat_groups.items():
        label = f"{tags[rate]} {rate:>2}%"
        rows.append(("", f"{label:<9}{de_num(net):>9}{de_num(vat):>9}{de_num(gross):>9}"))
    rows += [
        ("", "-" * WIDTH),
        ("", cols(f"{r.issued.strftime('%d.%m.%Y')} {r.time}", f"Bon-Nr. {r.number}")),
        ("", cols("Kasse 03", "Bed. 112")),
        ("", ""),
        ("center", "Vielen Dank für Ihren Einkauf!"),
    ]
    return rows


def it_receipt_rows(r: Receipt) -> list[tuple[str, str]]:
    shop = SHOPS[r.shop]
    rows = [("center-bold", shop["name"])] + [("center", text) for text in shop["lines"]]
    rows += [
        ("center", f"P.IVA {shop['vat_id']}"),
        ("", "-" * WIDTH),
        ("center-bold", "DOCUMENTO COMMERCIALE"),
        ("center", "di vendita o prestazione"),
        ("", ""),
        ("", f"{'DESCRIZIONE':<24}{'IVA':>4}{'Prezzo(€)':>10}"),
    ]
    for line in r.lines:
        if line.quantity != "1":
            rows.append(("", f"{qty_text(line.quantity, True)} x {de_num(Decimal(line.unit_price))}"))
        if len(line.description) <= 23:
            rows.append(("", f"{line.description:<24}{line.vat_rate + '%':>4}{de_num(line.gross):>10}"))
        else:
            rows += [("", line.description), ("", f"{'':<24}{line.vat_rate + '%':>4}{de_num(line.gross):>10}")]
    vat_total = sum((vat for _, _, vat in r.vat_groups.values()), Decimal("0"))
    rows += [
        ("", "-" * WIDTH),
        ("bold", cols("TOTALE COMPLESSIVO", de_num(r.gross_total))),
        ("", cols("di cui IVA", de_num(vat_total))),
        ("", ""),
        ("", f"{'ALIQ.':<8}{'IMPONIBILE':>15}{'IMPOSTA':>15}"),
    ]
    for rate, (_, net, vat) in r.vat_groups.items():
        rows.append(("", f"{f'{rate}%':<8}{de_num(net):>15}{de_num(vat):>15}"))
    rows.append(("", "-" * WIDTH))
    if r.payment == "CONTANTI":
        given = cash_given(r.gross_total)
        rows += [
            ("", cols("Pagamento contante", de_num(given))),
            ("", cols("Resto", de_num(given - r.gross_total))),
        ]
    else:
        rows.append(("", cols("Pagamento elettronico", de_num(r.gross_total))))
    rows += [
        ("", cols("Importo pagato", de_num(r.gross_total))),
        ("", "-" * WIDTH),
        ("", f"{r.issued.strftime('%d-%m-%Y')} {r.time}"),
        ("", f"DOCUMENTO N. {r.number}"),
        ("", ""),
        ("center", "GRAZIE E ARRIVEDERCI"),
    ]
    return rows


def paper(rows: list[tuple[str, str]]) -> Image.Image:
    """The receipt itself: dark text on a narrow white till roll."""
    regular, bold = font(), font(bold=True)
    char_w = regular.getlength("M")
    margin_x, margin_y = 34, 46
    width = int(char_w * WIDTH) + 2 * margin_x
    height = len(rows) * LINE_HEIGHT + 2 * margin_y
    img = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(img)
    for i, (style, text) in enumerate(rows):
        assert len(text) <= WIDTH, f"too long for the receipt: {text!r}"
        x = margin_x + (int(char_w * (WIDTH - len(text)) / 2) if style.startswith("center") else 0)
        draw.text((x, margin_y + i * LINE_HEIGHT), text, font=bold if "bold" in style else regular, fill=INK)
    return img


def photo(receipt_img: Image.Image, seed: int) -> Image.Image:
    """Lay the receipt on a grey table, tilt it 1-3 degrees, add uneven light, sensor noise and blur."""
    rng = random.Random(seed)
    angle = rng.uniform(1.0, 3.0) * rng.choice((-1, 1))
    rgba = receipt_img.convert("RGBA")
    tilted = rgba.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    shadow = Image.new("RGBA", tilted.size, (0, 0, 0, 0))
    shadow.putalpha(tilted.getchannel("A").point(lambda a: a * 90 // 255))
    shadow = shadow.filter(ImageFilter.GaussianBlur(8))

    height = tilted.height + 120
    canvas = Image.new("RGB", (PHOTO_WIDTH, height), BACKGROUND)
    x = (PHOTO_WIDTH - tilted.width) // 2 + rng.randint(-15, 15)
    canvas.paste(shadow, (x + 10, 70), shadow)
    canvas.paste(tilted, (x, 60), tilted)

    # Uneven light: brightest off-centre, about 20% darker in the far corners.
    cx, cy = rng.uniform(0.3, 0.7), rng.uniform(0.25, 0.5)
    big = Image.radial_gradient("L").resize((canvas.width * 2, canvas.height * 2))
    left, top = int(canvas.width * (1 - cx)), int(canvas.height * (1 - cy))
    light = big.crop((left, top, left + canvas.width, top + canvas.height))
    light = light.point(lambda v: 255 - min(v, 255) * 50 // 255)
    canvas = ImageChops.multiply(canvas, Image.merge("RGB", (light, light, light)))

    noise = Image.frombytes("L", canvas.size, rng.randbytes(canvas.width * canvas.height))
    noise = noise.point(lambda v: v * 17 // 256)  # 0..16
    canvas = ImageChops.add(canvas, Image.merge("RGB", (noise, noise, noise)), scale=1.0, offset=-8)
    return canvas.filter(ImageFilter.GaussianBlur(0.7))


def render_receipt(receipt: Receipt, path: Path, seed: int) -> None:
    rows = de_receipt_rows(receipt) if receipt.language == "de" else it_receipt_rows(receipt)
    photo(paper(rows), seed).save(path, format="PNG")


# --- self-checks -------------------------------------------------------------------------------


def cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def api_totals_problems(truth: dict, tolerance: Decimal = Decimal("0.02")) -> list[str]:
    """The API's TOTALS_MISMATCH check (api/src/domain/match.ts), so no truth file trips it."""
    problems = []
    lines = truth["lines"]
    for i, line in enumerate(lines, start=1):
        expected = cents(Decimal(line["quantity"]) * Decimal(line["unitPrice"]))
        if abs(expected - Decimal(line["netAmount"])) > tolerance:
            problems.append(
                f"line {i}: {line['quantity']} x {line['unitPrice']} is {expected}, not {line['netAmount']}"
            )
    net = sum((Decimal(line["netAmount"]) for line in lines), Decimal("0"))
    if abs(net - Decimal(truth["netTotal"])) > tolerance:
        problems.append(f"lines add up to {net}, netTotal is {truth['netTotal']}")
    by_rate: dict[Decimal, Decimal] = {}
    for line in lines:
        rate = Decimal(line["vatRate"])
        by_rate[rate] = by_rate.get(rate, Decimal("0")) + Decimal(line["netAmount"])
    vat = sum((cents(amount * rate / 100) for rate, amount in by_rate.items()), Decimal("0"))
    if abs(vat - Decimal(truth["vatTotal"])) > tolerance:
        problems.append(f"VAT on the lines is {vat}, vatTotal is {truth['vatTotal']}")
    if abs(Decimal(truth["netTotal"]) + Decimal(truth["vatTotal"]) - Decimal(truth["grossTotal"])) > tolerance:
        problems.append("net plus VAT is not gross")
    return problems


def check_vat_id(vat_id: str) -> None:
    if vat_id.startswith("DE"):
        assert german_vat_id_valid(vat_id), f"invalid USt-IdNr {vat_id}"
    else:
        assert vat_id.startswith("IT") and partita_iva_valid(vat_id), f"invalid Partita IVA {vat_id}"


def self_check() -> None:
    """Fail before writing anything if an identifier or a sum in the samples is wrong."""
    for s in SUPPLIERS.values():
        check_vat_id(s["vat_id"])
        assert iban_valid(s["iban"]), f"invalid IBAN {s['iban']}"
        if s["iban"].startswith("IT"):
            assert italian_iban_valid(s["iban"]), f"invalid CIN in {s['iban']}"
    check_vat_id(IT_BUYER[-1])
    for shop in SHOPS.values():
        check_vat_id(shop["vat_id"])
    # The algorithms against identifiers with known-good check digits (format examples).
    assert partita_iva_valid("IT00743110157") and not partita_iva_valid("IT00743110158")
    assert italian_iban_valid("IT60X0542811101000000123456")

    for case in CASES:
        assert not api_totals_problems(case.truth()), (case.id, api_totals_problems(case.truth()))
    for r in RECEIPTS:
        truth = r.truth()
        groups = r.vat_groups
        assert sum(g for g, _, _ in groups.values()) == r.gross_total, r.id
        assert all(net + vat == g for g, net, vat in groups.values()), r.id
        # The truth is the gross-to-net of the printed values: per rate, the line nets add up to
        # the printed net and VAT, and the totals are the printed ones.
        for rate, (_, net, _) in groups.items():
            line_net = sum(Decimal(x["netAmount"]) for x in truth["lines"] if Decimal(x["vatRate"]) == rate)
            assert line_net == net, (r.id, rate, line_net, net)
        assert Decimal(truth["grossTotal"]) == r.gross_total, r.id
        assert Decimal(truth["vatTotal"]) == sum(vat for _, _, vat in groups.values()), r.id
        assert Decimal(truth["netTotal"]) + Decimal(truth["vatTotal"]) == Decimal(truth["grossTotal"]), r.id
        assert all("E" not in x["unitPrice"] and not x["unitPrice"].endswith("0") for x in truth["lines"]), r.id
        assert not api_totals_problems(truth), (r.id, api_totals_problems(truth))


def write_truth(case_id: str, truth: dict) -> None:
    (OUT / f"{case_id}.json").write_text(json.dumps(truth, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    self_check()
    OUT.mkdir(exist_ok=True)
    manifest = []
    en_style = 0
    for case in CASES:
        render(case, OUT / f"{case.id}.pdf", en_style)
        if case.layout == "en-modern":
            en_style = (en_style + 1) % 3
        write_truth(case.id, case.truth())
        manifest.append(
            {
                "id": case.id,
                "file": f"{case.id}.pdf",
                "kind": "invoice",
                "language": LANGUAGE[case.layout],
                "rules": case.layout in RULES_LAYOUTS,
            }
        )
    for i, receipt in enumerate(RECEIPTS):
        render_receipt(receipt, OUT / f"{receipt.id}.png", seed=1000 + i)
        write_truth(receipt.id, receipt.truth())
        manifest.append(
            {
                "id": receipt.id,
                "file": f"{receipt.id}.png",
                "kind": "receipt",
                "language": receipt.language,
                "rules": False,
            }
        )
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(CASES)} invoices and {len(RECEIPTS)} receipts to {OUT}, and {MANIFEST.name}")


if __name__ == "__main__":
    main()
