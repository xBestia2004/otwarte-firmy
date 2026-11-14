"""Redakcja danych wrażliwych z surowych odpowiedzi rejestrów.

Zgodnie z założeniami projektu NIE przechowujemy PESEL-i, telefonów,
e-maili ani (w MVP) numerów rachunków z białej listy VAT.
Redakcja działa rekurencyjnie na dict/list, zanim JSON trafi do bazy.

Uwaga: otwarte API KRS czasem wstawia numer PESEL *w treści opisu*
(np. rodzaj prokury: „… (PESEL: 82072702620)”). Dlatego czyscimy
także dowolne napisy, nie tylko pole o nazwie „pesel”.
"""

from __future__ import annotations

import re
from typing import Any

# Klucze, których wartości zamieniamy na None (zostawiamy klucz, by widać było redakcję).
_NULLIFY_KEYS = {"pesel"}

# Klucze usuwane w całości (kontakty, IBAN-y).
_DROP_SUBSTRINGS = (
    "pocztyelektronicznej",
    "email",
    "e-mail",
    "telefon",
    "phone",
    "fax",
    "accountnumbers",
    "nrtelefonu",
    "numertel",
)

# „(PESEL: 82072702620)” albo „PESEL 77041602214” w wolnym tekście.
_PESEL_IN_TEXT = re.compile(
    r"\(?\s*PESEL\s*[:.]?\s*[0-9*]{6,11}\s*\)?",
    flags=re.IGNORECASE,
)
# Na wszelki wypadek: 11 cyfr tuż po słowie PESEL już wyżej; tu nic więcej nie ruszamy,
# żeby nie wyciąć np. numeru KRS.


def _should_drop(key: str) -> bool:
    kl = key.lower()
    return any(s in kl for s in _DROP_SUBSTRINGS)


def _should_nullify(key: str) -> bool:
    kl = key.lower()
    return kl in _NULLIFY_KEYS or "pesel" in kl


def redact_text(value: str) -> str:
    """Usuń wzmianki o numerze PESEL z dowolnego napisu."""
    cleaned = _PESEL_IN_TEXT.sub("", value)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" +\n", "\n", cleaned)
    return cleaned.strip()


def redact(obj: Any) -> Any:
    """Zwraca kopię struktury bez PESEL-i i danych kontaktowych."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if _should_drop(key):
                continue
            if _should_nullify(key):
                out[key] = None
            else:
                out[key] = redact(value)
        return out
    if isinstance(obj, list):
        return [redact(item) for item in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


# Pola adresu ulicznego i imion z raportów BIR osoby fizycznej (CEIDG).
# Dla typów F/LF nie przechowujemy ulicy, numeru, kodu pocztowego ani osobnych
# pól imię/nazwisko (nazwa działalności zostaje w polu Nazwa / company.name).
_SOLE_TRADER_DROP_SUBSTRINGS = (
    "ulica",
    "numernieruchomosci",
    "numerlokalu",
    "nietypowemiejsce",
    "kodpocztowy",
    "miejscowoscpoczty",
    "fiz_imie",
    "fiz_nazwisko",
    "lokfiz_imie",
    "lokfiz_nazwisko",
)


def redact_sole_trader(obj: Any) -> Any:
    """Dodatkowa redakcja adresu zamieszkania / lokalu osoby fizycznej z BIR."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            kl = key.lower().replace("_", "")
            if any(s.replace("_", "") in kl for s in _SOLE_TRADER_DROP_SUBSTRINGS):
                continue
            # Krótkie klucze z DaneSzukajPodmioty.
            if key in {"Ulica", "NrNieruchomosci", "NrLokalu", "KodPocztowy", "MiejscowoscPoczty"}:
                continue
            out[key] = redact_sole_trader(value)
        return out
    if isinstance(obj, list):
        return [redact_sole_trader(item) for item in obj]
    return obj
