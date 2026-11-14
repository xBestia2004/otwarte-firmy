"""Publiczne, bezpłatne REST API (tylko odczyt, JSON).

Zwykłe widoki Django, bez dodatkowych zależności. Limit zapytań per IP
(cache Django), CORS dla GET. Opis: docs/api.md.
"""

from __future__ import annotations

import time
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from companies.export import company_payload
from companies.models import Company
from companies.search import unified_search
from companies.services import fetch_and_store, fetch_and_store_by_identifier
from packages.ingest.bir import BirAPIError, BirNotFound
from packages.ingest.identifiers import normalize_krs, normalize_nip, only_digits
from packages.ingest.krs import KrsAPIError, KrsNotFound

API_VERSION = "1"


def _client_ip(request: HttpRequest) -> str:
    if getattr(settings, "API_TRUST_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "") or "unknown"


def _cors(response: HttpResponse) -> HttpResponse:
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    response["Access-Control-Allow-Headers"] = "Accept, Content-Type"
    response["Access-Control-Max-Age"] = "86400"
    return response


def _json(data, status: int = 200) -> JsonResponse:
    return _cors(JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False, "indent": 2}))


def _error(message: str, status: int) -> JsonResponse:
    return _json({"blad": message, "status": status}, status=status)


def api_view(view):
    """GET/OPTIONS + CORS + limit zapytań per IP (okno stałe w cache)."""

    @require_http_methods(["GET", "OPTIONS"])
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs):
        if request.method == "OPTIONS":
            return _cors(HttpResponse(status=204))
        limit = int(getattr(settings, "API_RATE_LIMIT", 60))
        window = int(getattr(settings, "API_RATE_WINDOW", 60))
        remaining = limit
        if limit > 0:
            bucket = int(time.time() // window)
            key = f"of:api:{_client_ip(request)}:{bucket}"
            cache.add(key, 0, window + 5)
            try:
                count = cache.incr(key)
            except ValueError:
                cache.set(key, 1, window + 5)
                count = 1
            remaining = max(0, limit - count)
            if count > limit:
                response = _error(
                    f"Przekroczono limit {limit} zapytań na {window} s z jednego adresu IP. Spróbuj za chwilę.",
                    429,
                )
                response["Retry-After"] = str(window - int(time.time()) % window)
                response["X-RateLimit-Limit"] = str(limit)
                response["X-RateLimit-Remaining"] = "0"
                return response
        response = view(request, *args, **kwargs)
        if limit > 0:
            response["X-RateLimit-Limit"] = str(limit)
            response["X-RateLimit-Remaining"] = str(remaining)
        return response

    return wrapper


def _live_enabled() -> bool:
    return bool(getattr(settings, "API_LIVE_LOOKUP", True))


def _company_response(request: HttpRequest, company: Company) -> JsonResponse:
    return _json({"wersja_api": API_VERSION, "wygenerowano": timezone.localtime().isoformat(), "firma": company_payload(company, request)})


@api_view
def index(request: HttpRequest) -> JsonResponse:
    return _json(
        {
            "nazwa": "Otwarte Firmy: publiczne API",
            "wersja_api": API_VERSION,
            "licencja_kodu": "AGPL-3.0",
            "dokumentacja": "docs/api.md w repozytorium projektu",
            "limit": {
                "zapytan": int(getattr(settings, "API_RATE_LIMIT", 60)),
                "okno_sekund": int(getattr(settings, "API_RATE_WINDOW", 60)),
            },
            "endpointy": {
                "firma_po_krs": request.build_absolute_uri(reverse("api-krs", args=["0000028860"])),
                "firma_po_nip": request.build_absolute_uri(reverse("api-nip", args=["7740001454"])),
                "firma_po_regon": request.build_absolute_uri(reverse("api-regon", args=["610188201"])),
                "szukaj": request.build_absolute_uri(reverse("api-search")) + "?q=orlen",
            },
        }
    )


@api_view
def firma_krs(request: HttpRequest, krs: str) -> JsonResponse:
    krs = normalize_krs(krs)
    if len(krs) != 10:
        return _error("Numer KRS ma 10 cyfr.", 400)
    company = Company.objects.filter(krs=krs).first()
    if company is None and _live_enabled():
        try:
            company = fetch_and_store(krs)
        except KrsNotFound:
            company = None
        except KrsAPIError as exc:
            return _error(f"Otwarte API KRS jest niedostępne: {exc}", 502)
    if company is None:
        return _error(f"Nie znaleziono podmiotu o numerze KRS {krs}.", 404)
    return _company_response(request, company)


def _by_identifier(request: HttpRequest, *, nip: str = "", regon: str = "") -> JsonResponse:
    if nip:
        company = Company.objects.filter(nip=nip).first()
    else:
        company = Company.objects.filter(regon__startswith=regon[:9]).first()
    if company is None and _live_enabled():
        try:
            company = fetch_and_store_by_identifier(nip=nip, regon=regon)
        except BirNotFound:
            company = None
        except (BirAPIError, KrsAPIError, KrsNotFound) as exc:
            return _error(f"Rejestr jest chwilowo niedostępny: {exc}", 502)
    if company is None:
        label = f"NIP {nip}" if nip else f"REGON {regon}"
        return _error(f"Nie znaleziono podmiotu ({label}).", 404)
    return _company_response(request, company)


@api_view
def firma_nip(request: HttpRequest, nip: str) -> JsonResponse:
    nip = normalize_nip(only_digits(nip))
    if len(nip) != 10:
        return _error("Numer NIP ma 10 cyfr.", 400)
    return _by_identifier(request, nip=nip)


@api_view
def firma_regon(request: HttpRequest, regon: str) -> JsonResponse:
    regon = only_digits(regon)
    if len(regon) not in (9, 14):
        return _error("Numer REGON ma 9 albo 14 cyfr.", 400)
    return _by_identifier(request, regon=regon)


@api_view
def szukaj(request: HttpRequest) -> JsonResponse:
    query = (request.GET.get("q") or "").strip()
    if len(query) < 2:
        return _error("Podaj parametr q (co najmniej 2 znaki).", 400)
    if len(query) > 255:
        return _error("Zapytanie jest za długie (max 255 znaków).", 400)
    external = request.GET.get("rejestry") == "1"
    outcome = unified_search(query, external=external)
    return _json(
        {
            "wersja_api": API_VERSION,
            "zapytanie": query,
            "rodzaj": outcome.kind,
            "rejestry_zewnetrzne": outcome.external_searched,
            "wyniki": [
                {
                    "nazwa": hit.name,
                    "krs": hit.krs or None,
                    "nip": hit.nip or None,
                    "regon": hit.regon or None,
                    "lei": hit.lei or None,
                    "miejscowosc": hit.city or None,
                    "status": hit.status or None,
                    "zrodla": hit.sources,
                    "url": request.build_absolute_uri(hit.url),
                }
                for hit in outcome.hits
            ],
            "vies": (
                {**outcome.vies, "checked_at": outcome.vies["checked_at"].isoformat() if outcome.vies.get("checked_at") else None}
                if outcome.vies
                else None
            ),
            "bledy": outcome.errors,
        }
    )
