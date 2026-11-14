"""Klient VIES (Komisja Europejska): weryfikacja numerów VAT-UE.

Oficjalne, otwarte REST API „VIES on-the-Web” (bez klucza):
  POST https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number
       body: {"countryCode": "PL", "vatNumber": "7740001454"}
  GET  https://ec.europa.eu/taxation_customs/vies/rest-api/check-status

Kontrakt (Swagger 2.0) opublikowany przez KE:
  https://ec.europa.eu/assets/taxud/vow-information/swagger_publicVAT.yaml
Strona dla ludzi: https://ec.europa.eu/taxation_customs/vies/

Błędy zwracane są jako {"actionSucceed": false, "errorWrappers": [{"error": "MS_UNAVAILABLE"}]}
(np. INVALID_INPUT, MS_UNAVAILABLE, MS_MAX_CONCURRENT_REQ, SERVICE_UNAVAILABLE, TIMEOUT).

Prywatność: dla osób fizycznych (JDG) VIES potrafi zwrócić adres, który bywa
adresem zamieszkania, zapis adresu decyduje warstwa ``companies.services``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from packages.ingest.http import client as http_client
from packages.ingest.identifiers import VIES_COUNTRIES
from packages.ingest.redact import redact

BASE_URL = "https://ec.europa.eu/taxation_customs/vies/rest-api"
PUBLIC_URL = "https://ec.europa.eu/taxation_customs/vies/"

ERROR_MESSAGES = {
    "INVALID_INPUT": "VIES odrzucił numer jako niepoprawny.",
    "MS_UNAVAILABLE": "Rejestr VAT tego państwa członkowskiego jest chwilowo niedostępny w VIES.",
    "MS_MAX_CONCURRENT_REQ": "Rejestr państwa członkowskiego ma teraz zbyt wiele zapytań, spróbuj za chwilę.",
    "GLOBAL_MAX_CONCURRENT_REQ": "VIES ma teraz zbyt wiele zapytań, spróbuj za chwilę.",
    "SERVICE_UNAVAILABLE": "Usługa VIES jest chwilowo niedostępna.",
    "TIMEOUT": "Rejestr państwa członkowskiego nie odpowiedział na czas.",
}


class ViesError(Exception):
    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ViesResult:
    country_code: str
    vat_number: str
    valid: bool
    name: str
    address: str
    request_date: datetime | None
    url: str
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def full_number(self) -> str:
        return f"{self.country_code}{self.vat_number}"


def _clean(value: Any) -> str:
    text = (value or "").strip() if isinstance(value, str) else ""
    return "" if text in {"---", "-"} else text


class ViesClient:
    def __init__(self, base_url: str | None = None, timeout: float = 20.0) -> None:
        self.base_url = (base_url or os.environ.get("VIES_API_URL") or BASE_URL).rstrip("/")
        self.timeout = timeout

    def check(self, country_code: str, vat_number: str) -> ViesResult:
        country = (country_code or "").upper()
        if country == "GR":
            country = "EL"
        if country not in VIES_COUNTRIES:
            raise ViesError(f"VIES nie obsługuje kodu kraju „{country}”.", "INVALID_INPUT")
        number = "".join(ch for ch in (vat_number or "").upper() if ch.isalnum() or ch in "+*")
        if number.startswith(country):
            number = number[len(country):]
        if not number:
            raise ViesError("Pusty numer VAT.", "INVALID_INPUT")

        url = f"{self.base_url}/check-vat-number"
        with http_client(timeout=self.timeout) as client:
            try:
                response = client.post(url, json={"countryCode": country, "vatNumber": number})
            except httpx.HTTPError as exc:
                raise ViesError(f"Błąd sieci przy zapytaniu do VIES: {exc}", "NETWORK") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise ViesError(f"VIES zwrócił niepoprawną odpowiedź ({response.status_code}).") from exc

        if response.status_code != 200 or payload.get("actionSucceed") is False:
            errors = payload.get("errorWrappers") or []
            code = (errors[0].get("error") if errors else "") or f"HTTP_{response.status_code}"
            raise ViesError(ERROR_MESSAGES.get(code, f"VIES zwrócił błąd {code}."), code)

        request_date = None
        if payload.get("requestDate"):
            try:
                request_date = datetime.fromisoformat(payload["requestDate"].replace("Z", "+00:00"))
            except ValueError:
                request_date = None

        return ViesResult(
            country_code=payload.get("countryCode") or country,
            vat_number=payload.get("vatNumber") or number,
            valid=bool(payload.get("valid")),
            name=_clean(payload.get("name")),
            address=_clean(payload.get("address")),
            request_date=request_date,
            url=PUBLIC_URL,
            raw=redact(payload),
        )
