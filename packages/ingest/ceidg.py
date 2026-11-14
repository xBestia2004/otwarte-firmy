"""Klient API CEIDG v3: Hurtownia danych CEIDG i Biznes.gov.pl (MRiT).

Źródło prawdy: oficjalna dokumentacja dla integratorów (v1.4, 27.11.2025)
oraz specyfikacja OpenAPI „API HD v3.json”:
  https://pliki.biznes.gov.pl/akademia/20260422/Dokumentacja_dla_integratorow_API_HD_v3.7z
  (starsza wersja PDF: https://pliki.biznes.gov.pl/akademia/20250117/
   HD%20CEIDG%20-%20API%20v3%20HD%20-%20Dokumentacja%20dla%20integrator%C3%B3w%20v1.1.pdf)

Endpointy (GET, nagłówek ``Authorization: Bearer <TOKEN JWT>``):
  PRODUKCJA: https://dane.biznes.gov.pl/api/ceidg/v3/
  TEST:      https://test-dane.biznes.gov.pl/api/ceidg/v3/
  /firmy?nip=..&regon=..&nazwa=..&miasto=..&pkd=..&status=..&page=..&limit=..
         - lista wpisów (parametry są listami; nazwa = „Nazwa firmy”)
  /firma?nip=..  /firma?regon=..  /firma/{id}  - szczegóły wpisu

Kody odpowiedzi: 200 OK, 204 brak danych, 400, 401 brak autoryzacji,
403 brak uprawnień, 404, 429 zbyt wiele zapytań, 500.
Limity: 50 zapytań / 3 min ORAZ 1000 zapytań / 60 min (po przekroczeniu
limitu 3-minutowego 180 s blokady liczonej od ostatniego żądania).

Token (bezpłatny): wniosek „Wniosek o dostęp do raportów CEIDG” w e-usłudze
https://www.biznes.gov.pl/pl/e-uslugi/00_9999_00 (logowanie np. Profilem
Zaufanym / mObywatelem, podpis zaufany lub kwalifikowany); token przychodzi
e-mailem od administratora biznes.gov.pl.

Prywatność (RODO): CEIDG to rejestr osób fizycznych. Przechowujemy tylko
nazwę firmy, NIP, REGON, status, daty, PKD oraz miejscowość / gminę /
powiat / województwo miejsca wykonywania działalności. NIE zapisujemy:
ulicy, numeru budynku i lokalu, kodu pocztowego, adresu do korespondencji,
telefonu, e-maila, adresu do doręczeń elektronicznych, obywatelstwa,
osobnych pól imię/nazwisko właściciela ani danych kuratorów/zarządców.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx

from packages.ingest.http import client as http_client
from packages.ingest.identifiers import normalize_regon, only_digits

PRODUKCJA_URL = "https://dane.biznes.gov.pl/api/ceidg/v3"
TEST_URL = "https://test-dane.biznes.gov.pl/api/ceidg/v3"
TOKEN_REQUEST_URL = "https://www.biznes.gov.pl/pl/e-uslugi/00_9999_00"
PUBLIC_SEARCH_URL = "https://www.biznes.gov.pl/pl/wyszukiwarka-firm/"

STATUS_LABELS = {
    "AKTYWNY": "aktywna",
    "WYKRESLONY": "wykreślona",
    "ZAWIESZONY": "zawieszona",
    "OCZEKUJE_NA_ROZPOCZECIE_DZIALANOSCI": "oczekuje na rozpoczęcie działalności",
    "WYLACZNIE_W_FORMIE_SPOLKI": "wyłącznie w formie spółki cywilnej",
}

# Jedyne pola adresu, które zostawiamy (poziom miejscowości).
_SAFE_ADDRESS_KEYS = ("miasto", "gmina", "powiat", "wojewodztwo", "kraj", "terc", "simc")
# Pola rekordu, które w ogóle trafiają do zrzutu źródła.
_SAFE_TOP_KEYS = (
    "id",
    "nazwa",
    "status",
    "numerStatusu",
    "dataRozpoczecia",
    "dataZawieszenia",
    "dataWznowienia",
    "dataZakonczenia",
    "dataWykreslenia",
    "rokPkd",
    "pkd",
    "pkdGlowny",
    "spolki",
    "link",
)


class CeidgError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class CeidgNotConfigured(CeidgError):
    """Brak CEIDG_API_TOKEN: funkcja wyłączona."""


class CeidgNotFound(CeidgError):
    pass


def ceidg_token() -> str:
    return (os.environ.get("CEIDG_API_TOKEN") or "").strip()


def ceidg_enabled() -> bool:
    return bool(ceidg_token())


def redact_ceidg(item: dict[str, Any]) -> dict[str, Any]:
    """Zostaw wyłącznie bezpieczne pola wpisu CEIDG (lista białych pól)."""
    out: dict[str, Any] = {k: item.get(k) for k in _SAFE_TOP_KEYS if k in item}
    address = item.get("adresDzialalnosci") or {}
    if isinstance(address, dict):
        out["adresDzialalnosci"] = {k: address.get(k) for k in _SAFE_ADDRESS_KEYS if address.get(k)}
    owner = item.get("wlasciciel") or {}
    if isinstance(owner, dict):
        # tylko identyfikatory działalności, bez imienia i nazwiska
        out["wlasciciel"] = {k: owner.get(k) for k in ("nip", "regon") if owner.get(k)}
    return out


@dataclass
class CeidgFirm:
    id: str
    name: str
    nip: str
    regon: str
    status: str
    started_on: date | None
    city: str
    commune: str
    county: str
    voivodeship: str
    pkd_primary: dict[str, str] | None
    pkd: list[dict[str, str]]
    link: str
    raw: dict[str, Any] = field(default_factory=dict)
    is_test: bool = False

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status.lower())

    @property
    def is_active(self) -> bool:
        return self.status == "AKTYWNY"


def _parse_date(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _format_pkd(code: str) -> str:
    """„6201Z” → „62.01.Z” (zapis jak w KRS)."""
    raw = (code or "").replace(".", "").strip().upper()
    if len(raw) == 5 and raw[:4].isdigit():
        return f"{raw[:2]}.{raw[2:4]}.{raw[4]}"
    return code or ""


def parse_firm(item: dict[str, Any], *, is_test: bool = False) -> CeidgFirm:
    safe = redact_ceidg(item)
    address = safe.get("adresDzialalnosci") or {}
    owner = safe.get("wlasciciel") or {}
    pkd_primary_raw = item.get("pkdGlowny") or None
    pkd_primary = None
    if isinstance(pkd_primary_raw, dict) and pkd_primary_raw.get("kod"):
        pkd_primary = {"code": _format_pkd(pkd_primary_raw["kod"]), "description": pkd_primary_raw.get("nazwa") or ""}
    pkd: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in item.get("pkd") or []:
        if not isinstance(entry, dict) or not entry.get("kod"):
            continue
        code = _format_pkd(entry["kod"])
        if code in seen:
            continue
        seen.add(code)
        pkd.append({"code": code, "description": entry.get("nazwa") or ""})
    status = item.get("status")
    if isinstance(status, dict):  # na wszelki wypadek, gdyby API zwracało obiekt
        status = status.get("nazwa") or status.get("kod") or ""
    return CeidgFirm(
        id=str(item.get("id") or ""),
        name=(item.get("nazwa") or "").strip(),
        nip=only_digits(owner.get("nip")),
        regon=normalize_regon(owner.get("regon")),
        status=(status or "").upper(),
        started_on=_parse_date(item.get("dataRozpoczecia")),
        city=address.get("miasto") or "",
        commune=address.get("gmina") or "",
        county=address.get("powiat") or "",
        voivodeship=(address.get("wojewodztwo") or "").upper(),
        pkd_primary=pkd_primary,
        pkd=pkd,
        link=item.get("link") or "",
        raw=safe,
        is_test=is_test,
    )


class CeidgClient:
    """Minimalny klient /firmy i /firma. Bez tokenu rzuca CeidgNotConfigured."""

    # Dokumentacja zaleca ~3,6 s odstępu między zapytaniami, by nie wpaść w blokadę.
    MIN_INTERVAL = 3.6
    _last_call = 0.0

    def __init__(self, token: str | None = None, env: str | None = None, timeout: float = 20.0) -> None:
        self.token = (token if token is not None else ceidg_token()).strip()
        env = (env if env is not None else os.environ.get("CEIDG_ENV", "")).strip().lower()
        self.is_test = env in {"test", "testowe"}
        self.base_url = TEST_URL if self.is_test else PRODUKCJA_URL
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _get(self, path: str, params: list[tuple[str, str]] | None = None) -> tuple[dict[str, Any] | None, str]:
        if not self.token:
            raise CeidgNotConfigured(
                "Wyszukiwanie w CEIDG jest wyłączone, brak CEIDG_API_TOKEN w .env."
            )
        url = f"{self.base_url}{path}"
        wait = self.MIN_INTERVAL - (time.monotonic() - CeidgClient._last_call)
        if 0 < wait <= self.MIN_INTERVAL and os.environ.get("CEIDG_THROTTLE", "1") == "1":
            time.sleep(wait)
        CeidgClient._last_call = time.monotonic()
        with http_client(timeout=self.timeout) as client:
            try:
                response = client.get(url, params=params, headers={"Authorization": f"Bearer {self.token}"})
            except httpx.HTTPError as exc:
                raise CeidgError(f"Błąd sieci przy zapytaniu do CEIDG: {exc}") from exc
        public_url = str(response.request.url) if response.request else url
        if response.status_code == 204:
            return None, public_url
        if response.status_code == 401:
            raise CeidgError("CEIDG: brak autoryzacji, sprawdź CEIDG_API_TOKEN.", 401)
        if response.status_code == 403:
            raise CeidgError("CEIDG: token nie ma uprawnień do tego zasobu.", 403)
        if response.status_code == 404:
            return None, public_url
        if response.status_code == 429:
            raise CeidgError("CEIDG: przekroczony limit zapytań (50 / 3 min, 1000 / h). Spróbuj później.", 429)
        if response.status_code != 200:
            raise CeidgError(f"CEIDG zwrócił {response.status_code}.", response.status_code)
        try:
            return response.json(), public_url
        except ValueError as exc:
            raise CeidgError("CEIDG zwrócił niepoprawny JSON.") from exc

    def search(
        self,
        *,
        name: str = "",
        nip: str = "",
        regon: str = "",
        city: str = "",
        pkd: str = "",
        statuses: tuple[str, ...] = (),
        limit: int = 10,
        page: int = 1,
    ) -> tuple[list[CeidgFirm], int, str]:
        """GET /firmy: zwraca (wpisy, liczba wszystkich, adres zapytania bez tokenu)."""
        params: list[tuple[str, str]] = []
        if name:
            params.append(("nazwa", name.strip()))
        if nip:
            params.append(("nip", only_digits(nip)))
        if regon:
            params.append(("regon", only_digits(regon)))
        if city:
            params.append(("miasto", city.strip()))
        if pkd:
            params.append(("pkd", pkd.replace(".", "").strip().upper()))
        for status in statuses:
            params.append(("status", status))
        if not params:
            raise ValueError("Podaj przynajmniej jedno kryterium wyszukiwania CEIDG.")
        params.append(("limit", str(max(1, min(limit, 50)))))
        params.append(("page", str(max(page, 0))))
        payload, url = self._get("/firmy", params)
        if not payload:
            return [], 0, url
        firms = [parse_firm(item, is_test=self.is_test) for item in payload.get("firmy") or []]
        return firms, int(payload.get("count") or len(firms)), url

    def get_by_nip(self, nip: str) -> tuple[CeidgFirm, str]:
        return self._get_one([("nip", only_digits(nip))])

    def get_by_regon(self, regon: str) -> tuple[CeidgFirm, str]:
        return self._get_one([("regon", only_digits(regon))])

    def _get_one(self, params: list[tuple[str, str]]) -> tuple[CeidgFirm, str]:
        payload, url = self._get("/firma", params)
        items = (payload or {}).get("firma") or []
        if isinstance(items, dict):
            items = [items]
        if not items:
            raise CeidgNotFound("Brak wpisu w CEIDG.", 404)
        firms = [parse_firm(item, is_test=self.is_test) for item in items]
        # Kilka wpisów dla jednego NIP (np. wykreślone historyczne): preferuj aktywny.
        firms.sort(key=lambda f: (not f.is_active, f.status == "WYKRESLONY"))
        return firms[0], url
