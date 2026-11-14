"""Normalizacja numerów KRS, NIP i REGON."""

from __future__ import annotations

import re

_DIGITS = re.compile(r"\D+")


def only_digits(value: str | None) -> str:
    if not value:
        return ""
    return _DIGITS.sub("", str(value))


def normalize_krs(value: str | None) -> str:
    """Numer KRS to zawsze 10 cyfr (z zerami wiodącymi)."""
    digits = only_digits(value)
    if not digits:
        return ""
    if len(digits) > 10:
        digits = digits[-10:]
    return digits.zfill(10)


def normalize_nip(value: str | None) -> str:
    digits = only_digits(value)
    return digits if len(digits) == 10 else digits


def normalize_regon(value: str | None) -> str:
    """REGON ma 9 albo 14 cyfr. Z API KRS często przychodzi 14-cyfrowy."""
    digits = only_digits(value)
    if len(digits) == 14 and digits.endswith("00000"):
        # często jednostka lokalna zerowa: krótki REGON też jest poprawny
        return digits
    return digits


def classify_identifier(value: str | None) -> tuple[str | None, str]:
    """Zgadnij typ identyfikatora z samego ciągu.

    Zwraca (rodzaj, znormalizowana wartość). rodzaj: krs / nip / regon / None.
    KRS i NIP mają po 10 cyfr, nie da się ich jednoznacznie odróżnić bez kontekstu,
    więc przy 10 cyfrach zwracamy rodzaj None (wyszukujemy po obu).
    """
    raw = (value or "").strip()
    digits = only_digits(raw)
    if not digits:
        return None, raw
    if len(digits) in (9, 14):
        return "regon", normalize_regon(digits)
    if len(digits) == 10:
        return None, digits
    return None, digits


# --- Sumy kontrolne i identyfikatory spoza Polski ---------------------------

_NIP_WEIGHTS = (6, 5, 7, 2, 3, 4, 5, 6, 7)
_REGON9_WEIGHTS = (8, 9, 2, 3, 4, 5, 6, 7)
_REGON14_WEIGHTS = (2, 4, 8, 5, 0, 9, 7, 3, 6, 1, 2, 4, 8)


def is_valid_nip(value: str | None) -> bool:
    """Suma kontrolna NIP (wagi 6,5,7,2,3,4,5,6,7; mod 11)."""
    digits = only_digits(value)
    if len(digits) != 10:
        return False
    checksum = sum(int(d) * w for d, w in zip(digits, _NIP_WEIGHTS)) % 11
    return checksum != 10 and checksum == int(digits[9])


def is_valid_regon(value: str | None) -> bool:
    """Suma kontrolna REGON 9- albo 14-cyfrowego (mod 11, 10 → 0)."""
    digits = only_digits(value)
    if len(digits) == 9:
        weights = _REGON9_WEIGHTS
    elif len(digits) == 14:
        weights = _REGON14_WEIGHTS
    else:
        return False
    checksum = sum(int(d) * w for d, w in zip(digits, weights)) % 11
    return (checksum % 10) == int(digits[-1])


_LEI_RE = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")


def normalize_lei(value: str | None) -> str:
    return re.sub(r"\s+", "", (value or "")).upper()


def is_valid_lei(value: str | None) -> bool:
    """LEI wg ISO 17442: 20 znaków, cyfry kontrolne ISO 7064 MOD 97-10."""
    lei = normalize_lei(value)
    if not _LEI_RE.match(lei):
        return False
    numeric = "".join(str(int(ch, 36)) for ch in lei)
    return int(numeric) % 97 == 1


# Kody państw obsługiwane przez VIES (EL = Grecja, XI = Irlandia Północna).
VIES_COUNTRIES = (
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "ES", "FI", "FR", "HR", "HU",
    "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK", "XI",
)
_EU_VAT_RE = re.compile(r"^([A-Z]{2})([0-9A-Z+*]{2,12})$")


def parse_eu_vat(value: str | None) -> tuple[str, str] | None:
    """„DE 811569869” → („DE”, „811569869”). Zwraca None, gdy to nie numer VAT-UE."""
    compact = re.sub(r"[\s.\-]", "", (value or "")).upper()
    match = _EU_VAT_RE.match(compact)
    if not match:
        return None
    country, number = match.groups()
    if country == "GR":
        country = "EL"
    if country not in VIES_COUNTRIES:
        return None
    if not any(ch.isdigit() for ch in number):
        return None
    return country, number


def detect_query(value: str | None) -> tuple[str, str]:
    """Auto-detekcja zapytania w wyszukiwarce.

    Zwraca (rodzaj, wartość). rodzaj: ``nip_or_krs`` (10 cyfr), ``regon``,
    ``lei``, ``eu_vat`` (wartość „KK:NUMER”), ``name``.
    Prefiks „PL” + 10 cyfr traktujemy jak NIP.
    """
    raw = (value or "").strip()
    if not raw:
        return "name", ""
    compact = re.sub(r"[\s\-]", "", raw)
    digits = only_digits(raw)
    if digits and compact == digits:
        if len(digits) == 10:
            return "nip_or_krs", digits
        if len(digits) in (9, 14):
            return "regon", digits
        if len(digits) < 10:
            # „28860”: skrócony numer KRS
            return "nip_or_krs", normalize_krs(digits)
        return "name", raw
    if is_valid_lei(compact):
        return "lei", normalize_lei(compact)
    eu = parse_eu_vat(compact)
    if eu:
        country, number = eu
        if country == "PL" and len(only_digits(number)) == 10 and number.isdigit():
            return "nip_or_krs", number
        return "eu_vat", f"{country}:{number}"
    return "name", raw
