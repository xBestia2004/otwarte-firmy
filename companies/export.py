"""Wspólny, publiczny widok danych podmiotu: dla REST API i raportu PDF.

Każda sekcja niesie własne źródło (nazwa rejestru, URL, data odczytu).
Nigdy nie zawiera PESEL-i, telefonów, e-maili ani adresów ulicznych osób
fizycznych.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from companies.models import Company, Role, SourceSnapshot
from packages.ingest.ceidg import STATUS_LABELS as CEIDG_STATUS_LABELS

LICENSE_NOTE = (
    "Dane z oficjalnych, publicznych rejestrów (KRS, REGON, CEIDG, biała lista VAT, "
    "VIES, GLEIF). Wygenerowano bezpłatnie przez projekt open source Otwarte Firmy "
    "(licencja AGPL-3.0). To nie jest dokument urzędowy."
)


def source_dict(snapshot: SourceSnapshot | None) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    return {
        "rejestr": snapshot.get_source_display(),
        "kod": snapshot.source,
        "url": snapshot.url,
        "pobrano": timezone.localtime(snapshot.retrieved_at).isoformat(),
        "uwaga": snapshot.note or None,
    }


def annotated_roles(company: Company) -> list[Role]:
    """Role z dołączonym pełnym imieniem i nazwiskiem z odpisu urzędowego (jeśli jest)."""
    official = {
        (o.body, o.function, o.masked_given_name, o.masked_family_name): o
        for o in company.official_names.all()
    }
    roles = list(
        Role.objects.filter(company=company)
        .select_related("person", "source_snapshot")
        .order_by("body", "function")
    )
    # Organ reprezentacji (zwykle ZARZĄD) najpierw, potem nadzór i prokura.
    rep = (company.representation_body or "").casefold()
    roles.sort(key=lambda r: (r.body.casefold() != rep, r.body, r.function))
    for role in roles:
        person = role.person
        match = official.get((role.body, role.function, person.given_name, person.family_name))
        role.official_name = match
        role.shown_name = match.display_name if match else person.display_name
        role.is_masked = match is None and "*" in (person.display_name or "")
    return roles


def company_payload(company: Company, request=None) -> dict[str, Any]:
    roles = annotated_roles(company)
    vat = company.vat_statuses.select_related("source_snapshot").first()
    pkd = list(company.pkd_codes.all())
    registry_snapshot = company.krs_snapshot or company.bir_snapshot or company.ceidg_snapshot
    natural = company.is_natural_person

    profile_url = company.get_absolute_url()
    if request is not None:
        profile_url = request.build_absolute_uri(profile_url)

    data: dict[str, Any] = {
        "nazwa": company.name,
        "forma_prawna": company.legal_form or None,
        "osoba_fizyczna": natural,
        "identyfikatory": {
            "krs": company.krs or None,
            "nip": company.nip or None,
            "regon": company.regon or None,
            "lei": company.lei or None,
        },
        "profil_url": profile_url,
        "rejestr": {
            "rejestr_krs": company.get_registry_display() if company.registry else None,
            "data_wpisu_krs": company.registered_at.isoformat() if company.registered_at else None,
            "ostatni_wpis": company.last_entry_at.isoformat() if company.last_entry_at else None,
            "sad": company.registry_court or None,
            "status_ceidg": CEIDG_STATUS_LABELS.get(company.ceidg_status, company.ceidg_status.lower()) or None,
            "zrodlo": source_dict(registry_snapshot),
        },
        "siedziba": {
            "miejscowosc": company.seat_city or None,
            "gmina": company.seat_commune or None,
            "powiat": company.seat_county or None,
            "wojewodztwo": company.seat_voivodeship or None,
            "kraj": company.seat_country or None,
            # adres uliczny tylko dla podmiotów niebędących osobami fizycznymi
            "adres": None if natural else (company.address_line or None),
            "zrodlo": source_dict(registry_snapshot),
        },
        "kapital": {
            "kwota": str(company.share_capital) if company.share_capital is not None else None,
            "waluta": company.share_capital_currency or None,
            "zrodlo": source_dict(company.krs_snapshot),
        },
        "reprezentacja": {
            "organ": company.representation_body or None,
            "sposob": company.representation_method or None,
            "sklad": [
                {
                    "imie_nazwisko": role.shown_name,
                    "organ": role.body,
                    "funkcja": role.function or None,
                    "zawieszony": role.suspended,
                    "zamaskowane_przez_api_krs": role.is_masked,
                    "z_odpisu_urzedowego": bool(role.official_name),
                }
                for role in roles
            ],
            "zrodlo": source_dict(company.krs_snapshot),
        },
        "pkd": {
            "lista": [{"kod": p.code, "opis": p.description, "przewazajacy": p.is_primary} for p in pkd],
            "zrodlo": source_dict(pkd[0].source_snapshot if pkd else None),
        },
        "vat": {
            "status": vat.status if vat else None,
            "na_dzien": vat.checked_on.isoformat() if vat else None,
            "zrodlo": source_dict(company.vat_snapshot or (vat.source_snapshot if vat else None)),
        },
        "vies": {
            "numer": f"PL{company.nip}" if company.nip else None,
            "aktywny": company.vies_valid,
            "sprawdzono": timezone.localtime(company.vies_checked_at).isoformat() if company.vies_checked_at else None,
            "zrodlo": source_dict(company.vies_snapshot),
        },
        "lei": {
            "lei": company.lei or None,
            "status": company.lei_status or None,
            "nastepne_odnowienie": company.lei_next_renewal.isoformat() if company.lei_next_renewal else None,
            "zrodlo": source_dict(company.gleif_snapshot),
        },
        "zrodla": [source_dict(s) for s in company.snapshots.all()[:20]],
        "uwaga": LICENSE_NOTE,
    }
    return data
