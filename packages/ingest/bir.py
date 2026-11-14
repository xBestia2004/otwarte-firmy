"""Klient BIR 1.1 (REGON): oficjalna usługa SOAP GUS.

Dokumentacja (źródło prawdy):
  - Portal API GUS: https://api.stat.gov.pl/Home/RegonApi
  - Instrukcja techniczna usługi BIR1.1 / BIR1.2 (ZIP z portalu API GUS):
    https://api.stat.gov.pl/Content/files/regon/GUS-Regon-UslugaBIRver1.2-dokumentacjaVer1.4.zip
  - WSDL 1.1 (test):
    https://wyszukiwarkaregontest.stat.gov.pl/wsBIR/wsdl/UslugaBIRzewnPubl-ver11-test.wsdl
  - WSDL 1.1 (produkcja):
    https://wyszukiwarkaregon.stat.gov.pl/wsBIR/wsdl/UslugaBIRzewnPubl-ver11-prod.wsdl

Wyszukiwanie (DaneSzukajPodmioty) przyjmuje wyłącznie identyfikatory:
Krs, Krsy, Nip, Nipy, Regon, Regony9zn, Regony14zn. Usługa BIR 1.1
**nie obsługuje wyszukiwania po nazwie**, potwierdzone w instrukcji
technicznej i na stronie API GUS.

Sesja: Zaloguj zwraca 20-znakowy SID, wysyłany w nagłówku HTTP ``sid``
przy kolejnych wywołaniach; Wyloguj albo wygaśnięcie po 60 minutach.
"""

from __future__ import annotations

import html
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree as ET

import httpx

from packages.ingest.http import user_agent
from packages.ingest.identifiers import normalize_krs, normalize_nip, normalize_regon, only_digits
from packages.ingest.redact import redact, redact_sole_trader

logger = logging.getLogger(__name__)

# Oficjalny klucz testowy z instrukcji technicznej BIR, rozdział 2.1
# „Środowisko testowe usługi BIR1.1” (ZIP dokumentacji na api.stat.gov.pl).
OFFICIAL_TEST_KEY = "abcde12345abcde12345"

PRODUKCJA_URL = "https://wyszukiwarkaregon.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc"
TEST_URL = "https://wyszukiwarkaregontest.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc"
PRODUKCJA_WSDL = "https://wyszukiwarkaregon.stat.gov.pl/wsBIR/wsdl/UslugaBIRzewnPubl-ver11-prod.wsdl"
TEST_WSDL = "https://wyszukiwarkaregontest.stat.gov.pl/wsBIR/wsdl/UslugaBIRzewnPubl-ver11-test.wsdl"
PRODUKCJA_PUBLIC = "https://wyszukiwarkaregon.stat.gov.pl/appBIR/index.aspx"
TEST_PUBLIC = "https://wyszukiwarkaregontest.stat.gov.pl/appBIR/index.aspx"

NS_SOAP = "http://www.w3.org/2003/05/soap-envelope"
NS_PUBL = "http://CIS/BIR/PUBL/2014/07"
NS_DAT = "http://CIS/BIR/PUBL/2014/07/DataContract"
NS_BIR = "http://CIS/BIR/2014/07"
NS_WSA = "http://www.w3.org/2005/08/addressing"

ACTION_ZALOGUJ = "http://CIS/BIR/PUBL/2014/07/IUslugaBIRzewnPubl/Zaloguj"
ACTION_WYLOGUJ = "http://CIS/BIR/PUBL/2014/07/IUslugaBIRzewnPubl/Wyloguj"
ACTION_SZUKAJ = "http://CIS/BIR/PUBL/2014/07/IUslugaBIRzewnPubl/DaneSzukajPodmioty"
ACTION_RAPORT = "http://CIS/BIR/PUBL/2014/07/IUslugaBIRzewnPubl/DanePobierzPelnyRaport"
ACTION_GETVALUE = "http://CIS/BIR/2014/07/IUslugaBIR/GetValue"

