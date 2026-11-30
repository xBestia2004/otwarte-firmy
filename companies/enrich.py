"""Uzupełnianie profilu o dane z CEIDG, VIES i GLEIF.

Każda funkcja jest „miękka”: błąd zewnętrznego API nie przerywa zapisu
podmiotu, zwracamy None / False i logujemy ostrzeżenie. Każdy odczyt
zostawia SourceSnapshot z adresem źródła i datą pobrania.
"""

from __future__ import annotations

import logging
from datetime import date

from django.db import transaction
from django.utils import timezone

from companies.models import Company, PkdCode, SourceSnapshot
from packages.ingest.ceidg import PUBLIC_SEARCH_URL as CEIDG_PUBLIC_SEARCH_URL
from packages.ingest.ceidg import (
    CeidgClient,
    CeidgError,
    CeidgFirm,
    CeidgNotConfigured,
    CeidgNotFound,
    ceidg_enabled,
)
from packages.ingest.gleif import GleifClient, GleifError, GleifNotFound, LeiRecord
from packages.ingest.identifiers import is_valid_nip, only_digits
from packages.ingest.vies import ViesClient, ViesError, ViesResult

logger = logging.getLogger(__name__)

CEIDG_LEGAL_FORM = "osoba fizyczna prowadząca działalność gospodarczą (CEIDG)"


# --------------------------------------------------------------------- VIES
def persist_vies(company: Company, result: ViesResult, *, note: str = "") -> SourceSnapshot:
    raw = dict(result.raw)
    if company.is_natural_person:
        # adres i nazwa z VIES u osoby fizycznej mogą wskazywać miejsce zamieszkania
        raw.pop("address", None)
        raw.pop("name", None)
        raw.pop("traderStreet", None)
        raw.pop("traderPostalCode", None)
    snapshot = SourceSnapshot.objects.create(
        company=company,
        source=SourceSnapshot.Source.VIES,
        retrieved_at=result.request_date or timezone.now(),
        url=result.url,
        raw=raw,
        note=(f"{note} " if note else "") + f"Numer VAT-UE {result.full_number}.",
    )
    company.vies_valid = result.valid
    company.vies_checked_at = snapshot.retrieved_at
    company.vies_name = "" if company.is_natural_person else result.name[:512]
    company.vies_snapshot = snapshot
    company.save(
        update_fields=["vies_valid", "vies_checked_at", "vies_name", "vies_snapshot", "updated_at"]
    )
    return snapshot


def enrich_vies(company: Company, *, note: str = "", client: ViesClient | None = None) -> bool:
    """Sprawdź polski NIP jako numer VAT-UE (PL + NIP) w VIES."""
    if not company.nip or not is_valid_nip(company.nip):
        return False
    try:
        result = (client or ViesClient()).check("PL", company.nip)
    except ViesError as exc:
        logger.warning("VIES: %s (NIP %s)", exc, company.nip)
        return False
    persist_vies(company, result, note=note)
    return True


# -------------------------------------------------------------------- GLEIF
def persist_lei(company: Company, record: LeiRecord, *, note: str = "") -> SourceSnapshot:
    snapshot = SourceSnapshot.objects.create(
        company=company,
        source=SourceSnapshot.Source.GLEIF,
        retrieved_at=timezone.now(),
        url=record.url,
        raw=record.raw,
        note=note or "Dane GLEIF na licencji CC0.",
    )
    company.lei = record.lei
    company.lei_status = record.registration_status
    company.lei_next_renewal = (
        date.fromisoformat(record.next_renewal_date) if record.next_renewal_date else None
    )
    company.gleif_snapshot = snapshot
    company.save(
        update_fields=["lei", "lei_status", "lei_next_renewal", "gleif_snapshot", "updated_at"]
    )
    from companies.services import _upsert_identifiers

    _upsert_identifiers(company)
    return snapshot


def enrich_gleif(company: Company, *, note: str = "", client: GleifClient | None = None) -> bool:
    """Znajdź LEI po numerze KRS (registeredAs) albo odśwież znany LEI."""
    gleif = client or GleifClient()
    try:
        if company.lei:
            record = gleif.get(company.lei)
        elif company.krs:
            record = gleif.find_by_krs(company.krs)
        else:
            return False
    except GleifNotFound:
        return False
    except GleifError as exc:
        logger.warning("GLEIF: %s (%s)", exc, company)
        return False
    if record is None:
        return False
    if company.krs and record.krs and record.krs != company.krs:
        return False
    persist_lei(company, record, note=note)
    return True


