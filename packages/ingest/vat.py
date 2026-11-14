"""Klient API białej listy VAT Ministerstwa Finansów.

Oficjalne API jest otwarte i NIE wymaga klucza:
  GET https://wl-api.mf.gov.pl/api/search/nip/{nip}?date=YYYY-MM-DD
  GET https://wl-api.mf.gov.pl/api/search/regon/{regon}?date=YYYY-MM-DD
  GET https://wl-api.mf.gov.pl/api/search/bank-account/{iban}?date=YYYY-MM-DD

Wyszukiwarka dla ludzi:
  https://www.podatki.gov.pl/wykaz-podatnikow-vat-wyszukiwarka

W MVP zapisujemy status VAT (czynny / zwolniony / niezatwierdzony),
nie przechowujemy numerów rachunków (IBAN) ani danych kontaktowych.
Pole MF_VAT_API_KEY w .env jest zarezerwowane na wypadek przyszłych zmian API.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from packages.ingest.http import client as http_client
from packages.ingest.identifiers import normalize_nip, normalize_regon, only_digits
from packages.ingest.redact import redact

BASE_URL = "https://wl-api.mf.gov.pl"


class VatAPIError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class VatNotFound(VatAPIError):
    pass


@dataclass
class VatResult:
    name: str
    nip: str
    status: str
    krs: str
    regon: str
    residence_address: str
    registration_legal_date: str | None
    raw: dict[str, Any]
    url: str
    queried_on: date


class VatClient:
    def __init__(self, base_url: str = BASE_URL, timeout: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        # Zarezerwowane: obecnie API nie wymaga klucza.
        self.api_key = os.environ.get("MF_VAT_API_KEY", "").strip()

    def search_by_nip(self, nip: str, on: date | None = None) -> VatResult:
        nip = normalize_nip(nip)
        if len(nip) != 10:
            raise VatAPIError(f"Niepoprawny NIP: {nip!r}")
        on = on or date.today()
        url = f"{self.base_url}/api/search/nip/{nip}"
        return self._search(url, {"date": on.isoformat()}, on)

    def search_by_regon(self, regon: str, on: date | None = None) -> VatResult:
        regon = normalize_regon(regon)
        if len(only_digits(regon)) not in (9, 14):
            raise VatAPIError(f"Niepoprawny REGON: {regon!r}")
        on = on or date.today()
        # Biała lista oczekuje zwykle 9-cyfrowego REGON-u.
        short = only_digits(regon)[:9]
        url = f"{self.base_url}/api/search/regon/{short}"
        return self._search(url, {"date": on.isoformat()}, on)

    def _search(self, url: str, params: dict[str, str], on: date) -> VatResult:
        headers = {}
        if self.api_key:
            # TODO: gdyby MF wprowadziło obowiązkowy klucz: przekażemy go tutaj.
            headers["Authorization"] = f"Bearer {self.api_key}"
        with http_client(timeout=self.timeout) as client:
            try:
                response = client.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                raise VatAPIError(f"Błąd sieci przy zapytaniu do białej listy VAT: {exc}") from exc

        if response.status_code == 404:
            raise VatNotFound(f"Brak podmiotu na białej liście VAT ({url}).", 404)
        if response.status_code != 200:
            raise VatAPIError(
                f"Biała lista VAT zwróciła {response.status_code}: {response.text[:300]}",
                response.status_code,
            )

        payload = redact(response.json())
        subject = (payload.get("result") or {}).get("subject") or {}
        if not subject:
            raise VatNotFound("API VAT nie zwróciło podmiotu.", 404)

        query_url = f"{url}?date={on.isoformat()}"
        return VatResult(
            name=subject.get("name") or "",
            nip=subject.get("nip") or "",
            status=subject.get("statusVat") or "",
            krs=subject.get("krs") or "",
            regon=subject.get("regon") or "",
            residence_address=subject.get("residenceAddress") or subject.get("workingAddress") or "",
            registration_legal_date=subject.get("registrationLegalDate"),
            raw=payload,
            url=query_url,
            queried_on=on,
        )
