from decimal import Decimal

from app.gross import GrossLine, NetLine, net_lines, net_total, plain


def lines(*rows: tuple[str, str, str]) -> list[GrossLine]:
    return [GrossLine(Decimal(price), Decimal(amount), Decimal(rate)) for price, amount, rate in rows]


def test_two_rates_on_a_german_receipt() -> None:
    # 7%: 3.98 + 2.49 = 6.47 gross, VAT 0.42, net 6.05. 19%: 11.90 + 2.97 = 14.87, VAT 2.37, net 12.50.
    got = net_lines(
        lines(("1.99", "3.98", "7"), ("2.49", "2.49", "7"), ("11.90", "11.90", "19"), ("0.99", "2.97", "19"))
    )
    assert got == [
        NetLine(Decimal("1.8598"), Decimal("3.72")),
        NetLine(Decimal("2.3271"), Decimal("2.33")),
        NetLine(Decimal("10"), Decimal("10.00")),
        NetLine(Decimal("0.8319"), Decimal("2.50")),
    ]


def test_the_rounding_difference_lands_on_the_largest_line() -> None:
    # Per line 0.08 + 0.08 + 0.17 = 0.33, but 0.40 gross holds 0.06 VAT, so the net is 0.34.
    got = net_lines(lines(("0.10", "0.10", "19"), ("0.20", "0.20", "19"), ("0.10", "0.10", "19")))
    assert [n.amount for n in got] == [Decimal("0.08"), Decimal("0.18"), Decimal("0.08")]
    assert sum(n.amount for n in got) == Decimal("0.34")


def test_on_a_tie_the_first_largest_line_takes_the_difference() -> None:
    # 0.08 * 3 = 0.24, but 0.30 gross holds 0.05 VAT, so the net is 0.25.
    got = net_lines(lines(("0.10", "0.10", "19"), ("0.10", "0.10", "19"), ("0.10", "0.10", "19")))
    assert [n.amount for n in got] == [Decimal("0.09"), Decimal("0.08"), Decimal("0.08")]


def test_italian_rates_are_grouped_separately() -> None:
    # 22%: 12.20 gross is exactly 10.00 net. 10%: 5.50 + 5.50 = 11.00, VAT 1.00, net 10.00.
    got = net_lines(lines(("12.20", "12.20", "22"), ("5.50", "5.50", "10"), ("2.75", "5.50", "10")))
    assert [(n.unit_price, n.amount) for n in got] == [
        (Decimal("10"), Decimal("10.00")),
        (Decimal("5"), Decimal("5.00")),
        (Decimal("2.5"), Decimal("5.00")),
    ]


def test_unit_prices_never_use_scientific_notation() -> None:
    assert str(plain(Decimal("100.0000"))) == "100"
    assert str(plain(Decimal("12.5000"))) == "12.5"


def test_net_total_is_printed_or_gross_minus_vat() -> None:
    assert net_total(Decimal("21.34"), Decimal("2.79"), None) == Decimal("18.55")
    assert net_total(Decimal("21.34"), Decimal("2.79"), Decimal("18.56")) == Decimal("18.56")  # as printed