# Oficjalne nazwy raportów BIR 1.1 (instrukcja techniczna, tabela typ + SilosID).
REPORT_OS_PRAWNA = "BIR11OsPrawna"
REPORT_OS_PRAWNA_PKD = "BIR11OsPrawnaPkd"
REPORT_OS_FIZYCZNA_OGOLNE = "BIR11OsFizycznaDaneOgolne"
REPORT_OS_FIZYCZNA_PKD = "BIR11OsFizycznaPkd"
REPORT_CEIDG = "BIR11OsFizycznaDzialalnoscCeidg"
REPORT_ROLNICZA = "BIR11OsFizycznaDzialalnoscRolnicza"
REPORT_POZOSTALA = "BIR11OsFizycznaDzialalnoscPozostala"
REPORT_SKRESLONA = "BIR11OsFizycznaDzialalnoscSkreslonaDo20141108"
REPORT_JEDN_LOK_FIZ = "BIR11JednLokalnaOsFizycznej"
REPORT_JEDN_LOK_PRAW = "BIR11JednLokalnaOsPrawnej"

# SilosID 1–4 dotyczy typów F/LF; 6 dotyczy typów P/LP (instrukcja, pkt 3.3.1).
ACTIVITY_REPORT_BY_SILOS = {
    1: REPORT_CEIDG,
    2: REPORT_ROLNICZA,
    3: REPORT_POZOSTALA,
    4: REPORT_SKRESLONA,
}

# Rodzaj rejestru ewidencji, w którym numer to KRS (przykłady i słowniki GUS).
_KRS_REGISTER_HINTS = (
    "REJESTR PRZEDSIĘBIORCÓW",
    "REJESTR PRZEDSIEBIORCOW",
    "KRAJOWY REJESTR SĄDOWY",
    "KRAJOWY REJESTR SADOWY",
    "REJESTR STOWARZYSZEŃ",
    "REJESTR STOWARZYSZEN",
    "REJESTR STOWARZYSZEŃ, INNYCH ORGANIZACJI SPOŁECZNYCH I ZAWODOWYCH",
)

_LEGAL_FORM_BY_SILOS = {
    1: "osoba fizyczna prowadząca działalność gospodarczą (CEIDG)",
    2: "działalność rolnicza (osoba fizyczna)",
    3: "działalność pozostała (osoba fizyczna)",
    4: "działalność skreślona z REGON przed 2014-11-08",
}

_XML_DECL = re.compile(r"^<\?xml[^?]*\?>", re.I)


class BirAPIError(Exception):
    def __init__(self, message: str, code: str | int | None = None) -> None:
        super().__init__(message)
        self.code = code


class BirAuthError(BirAPIError):
    pass


class BirNotFound(BirAPIError):
    pass


@dataclass
class BirEntity:
    """Znormalizowany wynik wyszukiwania BIR, po redakcji."""

    typ: str
    silos_id: int | None
    name: str
    nip: str
    regon: str
    krs: str = ""
    legal_form: str = ""
    voivodeship: str = ""
    county: str = ""
    commune: str = ""
    city: str = ""
    street: str = ""
    building_no: str = ""
    apartment_no: str = ""
    postal_code: str = ""
    post_office: str = ""
    status_in_register: str = ""
    ended_on: str = ""
    pkd: list[dict[str, Any]] = field(default_factory=list)
    search: dict[str, str] = field(default_factory=dict)
    reports: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    is_test: bool = False

    @property
    def is_natural_person(self) -> bool:
        return self.typ.upper() in {"F", "LF"}

    @property
    def is_legal_person(self) -> bool:
        return self.typ.upper() in {"P", "LP"}


def _local(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _text(element: ET.Element | None) -> str:
    if element is None or element.text is None:
        return ""
    return element.text.strip()


def _xml_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )



def extract_soap_xml(raw: str) -> str:
    """Wyjmij dokument SOAP z odpowiedzi, także z opakowania MTOM/XOP (multipart/related).

    Oficjalna usługa BIR 1.1 często zwraca ``Content-Type: multipart/related``
    z częścią ``application/xop+xml`` zamiast gołego ``application/soap+xml``.
    """
    if not raw:
        return raw
    start = -1
    for marker in ("<s:Envelope", "<S:Envelope", "<soap:Envelope", "<soap12:Envelope", "<Envelope"):
        start = raw.find(marker)
        if start != -1:
            break
    if start == -1:
        stripped = raw.lstrip()
        if stripped.startswith("<?xml") or stripped.startswith("<"):
            return raw
        return raw
    end = -1
    for marker in ("</s:Envelope>", "</S:Envelope>", "</soap:Envelope>", "</soap12:Envelope>", "</Envelope>"):
        idx = raw.find(marker, start)
        if idx != -1:
            end = idx + len(marker)
            break
    if end == -1:
        return raw[start:]
    return raw[start:end]


