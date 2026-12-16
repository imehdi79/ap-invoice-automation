"""The sample invoices: one definition drives both the PDF and its ground truth.

Every company, VAT ID and IBAN here is invented (the check digits are valid). Suppliers, purchase
orders and goods receipts match the API's demo seed (api/src/db/seed.ts), so the same PDFs can be
uploaded to a running stack. Amounts are computed here, with commercial rounding, never typed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

SUPPLIERS = {
    "lindner": {
        "name": "Baustoffe Lindner GmbH",
        "street": "Industriestraße 12",
        "city": "86153 Augsburg",
        "vat_id": "DE287654324",
        "iban": "DE13720500004471230085",
    },
    "kontor": {
        "name": "Kontor Bürobedarf GmbH",
        "street": "Lindwurmstraße 88",
        "city": "80337 München",
        "vat_id": "DE814526379",
        "iban": "DE84370400445320130000",
    },
    "polarbyte": {
        "name": "Polar Byte IT GmbH",
        "street": "Speicherstraße 3",
        "city": "04109 Leipzig",
        "vat_id": "DE319402758",
        "iban": "DE09100100100284620118",
    },
    "brandt": {
        "name": "Elektro Brandt GmbH",
        "street": "Gewerbering 7",
        "city": "86368 Gersthofen",
        "vat_id": "DE265193841",
        "iban": "DE14760501011129384750",
    },
    # Italian supplier for the model-only invoice (layout it-fattura); not in the API's demo seed.
    "edilcorte": {
        "name": "Edilcorte Materiali S.r.l.",
        "street": "Via dell'Artigianato 21",
        "city": "25030 Castel Mella (BS)",
        "vat_id": "IT04182370959",
        "iban": "IT88B0348254620000000418273",
    },
}

BUYER = ("Neubau Süd GmbH", "Kirchstraße 5", "86150 Augsburg")
IT_BUYER = ("Ristrutturazioni Ponte S.r.l.", "Via San Faustino 9", "25122 Brescia (BS)", "IT05276140836")

CENT = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Line:
    sku: str | None
    description: str
    quantity: str
    unit_price: str
    vat_rate: str = "19"
    unit: str = ""  # printed after the quantity on some layouts, e.g. "Stk."

    @property
    def net(self) -> Decimal:
        return money(Decimal(self.quantity) * Decimal(self.unit_price))


@dataclass
class Case:
    id: str
    layout: str  # de-classic | de-compact | en-modern | it-fattura
    supplier: str
    number: str
    invoice_date: date
    due_date: date | None
    po_number: str | None
    lines: list[Line]
    note: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def vat_by_rate(self) -> dict[Decimal, tuple[Decimal, Decimal]]:
        """Rate -> (net base, VAT), VAT rounded once per rate as German invoices do."""
        out: dict[Decimal, Decimal] = {}
        for line in self.lines:
            rate = Decimal(line.vat_rate)
            out[rate] = out.get(rate, Decimal("0")) + line.net
        return {rate: (base, money(base * rate / 100)) for rate, base in out.items()}

    @property
    def net_total(self) -> Decimal:
        return sum((line.net for line in self.lines), Decimal("0"))

    @property
    def vat_total(self) -> Decimal:
        return sum((vat for _, vat in self.vat_by_rate.values()), Decimal("0"))

    @property
    def gross_total(self) -> Decimal:
        return self.net_total + self.vat_total

    def truth(self) -> dict:
        """The expected extraction, in the contract's JSON shape."""
        s = SUPPLIERS[self.supplier]
        return {
            "invoiceNumber": self.number,
            "invoiceDate": self.invoice_date.isoformat(),
            "dueDate": self.due_date.isoformat() if self.due_date else None,
            "supplierName": s["name"],
            "supplierVatId": s["vat_id"],
            "supplierIban": s["iban"],
            "poNumber": self.po_number,
            "currency": "EUR",
            "lines": [
                {
                    "sku": line.sku,
                    "description": line.description,
                    "quantity": line.quantity,
                    "unitPrice": line.unit_price,
                    "vatRate": line.vat_rate,
                    "netAmount": str(line.net),
                }
                for line in self.lines
            ],
            "netTotal": str(self.net_total),
            "vatTotal": str(self.vat_total),
            "grossTotal": str(self.gross_total),
        }


