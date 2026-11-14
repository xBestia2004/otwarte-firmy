"""Parser odpisu aktualnego KRS → struktury niezależne od Django.

Zwraca dataclass-y, które warstwa serwisowa zapisuje do modeli.
Nie przechowujemy PESEL-i ani kontaktów, nawet jeśli surowy odpis je zawierał
(klient i tak je redaguje przed przekazaniem tutaj).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from packages.ingest.identifiers import normalize_krs, normalize_nip, normalize_regon

_DATE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
_DATETIME = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2})(?::(\d{2}))?)?$")


def parse_pl_date(value: str | None) -> date | None:
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    m = _DATE.match(value) or _DATETIME.match(value)
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_pl_datetime(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    m = _DATETIME.match(value)
    if not m:
        d = parse_pl_date(value)
        return datetime(d.year, d.month, d.day) if d else None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hour = int(m.group(4) or 0)
    minute = int(m.group(5) or 0)
    second = int(m.group(6) or 0)
    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


def parse_pl_decimal(value: str | None) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = str(value).strip().replace(" ", "").replace("\xa0", "").replace(",", ".")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def compose_pkd(item: dict[str, Any]) -> str:
    dzial = str(item.get("kodDzial") or "").strip()
    klasa = str(item.get("kodKlasa") or "").strip()
    pod = str(item.get("kodPodklasa") or "").strip()
    if not dzial:
        return ""
    parts = [dzial]
    if klasa:
        parts.append(klasa.zfill(2))
    if pod:
        parts.append(pod.upper())
    return ".".join(parts)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def person_display_name(imie: str, nazwisko: str) -> str:
    return " ".join(p for p in (imie, nazwisko) if p).strip()


def stable_person_hash(imie: str, nazwisko: str, extra: str = "") -> str:
    """Stabilny, nieodwracalny identyfikator osoby.

    Nie używamy PESEL-u (nawet maskowanego). Hash powstaje z imienia i
    nazwiska tak, jak podaje je oficjalne API (często już zanonimizowanych)
    oraz opcjonalnego dopisku (np. numer KRS + funkcja, tylko gdy imię
    i nazwisko są puste, czego nie spodziewamy się w praktyce).
    """
    raw = f"{nazwisko.casefold().strip()}|{imie.casefold().strip()}|{extra.casefold().strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _name_parts(entry: dict[str, Any]) -> tuple[str, str]:
    imiona = entry.get("imiona") or {}
    nazwisko = entry.get("nazwisko") or {}
    imie = _text(imiona.get("imie") if isinstance(imiona, dict) else imiona)
    if isinstance(imiona, dict):
        drugie = _text(imiona.get("imieDrugie"))
        if drugie:
            imie = f"{imie} {drugie}".strip()
    nazw = _text(nazwisko.get("nazwiskoICzlon") if isinstance(nazwisko, dict) else nazwisko)
    return imie, nazw


@dataclass
class ParsedPersonRole:
    given_name: str
    family_name: str
    display_name: str
    stable_hash: str
    body: str
    function: str
    suspended: bool = False


@dataclass
class ParsedShareholding:
    name: str
    share_count: str = ""
    share_value: Decimal | None = None
    share_currency: str = ""
    is_company: bool = False
    krs: str = ""
    person_hash: str = ""
    given_name: str = ""
    family_name: str = ""


@dataclass
class ParsedPkd:
    code: str
    description: str
    is_primary: bool


@dataclass
class ParsedCompany:
    name: str
    legal_form: str
    krs: str
    nip: str
    regon: str
    registry: str  # P lub S
    registered_at: date | None
    last_entry_at: date | None
    last_entry_number: int | None
    registry_court: str
    status_in_register: str
    odpis_at: datetime | None
    stan_z_dnia: date | None
    seat_country: str = ""
    seat_voivodeship: str = ""
    seat_county: str = ""
    seat_commune: str = ""
    seat_city: str = ""
    street: str = ""
    building_no: str = ""
    apartment_no: str = ""
    postal_code: str = ""
    post_office: str = ""
    website: str = ""
    share_capital: Decimal | None = None
    share_capital_currency: str = ""
    representation_body: str = ""
    representation_method: str = ""
    roles: list[ParsedPersonRole] = field(default_factory=list)
    shareholdings: list[ParsedShareholding] = field(default_factory=list)
    pkd: list[ParsedPkd] = field(default_factory=list)
    source_url: str = ""
    source_register: str = "P"


def _first(*values: Any) -> Any:
    for value in values:
        if value:
            return value
    return None


def parse_odpis_aktualny(payload: dict[str, Any]) -> ParsedCompany:
    """Rozpoznaje zarówno surowy JSON z API, jak i nasz pakiet fixture."""
    odpis = payload.get("odpis") or payload
    naglowek = odpis.get("naglowekA") or odpis.get("naglowekP") or {}
    dane = odpis.get("dane") or {}
    dzial1 = dane.get("dzial1") or {}
    dzial2 = dane.get("dzial2") or {}
    dzial3 = dane.get("dzial3") or {}

    podmiot = dzial1.get("danePodmiotu") or {}
    ident = podmiot.get("identyfikatory") or {}
    siedziba_blok = dzial1.get("siedzibaIAdres") or {}
    siedziba = siedziba_blok.get("siedziba") or {}
    adres = siedziba_blok.get("adres") or {}
    kapital = dzial1.get("kapital") or {}
    kapital_wartosc = kapital.get("wysokoscKapitaluZakladowego") or {}

    krs = normalize_krs(naglowek.get("numerKRS") or (payload.get("_meta") or {}).get("krs"))
    rejestr_raw = _text(naglowek.get("rejestr") or (payload.get("_meta") or {}).get("rejestr") or "P")
    rejestr = "S" if rejestr_raw.upper().startswith("S") or "STOWARZYSZ" in rejestr_raw.upper() else "P"

    meta = payload.get("_meta") or {}
    source_url = (
        meta.get("url")
        or payload.get("_zrodlo_url")
        or f"https://api-krs.ms.gov.pl/api/krs/OdpisAktualny/{krs}?rejestr={rejestr}&format=json"
    )

    company = ParsedCompany(
        name=_text(podmiot.get("nazwa")),
        legal_form=_text(podmiot.get("formaPrawna")),
        krs=krs,
        nip=normalize_nip(ident.get("nip")),
        regon=normalize_regon(ident.get("regon")),
        registry=rejestr,
        registered_at=parse_pl_date(naglowek.get("dataRejestracjiWKRS")),
        last_entry_at=parse_pl_date(naglowek.get("dataOstatniegoWpisu")),
        last_entry_number=naglowek.get("numerOstatniegoWpisu"),
        registry_court=_text(naglowek.get("oznaczenieSaduDokonujacegoOstatniegoWpisu")),
        status_in_register=str(naglowek.get("stanPozycji") or ""),
        odpis_at=parse_pl_datetime(naglowek.get("dataCzasOdpisu")),
        stan_z_dnia=parse_pl_date(naglowek.get("stanZDnia")),
        seat_country=_text(siedziba.get("kraj") or adres.get("kraj")),
        seat_voivodeship=_text(siedziba.get("wojewodztwo")),
        seat_county=_text(siedziba.get("powiat")),
        seat_commune=_text(siedziba.get("gmina")),
        seat_city=_text(siedziba.get("miejscowosc") or adres.get("miejscowosc")),
        street=_text(adres.get("ulica")),
        building_no=_text(adres.get("nrDomu")),
        apartment_no=_text(adres.get("nrLokalu")),
        postal_code=_text(adres.get("kodPocztowy")),
        post_office=_text(adres.get("poczta")),
        website=_normalize_website(
            _text(
                siedziba_blok.get("adresStronyInternetowej")
                or siedziba_blok.get("adresStronyWww")
            )
        ),
        share_capital=parse_pl_decimal(kapital_wartosc.get("wartosc")),
        share_capital_currency=_text(kapital_wartosc.get("waluta")) or "PLN",
        source_url=source_url,
        source_register=rejestr,
    )

    _parse_representation(dzial2, company)
    _parse_pkd(dzial3, company)
    _parse_shareholdings(dzial1, company)
    return company


def _normalize_website(value: str) -> str:
    if not value:
        return ""
    value = value.strip()
    if value.lower().startswith(("http://", "https://")):
        return value
    return f"https://{value.lstrip()}"


def _add_role(company: ParsedCompany, entry: dict[str, Any], body: str, default_fn: str = "") -> None:
    imie, nazwisko = _name_parts(entry)
    if not imie and not nazwisko:
        # Czasem API zwraca osobę prawną w składzie: pomijamy tu, obsłuży shareholding.
        return
    function = _text(entry.get("funkcjaWOrganie") or entry.get("funkcja") or default_fn)
    extra = f"{company.krs}|{body}|{function}"
    company.roles.append(
        ParsedPersonRole(
            given_name=imie,
            family_name=nazwisko,
            display_name=person_display_name(imie, nazwisko),
            stable_hash=stable_person_hash(imie, nazwisko, extra),
            body=body,
            function=function,
            suspended=bool(entry.get("czyZawieszona")),
        )
    )


def _parse_representation(dzial2: dict[str, Any], company: ParsedCompany) -> None:
    rep = dzial2.get("reprezentacja") or {}
    company.representation_body = _text(rep.get("nazwaOrganu") or "Zarząd")
    company.representation_method = _text(rep.get("sposobReprezentacji"))

    for member in rep.get("sklad") or []:
        if isinstance(member, dict):
            _add_role(company, member, company.representation_body or "Zarząd")

    for organ in dzial2.get("organNadzoru") or []:
        if not isinstance(organ, dict):
            continue
        nazwa = _text(organ.get("nazwa") or "Organ nadzoru")
        for member in organ.get("sklad") or []:
            if isinstance(member, dict):
                _add_role(company, member, nazwa)

    for prok in dzial2.get("prokurenci") or []:
        if isinstance(prok, dict):
            _add_role(company, prok, "Prokura", default_fn=_text(prok.get("rodzajProkury") or "Prokurent"))


def _parse_pkd(dzial3: dict[str, Any], company: ParsedCompany) -> None:
    przedmiot = dzial3.get("przedmiotDzialalnosci") or {}
    for item in przedmiot.get("przedmiotPrzewazajacejDzialalnosci") or []:
        if not isinstance(item, dict):
            continue
        code = compose_pkd(item)
        if code:
            company.pkd.append(ParsedPkd(code=code, description=_text(item.get("opis")), is_primary=True))
    for item in przedmiot.get("przedmiotPozostalejDzialalnosci") or []:
        if not isinstance(item, dict):
            continue
        code = compose_pkd(item)
        if code:
            company.pkd.append(ParsedPkd(code=code, description=_text(item.get("opis")), is_primary=False))


def _as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _parse_shareholdings(dzial1: dict[str, Any], company: ParsedCompany) -> None:
    """Szuka wspólników / jedynego akcjonariusza pod typowymi kluczami odpisu."""
    candidate_keys = [
        "wspolnicy",
        "wspolnicySpzoo",
        "wspolnicySpolki",
        "wspolnik",
        "jedynyAkcjonariusz",
        "wzmiankaOJedynymAkcjonariuszu",
        "akcjonariusze",
    ]
    found: list[Any] = []
    for key, value in dzial1.items():
        kl = key.lower()
        if key in candidate_keys or "wspolni" in kl or "akcjonariusz" in kl or "udzialowc" in kl:
            found.extend(_as_list(value))

    for item in found:
        if not isinstance(item, dict):
            continue
        # Osoba fizyczna
        imie, nazwisko = _name_parts(item)
        nazwa = _text(
            _first(
                item.get("nazwa"),
                item.get("nazwaPodmiotu"),
                item.get("firma"),
                person_display_name(imie, nazwisko),
            )
        )
        if not nazwa:
            continue
        ident = item.get("identyfikatory") or {}
        krs = normalize_krs(item.get("numerKRS") or ident.get("krs"))
        kapital = item.get("posiadaneUdzialy") or item.get("udzialy") or {}
        if isinstance(kapital, list):
            kapital = kapital[0] if kapital else {}
        wartosc = None
        waluta = ""
        liczba = ""
        if isinstance(kapital, dict):
            liczba = _text(kapital.get("liczba") or kapital.get("liczbaUdzialow") or item.get("liczbaUdzialow"))
            kwota = kapital.get("wartosc") or kapital.get("wartoscUdzialow") or {}
            if isinstance(kwota, dict):
                wartosc = parse_pl_decimal(kwota.get("wartosc"))
                waluta = _text(kwota.get("waluta"))
            else:
                wartosc = parse_pl_decimal(kwota)
        is_company = bool(krs) or not (imie or nazwisko)
        person_hash = ""
        if not is_company:
            person_hash = stable_person_hash(imie, nazwisko, company.krs)
        company.shareholdings.append(
            ParsedShareholding(
                name=nazwa,
                share_count=liczba,
                share_value=wartosc,
                share_currency=waluta,
                is_company=is_company,
                krs=krs,
                person_hash=person_hash,
                given_name=imie,
                family_name=nazwisko,
            )
        )