# -------------------------------------------------------------------- CEIDG
def persist_ceidg_firm(firm: CeidgFirm, *, url: str, note: str = "", company: Company | None = None) -> Company:
    """Zapisz wpis CEIDG: bez adresu ulicznego, kontaktów i danych osobowych."""
    from companies.services import _find_company, _upsert_identifiers

    if company is None:
        company = _find_company(nip=firm.nip, regon=firm.regon)
    with transaction.atomic():
        if company is None:
            company = Company(name=firm.name or "-")
        if not company.krs:
            # Dla podmiotów z KRS nazwą i adresem rządzi odpis KRS.
            company.name = firm.name or company.name
            company.legal_form = company.legal_form or CEIDG_LEGAL_FORM
            company.bir_typ = company.bir_typ or "F"
            company.seat_city = firm.city or company.seat_city
            company.seat_commune = firm.commune or company.seat_commune
            company.seat_county = firm.county or company.seat_county
            company.seat_voivodeship = firm.voivodeship or company.seat_voivodeship
            company.seat_country = company.seat_country or "POLSKA"
            company.street = ""
            company.building_no = ""
            company.apartment_no = ""
            company.postal_code = ""
            company.post_office = ""
        if firm.nip and not company.nip:
            company.nip = firm.nip
        if firm.regon and not company.regon:
            company.regon = firm.regon
        company.ceidg_status = firm.status
        company.ceidg_started_on = firm.started_on
        company.save()
        _upsert_identifiers(company)

        snapshot_note = note
        if firm.is_test:
            snapshot_note = f"{note} Środowisko testowe CEIDG.".strip()
        snapshot = SourceSnapshot.objects.create(
            company=company,
            source=SourceSnapshot.Source.CEIDG,
            retrieved_at=timezone.now(),
            # Link dla czytelnika: publiczna wyszukiwarka firm biznes.gov.pl
            # (API wymaga tokenu). Dokładne zapytanie API zostaje w zrzucie.
            url=CEIDG_PUBLIC_SEARCH_URL,
            raw={**firm.raw, "_zapytanieApi": url},
            note=snapshot_note,
        )
        company.ceidg_snapshot = snapshot
        company.save(update_fields=["ceidg_snapshot", "updated_at"])

        if (firm.pkd or firm.pkd_primary) and not company.krs_snapshot:
            company.pkd_codes.all().delete()
            primary_code = firm.pkd_primary["code"] if firm.pkd_primary else ""
            items = list(firm.pkd)
            if firm.pkd_primary and primary_code not in {p["code"] for p in items}:
                items.insert(0, firm.pkd_primary)
            for item in items:
                PkdCode.objects.create(
                    company=company,
                    code=item["code"],
                    description=item.get("description") or "",
                    is_primary=item["code"] == primary_code,
                    source_snapshot=snapshot,
                )
    return company


def _public_ceidg_url(url: str) -> str:
    """Adres zapytania do API (token jest wyłącznie w nagłówku, nie w URL-u)."""
    return url


def enrich_ceidg(company: Company, *, note: str = "", client: CeidgClient | None = None) -> bool:
    if not company.nip and not company.regon:
        return False
    ceidg = client or CeidgClient()
    if not ceidg.enabled:
        return False
    try:
        if company.nip:
            firm, url = ceidg.get_by_nip(company.nip)
        else:
            firm, url = ceidg.get_by_regon(company.regon)
    except (CeidgNotFound, CeidgNotConfigured):
        return False
    except CeidgError as exc:
        logger.warning("CEIDG: %s (%s)", exc, company)
        return False
    persist_ceidg_firm(firm, url=_public_ceidg_url(url), note=note, company=company)
    return True


def create_from_ceidg(*, nip: str = "", regon: str = "", note: str = "", client: CeidgClient | None = None) -> Company | None:
    ceidg = client or CeidgClient()
    if not ceidg.enabled:
        return None
    try:
        if nip:
            firm, url = ceidg.get_by_nip(only_digits(nip))
        elif regon:
            firm, url = ceidg.get_by_regon(only_digits(regon))
        else:
            return None
    except (CeidgNotFound, CeidgNotConfigured):
        return None
    except CeidgError as exc:
        logger.warning("CEIDG: %s", exc)
        return None
    return persist_ceidg_firm(firm, url=_public_ceidg_url(url), note=note)


def refresh_external(company: Company, *, note: str = "") -> dict[str, bool]:
    """Odśwież VIES, GLEIF i (dla osób fizycznych, z tokenem) CEIDG."""
    out = {
        "vies": enrich_vies(company, note=note),
        "gleif": enrich_gleif(company, note=note),
        "ceidg": False,
    }
    if ceidg_enabled() and not company.krs:
        out["ceidg"] = enrich_ceidg(company, note=note)
    return out
