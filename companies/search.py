"""Ujednolicona wyszukiwarka: lokalna baza + CEIDG + GLEIF (+ VIES dla VAT-UE).

1. Auto-detekcja zapytania: NIP/KRS (10 cyfr), REGON (9/14), LEI (20 znaków,
   ISO 17442), numer VAT-UE (np. „DE811569869”), w pozostałych przypadkach nazwa.
2. Numery idą do urzędowych rejestrów (BIR, KRS, CEIDG, GLEIF, VIES).
3. Nazwa: lokalna baza + CEIDG ``/firmy?nazwa=`` (jeśli jest token) + GLEIF
   ``filter[fulltext]`` (tylko podmioty z siedzibą w PL). BIR nie szuka po nazwie.
4. Wyniki są deduplikowane po NIP / KRS / REGON / LEI i mają plakietki źródeł.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.urls import reverse

from companies.models import Company
from packages.ingest.ceidg import CeidgClient, CeidgError, STATUS_LABELS, ceidg_enabled
from packages.ingest.gleif import GleifClient, GleifError, GleifNotFound
from packages.ingest.identifiers import detect_query, normalize_regon, only_digits
from packages.ingest.vies import ViesClient, ViesError

logger = logging.getLogger(__name__)

SOURCE_LABELS = {
    "local": "baza lokalna",
    "krs": "KRS",
    "bir": "REGON",
    "ceidg": "CEIDG",
    "gleif": "GLEIF",
    "vies": "VIES",
    "vat": "biała lista",
}


@dataclass
class SearchHit:
    name: str
    url: str
    nip: str = ""
    krs: str = ""
    regon: str = ""
    lei: str = ""
    city: str = ""
    legal_form: str = ""
    status: str = ""
    sources: list[str] = field(default_factory=list)
    is_local: bool = False
    is_external_link: bool = False

    def add_source(self, source: str) -> None:
        if source not in self.sources:
            self.sources.append(source)

    @property
    def source_labels(self) -> list[tuple[str, str]]:
        return [(s, SOURCE_LABELS.get(s, s)) for s in self.sources]

    @property
    def keys(self) -> set[str]:
        out = set()
        if self.nip:
            out.add(f"nip:{self.nip}")
        if self.krs:
            out.add(f"krs:{self.krs}")
        if self.regon:
            out.add(f"regon:{self.regon[:9]}")
        if self.lei:
            out.add(f"lei:{self.lei}")
        return out


@dataclass
class SearchOutcome:
    query: str
    kind: str
    hits: list[SearchHit] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    external_searched: bool = False
    ceidg_enabled: bool = False
    vies: dict | None = None


def hit_from_company(company: Company) -> SearchHit:
    sources = ["local"]
    if company.krs_snapshot_id:
        sources.append("krs")
    if company.bir_snapshot_id:
        sources.append("bir")
    if company.ceidg_snapshot_id:
        sources.append("ceidg")
    if company.gleif_snapshot_id:
        sources.append("gleif")
    status = ""
    if company.ceidg_status:
        status = STATUS_LABELS.get(company.ceidg_status, company.ceidg_status.lower())
    return SearchHit(
        name=company.name,
        url=company.get_absolute_url(),
        nip=company.nip or "",
        krs=company.krs or "",
        regon=company.regon or "",
        lei=company.lei or "",
        city=company.seat_city,
        legal_form=company.legal_form,
        status=status,
        sources=sources,
        is_local=True,
    )


class _Merger:
    def __init__(self) -> None:
        self.hits: list[SearchHit] = []
        self._index: dict[str, SearchHit] = {}

    def add(self, hit: SearchHit) -> None:
        existing = None
        for key in hit.keys:
            if key in self._index:
                existing = self._index[key]
                break
        if existing is None:
            self.hits.append(hit)
            existing = hit
        else:
            for source in hit.sources:
                existing.add_source(source)
            for attr in ("nip", "krs", "regon", "lei", "city", "legal_form", "status"):
                if not getattr(existing, attr) and getattr(hit, attr):
                    setattr(existing, attr, getattr(hit, attr))
        for key in existing.keys:
            self._index[key] = existing


def _cache_key(prefix: str, query: str) -> str:
    digest = hashlib.sha256(query.casefold().encode("utf-8")).hexdigest()[:32]
    return f"of:{prefix}:{digest}"


def _ceidg_name_hits(query: str) -> tuple[list[SearchHit], str]:
    key = _cache_key("ceidg", query)
    cached = cache.get(key)
    if cached is not None:
        return cached, ""
    try:
        firms, _count, _url = CeidgClient().search(name=query, limit=15)
    except CeidgError as exc:
        return [], str(exc)
    hits = []
    for firm in firms:
        if not firm.nip and not firm.regon:
            continue
        hits.append(
            SearchHit(
                name=firm.name,
                url=reverse("company-nip", args=[firm.nip]) if firm.nip else reverse("company-regon", args=[firm.regon]),
                nip=firm.nip,
                regon=normalize_regon(firm.regon),
                city=firm.city,
                legal_form="działalność gospodarcza (CEIDG)",
                status=firm.status_label,
                sources=["ceidg"],
            )
        )
    cache.set(key, hits, getattr(settings, "EXTERNAL_SEARCH_CACHE_SECONDS", 900))
    return hits, ""


def _gleif_name_hits(query: str) -> tuple[list[SearchHit], str]:
    key = _cache_key("gleif", query)
    cached = cache.get(key)
    if cached is not None:
        return cached, ""
    try:
        records = GleifClient().search_by_name(query, country="PL", limit=10)
    except GleifError as exc:
        return [], str(exc)
    hits = []
    for record in records:
        krs = record.krs
        if krs:
            # Nieznany lokalnie KRS: profil pobierze odpis z API KRS przy wejściu.
            url = reverse("company-krs", args=[krs]) + "?pobierz=1"
        else:
            url = reverse("company-lei", args=[record.lei])
        hits.append(
            SearchHit(
                name=record.legal_name,
                url=url,
                krs=krs,
                lei=record.lei,
                city=record.city.title() if record.city else "",
                status="LEI " + record.registration_status.lower() if record.registration_status else "",
                sources=["gleif"],
            )
        )
    cache.set(key, hits, getattr(settings, "EXTERNAL_SEARCH_CACHE_SECONDS", 900))
    return hits, ""


def unified_search(query: str, *, external: bool = True, local_limit: int = 25) -> SearchOutcome:
    """Wyszukiwanie po nazwie albo identyfikatorze z deduplikacją wyników.

    Numery (NIP/KRS/REGON) obsługuje dalej ``views._live_lookup``, tutaj
    zajmujemy się nazwą, LEI i numerami VAT-UE oraz scalaniem wyników.
    """
    from companies.services import search_local_companies

    kind, value = detect_query(query)
    external = external and getattr(settings, "EXTERNAL_SEARCH_ENABLED", True)
    outcome = SearchOutcome(query=query, kind=kind, ceidg_enabled=ceidg_enabled())
    merger = _Merger()

    if kind == "lei":
        for company in Company.objects.filter(lei=value):
            merger.add(hit_from_company(company))
        if not merger.hits and external:
            outcome.external_searched = True
            try:
                record = GleifClient().get(value)
            except GleifNotFound:
                record = None
            except GleifError as exc:
                outcome.errors.append(f"GLEIF: {exc}")
                record = None
            if record is not None:
                url = reverse("company-krs", args=[record.krs]) if record.krs else reverse("company-lei", args=[record.lei])
                merger.add(
                    SearchHit(
                        name=record.legal_name,
                        url=url,
                        krs=record.krs,
                        lei=record.lei,
                        city=record.city.title() if record.city else "",
                        status="LEI " + record.registration_status.lower(),
                        sources=["gleif"],
                    )
                )
        outcome.hits = merger.hits
        return outcome

    if kind == "eu_vat":
        country, number = value.split(":", 1)
        if external:
            outcome.external_searched = True
            try:
                result = ViesClient().check(country, number)
            except ViesError as exc:
                outcome.errors.append(f"VIES: {exc}")
            else:
                outcome.vies = {
                    "number": result.full_number,
                    "valid": result.valid,
                    "name": result.name,
                    "checked_at": result.request_date,
                    "url": result.url,
                }
        return outcome

    for company in search_local_companies(query, limit=local_limit):
        merger.add(hit_from_company(company))

    if kind == "name" and external and len(query.strip()) >= 3:
        outcome.external_searched = True
        if outcome.ceidg_enabled:
            hits, error = _ceidg_name_hits(query.strip())
            for hit in hits:
                merger.add(hit)
            if error:
                outcome.errors.append(f"CEIDG: {error}")
        else:
            outcome.notices.append("ceidg_disabled")
        hits, error = _gleif_name_hits(query.strip())
        for hit in hits:
            merger.add(hit)
        if error:
            outcome.errors.append(f"GLEIF: {error}")

    outcome.hits = merger.hits
    return outcome


def ceidg_token_help_url() -> str:
    return "https://www.biznes.gov.pl/pl/e-uslugi/00_9999_00"


def search_url(query: str) -> str:
    return f"{reverse('home')}?{urlencode({'q': query})}"
