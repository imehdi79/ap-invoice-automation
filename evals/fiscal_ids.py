"""Check digits for the invented VAT IDs and IBANs in the samples.

The generator asserts every identifier with these functions, so a typo in cases.py or receipts.py
fails loudly instead of producing a sample whose IDs no real validator would accept.
"""

from __future__ import annotations

import re

# Italian CIN: value of a character in an odd and in an even position (ABI + CAB + account number).
_CIN_ODD = [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]


def partita_iva_check_digit(first_ten: str) -> int:
    """Luhn-style: odd positions as they are, even positions doubled (minus 9 above 9)."""
    assert re.fullmatch(r"\d{10}", first_ten), first_ten
    total = 0
    for i, ch in enumerate(first_ten):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return (10 - total % 10) % 10


def partita_iva_valid(value: str) -> bool:
    """An Italian Partita IVA, with or without the IT prefix: 11 digits, the last a check digit."""
    digits = value.removeprefix("IT")
    return bool(re.fullmatch(r"\d{11}", digits)) and partita_iva_check_digit(digits[:10]) == int(digits[10])


def german_vat_id_check_digit(first_eight: str) -> int:
    """USt-IdNr: ISO 7064 MOD 11,10 over the eight digits after DE."""
    assert re.fullmatch(r"\d{8}", first_eight), first_eight
    product = 10
    for ch in first_eight:
        total = (int(ch) + product) % 10 or 10
        product = (2 * total) % 11
    check = 11 - product
    return 0 if check == 10 else check


def german_vat_id_valid(value: str) -> bool:
    return bool(re.fullmatch(r"DE\d{9}", value)) and german_vat_id_check_digit(value[2:10]) == int(value[10])


def italian_cin(abi: str, cab: str, account: str) -> str:
    """The check letter in front of an Italian BBAN."""
    total = 0
    for i, ch in enumerate(abi + cab + account):
        index = int(ch) if ch.isdigit() else ord(ch) - ord("A")
        total += _CIN_ODD[index] if i % 2 == 0 else index
    return chr(ord("A") + total % 26)


def iban(country: str, bban: str) -> str:
    """Prepend ISO 13616 check digits to a BBAN."""
    digits = "".join(str(int(ch, 36)) for ch in bban + country + "00")
    return f"{country}{98 - int(digits) % 97:02d}{bban}"


def iban_valid(value: str) -> bool:
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", value):
        return False
    digits = "".join(str(int(ch, 36)) for ch in value[4:] + value[:4])
    return int(digits) % 97 == 1


def italian_iban_valid(value: str) -> bool:
    """IBAN checksum plus the CIN letter of the Italian BBAN."""
    m = re.fullmatch(r"IT\d{2}([A-Z])(\d{5})(\d{5})([A-Z0-9]{12})", value)
    return bool(m) and iban_valid(value) and italian_cin(m[2], m[3], m[4]) == m[1]