D = date

CASES: list[Case] = [
    Case(
        "inv-01-lindner-clean",
        "de-classic",
        "lindner",
        "RE-2026-1187",
        D(2026, 12, 8),
        D(2027, 1, 7),
        "PO-2026-0101",
        [
            Line("ZE-4250", "Zement CEM II 25 kg", "40", "6.90"),
            Line("FL-6060", "Feinsteinzeug 60x60 grau", "120", "24.50"),
            Line("KL-0025", "Fliesenkleber flexibel 25 kg", "30", "18.75"),
        ],
        note="Bills PO-2026-0101 exactly; everything was received.",
        tags=["demo", "matches"],
    ),
    Case(
        "inv-02-lindner-boards",
        "de-classic",
        "lindner",
        "RE-2026-1203",
        D(2026, 12, 9),
        D(2027, 1, 8),
        "PO-2026-0102",
        [
            Line("DA-1200", "Dämmplatte EPS 035, 120 mm", "80", "11.20"),
            Line("PU-0750", "PU-Schaum 750 ml", "24", "7.40"),
        ],
        note="Bills 80 boards; only 50 have arrived. Clears once the rest is received.",
        tags=["demo", "quantity"],
    ),
    Case(
        "inv-03-lindner-copy",
        "de-classic",
        "lindner",
        "RE-2026-1187",
        D(2026, 12, 10),
        D(2027, 1, 9),
        "PO-2026-0101",
        [
            Line("ZE-4250", "Zement CEM II 25 kg", "40", "6.90"),
        ],
        note="Same supplier and invoice number as inv-01: a duplicate.",
        tags=["demo", "duplicate"],
    ),
    Case(
        "inv-04-kontor-toner",
        "de-compact",
        "kontor",
        "RE 2026.0412",
        D(2026, 12, 8),
        D(2027, 1, 7),
        "PO-2026-0201",
        [
            Line("PA-A4-500", "Kopierpapier A4 80 g, 500 Blatt", "20", "4.99", unit="Stk."),
            Line("TO-415-BK", "Toner TK-415 schwarz", "4", "94.50", unit="Stk."),
            Line("BU-BR-26", "Fachbuch Baurecht 2026", "1", "39.90", "7", unit="Stk."),
        ],
        note="Toner billed at 94.50 against 89.00 on the order; two VAT rates.",
        tags=["demo", "price"],
    ),
    Case(
        "inv-05-kontor-no-po",
        "de-compact",
        "kontor",
        "RE 2026.0433",
        D(2026, 12, 10),
        D(2027, 1, 9),
        None,
        [
            Line("OR-A4-BL", "Ordner A4 breit, blau", "10", "2.35", unit="Stk."),
            Line("HN-7676-12", "Haftnotizen 76x76 mm, 12er Pack", "3", "6.80", unit="Pck."),
        ],
        note="Small purchase without a purchase order.",
        tags=["no-po"],
    ),
    Case(
        "inv-06-polarbyte-services",
        "en-modern",
        "polarbyte",
        "INV-PB-2026-118",
        D(2026, 12, 9),
        D(2027, 1, 8),
        "PO-2026-0301",
        [
            Line("SV-WART-12", "Wartung Server und Netzwerk, Dezember 2026", "1", "450.00"),
            Line("LIC-OFF-25", "Office-Lizenzen, 25 Nutzer, Dezember 2026", "25", "11.70"),
        ],
        note="English layout, services against a purchase order.",
        tags=["demo", "matches"],
    ),
    Case(
        "inv-07-polarbyte-call-out",
        "en-modern",
        "polarbyte",
        "INV-PB-2026-121",
        D(2026, 12, 10),
        D(2026, 12, 24),
        None,
        [
            Line(None, "On-site support, network outage (hours)", "3", "95.00"),
        ],
        note="No purchase order and no article number.",
        tags=["demo", "no-po"],
    ),
    Case(
        "inv-08-brandt-unknown",
        "de-classic",
        "brandt",
        "EB-55120",
        D(2026, 12, 7),
        D(2026, 12, 21),
        None,
        [
            Line("PR-DGUV3", "Prüfung ortsveränderlicher Geräte (DGUV V3)", "1", "180.00"),
            Line("PR-PROT", "Prüfprotokoll je Gerät", "24", "2.50"),
        ],
        note="A supplier that is not on file.",
        tags=["demo", "unknown-supplier"],
    ),
    Case(
        "inv-09-lindner-decimals",
        "de-classic",
        "lindner",
        "RE-2026-1215",
        D(2026, 12, 10),
        D(2027, 1, 9),
        "PO-2026-0103",
        [
            Line("FL-6060", "Feinsteinzeug 60x60 grau", "12.5", "24.50", unit="m²"),
            Line("SC-0440", "Schrauben 4x40 verzinkt", "2000", "0.0125"),
        ],
        note="Fractional quantity and a four-decimal unit price.",
        tags=["formats"],
    ),
    Case(
        "inv-10-polarbyte-hardware",
        "en-modern",
        "polarbyte",
        "INV-PB-2026-140",
        D(2026, 12, 4),
        D(2027, 1, 3),
        None,
        [
            Line("FW-200", "Firewall appliance, 8 ports", "2", "1249.00"),
            Line(None, "Installation and configuration (hours)", "6", "95.00"),
        ],
        note="Thousands separators and a line without article number.",
        tags=["formats"],
    ),
    Case(
        "inv-11-kontor-subscription",
        "de-compact",
        "kontor",
        "RE 2026.0451",
        D(2026, 12, 3),
        D(2027, 1, 2),
        None,
        [
            Line("ZS-BW-27", "Fachzeitschrift Bauwelt, Jahresabo 2027", "1", "189.00", "7", unit="Stk."),
        ],
        note="Reduced VAT only.",
        tags=["formats"],
    ),
    Case(
        "inv-12-lindner-concrete",
        "de-classic",
        "lindner",
        "RE-2026-1240",
        D(2026, 12, 2),
        D(2027, 1, 1),
        "PO-2026-0104",
        [
            Line("BT-2530", "Transportbeton C25/30", "38.5", "132.00", unit="m³"),
            Line("PE-0001", "Pumpeneinsatz Autobetonpumpe", "1", "680.00"),
        ],
        note="Four-digit totals with thousands separators.",
        tags=["formats"],
    ),
    Case(
        "inv-13-edilcorte-fattura",
        "it-fattura",
        "edilcorte",
        "912/2026",
        D(2026, 12, 11),
        D(2027, 1, 10),
        "2026-118",
        [
            Line("CEM-325R", "Cemento Portland 32,5 R sacco 25 kg", "60", "6.35", "22", unit="sc"),
            Line("MF-0825", "Mattone forato 8x25x25", "450", "0.4120", "22", unit="pz"),
            Line("SB-04BB", "Sabbia lavata 0/4 big bag", "1.5", "48.00", "22", unit="t"),
            Line("PI-8021", "Porta interna laccata bianca 80x210", "2", "189.00", "10", unit="pz"),
        ],
        note="Italian supplier invoice: IVA 22% and 10%, decimal commas, the buyer's Partita IVA "
        "printed next to the supplier's. Model only; the rules baseline reads German and English.",
        tags=["model-only", "it"],
    ),
]