def _parse_inner_xml(raw: str) -> ET.Element | None:
    """Z wyniku SOAP (tekst / CDATA / zescapesowany XML) zrób element <root>."""
    text = (raw or "").strip()
    if not text:
        return None
    if "&lt;" in text and "<" not in text[:20]:
        text = html.unescape(text)
    text = _XML_DECL.sub("", text).strip()
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        wrapped = f"<root>{text}</root>"
        try:
            return ET.fromstring(wrapped)
        except ET.ParseError as exc:
            raise BirAPIError(f"Nie udało się sparsować XML z odpowiedzi BIR: {exc}") from exc


def parse_result_records(raw: str) -> list[dict[str, str]]:
    """Zamienia XML wyniku (root/dane/...) na listę słowników."""
    root = _parse_inner_xml(raw)
    if root is None:
        return []
    records: list[dict[str, str]] = []
    dane_nodes = [root] if _local(root.tag).lower() == "dane" else list(root)
    if _local(root.tag).lower() == "root":
        dane_nodes = [child for child in root if _local(child.tag).lower() == "dane"]
    for node in dane_nodes:
        if _local(node.tag).lower() != "dane":
            continue
        row: dict[str, str] = {}
        for child in node:
            row[_local(child.tag)] = _text(child)
        if row:
            records.append(row)
    return records


def _first_error(records: list[dict[str, str]]) -> tuple[str, str] | None:
    for row in records:
        code = row.get("ErrorCode") or row.get("errorCode") or ""
        if code:
            msg = row.get("ErrorMessagePl") or row.get("ErrorMessageEn") or f"Błąd BIR {code}"
            return code, msg
    return None


def extract_krs(report: dict[str, str] | None) -> str:
    """Wyciągnij numer KRS z raportu BIR11OsPrawna, tylko gdy rejestr to KRS."""
    if not report:
        return ""
    numer = only_digits(report.get("praw_numerWRejestrzeEwidencji") or "")
    rodzaj = (report.get("praw_rodzajRejestruEwidencji_Nazwa") or "").upper()
    if not numer or len(numer) > 10:
        return ""
    if any(hint in rodzaj for hint in _KRS_REGISTER_HINTS):
        return normalize_krs(numer)
    return ""


def _format_pkd_code(code: str) -> str:
    digits = only_digits(code)
    letter = "".join(ch for ch in code if ch.isalpha())
    if len(digits) >= 4:
        formatted = f"{digits[:2]}.{digits[2:4]}"
        if len(digits) >= 5:
            formatted += f".{digits[4:]}"
        if letter:
            formatted += f".{letter}" if len(digits) < 5 else letter
        # typowy kod 5 znaków: 1920Z → 19.20.Z
        if len(digits) == 4 and letter:
            return f"{digits[:2]}.{digits[2:4]}.{letter}"
        return formatted
    return code


