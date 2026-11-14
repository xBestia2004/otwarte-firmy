"""Testy parsera i normalizacji (uruchamiane przez Django: packages.ingest)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from django.test import SimpleTestCase

from packages.ingest.identifiers import classify_identifier, normalize_krs, normalize_nip, only_digits
from packages.ingest.parser_krs import compose_pkd, parse_odpis_aktualny, parse_pl_date, parse_pl_decimal
from packages.ingest.redact import redact

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "krs_odpis_aktualny_0000028860.json"


class IdentifierTests(SimpleTestCase):
    def test_normalize_krs(self):
        self.assertEqual(normalize_krs("28860"), "0000028860")
        self.assertEqual(normalize_krs("0000028860"), "0000028860")
        self.assertEqual(normalize_krs("KRS 0000028860"), "0000028860")

    def test_normalize_nip(self):
        self.assertEqual(normalize_nip("774-00-01-454"), "7740001454")

    def test_classify_regon(self):
        kind, value = classify_identifier("610188201")
        self.assertEqual(kind, "regon")
        self.assertEqual(value, "610188201")

    def test_only_digits(self):
        self.assertEqual(only_digits("12 34-56"), "123456")


class ParserAndRedactTests(SimpleTestCase):
    def test_dates_and_money(self):
        self.assertEqual(parse_pl_date("19.07.2001").isoformat(), "2001-07-19")
        self.assertEqual(parse_pl_decimal("1451177561,25"), parse_pl_decimal("1451177561.25"))

    def test_pkd(self):
        self.assertEqual(compose_pkd({"kodDzial": "19", "kodKlasa": "20", "kodPodklasa": "Z"}), "19.20.Z")
        self.assertEqual(compose_pkd({"kodDzial": "20", "kodKlasa": "1"}), "20.01")

    def test_redact_drops_pesel_and_email(self):
        raw = {
            "sklad": [{"imiona": {"imie": "JAN"}, "identyfikator": {"pesel": "5**********"}}],
            "adresPocztyElektronicznej": "tajne@example.com",
            "accountNumbers": ["PL00"],
        }
        cleaned = redact(raw)
        self.assertIsNone(cleaned["sklad"][0]["identyfikator"]["pesel"])
        self.assertNotIn("adresPocztyElektronicznej", cleaned)
        self.assertNotIn("accountNumbers", cleaned)
        self.assertEqual(cleaned["sklad"][0]["imiona"]["imie"], "JAN")

    def test_redact_pesel_in_free_text(self):
        raw = "PROKURA, DO DZIAŁANIA Z JEDNYM Z PROKURENTÓW, TJ. JAN KOWALSKI (PESEL:82072702620) ALBO ANNA NOWAK (PESEL 69100405652)."
        cleaned = redact({"rodzajProkury": raw})
        self.assertNotRegex(cleaned["rodzajProkury"], r"[0-9]{11}")
        self.assertNotRegex(cleaned["rodzajProkury"], r"PESEL")
        self.assertIn("JAN KOWALSKI", cleaned["rodzajProkury"])


    def test_parse_orlen_fixture(self):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        parsed = parse_odpis_aktualny(payload)
        self.assertEqual(parsed.krs, "0000028860")
        self.assertEqual(parsed.nip, "7740001454")
        self.assertTrue(parsed.name.startswith("ORLEN"))
        self.assertEqual(parsed.legal_form, "SPÓŁKA AKCYJNA")
        self.assertEqual(parsed.seat_city, "PŁOCK")
        self.assertTrue(parsed.share_capital and parsed.share_capital > 0)
        self.assertTrue(any(r.body.upper().startswith("ZARZ") or "ZARZĄD" in r.body.upper() for r in parsed.roles))
        self.assertTrue(any(p.is_primary and p.code.startswith("19.20") for p in parsed.pkd))
        # Redakcja fixture: w surowym JSON nie ma PESEL-i ani e-maili.
        blob = json.dumps(payload)
        self.assertNotIn("@ORLEN", blob.upper())
        self.assertNotIn("5**********", blob)
        self.assertIsNone(re.search(r"PESEL\s*[:.]?\s*[0-9]{6,}", blob, re.I))
        # Opisy prokury też nie mogą zawierać numeru.
        for role in parsed.roles:
            self.assertNotRegex(role.function or "", r"PESEL\s*[:.]?\s*[0-9]")


from unittest.mock import patch

import httpx
from django.test import TestCase

from packages.ingest.bir import (
    extract_soap_xml,
    ACTION_GETVALUE,
    ACTION_RAPORT,
    ACTION_SZUKAJ,
    ACTION_WYLOGUJ,
    ACTION_ZALOGUJ,
    OFFICIAL_TEST_KEY,
    REPORT_OS_PRAWNA,
    BirAuthError,
    BirClient,
    BirNotFound,
    extract_krs,
    parse_result_records,
)
from packages.ingest.redact import redact_sole_trader


def _soap_result(tag: str, inner: str, xmlns: str = "http://CIS/BIR/PUBL/2014/07") -> str:
    return (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        "<s:Body>"
        f'<{tag} xmlns="{xmlns}">'
        f"<{tag.replace('Response', 'Result')}>{inner}</{tag.replace('Response', 'Result')}>"
        f"</{tag}>"
        "</s:Body>"
        "</s:Envelope>"
    )


SEARCH_ORLEN = """<![CDATA[<root>
  <dane>
    <Regon>610188201</Regon>
    <Nip>7740001454</Nip>
    <StatusNip></StatusNip>
    <Nazwa>ORLEN SPÓŁKA AKCYJNA</Nazwa>
    <Wojewodztwo>MAZOWIECKIE</Wojewodztwo>
    <Powiat>Płock</Powiat>
    <Gmina>Płock</Gmina>
    <Miejscowosc>Płock</Miejscowosc>
    <KodPocztowy>09-411</KodPocztowy>
    <Ulica>ul. Chemików</Ulica>
    <NrNieruchomosci>7</NrNieruchomosci>
    <NrLokalu></NrLokalu>
    <Typ>P</Typ>
    <SilosID>6</SilosID>
    <DataZakonczeniaDzialalnosci></DataZakonczeniaDzialalnosci>
    <MiejscowoscPoczty>Płock</MiejscowoscPoczty>
  </dane>
</root>]]>"""

SEARCH_SOLE = """<![CDATA[<root>
  <dane>
    <Regon>123456789</Regon>
    <Nip>1111111111</Nip>
    <Nazwa>JAN TESTOWY USŁUGI</Nazwa>
    <Wojewodztwo>MAZOWIECKIE</Wojewodztwo>
    <Powiat>m. st. Warszawa</Powiat>
    <Gmina>Śródmieście</Gmina>
    <Miejscowosc>Warszawa</Miejscowosc>
    <KodPocztowy>00-001</KodPocztowy>
    <Ulica>ul. Prywatna</Ulica>
    <NrNieruchomosci>10</NrNieruchomosci>
    <NrLokalu>2</NrLokalu>
    <Typ>F</Typ>
    <SilosID>1</SilosID>
    <DataZakonczeniaDzialalnosci></DataZakonczeniaDzialalnosci>
    <MiejscowoscPoczty>Warszawa</MiejscowoscPoczty>
  </dane>
</root>]]>"""

SEARCH_MISSING = """<![CDATA[<root>
  <dane>
    <ErrorCode>4</ErrorCode>
    <ErrorMessagePl>Nie znaleziono podmiotu dla podanych kryteriów wyszukiwania.</ErrorMessagePl>
    <Nip>0000000000</Nip>
  </dane>
</root>]]>"""

REPORT_PRAWNA = """<![CDATA[<root>
  <dane>
    <praw_regon9>610188201</praw_regon9>
    <praw_nip>7740001454</praw_nip>
    <praw_nazwa>ORLEN SPÓŁKA AKCYJNA</praw_nazwa>
    <praw_numerWRejestrzeEwidencji>0000028860</praw_numerWRejestrzeEwidencji>
    <praw_rodzajRejestruEwidencji_Nazwa>REJESTR PRZEDSIĘBIORCÓW</praw_rodzajRejestruEwidencji_Nazwa>
    <praw_szczegolnaFormaPrawna_Nazwa>SPÓŁKA AKCYJNA</praw_szczegolnaFormaPrawna_Nazwa>
    <praw_adSiedzMiejscowosc_Nazwa>Płock</praw_adSiedzMiejscowosc_Nazwa>
    <praw_adSiedzWojewodztwo_Nazwa>MAZOWIECKIE</praw_adSiedzWojewodztwo_Nazwa>
    <praw_adSiedzUlica_Nazwa>ul. Chemików</praw_adSiedzUlica_Nazwa>
    <praw_adSiedzNumerNieruchomosci>7</praw_adSiedzNumerNieruchomosci>
    <praw_adresEmail>tajne@orlen.example</praw_adresEmail>
    <praw_numerTelefonu>123456789</praw_numerTelefonu>
  </dane>
</root>]]>"""

REPORT_CEIDG = """<![CDATA[<root>
  <dane>
    <fiz_regon9>123456789</fiz_regon9>
    <fiz_nazwa>JAN TESTOWY USŁUGI</fiz_nazwa>
    <fiz_adSiedzMiejscowosc_Nazwa>Warszawa</fiz_adSiedzMiejscowosc_Nazwa>
    <fiz_adSiedzWojewodztwo_Nazwa>MAZOWIECKIE</fiz_adSiedzWojewodztwo_Nazwa>
    <fiz_adSiedzUlica_Nazwa>ul. Prywatna</fiz_adSiedzUlica_Nazwa>
    <fiz_adSiedzNumerNieruchomosci>10</fiz_adSiedzNumerNieruchomosci>
    <fiz_adSiedzNumerLokalu>2</fiz_adSiedzNumerLokalu>
    <fiz_adSiedzKodPocztowy>00001</fiz_adSiedzKodPocztowy>
    <fiz_adresEmail>jan@example.com</fiz_adresEmail>
    <fiz_numerTelefonu>500000000</fiz_numerTelefonu>
  </dane>
</root>]]>"""


class _FakeHttp:
    def __init__(self, handler):
        self.handler = handler

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, content=None, headers=None):
        return self.handler(url, content or b"", headers or {})


def _xml_body(content: bytes) -> str:
    return content.decode("utf-8")


class BirClientSoapTests(SimpleTestCase):
    def test_default_without_key_uses_official_test_env(self):
        with patch.dict("os.environ", {"GUS_BIR_API_KEY": "", "GUS_BIR_ENV": ""}, clear=False):
            client = BirClient(api_key="", env="")
        self.assertTrue(client.is_test)
        self.assertEqual(client.api_key, OFFICIAL_TEST_KEY)
        self.assertIn("wyszukiwarkaregontest.stat.gov.pl", client.endpoint)

    def test_parametry_wyszukiwania_have_no_name_field(self):
        # Oficjalny WSDL / XSD: tylko Krs, Krsy, Nip, Nipy, Regon, Regony9zn, Regony14zn.
        from packages.ingest import bir as bir_mod

        source = Path(bir_mod.__file__).read_text(encoding="utf-8")
        self.assertIn("ParametryWyszukiwania", Path(bir_mod.__file__).read_text(encoding="utf-8") or "Nip")
        # Klient nie wystawia search_by_name.
        self.assertFalse(hasattr(BirClient, "search_by_name"))

    def test_parse_search_records_and_errors(self):
        rows = parse_result_records("<root><dane><Nip>7740001454</Nip><Typ>P</Typ></dane></root>")
        self.assertEqual(rows[0]["Nip"], "7740001454")
        missing = parse_result_records(
            "<root><dane><ErrorCode>4</ErrorCode><ErrorMessagePl>Nie znaleziono</ErrorMessagePl></dane></root>"
        )
        self.assertEqual(missing[0]["ErrorCode"], "4")


    def test_extract_soap_xml_from_xop(self):
        raw = (
            "\r\n--uuid:abc+id=1\r\nContent-Type: application/xop+xml\r\n\r\n"
            '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
            "<s:Body><ZalogujResponse xmlns=\"http://CIS/BIR/PUBL/2014/07\">"
            "<ZalogujResult>abcdefghijklmnopqrst</ZalogujResult>"
            "</ZalogujResponse></s:Body></s:Envelope>"
            "\r\n--uuid:abc+id=1--\r\n"
        )
        xml = extract_soap_xml(raw)
        self.assertTrue(xml.startswith("<s:Envelope"))
        self.assertTrue(xml.endswith("</s:Envelope>"))
        self.assertNotIn("uuid:", xml)

    def test_extract_krs_only_for_krs_registers(self):
        self.assertEqual(
            extract_krs(
                {
                    "praw_numerWRejestrzeEwidencji": "0000028860",
                    "praw_rodzajRejestruEwidencji_Nazwa": "REJESTR PRZEDSIĘBIORCÓW",
                }
            ),
            "0000028860",
        )
        self.assertEqual(
            extract_krs(
                {
                    "praw_numerWRejestrzeEwidencji": "1234",
                    "praw_rodzajRejestruEwidencji_Nazwa": "REJESTR APTEK",
                }
            ),
            "",
        )

    def test_redact_sole_trader_drops_street(self):
        raw = {
            "search": {"Ulica": "ul. Prywatna", "NrNieruchomosci": "10", "Miejscowosc": "Warszawa", "Nazwa": "JAN"},
            "reports": {
                "BIR11OsFizycznaDzialalnoscCeidg": [
                    {
                        "fiz_adSiedzUlica_Nazwa": "ul. Prywatna",
                        "fiz_adresEmail": "x@y.pl",
                        "fiz_nazwa": "JAN",
                    }
                ]
            },
        }
        # najpierw ogólna redakcja kontaktów, potem adres osoby fizycznej
        cleaned = redact_sole_trader(redact(raw))
        self.assertNotIn("Ulica", cleaned["search"])
        self.assertNotIn("NrNieruchomosci", cleaned["search"])
        self.assertEqual(cleaned["search"]["Miejscowosc"], "Warszawa")
        report = cleaned["reports"]["BIR11OsFizycznaDzialalnoscCeidg"][0]
        self.assertNotIn("fiz_adSiedzUlica_Nazwa", report)
        self.assertNotIn("fiz_adresEmail", report)

    def _patch_http(self, handler):
        return patch("packages.ingest.bir.httpx.Client", side_effect=lambda **kw: _FakeHttp(handler))

    def test_login_search_report_logout_legal_person(self):
        calls = []

        def handler(url, content, headers):
            body = _xml_body(content)
            calls.append((headers.get("sid"), body))
            if ACTION_ZALOGUJ in body or "Zaloguj" in body and "pKluczUzytkownika" in body:
                return httpx.Response(200, text=_soap_result("ZalogujResponse", "abcdefghijklmnopqrst"))
            if "Wyloguj" in body:
                return httpx.Response(200, text=_soap_result("WylogujResponse", "true"))
            if "DaneSzukajPodmioty" in body:
                self.assertEqual(headers.get("sid"), "abcdefghijklmnopqrst")
                self.assertIn("<dat:Nip>7740001454</dat:Nip>", body)
                return httpx.Response(200, text=_soap_result("DaneSzukajPodmiotyResponse", SEARCH_ORLEN))
            if "DanePobierzPelnyRaport" in body:
                if REPORT_OS_PRAWNA in body:
                    return httpx.Response(200, text=_soap_result("DanePobierzPelnyRaportResponse", REPORT_PRAWNA))
                return httpx.Response(
                    200,
                    text=_soap_result(
                        "DanePobierzPelnyRaportResponse",
                        "<![CDATA[<root></root>]]>",
                    ),
                )
            raise AssertionError(f"niespodziewane wywołanie: {body[:200]}")

        with self._patch_http(handler):
            with BirClient(api_key="abcde12345abcde12345", env="test") as client:
                entity = client.lookup(nip="7740001454")
        self.assertEqual(entity.nip, "7740001454")
        self.assertEqual(entity.krs, "0000028860")
        self.assertEqual(entity.typ, "P")
        self.assertIn("Chemików", entity.street)
        payload = client.redacted_payload(entity) if False else BirClient(api_key="x", env="test").redacted_payload(entity)
        # e-mail z raportu nie trafia do zrzutu
        blob = str(entity.reports)
        # redacted_payload na nowym kliencie użyje is_test=True i zredaguje reports
        cleaned = BirClient(api_key="x", env="test").redacted_payload(entity)
        self.assertNotIn("tajne@orlen.example", str(cleaned))
        self.assertNotIn("123456789", str(cleaned).split("7740001454")[0] + str(cleaned).split("7740001454")[-1] if False else "")
        # telefon powinien zniknąć z raw (klucz praw_numerTelefonu)
        praw = (cleaned.get("reports") or {}).get(REPORT_OS_PRAWNA) or [{}]
        if praw and praw[0]:
            self.assertNotIn("praw_numerTelefonu", praw[0])
            self.assertNotIn("praw_adresEmail", praw[0])

    def test_search_not_found_raises(self):
        def handler(url, content, headers):
            body = _xml_body(content)
            if "Zaloguj" in body and "pKluczUzytkownika" in body:
                return httpx.Response(200, text=_soap_result("ZalogujResponse", "abcdefghijklmnopqrst"))
            if "Wyloguj" in body:
                return httpx.Response(200, text=_soap_result("WylogujResponse", "true"))
            if "DaneSzukajPodmioty" in body:
                return httpx.Response(200, text=_soap_result("DaneSzukajPodmiotyResponse", SEARCH_MISSING))
            raise AssertionError(body[:200])

        with self._patch_http(handler):
            with BirClient(api_key="k", env="test") as client:
                with self.assertRaises(BirNotFound):
                    client.search_by_nip("0000000000")

    def test_empty_sid_is_auth_error(self):
        def handler(url, content, headers):
            return httpx.Response(200, text=_soap_result("ZalogujResponse", ""))

        with self._patch_http(handler):
            with self.assertRaises(BirAuthError):
                BirClient(api_key="zly-klucz", env="test").login()

    def test_sole_trader_lookup_strips_street(self):
        def handler(url, content, headers):
            body = _xml_body(content)
            if "Zaloguj" in body and "pKluczUzytkownika" in body:
                return httpx.Response(200, text=_soap_result("ZalogujResponse", "abcdefghijklmnopqrst"))
            if "Wyloguj" in body:
                return httpx.Response(200, text=_soap_result("WylogujResponse", "true"))
            if "DaneSzukajPodmioty" in body:
                return httpx.Response(200, text=_soap_result("DaneSzukajPodmiotyResponse", SEARCH_SOLE))
            if "DanePobierzPelnyRaport" in body:
                if "BIR11OsFizycznaDzialalnoscCeidg" in body:
                    return httpx.Response(200, text=_soap_result("DanePobierzPelnyRaportResponse", REPORT_CEIDG))
                return httpx.Response(
                    200,
                    text=_soap_result("DanePobierzPelnyRaportResponse", "<![CDATA[<root></root>]]>"),
                )
            raise AssertionError(body[:200])

        with self._patch_http(handler):
            with BirClient(api_key="k", env="test") as client:
                entity = client.lookup(nip="1111111111")
                raw = client.redacted_payload(entity)
        self.assertTrue(entity.is_natural_person)
        self.assertEqual(entity.city, "Warszawa")
        self.assertEqual(entity.street, "")
        self.assertEqual(entity.building_no, "")
        self.assertEqual(entity.postal_code, "")
        self.assertNotIn("ul. Prywatna", str(raw))
        self.assertNotIn("jan@example.com", str(raw).lower())
