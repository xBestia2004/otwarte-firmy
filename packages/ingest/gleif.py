"""Klient GLEIF (Global Legal Entity Identifier Foundation): numery LEI.

Oficjalne, otwarte API JSON:API, bez klucza; dane na licencji CC0:
  https://api.gleif.org/api/v1/lei-records/{LEI}
  https://api.gleif.org/api/v1/lei-records?filter[entity.registeredAs]=0000028860
                                          &filter[entity.legalAddress.country]=PL
  https://api.gleif.org/api/v1/lei-records?filter[fulltext]=ORLEN
Dokumentacja: https://www.gleif.org/en/lei-data/gleif-api
Limit: 60 zapytań na minutę na klienta (dokumentacja GLEIF API).

W Polsce organem rejestracji dla KRS jest RA000484, pole ``registeredAs``
zawiera wtedy numer KRS (10 cyfr).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import httpx

from packages.ingest.http import client as http_client
from packages.ingest.identifiers import is_valid_lei, normalize_krs, normalize_lei

BASE_URL = "https://api.gleif.org/api/v1"
PUBLIC_RECORD_URL = "https://search.gleif.org/#/record/{lei}"
KRS_REGISTRATION_AUTHORITY = "RA000484"


class GleifError(Exception):
    pass


class GleifNotFound(GleifError):
    pass


@dataclass
class LeiRecord:
    lei: str
    legal_name: str
    registered_as: str
    registered_at: str
    country: str
    city: str
    entity_status: str
    registration_status: str
    next_renewal_date: str
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def url(self) -> str:
        return PUBLIC_RECORD_URL.format(lei=self.lei)

    @property
    def api_url(self) -> str:
        return f"{BASE_URL}/lei-records/{self.lei}"

    @property
    def krs(self) -> str:
        """Numer KRS, jeśli rekord jest zarejestrowany w polskim KRS."""
        if self.country == "PL" and self.registered_at == KRS_REGISTRATION_AUTHORITY and self.registered_as:
            digits = "".join(ch for ch in self.registered_as if ch.isdigit())
            if digits and len(digits) <= 10:
                return normalize_krs(digits)
        return ""


def parse_record(item: dict[str, Any]) -> LeiRecord:
    attrs = item.get("attributes") or {}
    entity = attrs.get("entity") or {}
    registration = attrs.get("registration") or {}
    legal_address = entity.get("legalAddress") or {}
    return LeiRecord(
        lei=attrs.get("lei") or item.get("id") or "",
        legal_name=(entity.get("legalName") or {}).get("name") or "",
        registered_as=entity.get("registeredAs") or "",
        registered_at=(entity.get("registeredAt") or {}).get("id") or "",
        country=legal_address.get("country") or "",
        city=legal_address.get("city") or "",
        entity_status=entity.get("status") or "",
        registration_status=registration.get("status") or "",
        next_renewal_date=(registration.get("nextRenewalDate") or "")[:10],
        raw=item,
    )


class GleifClient:
    def __init__(self, base_url: str | None = None, timeout: float = 15.0) -> None:
        self.base_url = (base_url or os.environ.get("GLEIF_API_URL") or BASE_URL).rstrip("/")
        self.timeout = timeout

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        with http_client(timeout=self.timeout) as client:
            try:
                response = client.get(url, params=params, headers={"Accept": "application/vnd.api+json"})
            except httpx.HTTPError as exc:
                raise GleifError(f"Błąd sieci przy zapytaniu do GLEIF: {exc}") from exc
        if response.status_code == 404:
            raise GleifNotFound("GLEIF nie zna tego numeru LEI.")
        if response.status_code != 200:
            raise GleifError(f"GLEIF zwrócił {response.status_code}: {response.text[:200]}")
        try:
            return response.json()
        except ValueError as exc:
            raise GleifError("GLEIF zwrócił niepoprawny JSON.") from exc

    def get(self, lei: str) -> LeiRecord:
        lei = normalize_lei(lei)
        if not is_valid_lei(lei):
            raise GleifNotFound("Niepoprawny numer LEI (suma kontrolna ISO 17442).")
        payload = self._get(f"/lei-records/{lei}")
        data = payload.get("data")
        if not data:
            raise GleifNotFound("GLEIF nie zna tego numeru LEI.")
        return parse_record(data)

    def find_by_krs(self, krs: str) -> LeiRecord | None:
        """LEI podmiotu z polskiego KRS (registeredAs = numer KRS)."""
        krs = normalize_krs(krs)
        if not krs:
            return None
        payload = self._get(
            "/lei-records",
            {
                "filter[entity.registeredAs]": krs,
                "filter[entity.legalAddress.country]": "PL",
                "page[size]": 5,
            },
        )
        records = [parse_record(item) for item in payload.get("data") or []]
        for record in records:
            if record.krs == krs:
                return record
        return records[0] if records else None

    def search_by_name(self, name: str, *, country: str | None = "PL", limit: int = 10) -> list[LeiRecord]:
        name = (name or "").strip()
        if len(name) < 3:
            return []
        params: dict[str, Any] = {"filter[fulltext]": name, "page[size]": max(1, min(limit, 50))}
        if country:
            params["filter[entity.legalAddress.country]"] = country
        payload = self._get("/lei-records", params)
        return [parse_record(item) for item in payload.get("data") or []]
