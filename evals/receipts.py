"""The sample till receipts: one definition drives both the photo and its ground truth.

Receipts print GROSS prices: each line with VAT included, a VAT summary per rate and the total.
The extraction contract holds NET prices, so the truth is derived from the printed gross values
with one fixed rule (the extractor applies the same rule; see evals/README.md):

- per line at rate r: netAmount = round(gross * 100 / (100 + r), 0.01),
  unitPrice = round(gross unit price * 100 / (100 + r), 0.0001);
- per rate with gross sum G: VAT = round(G * r / (100 + r), 0.01), net = G - VAT, and the
  difference between that net and the sum of the line nets goes to the line with the largest
  gross amount (the first one on a tie);
- grossTotal is the printed total, vatTotal the sum of the VAT per rate, netTotal the difference.

Rounding is commercial (half up) throughout. Every shop, address and VAT ID is invented; the check
digits are valid.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
TEN_THOUSANDTH = Decimal("0.0001")
HUNDRED = Decimal("100")

SHOPS = {
    "werkhof": {
        "name": "Werkhof Baumarkt Rieger GmbH",
        "lines": ("Gersthofer Straße 140", "86156 Augsburg", "Tel. 0821 4471 300"),
        "vat_id": "DE315287466",
    },
    "hartl": {
        "name": "Tankstelle Hartl",
        "lines": ("Inh. Josef Hartl e.K.", "Bürgermeister-Wegele-Str. 3", "86167 Augsburg"),
        "vat_id": "DE294618733",
    },
    "colombo": {
        "name": "FERRAMENTA COLOMBO S.N.C.",
        "lines": ("di R. Colombo & C.", "Via Milano 58", "25126 Brescia (BS)"),
        "vat_id": "IT03901258768",
    },
    "fornace": {
        "name": "LA FORNACE EDILIZIA S.R.L.",
        "lines": ("Materiali per l'edilizia", "Via Industriale 12", "25016 Ghedi (BS)"),
        "vat_id": "IT06523810940",
    },
    "aurora": {
        "name": "BAR PASTICCERIA AURORA",
        "lines": ("di Benvenuti Aurora", "Piazza Vittoria 4", "25122 Brescia (BS)"),
        "vat_id": "IT02819370467",
    },
}


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def plain(value: Decimal) -> str:
    """Without trailing zeros and never in scientific notation: 2.5000 -> '2.5', 100.0 -> '100'."""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


@dataclass
class ReceiptLine:
    description: str
    unit_price: str  # gross, as printed
    vat_rate: str
    quantity: str = "1"
    unit: str = ""  # "kg" or "l" for weighed or metered goods, printed as "0,456 kg x 2,99"

    @property
    def gross(self) -> Decimal:
        return money(Decimal(self.quantity) * Decimal(self.unit_price))


@dataclass
class Receipt:
    id: str
    language: str  # de | it
    shop: str
    number: str
    issued: date
    time: str
    lines: list[ReceiptLine]
    payment: str  # how it was paid, printed at the bottom
    note: str = ""

    @property
    def gross_total(self) -> Decimal:
        return sum((line.gross for line in self.lines), Decimal("0"))

    @property
    def vat_groups(self) -> dict[Decimal, tuple[Decimal, Decimal, Decimal]]:
        """Rate -> (gross, net, VAT) in order of first appearance; VAT is printed exactly like this."""
        gross: dict[Decimal, Decimal] = {}
        for line in self.lines:
            rate = Decimal(line.vat_rate)
            gross[rate] = gross.get(rate, Decimal("0")) + line.gross
        out = {}
        for rate, g in gross.items():
            vat = money(g * rate / (HUNDRED + rate))
            out[rate] = (g, g - vat, vat)
        return out

    def net_lines(self) -> list[tuple[Decimal, Decimal]]:
        """(unit price, net amount) per line, by the gross-to-net rule in the module docstring."""
        result = []
        for line in self.lines:
            rate = Decimal(line.vat_rate)
            unit = (Decimal(line.unit_price) * HUNDRED / (HUNDRED + rate)).quantize(
                TEN_THOUSANDTH, rounding=ROUND_HALF_UP
            )
            result.append((unit, money(line.gross * HUNDRED / (HUNDRED + rate))))
        for rate, (_, net, _) in self.vat_groups.items():
            members = [i for i, line in enumerate(self.lines) if Decimal(line.vat_rate) == rate]
            diff = net - sum(result[i][1] for i in members)
            biggest = max(members, key=lambda i: (self.lines[i].gross, -i))  # first one on a tie
            unit, amount = result[biggest]
            result[biggest] = (unit, amount + diff)
        return result

    def truth(self) -> dict:
        """The expected extraction, in the contract's JSON shape (net prices)."""
        shop = SHOPS[self.shop]
        vat_total = sum((vat for _, _, vat in self.vat_groups.values()), Decimal("0"))
        return {
            "invoiceNumber": self.number,
            "invoiceDate": self.issued.isoformat(),
            "dueDate": None,
            "supplierName": shop["name"],
            "supplierVatId": shop["vat_id"],
            "supplierIban": None,
            "poNumber": None,
            "currency": "EUR",
            "lines": [
                {
                    "sku": None,
                    "description": line.description,
                    "quantity": line.quantity,
                    "unitPrice": plain(unit),
                    "vatRate": line.vat_rate,
                    "netAmount": str(amount),
                }
                for line, (unit, amount) in zip(self.lines, self.net_lines(), strict=True)
            ],
            "netTotal": str(self.gross_total - vat_total),
            "vatTotal": str(vat_total),
            "grossTotal": str(self.gross_total),
        }


