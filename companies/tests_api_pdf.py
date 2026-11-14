"""Testy publicznego API i raportu PDF (bez sieci)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from companies.models import Company, OfficialPersonName, Role
from companies.services import persist_parsed_company
from packages.ingest.parser_krs import parse_odpis_aktualny

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _load_orlen() -> Company:
    payload = json.loads((FIXTURES / "krs_odpis_aktualny_0000028860.json").read_text(encoding="utf-8"))
    return persist_parsed_company(parse_odpis_aktualny(payload), payload, note="test")


@override_settings(API_RATE_LIMIT=100, API_RATE_WINDOW=60, API_LIVE_LOOKUP=False)
class ApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = _load_orlen()

    def test_firma_by_krs_has_sources_and_no_pesel(self):
        response = self.client.get(reverse("api-krs", args=["28860"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Access-Control-Allow-Origin"], "*")
        self.assertEqual(response["X-RateLimit-Limit"], "100")
        data = response.json()["firma"]
        self.assertEqual(data["identyfikatory"]["krs"], "0000028860")
        self.assertEqual(data["identyfikatory"]["nip"], "7740001454")
        self.assertEqual(data["rejestr"]["zrodlo"]["kod"], "krs")
        self.assertIn("pobrano", data["reprezentacja"]["zrodlo"])
        self.assertTrue(data["reprezentacja"]["sklad"])
        self.assertTrue(data["reprezentacja"]["sklad"][0]["zamaskowane_przez_api_krs"])
        self.assertTrue(data["pkd"]["lista"])
        body = response.content.decode()
        self.assertNotRegex(body, r"PESEL\s*[:.]?\s*[0-9]")
        self.assertNotIn('"pesel"', body.lower())

    def test_firma_by_nip_and_regon(self):
        self.assertEqual(self.client.get(reverse("api-nip", args=["7740001454"])).status_code, 200)
        self.assertEqual(self.client.get(reverse("api-regon", args=["610188201"])).status_code, 200)

    def test_errors(self):
        self.assertEqual(self.client.get(reverse("api-krs", args=["0000000001"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("api-nip", args=["123"])).status_code, 400)
        r = self.client.get(reverse("api-search"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("blad", r.json())
        self.assertEqual(self.client.post(reverse("api-krs", args=["0000028860"])).status_code, 405)

    def test_options_preflight(self):
        r = self.client.options(reverse("api-krs", args=["0000028860"]))
        self.assertEqual(r.status_code, 204)
        self.assertIn("GET", r["Access-Control-Allow-Methods"])

    def test_search(self):
        r = self.client.get(reverse("api-search"), {"q": "orlen"})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["rodzaj"], "name")
        self.assertEqual(data["wyniki"][0]["krs"], "0000028860")
        self.assertIn("local", data["wyniki"][0]["zrodla"])
        self.assertTrue(data["wyniki"][0]["url"].startswith("http"))

    def test_index(self):
        r = self.client.get(reverse("api-index"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("endpointy", r.json())
        self.assertEqual(self.client.get(reverse("api-docs")).status_code, 200)

    @override_settings(API_RATE_LIMIT=3, API_RATE_WINDOW=60)
    def test_rate_limit_per_ip(self):
        url = reverse("api-krs", args=["0000028860"])
        codes = [self.client.get(url, REMOTE_ADDR="10.0.0.1").status_code for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])
        blocked = self.client.get(url, REMOTE_ADDR="10.0.0.1")
        self.assertIn("Retry-After", blocked)
        self.assertEqual(self.client.get(url, REMOTE_ADDR="10.0.0.2").status_code, 200)

    @override_settings(API_LIVE_LOOKUP=True)
    def test_live_lookup_for_unknown_nip(self):
        with patch("companies.api.fetch_and_store_by_identifier", return_value=self.company) as mocked:
            r = self.client.get(reverse("api-nip", args=["5250007738"]))
        self.assertEqual(r.status_code, 200)
        mocked.assert_called_once_with(nip="5250007738", regon="")


try:
    import pypdf  # noqa: F401

    HAS_PYPDF = True
except ImportError:  # pragma: no cover
    HAS_PYPDF = False


@skipUnless(HAS_PYPDF, "pip install -r requirements-dev.txt (pypdf)")
class PdfReportTests(TestCase):
    def setUp(self):
        self.company = _load_orlen()

    def _text(self, content: bytes) -> str:
        from pypdf import PdfReader

        return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)

    def test_pdf_by_krs_and_nip(self):
        role = Role.objects.filter(company=self.company, function="PREZES ZARZĄDU").select_related("person").first()
        OfficialPersonName.objects.create(
            company=self.company, body=role.body, function=role.function,
            masked_given_name=role.person.given_name, masked_family_name=role.person.family_name,
            # polskie znaki muszą przejść przez osadzoną czcionkę DejaVu
            given_name=(role.person.given_name[0] + "ółćęś").ljust(len(role.person.given_name), "a"),
            family_name=role.person.family_name[0] + "a" * (len(role.person.family_name) - 1),
        )
        response = self.client.get(reverse("report-krs", args=["0000028860"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("otwarte-firmy-0000028860.pdf", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"%PDF"))
        text = self._text(response.content)
        for needle in ("ORLEN SPÓŁKA AKCYJNA", "0000028860", "7740001454", "PKD", "Źródło", "AGPL-3.0", "z odpisu urzędowego", "ółćęś"):
            self.assertIn(needle, text)
        self.assertNotRegex(text, r"PESEL\s*[:.]?\s*[0-9]")
        nip = self.client.get(reverse("report-nip", args=["7740001454"]))
        self.assertEqual(nip.status_code, 200)
        self.assertEqual(self.client.get(reverse("report-krs", args=["0000000001"])).status_code, 404)

    def test_profile_has_pdf_button(self):
        response = self.client.get(reverse("company-krs", args=["0000028860"]))
        self.assertContains(response, "Pobierz raport PDF")
        self.assertContains(response, reverse("report-krs", args=["0000028860"]))
