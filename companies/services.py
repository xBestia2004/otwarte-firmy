"""Zapis podmiotu z oficjalnych rejestrów do bazy."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from companies.models import (
    Company,
    CompanyIdentifier,
    Person,
    PkdCode,
    Role,
    Shareholding,
    SourceSnapshot,
    VatStatus,
)
from packages.ingest.bir import BirAPIError, BirClient, BirEntity, BirNotFound
from packages.ingest.identifiers import normalize_krs, normalize_nip, normalize_regon, only_digits
from packages.ingest.krs import KrsAPIError, KrsClient, KrsNotFound
from packages.ingest.parser_krs import ParsedCompany, parse_odpis_aktualny
from packages.ingest.redact import redact
from packages.ingest.vat import VatAPIError, VatClient, VatNotFound

WARSAW = ZoneInfo("Europe/Warsaw")


def _aware(dt: datetime | None) -> datetime:
    if dt is None:
        return timezone.now()
    if timezone.is_naive(dt):
        return timezone.make_aware(dt, WARSAW)
    return dt



def _find_company(*, krs: str = "", nip: str = "", regon: str = "") -> Company | None:
    """Znajdź podmiot po dowolnym identyfikatorze, bez tworzenia duplikatów."""
    if krs:
        found = Company.objects.filter(krs=normalize_krs(krs)).first()
        if found:
            return found
    if nip:
        found = Company.objects.filter(nip=normalize_nip(nip)).first()
        if found:
            return found
    if regon:
        value = normalize_regon(regon)
        found = Company.objects.filter(regon=value).first()
        if found:
            return found
        if len(value) >= 9:
            found = Company.objects.filter(regon__startswith=value[:9]).first()
            if found:
                return found
    return None


def _upsert_identifiers(company: Company) -> None:
    CompanyIdentifier.objects.filter(company=company).delete()
    for kind, value in (
        (CompanyIdentifier.Kind.KRS, company.krs),
        (CompanyIdentifier.Kind.NIP, company.nip),
        (CompanyIdentifier.Kind.REGON, company.regon),
        (CompanyIdentifier.Kind.LEI, company.lei),
    ):
        if value:
            CompanyIdentifier.objects.update_or_create(
                kind=kind, value=value, defaults={"company": company}
            )


def _apply_parsed(company: Company, parsed: ParsedCompany) -> None:
    company.name = parsed.name
    company.legal_form = parsed.legal_form
    company.krs = parsed.krs or None
    company.nip = parsed.nip or None
    company.regon = parsed.regon or ""
    company.registry = parsed.registry or ""
    company.registered_at = parsed.registered_at
    company.last_entry_at = parsed.last_entry_at
    company.last_entry_number = parsed.last_entry_number
    company.registry_court = parsed.registry_court
    company.status_in_register = parsed.status_in_register
    company.seat_country = parsed.seat_country
    company.seat_voivodeship = parsed.seat_voivodeship
    company.seat_county = parsed.seat_county
    company.seat_commune = parsed.seat_commune
    company.seat_city = parsed.seat_city
    company.street = parsed.street
    company.building_no = parsed.building_no
    company.apartment_no = parsed.apartment_no
    company.postal_code = parsed.postal_code
    company.post_office = parsed.post_office
    company.website = parsed.website
    company.share_capital = parsed.share_capital
    company.share_capital_currency = parsed.share_capital_currency
    company.representation_body = parsed.representation_body
    company.representation_method = parsed.representation_method


@transaction.atomic
def persist_parsed_company(
    parsed: ParsedCompany,
    raw: dict[str, Any],
    retrieved_at: datetime | None = None,
    note: str = "",
    is_example: bool = False,
) -> Company:
    """Tworzy albo aktualizuje podmiot wraz z organami, PKD i zrzutem źródła."""
    if not parsed.krs and not parsed.nip:
        raise ValueError("Brak KRS i NIP, nie da się zapisać podmiotu.")

    company = _find_company(krs=parsed.krs, nip=parsed.nip, regon=parsed.regon)
    if company is None:
        company = Company(name=parsed.name or "-", krs=parsed.krs or None, nip=parsed.nip or None)
    _apply_parsed(company, parsed)
    if is_example:
        company.is_example = True
    company.save()
    _upsert_identifiers(company)

    snapshot = SourceSnapshot.objects.create(
        company=company,
        source=SourceSnapshot.Source.KRS,
        retrieved_at=_aware(retrieved_at or parsed.odpis_at),
        url=parsed.source_url,
        raw=redact(raw),
        note=note,
    )
    company.krs_snapshot = snapshot
    company.save(update_fields=["krs_snapshot", "updated_at"])

    # Odświeżamy relacje z bieżącego odpisu (MVP: pełna podmiana składu).
    company.roles.all().delete()
    company.pkd_codes.all().delete()
    company.shareholdings.all().delete()

    for role in parsed.roles:
        person, _ = Person.objects.get_or_create(
            stable_hash=role.stable_hash,
            defaults={
                "given_name": role.given_name,
                "family_name": role.family_name,
                "display_name": role.display_name,
            },
        )
        Role.objects.create(
            company=company,
            person=person,
            body=role.body,
            function=role.function,
            suspended=role.suspended,
            source_snapshot=snapshot,
        )

    for pkd in parsed.pkd:
        PkdCode.objects.create(
            company=company,
            code=pkd.code,
            description=pkd.description,
            is_primary=pkd.is_primary,
            source_snapshot=snapshot,
        )

    for hold in parsed.shareholdings:
        person = None
        if hold.person_hash:
            person, _ = Person.objects.get_or_create(
                stable_hash=hold.person_hash,
                defaults={
                    "given_name": hold.given_name,
                    "family_name": hold.family_name,
                    "display_name": hold.name,
                },
            )
        related = None
        if hold.krs:
            related = Company.objects.filter(krs=hold.krs).first()
        Shareholding.objects.create(
            company=company,
            person=person,
            shareholder_name=hold.name,
            shareholder_company=related,
            share_count=hold.share_count,
            share_value=hold.share_value,
            share_currency=hold.share_currency,
            source_snapshot=snapshot,
        )

    return company


def persist_vat_status(company: Company, vat, note: str = "") -> VatStatus:
    from datetime import date as date_cls

    snapshot = SourceSnapshot.objects.create(
        company=company,
        source=SourceSnapshot.Source.VAT,
        retrieved_at=timezone.now(),
        url=vat.url,
        raw=redact(vat.raw),
        note=note,
    )
    company.vat_snapshot = snapshot
    company.save(update_fields=["vat_snapshot", "updated_at"])

    reg_date = None
    if vat.registration_legal_date:
        try:
            reg_date = date_cls.fromisoformat(vat.registration_legal_date)
        except ValueError:
            reg_date = None

    return VatStatus.objects.create(
        company=company,
        status=vat.status,
        checked_on=vat.queried_on,
        registration_legal_date=reg_date,
        address=vat.residence_address,
        source_snapshot=snapshot,
    )


def fetch_and_store(
    krs: str,
    *,
    include_vat: bool = True,
    include_eu: bool | None = None,
    note: str = "",
) -> Company:
    """Pobierz odpis aktualny z API KRS (i opcjonalnie status VAT, VIES, LEI) i zapisz."""
    krs = normalize_krs(krs)
    payload = KrsClient().fetch_odpis_aktualny(krs)
    parsed = parse_odpis_aktualny(payload)
    company = persist_parsed_company(parsed, payload, note=note)

    if include_vat and company.nip:
        try:
            vat = VatClient().search_by_nip(company.nip)
            persist_vat_status(company, vat, note=note)
        except (VatNotFound, VatAPIError):
            # VAT jest uzupełnieniem: brak wyniku nie psuje odpisu KRS.
            pass
    _maybe_enrich_eu(company, include_eu, note=note)
    return company


def _maybe_enrich_eu(company: Company, include_eu: bool | None, *, note: str = "") -> None:
    """VIES + GLEIF jako uzupełnienie (błędy nie przerywają zapisu)."""
    if include_eu is None:
        include_eu = getattr(settings, "ENRICH_EU_ON_FETCH", True)
    if not include_eu:
        return
    from companies.enrich import enrich_gleif, enrich_vies

    enrich_vies(company, note=note)
    enrich_gleif(company, note=note)


def _load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def load_example_orlen(force: bool = False) -> Company:
    """Wczytaj przykładowy odpis ORLEN S.A. z fixtures/.

    Jeśli API KRS jest osiągalne, preferujemy świeże dane (oznaczone jako
    nie-przykładowe). Gdy sieć nie działa, bierzemy fixture.
    """
    fixtures = Path(settings.FIXTURES_DIR)
    krs_path = fixtures / "krs_odpis_aktualny_0000028860.json"
    vat_path = fixtures / "vat_biala_lista_7740001454.json"
    krs = "0000028860"

    existing = Company.objects.filter(krs=krs).first()
    if existing and not force:
        return existing

    note = ""
    is_example = False
    try:
        payload = KrsClient().fetch_odpis_aktualny(krs)
        note = "pobrane na żywo z otwartego API KRS"
    except Exception:
        payload = _load_json(krs_path)
        note = "DANE PRZYKŁADOWE, odpis z fixture (API KRS było niedostępne)"
        is_example = True

    parsed = parse_odpis_aktualny(payload)
    retrieved = parsed.odpis_at
    if is_example and payload.get("_pobrano"):
        try:
            retrieved = datetime.fromisoformat(payload["_pobrano"])
        except ValueError:
            retrieved = parsed.odpis_at

    company = persist_parsed_company(
        parsed,
        payload,
        retrieved_at=retrieved,
        note=note,
        is_example=is_example,
    )

    # VAT: żywe API, w razie wpadki: fixture
    vat_note = note
    try:
        vat = VatClient().search_by_nip(company.nip or "7740001454")
        persist_vat_status(company, vat, note="pobrane na żywo z białej listy VAT (MF)")
    except Exception:
        if vat_path.exists():
            raw = _load_json(vat_path)
            from packages.ingest.vat import VatResult

            subject = (raw.get("result") or {}).get("subject") or {}
            vat = VatResult(
                name=subject.get("name") or "",
                nip=subject.get("nip") or "",
                status=subject.get("statusVat") or "",
                krs=subject.get("krs") or "",
                regon=subject.get("regon") or "",
                residence_address=subject.get("residenceAddress") or "",
                registration_legal_date=subject.get("registrationLegalDate"),
                raw=raw,
                url=raw.get("_zrodlo_url") or "https://wl-api.mf.gov.pl/",
                queried_on=date.today(),
            )
            persist_vat_status(
                company,
                vat,
                note="DANE PRZYKŁADOWE, odpowiedź z fixture białej listy VAT",
            )
    return company


def persist_bir_entity(entity: BirEntity, *, note: str = "", client: BirClient | None = None) -> Company:
    """Zapisz (albo zaktualizuj) podmiot na podstawie wyniku BIR.

    Dla osoby fizycznej nie zapisujemy adresu ulicznego. Jeśli BIR zwrócił
    numer KRS, pola adresu i organów zostawi ingest KRS (wywoływany osobno).
    """
    if not entity.nip and not entity.regon and not entity.krs:
        raise ValueError("Wynik BIR nie ma ani NIP, ani REGON, ani KRS.")

    company = _find_company(krs=entity.krs, nip=entity.nip, regon=entity.regon)
    if company is None:
        company = Company(name=entity.name or "-")

    company.name = entity.name or company.name or "-"
    if entity.nip:
        company.nip = entity.nip
    if entity.regon:
        company.regon = entity.regon
    if entity.krs and not company.krs:
        company.krs = entity.krs
    if entity.legal_form:
        company.legal_form = entity.legal_form
    company.bir_typ = entity.typ or company.bir_typ
    if entity.status_in_register:
        company.status_in_register = entity.status_in_register
    company.seat_voivodeship = entity.voivodeship
    company.seat_county = entity.county
    company.seat_commune = entity.commune
    company.seat_city = entity.city
    if entity.is_natural_person:
        company.street = ""
        company.building_no = ""
        company.apartment_no = ""
        company.postal_code = ""
        company.post_office = ""
    else:
        company.street = entity.street
        company.building_no = entity.building_no
        company.apartment_no = entity.apartment_no
        company.postal_code = entity.postal_code
        company.post_office = entity.post_office
        if not company.seat_country:
            company.seat_country = "POLSKA"
    company.save()
    _upsert_identifiers(company)

    bir = client or BirClient()
    raw = bir.redacted_payload(entity)
    snapshot_note = note
    if entity.is_test:
        test_note = (
            "Środowisko testowe GUS (baza nieaktualizowana, stan z 8.11.2014; "
            "adresy zanonimizowane)."
        )
        snapshot_note = f"{snapshot_note} {test_note}".strip() if snapshot_note else test_note

    snapshot = SourceSnapshot.objects.create(
        company=company,
        source=SourceSnapshot.Source.BIR,
        retrieved_at=timezone.now(),
        url=bir.public_url,
        raw=raw,
        note=snapshot_note,
    )
    company.bir_snapshot = snapshot
    company.save(update_fields=["bir_snapshot", "updated_at"])

    # PKD z BIR tylko gdy nie mamy jeszcze odpisu KRS (inaczej KRS jest źródłem organów i PKD).
    if entity.pkd and not company.krs_snapshot:
        company.pkd_codes.all().delete()
        for item in entity.pkd:
            PkdCode.objects.create(
                company=company,
                code=item["code"],
                description=item.get("description") or "",
                is_primary=bool(item.get("is_primary")),
                source_snapshot=snapshot,
            )
    return company


def fetch_and_store_by_identifier(
    *,
    nip: str = "",
    krs: str = "",
    regon: str = "",
    include_vat: bool = True,
    include_eu: bool | None = None,
    note: str = "",
) -> Company:
    """NIP/REGON/KRS → BIR, a gdy jest numer KRS: odpis z otwartego API KRS.

    Osoba fizyczna (CEIDG itd.) zostaje zapisana wyłącznie na podstawie BIR,
    bez adresu ulicznego i bez dopytywania białej listy VAT (adres z wykazu
    bywa adresem zamieszkania).
    """
    identifiers = [bool(nip), bool(krs), bool(regon)]
    if sum(identifiers) != 1:
        raise ValueError("Podaj dokładnie jeden identyfikator: NIP, KRS albo REGON.")

    existing = _find_company(krs=krs, nip=nip, regon=regon)
    # Świeży odpis KRS mamy: nie ma po co iść do BIR, chyba że szukamy po NIP
    # podmiotu, którego jeszcze nie powiązaliśmy.
    if existing and existing.krs and existing.krs_snapshot and krs:
        return existing

    entity: BirEntity | None = None
    bir_error: Exception | None = None
    with BirClient() as bir:
        try:
            entity = bir.lookup(nip=nip, krs=krs, regon=regon, with_reports=True)
        except (BirNotFound, BirAPIError) as exc:
            bir_error = exc

    if entity is not None:
        company = persist_bir_entity(entity, note=note)
        if entity.krs:
            try:
                return fetch_and_store(
                    entity.krs, include_vat=include_vat, include_eu=include_eu, note=note
                )
            except (KrsNotFound, KrsAPIError):
                # Zostaje profil z BIR: KRS mógł być nieaktualny albo API padło.
                pass
        if include_vat and company.nip and not entity.is_natural_person and not company.vat_snapshot:
            try:
                vat = VatClient().search_by_nip(company.nip)
                persist_vat_status(company, vat, note=note)
            except (VatNotFound, VatAPIError):
                pass
        if entity.is_natural_person:
            from companies.enrich import enrich_ceidg

            enrich_ceidg(company, note=note)
        _maybe_enrich_eu(company, include_eu, note=note)
        return company

    # BIR nic nie znalazł. Ostatnia szansa: 10-cyfrowy numer jako KRS.
    if krs or (nip and len(only_digits(nip)) == 10):
        candidate = normalize_krs(krs or nip)
        try:
            return fetch_and_store(candidate, include_vat=include_vat, include_eu=include_eu, note=note)
        except (KrsNotFound, KrsAPIError):
            pass

    # Ani BIR, ani KRS: jednoosobowa działalność może być w CEIDG (jeśli jest token).
    if nip or regon:
        from companies.enrich import create_from_ceidg

        company = create_from_ceidg(nip=nip, regon=regon, note=note)
        if company is not None:
            return company

    if bir_error is not None:
        raise bir_error
    raise BirNotFound("Nie znaleziono podmiotu w BIR ani w KRS.")


def search_local_companies(query: str, limit: int = 25):
    """Wyszukiwanie w lokalnej bazie: identyfikatory albo nazwa.

    Po nazwie: na PostgreSQL trigram (pg_trgm), na SQLite icontains.
    BIR 1.1 nie obsługuje wyszukiwania po nazwie, więc nazwa nigdy nie idzie
    do GUS.
    """
    from django.db import connection
    from django.db.models import Q

    query = (query or "").strip()
    if not query:
        return Company.objects.none()

    qs = Company.objects.all()
    digits = only_digits(query)
    ident_q = Q()
    if digits:
        if len(digits) == 10:
            ident_q |= Q(krs=normalize_krs(digits)) | Q(nip=normalize_nip(digits))
            ident_q |= Q(identifiers__value=normalize_krs(digits)) | Q(
                identifiers__value=normalize_nip(digits)
            )
        elif len(digits) in (9, 14):
            ident_q |= Q(regon__startswith=digits[:9]) | Q(identifiers__value__startswith=digits[:9])

    compact = query.replace(" ", "").replace("-", "")
    is_pure_identifier = bool(digits) and compact == digits

    if digits and len(digits) in (9, 14) and is_pure_identifier:
        return qs.filter(ident_q).distinct()[:limit]
    if digits and len(digits) == 10 and is_pure_identifier:
        return qs.filter(ident_q).distinct()[:limit]

    name_q = Q(name__icontains=query)
    if connection.vendor == "postgresql":
        try:
            from django.contrib.postgres.search import TrigramSimilarity

            ranked = (
                qs.annotate(sim=TrigramSimilarity("name", query))
                .filter(Q(sim__gte=0.15) | name_q | ident_q)
                .distinct()
                .order_by("-sim", "name")
            )
            return ranked[:limit]
        except Exception:
            pass
    return qs.filter(name_q | ident_q).distinct()[:limit]
