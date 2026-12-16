"""Gross to net for documents that print prices including VAT (till receipts).

The contract holds net prices, but a receipt prints gross ones. The model records what is printed
and this module converts, because arithmetic is code's job, not the model's. The algorithm is fixed
(the evals build their ground truth from the same spec), so change it only together with them:

- each line: net amount = gross amount * 100 / (100 + rate), to the cent; unit price likewise, to
  four places, trailing zeros dropped;
- each VAT rate: the VAT of the group is computed once from the printed gross sum, as a till does;
  the cent that per-line rounding loses or gains goes to the group's largest line, so the lines add
  up to the group's net exactly.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
UNIT = Decimal("0.0001")
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class GrossLine:
    unit_price: Decimal
    amount: Decimal
    vat_rate: Decimal


@dataclass(frozen=True)
class NetLine:
    unit_price: Decimal
    amount: Decimal


def round_half_up(value: Decimal, step: Decimal) -> Decimal:
    return value.quantize(step, rounding=ROUND_HALF_UP)


def plain(value: Decimal) -> Decimal:
    """Trailing zeros dropped without scientific notation: 12.5000 -> 12.5, 100.0000 -> 100."""
    return Decimal(format(value.normalize(), "f"))


def net_of(gross: Decimal, rate: Decimal, step: Decimal) -> Decimal:
    return round_half_up(gross * HUNDRED / (HUNDRED + rate), step)


def vat_of(gross: Decimal, rate: Decimal) -> Decimal:
    """The VAT contained in a gross amount, to the cent."""
    return round_half_up(gross * rate / (HUNDRED + rate), CENT)


def net_lines(lines: Sequence[GrossLine]) -> list[NetLine]:
    """Net unit prices and amounts for gross lines, in the same order."""
    amounts = [net_of(line.amount, line.vat_rate, CENT) for line in lines]
    for rate in dict.fromkeys(line.vat_rate for line in lines):
        group = [i for i, line in enumerate(lines) if line.vat_rate == rate]
        gross = sum((lines[i].amount for i in group), Decimal(0))
        net = gross - vat_of(gross, rate)
        largest = max(group, key=lambda i: lines[i].amount)  # max() keeps the first on a tie
        amounts[largest] += net - sum((amounts[i] for i in group), Decimal(0))
    return [
        NetLine(unit_price=plain(net_of(line.unit_price, line.vat_rate, UNIT)), amount=amount)
        for line, amount in zip(lines, amounts, strict=True)
    ]


def net_total(gross_total: Decimal, vat_total: Decimal, printed: Decimal | None) -> Decimal:
    """The printed net total, or gross minus VAT when the document prints none."""
    return printed if printed is not None else gross_total - vat_total
