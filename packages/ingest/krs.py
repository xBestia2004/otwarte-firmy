"""Klient otwartego API KRS Ministerstwa Sprawiedliwości.

Dokumentacja / opis usługi:
  https://prs.ms.gov.pl/
  https://api-krs.ms.gov.pl/

Usługi (GET, JSON, bez klucza i bez rejestracji):

  /api/krs/OdpisAktualny/{krs}?rejestr={P|S}&format=json
  /api/krs/OdpisPelny/{krs}?rejestr={P|S}&format=json
  /api/Krs/Biuletyn/{RRRR-MM-DD}
  /api/Krs/BiuletynGodzinowy/{RRRR-MM-DD}?godzinaOd={HH}&godzinaDo={HH}

Rejestr P = przedsiębiorcy, S = stowarzyszenia, fundacje, SP ZOZ itd.
Dane osobowe w odpowiedzi są już maskowane przez MS; i tak usuwamy PESEL
oraz kontakty przed zapisem (patrz packages.ingest.redact).
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

import httpx

from packages.ingest.http import client as http_client
from packages.ingest.identifiers import normalize_krs
from packages.ingest.redact import redact

BASE_URL = "https://api-krs.ms.gov.pl"
Rejestr = Literal["P", "S"]


class KrsAPIError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class KrsNotFound(KrsAPIError):
    pass


class KrsClient:
    def __init__(self, base_url: str = BASE_URL, timeout: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        url = f"{self.base_url}{path}"
        with http_client(timeout=self.timeout) as client:
            try:
                response = client.get(url, params=params)
            except httpx.HTTPError as exc:
                raise KrsAPIError(f"Błąd sieci przy zapytaniu do API KRS: {exc}") from exc
        return response

    def fetch_odpis(
        self,
        krs: str,
        rejestr: Rejestr = "P",
        pelny: bool = False,
        try_other_register: bool = True,
    ) -> dict[str, Any]:
        """Pobierz odpis aktualny (domyślnie) albo pełny.

        Jeśli w podanym rejestrze nie ma podmiotu (404), próbuje drugiego
        rejestru, o ile try_other_register=True.
        Zwraca zredagowany JSON (bez PESEL-i i kontaktów).
        """
        krs = normalize_krs(krs)
        if len(krs) != 10:
            raise KrsAPIError(f"Niepoprawny numer KRS: {krs!r}")

        kind = "OdpisPelny" if pelny else "OdpisAktualny"
        path = f"/api/krs/{kind}/{krs}"
        params = {"rejestr": rejestr, "format": "json"}
        response = self._get(path, params)

        if response.status_code == 404 and try_other_register:
            other: Rejestr = "S" if rejestr == "P" else "P"
            params = {"rejestr": other, "format": "json"}
            response = self._get(path, params)
            rejestr = other

        if response.status_code == 404:
            raise KrsNotFound(f"Brak podmiotu KRS {krs} w rejestrach P i S.", 404)
        if response.status_code >= 500:
            raise KrsAPIError(
                f"API KRS zwróciło {response.status_code} (chwilowa niedostępność).",
                response.status_code,
            )
        if response.status_code != 200:
            raise KrsAPIError(
                f"API KRS zwróciło {response.status_code}: {response.text[:300]}",
                response.status_code,
            )

        data = response.json()
        data = redact(data)
        # Zapamiętaj, z którego rejestru i z jakiego URL-a pochodzi odpis.
        data["_meta"] = {
            "url": f"{self.base_url}{path}?rejestr={rejestr}&format=json",
            "rejestr": rejestr,
            "krs": krs,
            "pelny": pelny,
        }
        return data

    def fetch_odpis_aktualny(self, krs: str, rejestr: Rejestr = "P") -> dict[str, Any]:
        return self.fetch_odpis(krs, rejestr=rejestr, pelny=False)

    def fetch_odpis_pelny(self, krs: str, rejestr: Rejestr = "P") -> dict[str, Any]:
        return self.fetch_odpis(krs, rejestr=rejestr, pelny=True)

    def fetch_biuletyn(self, dzien: date) -> dict[str, Any]:
        """Lista numerów KRS, w których w danym dniu pojawiła się zmiana.

        Biuletyny są dostępne dla dat późniejszych niż 8 grudnia 2021 r.
        """
        path = f"/api/Krs/Biuletyn/{dzien.isoformat()}"
        response = self._get(path)
        if response.status_code != 200:
            raise KrsAPIError(
                f"Biuletyn KRS: HTTP {response.status_code}: {response.text[:300]}",
                response.status_code,
            )
        return response.json()

    @staticmethod
    def human_register_url(krs: str) -> str:
        """Publiczna wyszukiwarka odpisów (PDF): link „zobacz w rejestrze"."""
        krs = normalize_krs(krs)
        return f"https://wyszukiwarka-krs.ms.gov.pl/"

    @staticmethod
    def api_url(krs: str, rejestr: str = "P", pelny: bool = False) -> str:
        kind = "OdpisPelny" if pelny else "OdpisAktualny"
        return f"{BASE_URL}/api/krs/{kind}/{normalize_krs(krs)}?rejestr={rejestr}&format=json"
