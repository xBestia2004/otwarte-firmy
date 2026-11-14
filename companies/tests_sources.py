"""Testy integracji CEIDG / VIES / GLEIF, wyszukiwarki i pełnych nazw z odpisu KRS."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import httpx
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from companies.enrich import enrich_gleif, enrich_vies, persist_ceidg_firm
from companies.models import Company, OfficialPersonName, Role, SourceSnapshot, matches_mask
from companies.services import persist_parsed_company
from packages.ingest.ceidg import parse_firm
from packages.ingest.gleif import parse_record
from packages.ingest.parser_krs import parse_odpis_aktualny
from packages.ingest.tests_clients import CEIDG_FIRMA, CEIDG_FIRMY, _mock_client
from packages.ingest.vies import ViesResult

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _fx(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _load_orlen() -> Company:
    payload = _fx("krs_odpis_aktualny_0000028860.json")
    return persist_parsed_company(parse_odpis_aktualny(payload), payload, note="test")


class MaskTests(TestCase):
    def test_matches_mask(self):
        self.assertTrue(matches_mask("Ireneusz", "I*******"))
        self.assertTrue(matches_mask("FIRLEJ", "F*****"))
        self.assertFalse(matches_mask("Jan", "I*******"))
        self.assertFalse(matches_mask("Ireneusza", "I*******"))
        self.assertTrue(matches_mask("Kowalska-Nowak", "K*************"))

    def test_model_clean_rejects_wrong_name(self):
        company = _load_orlen()
        obj = OfficialPersonName(
            company=company, body="ZARZĄD", function="PREZES ZARZĄDU",
            masked_given_name="I*******", masked_family_name="F*****",
            given_name="Jan", family_name="Kowalski",
        )
        with self.assertRaises(ValidationError):
            obj.full_clean()


class BoardNamesTests(TestCase):
    def setUp(self):
        self.company = _load_orlen()

    def test_masked_note_and_link(self):
        response = self.client.get(reverse("company-krs", args=["0000028860"]))
        self.assertContains(response, "Dlaczego imiona i nazwiska są zamaskowane?")
        self.assertContains(response, "https://wyszukiwarka-krs.ms.gov.pl/")
        self.assertContains(response, "I******* F*****")

    def test_command_fills_full_name_from_official_odpis(self):
        role = Role.objects.filter(company=self.company, function="PREZES ZARZĄDU").select_related("person").first()
        given = role.person.given_name[0] + "x" * (len(role.person.given_name) - 1)
        family = role.person.family_name[0] + "y" * (len(role.person.family_name) - 1)
        out = StringIO()
        call_command(
            "uzupelnij_zarzad", "0000028860",
            "--osoba", f"PREZES ZARZĄDU={given} {family}",
            "--osoba", "PREZES ZARZĄDU=Zła Osoba",
            "--stan-na", "2026-11-14", stdout=out, stderr=StringIO(),
        )
        self.assertIn("Zapisano: 1", out.getvalue())
        response = self.client.get(reverse("company-krs", args=["0000028860"]))
        self.assertContains(response, f"{given} {family}")
        self.assertContains(response, "z odpisu urzędowego")
        self.assertNotRegex(response.content.decode(), r"PESEL\s*[:.]?\s*[0-9]")


class EnrichmentTests(TestCase):
    def test_enrich_vies_and_gleif_create_snapshots(self):
        company = _load_orlen()
        vies_payload = _fx("vies_PL7740001454.json")
        gleif_payload = _fx("gleif_registeredAs_0000028860.json")
        with patch("packages.ingest.vies.http_client", _mock_client(lambda r: httpx.Response(200, json=vies_payload))), \
             patch("packages.ingest.gleif.http_client", _mock_client(lambda r: httpx.Response(200, json=gleif_payload))):
            self.assertTrue(enrich_vies(company))
            self.assertTrue(enrich_gleif(company))
        company.refresh_from_db()
        self.assertTrue(company.vies_valid)
        self.assertEqual(company.lei, "259400VVMM70CQREJT74")
        self.assertEqual(company.lei_status, "ISSUED")
        self.assertTrue(company.identifiers.filter(kind="lei", value=company.lei).exists())
        self.assertEqual(SourceSnapshot.objects.filter(company=company, source="vies").count(), 1)
        snap = SourceSnapshot.objects.get(company=company, source="gleif")
        self.assertEqual(snap.url, "https://search.gleif.org/#/record/259400VVMM70CQREJT74")
        response = self.client.get(reverse("company-krs", args=["0000028860"]))
        self.assertContains(response, "259400VVMM70CQREJT74")
        self.assertContains(response, "aktywny")
        self.assertContains(response, "VIES")

    def test_vies_for_sole_trader_drops_address(self):
        company = Company.objects.create(name="JAN TEST USŁUGI", nip="7740001454", bir_typ="F")
        from companies.enrich import persist_vies

        result = ViesResult("PL", "7740001454", True, "JAN TEST", "UL. DOMOWA 1", None, "https://x", {"address": "UL. DOMOWA 1", "name": "JAN TEST", "valid": True})
        snap = persist_vies(company, result)
        self.assertNotIn("address", snap.raw)
        company.refresh_from_db()
        self.assertEqual(company.vies_name, "")

    def test_persist_ceidg_firm_privacy_and_profile(self):
        firm = parse_firm(CEIDG_FIRMA["firma"][0], is_test=True)
        company = persist_ceidg_firm(firm, url="https://test-dane.biznes.gov.pl/api/ceidg/v3/firma?nip=2367852376")
        self.assertTrue(company.is_natural_person)
        self.assertEqual(company.seat_city, "Białystok")
        self.assertEqual(company.street, "")
        self.assertEqual(company.ceidg_status, "AKTYWNY")
        self.assertTrue(company.pkd_codes.filter(code="62.01.Z", is_primary=True).exists())
        snap = company.ceidg_snapshot
        self.assertEqual(snap.url, "https://www.biznes.gov.pl/pl/wyszukiwarka-firm/")
        self.assertNotIn("Zwierzyniecka", json.dumps(snap.raw, ensure_ascii=False))
        response = self.client.get(company.get_absolute_url())
        self.assertContains(response, "CEIDG")
        self.assertContains(response, "aktywna")
        self.assertNotContains(response, "Zwierzyniecka")
        self.assertNotContains(response, "adam@example.com")


@override_settings(EXTERNAL_SEARCH_ENABLED=True)
class UnifiedSearchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = _load_orlen()
        self.gleif_payload = _fx("gleif_fulltext_orlen.json")
        env = patch.dict("os.environ", {"CEIDG_API_TOKEN": "", "CEIDG_THROTTLE": "0"})
        env.start()
        self.addCleanup(env.stop)

    def _gleif(self, calls=None):
        return patch("packages.ingest.gleif.http_client", _mock_client(lambda r: httpx.Response(200, json=self.gleif_payload), calls))

    def test_name_search_merges_local_and_gleif_without_duplicates(self):
        with self._gleif():
            response = self.client.get(reverse("home"), {"q": "Orlen"})
        html = response.content.decode()
        self.assertEqual(html.count(">ORLEN SPÓŁKA AKCYJNA<"), 1)
        self.assertIn("ORLEN UPSTREAM POLSKA", html)
        self.assertIn("gleif", html.lower())
        # bez tokenu: jasny komunikat, jak zdobyć bezpłatny token CEIDG
        self.assertIn("CEIDG_API_TOKEN", html)
        self.assertIn("https://www.biznes.gov.pl/pl/e-uslugi/00_9999_00", html)

    def test_typing_does_not_hit_external_registers(self):
        calls: list = []
        with self._gleif(calls):
            response = self.client.get(reverse("search-partial"), {"q": "Orlen"}, HTTP_HX_TRIGGER="q")
        self.assertEqual(calls, [])
        self.assertContains(response, "Szukaj też w rejestrach")

    def test_submit_hits_ceidg_and_gleif_when_token_set(self):
        ceidg_calls: list = []
        with patch.dict("os.environ", {"CEIDG_API_TOKEN": "tok"}), self._gleif(), patch(
            "packages.ingest.ceidg.http_client",
            _mock_client(lambda r: httpx.Response(200, json=CEIDG_FIRMY), ceidg_calls),
        ):
            response = self.client.get(reverse("search-partial"), {"q": "Integracja"}, HTTP_HX_TRIGGER="szukaj-form")
        self.assertEqual(len(ceidg_calls), 1)
        self.assertContains(response, "Adam IntegracjaMGMF")
        self.assertContains(response, "/nip/3563457932")
        self.assertContains(response, "wykreślona")
        self.assertNotContains(response, "Zwierzyniecka")

    def test_eu_vat_query_uses_vies(self):
        payload = {"countryCode": "DE", "vatNumber": "811569869", "valid": True, "name": "---", "address": "---", "requestDate": "2026-11-14T00:00:00.000Z"}
        with patch("packages.ingest.vies.http_client", _mock_client(lambda r: httpx.Response(200, json=payload))):
            response = self.client.get(reverse("home"), {"q": "DE811569869"})
        self.assertContains(response, "DE811569869")
        self.assertContains(response, "aktywny w VIES")

    def test_lei_query_finds_local_company(self):
        self.company.lei = "259400VVMM70CQREJT74"
        self.company.save()
        response = self.client.get(reverse("search-partial"), {"q": "259400VVMM70CQREJT74"})
        self.assertContains(response, "0000028860")

    def test_lei_page_redirects_to_krs(self):
        record = _fx("gleif_registeredAs_0000028860.json")["data"][0]
        with patch("packages.ingest.gleif.http_client", _mock_client(lambda r: httpx.Response(200, json={"data": record}))):
            response = self.client.get(reverse("company-lei", args=["259400VVMM70CQREJT74"]))
        # ORLEN jest w bazie, ale bez LEI → przekierowanie na KRS z pobraniem
        self.assertEqual(response.status_code, 302)
        self.assertIn("/krs/0000028860", response["Location"])

    def test_refresh_endpoint(self):
        with patch("companies.views.refresh_external_sources", return_value={"vies": True, "gleif": False, "ceidg": False}) as mocked:
            response = self.client.post(reverse("refresh-external", args=[self.company.pk]))
        self.assertEqual(response.status_code, 302)
        mocked.assert_called_once()
        self.assertEqual(self.client.get(reverse("refresh-external", args=[self.company.pk])).status_code, 405)