D = date
L = ReceiptLine

RECEIPTS: list[Receipt] = [
    Receipt(
        "rcp-01-werkhof-baumarkt",
        "de",
        "werkhof",
        "4471",
        D(2026, 12, 12),
        "10:42",
        [
            L("Schrauben lose 4x40", "2.99", "19", "0.456", "kg"),
            L("Silikon transparent 310ml", "6.49", "19", "2"),
            L("Malerkrepp 38mm x 50m", "3.29", "19"),
            L("Arbeitshandschuhe Gr. 10", "4.99", "19"),
            L("Zimmerpflanze Ficus 12cm", "7.99", "7"),
        ],
        "EC-Karte",
        note="German DIY store: a weighed item (0,456 kg x 2,99) and two rates, 19% and 7%.",
    ),
    Receipt(
        "rcp-02-hartl-tankstelle",
        "de",
        "hartl",
        "18822",
        D(2026, 12, 13),
        "07:18",
        [
            L("Super E10 Säule 4", "1.799", "19", "42.37", "l"),
            L("Kaffee groß", "2.90", "19"),
            L("Laugenbrezel", "1.20", "7"),
        ],
        "BAR",
        note="Fuel by the litre at a three-decimal price, a coffee at 19% and a pretzel at 7%.",
    ),
    Receipt(
        "rcp-03-colombo-ferramenta",
        "it",
        "colombo",
        "0187-0042",
        D(2026, 12, 9),
        "16:05",
        [
            L("VITI TRUCIOLARE 4X40 CF.200", "5.90", "22", "2"),
            L("TASSELLI NYLON 8MM CF.50", "3.20", "22"),
            L("NASTRO ISOLANTE NERO", "1.50", "22", "3"),
            L("SILICONE ACETICO BIANCO", "4.80", "22"),
        ],
        "CONTANTI",
        note="Italian hardware store, documento commerciale, one rate (22%).",
    ),
    Receipt(
        "rcp-04-fornace-edilizia",
        "it",
        "fornace",
        "0312-0118",
        D(2026, 12, 10),
        "11:27",
        [
            L("CEMENTO 32,5R SACCO 25KG", "7.20", "22", "10"),
            L("SABBIA LAVATA SACCO 25KG", "4.10", "22", "4"),
            L("RETE ELETTROSALDATA 2X3M", "12.90", "22", "3"),
            L("PIATTO DOCCIA 80X120", "164.00", "10"),
        ],
        "CARTA DI CREDITO",
        note="Italian building supplier: 22% on materials, 10% on a renovation item.",
    ),
    Receipt(
        "rcp-05-aurora-bar",
        "it",
        "aurora",
        "0063-0215",
        D(2026, 12, 14),
        "08:09",
        [
            L("CAFFE'", "1.20", "10", "2"),
            L("CAPPUCCINO", "1.60", "10"),
            L("BRIOCHE CREMA", "1.40", "10", "3"),
            L("ACQUA NAT. 0,5L", "1.00", "10"),
            L("QUOTIDIANO", "1.70", "4"),
        ],
        "CONTANTI",
        note="Italian bar: food and drinks at 10%, a newspaper at 4%.",
    ),
]