def _pkd_from_reports(reports: dict[str, list[dict[str, str]]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for name, rows in reports.items():
        if name not in {REPORT_OS_PRAWNA_PKD, REPORT_OS_FIZYCZNA_PKD}:
            continue
        for row in rows:
            code = row.get("praw_pkdKod") or row.get("fiz_pkd_Kod") or ""
            desc = row.get("praw_pkdNazwa") or row.get("fiz_pkd_Nazwa") or ""
            flag = row.get("praw_pkdPrzewazajace") or row.get("fiz_pkd_Przewazajace") or ""
            if not code:
                continue
            out.append(
                {
                    "code": _format_pkd_code(code),
                    "description": desc,
                    "is_primary": flag in {"1", "true", "True", "T"},
                }
            )
    return out


def _silos_int(value: Any) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


class BirClient:
    """Klient SOAP BIR 1.1 (Zaloguj, DaneSzukajPodmioty, DanePobierzPelnyRaport, Wyloguj)."""

    def __init__(
        self,
        api_key: str | None = None,
        env: str | None = None,
        timeout: float = 20.0,
    ) -> None:
        key = (api_key if api_key is not None else os.environ.get("GUS_BIR_API_KEY") or "").strip()
        env_raw = (env if env is not None else os.environ.get("GUS_BIR_ENV") or "").strip().lower()
        if not key:
            # Bez klucza produkcyjnego korzystamy z oficjalnego środowiska testowego.
            self.api_key = OFFICIAL_TEST_KEY
            self.is_test = True
            self.used_official_test_key = True
        else:
            self.api_key = key
            self.used_official_test_key = False
            if env_raw in {"test", "dev"}:
                self.is_test = True
            elif env_raw in {"produkcja", "production", "prod"}:
                self.is_test = False
            else:
                self.is_test = False
        self.endpoint = TEST_URL if self.is_test else PRODUKCJA_URL
        self.wsdl = TEST_WSDL if self.is_test else PRODUKCJA_WSDL
        self.public_url = TEST_PUBLIC if self.is_test else PRODUKCJA_PUBLIC
        self.timeout = timeout
        self._sid: str = ""

    def is_configured(self) -> bool:
        """Klient zawsze ma czym się zalogować (klucz własny albo oficjalny testowy)."""
        return bool(self.api_key)

    def __enter__(self) -> "BirClient":
        self.login()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.logout()

    def login(self) -> str:
        body = (
            f"<ns:Zaloguj>"
            f"<ns:pKluczUzytkownika>{_xml_escape(self.api_key)}</ns:pKluczUzytkownika>"
            f"</ns:Zaloguj>"
        )
        result = self._call(ACTION_ZALOGUJ, body, ns=NS_PUBL, with_sid=False)
        sid = (result or "").strip()
        if not sid:
            raise BirAuthError(
                "BIR odrzucił klucz użytkownika (pusty SID). "
                "Na produkcji potrzebny jest klucz z wniosku na regon_bir@stat.gov.pl. "
                "Środowisko testowe używa klucza z instrukcji technicznej BIR."
            )
        self._sid = sid
        return sid

    def logout(self) -> bool:
        if not self._sid:
            return True
        body = (
            f"<ns:Wyloguj>"
            f"<ns:pIdentyfikatorSesji>{_xml_escape(self._sid)}</ns:pIdentyfikatorSesji>"
            f"</ns:Wyloguj>"
        )
        try:
            result = self._call(ACTION_WYLOGUJ, body, ns=NS_PUBL, with_sid=False)
        except BirAPIError:
            logger.warning("Wyloguj BIR nie powiodło się", exc_info=True)
            self._sid = ""
            return False
        self._sid = ""
        return (result or "").strip().lower() in {"true", "1"}

    def get_value(self, name: str) -> str:
        body = (
            f"<ns:GetValue>"
            f"<ns:pNazwaParametru>{_xml_escape(name)}</ns:pNazwaParametru>"
            f"</ns:GetValue>"
        )
        needs_sid = name not in {"StatusUslugi", "KomunikatUslugi"}
        return (self._call(ACTION_GETVALUE, body, ns=NS_BIR, with_sid=needs_sid) or "").strip()

    def search(self, *, nip: str = "", krs: str = "", regon: str = "") -> list[dict[str, str]]:
        """DaneSzukajPodmioty: jeden identyfikator (NIP albo KRS albo REGON)."""
        params: list[tuple[str, str]] = []
        if nip:
            value = normalize_nip(nip)
            if len(value) != 10:
                raise BirAPIError(f"Niepoprawny NIP: {nip!r}")
            params.append(("Nip", value))
        if krs:
            value = normalize_krs(krs)
            if len(value) != 10:
                raise BirAPIError(f"Niepoprawny KRS: {krs!r}")
            params.append(("Krs", value))
        if regon:
            value = normalize_regon(regon)
            if len(value) not in {9, 14}:
                raise BirAPIError(f"Niepoprawny REGON: {regon!r}")
            params.append(("Regon", value))
        if len(params) != 1:
            raise BirAPIError("Podaj dokładnie jeden identyfikator: NIP, KRS albo REGON.")
        field, value = params[0]
        inner = f"<dat:{field}>{_xml_escape(value)}</dat:{field}>"
        body = (
            "<ns:DaneSzukajPodmioty>"
            f"<ns:pParametryWyszukiwania>{inner}</ns:pParametryWyszukiwania>"
            "</ns:DaneSzukajPodmioty>"
        )
        result = self._ensure_session_call(ACTION_SZUKAJ, body, ns=NS_PUBL)
        records = parse_result_records(result)
        error = _first_error(records)
        if error:
            code, msg = error
            if str(code) == "4":
                raise BirNotFound(msg, code)
            raise BirAPIError(msg, code)
        if not records:
            raise BirNotFound("Nie znaleziono podmiotu dla podanych kryteriów wyszukiwania.", 4)
        return records

    def search_by_nip(self, nip: str) -> list[dict[str, str]]:
        return self.search(nip=nip)

    def search_by_regon(self, regon: str) -> list[dict[str, str]]:
        return self.search(regon=regon)

    def search_by_krs(self, krs: str) -> list[dict[str, str]]:
        return self.search(krs=krs)

    def fetch_full_report(self, regon: str, report_name: str) -> list[dict[str, str]]:
        """DanePobierzPelnyRaport(pRegon, pNazwaRaportu)."""
        value = normalize_regon(regon)
        if len(value) not in {9, 14}:
            raise BirAPIError(f"Niepoprawny REGON: {regon!r}")
        # Raporty główne osoby prawnej / fizycznej biorą REGON 9-cyfrowy.
        if report_name.startswith("BIR11Os") and not report_name.startswith("BIR11OsPrawnaLista"):
            if len(value) == 14:
                value = value[:9]
        body = (
            "<ns:DanePobierzPelnyRaport>"
            f"<ns:pRegon>{_xml_escape(value)}</ns:pRegon>"
            f"<ns:pNazwaRaportu>{_xml_escape(report_name)}</ns:pNazwaRaportu>"
            "</ns:DanePobierzPelnyRaport>"
        )
        result = self._ensure_session_call(ACTION_RAPORT, body, ns=NS_PUBL)
        records = parse_result_records(result)
        error = _first_error(records)
        if error:
            code, msg = error
            if str(code) == "4":
                return []
            raise BirAPIError(f"{msg} (raport {report_name})", code)
        return records

    def lookup(self, *, nip: str = "", krs: str = "", regon: str = "", with_reports: bool = True) -> BirEntity:
        """Wyszukaj podmiot i (domyślnie) dociągnij raport pełny + PKD."""
        rows = self.search(nip=nip, krs=krs, regon=regon)
        # Jednostka główna ma typ P albo F; lokalne (LP/LF) odkładamy na koniec.
        rows = sorted(rows, key=lambda r: 1 if (r.get("Typ") or "").upper() in {"LP", "LF"} else 0)
        return self.hydrate(rows[0], with_reports=with_reports)

    def hydrate(self, search_row: dict[str, str], *, with_reports: bool = True) -> BirEntity:
        typ = (search_row.get("Typ") or "").upper()
        silos = _silos_int(search_row.get("SilosID"))
        regon = normalize_regon(search_row.get("Regon") or "")
        reports: dict[str, list[dict[str, str]]] = {}
        if with_reports and regon:
            try:
                reports = self._fetch_reports_for(typ, silos, regon)
            except BirAPIError:
                logger.warning("Nie udało się pobrać raportu pełnego BIR dla REGON %s", regon, exc_info=True)

        praw = (reports.get(REPORT_OS_PRAWNA) or [None])[0]
        fiz_og = (reports.get(REPORT_OS_FIZYCZNA_OGOLNE) or [None])[0]
        activity_name = ACTIVITY_REPORT_BY_SILOS.get(silos or -1)
        fiz_act = (reports.get(activity_name) or [None])[0] if activity_name else None

        name = (
            (praw or {}).get("praw_nazwa")
            or (fiz_act or {}).get("fiz_nazwa")
            or search_row.get("Nazwa")
            or ""
        ).strip()
        nip = normalize_nip(
            (praw or {}).get("praw_nip") or search_row.get("Nip") or ""
        )
        krs = extract_krs(praw)
        legal_form = ""
        if typ in {"P", "LP"}:
            legal_form = ((praw or {}).get("praw_szczegolnaFormaPrawna_Nazwa") or "").strip()
        elif typ in {"F", "LF"}:
            legal_form = _LEGAL_FORM_BY_SILOS.get(silos or 0, "osoba fizyczna prowadząca działalność")

        # Adres: dla osoby fizycznej zostawiamy tylko miejscowość / JST (bez ulicy).
        if typ in {"F", "LF"}:
            city = search_row.get("Miejscowosc") or (fiz_act or {}).get("fiz_adSiedzMiejscowosc_Nazwa") or ""
            voivodeship = search_row.get("Wojewodztwo") or (fiz_act or {}).get("fiz_adSiedzWojewodztwo_Nazwa") or ""
            county = search_row.get("Powiat") or (fiz_act or {}).get("fiz_adSiedzPowiat_Nazwa") or ""
            commune = search_row.get("Gmina") or (fiz_act or {}).get("fiz_adSiedzGmina_Nazwa") or ""
            street = building = apt = postal = post = ""
        else:
            city = (
                (praw or {}).get("praw_adSiedzMiejscowosc_Nazwa")
                or search_row.get("Miejscowosc")
                or ""
            )
            voivodeship = (
                (praw or {}).get("praw_adSiedzWojewodztwo_Nazwa")
                or search_row.get("Wojewodztwo")
                or ""
            )
            county = (praw or {}).get("praw_adSiedzPowiat_Nazwa") or search_row.get("Powiat") or ""
            commune = (praw or {}).get("praw_adSiedzGmina_Nazwa") or search_row.get("Gmina") or ""
            street = (praw or {}).get("praw_adSiedzUlica_Nazwa") or search_row.get("Ulica") or ""
            building = (praw or {}).get("praw_adSiedzNumerNieruchomosci") or search_row.get("NrNieruchomosci") or ""
            apt = (praw or {}).get("praw_adSiedzNumerLokalu") or search_row.get("NrLokalu") or ""
            postal = (praw or {}).get("praw_adSiedzKodPocztowy") or search_row.get("KodPocztowy") or ""
            if postal and len(only_digits(postal)) == 5 and "-" not in postal:
                d = only_digits(postal)
                postal = f"{d[:2]}-{d[2:]}"
            post = (praw or {}).get("praw_adSiedzMiejscowoscPoczty_Nazwa") or search_row.get("MiejscowoscPoczty") or ""

        ended = (search_row.get("DataZakonczeniaDzialalnosci") or "").strip()
        status = "skreślony z REGON" if ended else "aktywny w REGON"
        if typ in {"P", "LP"} and praw:
            if (praw.get("praw_dataSkresleniaZRegon") or "").strip():
                status = "skreślony z REGON"
            elif (praw.get("praw_dataZakonczeniaDzialalnosci") or "").strip():
                status = "zakończona działalność"
            elif (praw.get("praw_dataZawieszeniaDzialalnosci") or "").strip() and not (
                praw.get("praw_dataWznowieniaDzialalnosci") or ""
            ).strip():
                status = "zawieszona działalność"

        entity = BirEntity(
            typ=typ,
            silos_id=silos,
            name=name,
            nip=nip if len(nip) == 10 else "",
            regon=regon,
            krs=krs,
            legal_form=legal_form,
            voivodeship=voivodeship.strip(),
            county=county.strip(),
            commune=commune.strip(),
            city=city.strip(),
            street=street.strip(),
            building_no=building.strip(),
            apartment_no=apt.strip(),
            postal_code=postal.strip(),
            post_office=post.strip(),
            status_in_register=status,
            ended_on=ended,
            pkd=_pkd_from_reports(reports),
            search=dict(search_row),
            reports=reports,
            is_test=self.is_test,
        )
        return entity

    def redacted_payload(self, entity: BirEntity) -> dict[str, Any]:
        """Zrzut do SourceSnapshot.raw: po redakcji, bez adresu ulicznego osoby fizycznej."""
        bundle: dict[str, Any] = {
            "search": entity.search,
            "reports": entity.reports,
            "meta": {
                "endpoint": self.endpoint,
                "public_url": self.public_url,
                "is_test": self.is_test,
                "typ": entity.typ,
                "silos_id": entity.silos_id,
            },
        }
        cleaned = redact(bundle)
        if entity.is_natural_person:
            cleaned = redact_sole_trader(cleaned)
        return cleaned

    def _fetch_reports_for(self, typ: str, silos: int | None, regon: str) -> dict[str, list[dict[str, str]]]:
        typ = (typ or "").upper()
        reports: dict[str, list[dict[str, str]]] = {}
        wanted: list[str] = []
        if typ == "P":
            wanted = [REPORT_OS_PRAWNA, REPORT_OS_PRAWNA_PKD]
        elif typ == "F":
            wanted = [REPORT_OS_FIZYCZNA_OGOLNE]
            if silos in ACTIVITY_REPORT_BY_SILOS:
                wanted.append(ACTIVITY_REPORT_BY_SILOS[silos])
            wanted.append(REPORT_OS_FIZYCZNA_PKD)
        elif typ == "LP":
            wanted = [REPORT_JEDN_LOK_PRAW]
        elif typ == "LF":
            wanted = [REPORT_JEDN_LOK_FIZ]
        for name in wanted:
            rows = self.fetch_full_report(regon, name)
            if rows:
                reports[name] = rows
        return reports

    def _ensure_session_call(self, action: str, inner_body: str, *, ns: str) -> str:
        if not self._sid:
            self.login()
        try:
            return self._call(action, inner_body, ns=ns, with_sid=True)
        except BirAuthError:
            self._sid = ""
            self.login()
            return self._call(action, inner_body, ns=ns, with_sid=True)

    def _call(self, action: str, inner_body: str, *, ns: str, with_sid: bool) -> str:
        envelope = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope" '
            f'xmlns:ns="{ns}" xmlns:dat="{NS_DAT}">'
            f'<soap:Header xmlns:wsa="{NS_WSA}">'
            f"<wsa:To>{_xml_escape(self.endpoint)}</wsa:To>"
            f"<wsa:Action>{_xml_escape(action)}</wsa:Action>"
            "</soap:Header>"
            f"<soap:Body>{inner_body}</soap:Body>"
            "</soap:Envelope>"
        )
        headers = {
            "Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"',
            "User-Agent": user_agent(),
        }
        if with_sid:
            if not self._sid:
                raise BirAuthError("Brak sesji BIR, najpierw Zaloguj.")
            headers["sid"] = self._sid
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
                response = client.post(self.endpoint, content=envelope.encode("utf-8"), headers=headers)
        except httpx.HTTPError as exc:
            raise BirAPIError(f"Błąd sieci przy zapytaniu do BIR/REGON: {exc}") from exc
        return self._parse_soap_result(response, action)

    def _parse_soap_result(self, response: httpx.Response, action: str) -> str:
        text = extract_soap_xml(response.text or "")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise BirAPIError(
                f"BIR zwróciło nieparowalną odpowiedź (HTTP {response.status_code}): {(response.text or '')[:300]}"
            ) from exc

        fault = _find_by_local(root, "Fault")
        if fault is not None:
            reason = _text(_find_by_local(fault, "Text") or _find_by_local(fault, "faultstring"))
            raise BirAPIError(f"Błąd SOAP BIR: {reason or 'Fault'}")

        result_el = None
        for suffix in ("Result",):
            for node in root.iter():
                if _local(node.tag).endswith(suffix) and _local(node.tag) != "Fault":
                    # ZalogujResult, WylogujResult, DaneSzukajPodmiotyResult, ...
                    if _local(node.tag).endswith("Result"):
                        result_el = node
                        break
            if result_el is not None:
                break
        if result_el is None:
            if response.status_code >= 400:
                raise BirAPIError(f"BIR zwróciło HTTP {response.status_code}: {text[:300]}")
            return ""
        value = "".join(result_el.itertext())
        return value


def _find_by_local(root: ET.Element, name: str) -> ET.Element | None:
    for node in root.iter():
        if _local(node.tag) == name:
            return node
    return None
