"""Testy klientów CEIDG, VIES i GLEIF: HTTP zamockowany (httpx.MockTransport)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase

from packages.ingest.ceidg import CeidgClient, CeidgError, CeidgNotConfigured, CeidgNotFound, redact_ceidg
from packages.ingest.gleif import GleifClient, GleifNotFound
from packages.ingest.identifiers import (
    detect_query,
    is_valid_lei,
    is_valid_nip,
    is_valid_regon,
    parse_eu_vat,
)
from packages.ingest.vies import ViesClient, ViesError

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _mock_client(handler, calls: list | None = None):
    def factory(timeout: float = 20.0):
        def wrapped(request: httpx.Request) -> httpx.Response:
            if calls is not None:
                calls.append(request)
            return handler(request)

        return httpx.Client(transport=httpx.MockTransport(wrapped), timeout=timeout)

    return factory


# Przykład z oficjalnej dokumentacji API CEIDG v3 (dane testowe „IntegracjaMGMF”),
# uzupełniony o pola kontaktowe, których NIE wolno nam zapisać.
CEIDG_FIRMA = {
    "firma": [
        {
            "id": "31F87519-9395-4FCF-8E19-6D5C0522FA7A",
            "nazwa": "Adam IntegracjaMGMF - Zmiana",
            "adresDzialalnosci": {
                "ulica": "ul. Zwierzyniecka",
                "budynek": "1",
                "miasto": "Białystok",
                "wojewodztwo": "PODLASKIE",
                "powiat": "Białystok",
                "gmina": "Białystok",
                "kraj": "PL",
                "kod": "15-333",
            },
            "adresKorespondencyjny": {"ulica": "ul. Prywatna", "budynek": "9", "miasto": "Białystok"},
            "wlasciciel": {"imie": "Adam", "nazwisko": "IntegracjaMGMF - Zmiana", "nip": "2367852376", "regon": "29883786011481"},
            "obywatelstwa": [{"symbol": "PL", "kraj": "Polska"}],
            "pkd": [{"kod": "3030Z", "nazwa": "Produkcja statków powietrznych"}, {"kod": "6201Z", "nazwa": "Programowanie"}],
            "pkdGlowny": {"kod": "6201Z", "nazwa": "Programowanie"},
            "dataRozpoczecia": "2014-07-28",
            "status": "AKTYWNY",
            "telefon": "+48 600 000 000",
            "email": "adam@example.com",
            "adresDoreczenElektronicznych": "AE:PL-00000-00000-AAAAA-00",
            "link": "https://test-dane.biznes.gov.pl/api/ceidg/v3/firma/31F87519-9395-4FCF-8E19-6D5C0522FA7A",
        }
    ]
}

CEIDG_FIRMY = {
    "firmy": [
        {
            "id": "9D2531B1-6DED-4538-95EA-22FF2C7D2E20",
            "nazwa": "Adam IntegracjaMGMF",
            "adresDzialalnosci": {"ulica": "ul. Zwierzyniecka", "budynek": "1", "miasto": "Białystok", "kod": "15-333"},
            "wlasciciel": {"imie": "Adam", "nazwisko": "IntegracjaMGMF", "nip": "3563457932", "regon": "618155359"},
            "dataRozpoczecia": "2014-07-29",
            "status": "WYKRESLONY",
            "link": "https://test-dane.biznes.gov.pl/api/ceidg/v3/firma/9D2531B1-6DED-4538-95EA-22FF2C7D2E20",
        }
    ],
    "count": 1,
    "links": {},
}


class IdentifierDetectionTests(SimpleTestCase):
    def test_checksums(self):
        self.assertTrue(is_valid_nip("7740001454"))
        self.assertFalse(is_valid_nip("7740001455"))
        self.assertTrue(is_valid_regon("610188201"))
        self.assertTrue(is_valid_lei("259400VVMM70CQREJT74"))
        self.assertFalse(is_valid_lei("259400VVMM70CQREJT75"))

    def test_detect(self):
        self.assertEqual(detect_query("774-000-14-54"), ("nip_or_krs", "7740001454"))
        self.assertEqual(detect_query("PL7740001454"), ("nip_or_krs", "7740001454"))
        self.assertEqual(detect_query("610188201")[0], "regon")
        self.assertEqual(detect_query("259400vvmm70cqrejt74"), ("lei", "259400VVMM70CQREJT74"))
        self.assertEqual(detect_query("DE 811569869"), ("eu_vat", "DE:811569869"))
        self.assertEqual(detect_query("GR123456789"), ("eu_vat", "EL:123456789"))
        self.assertEqual(detect_query("Orlen")[0], "name")
        self.assertEqual(detect_query("Deutsche Bank")[0], "name")
        self.assertIsNone(parse_eu_vat("ORLEN"))


class ViesClientTests(SimpleTestCase):
    def test_valid_number_from_fixture(self):
        calls: list = []
        payload = _fixture("vies_PL7740001454.json")
        with patch("packages.ingest.vies.http_client", _mock_client(lambda r: httpx.Response(200, json=payload), calls)):
            result = ViesClient().check("PL", "7740001454")
        self.assertTrue(result.valid)
        self.assertEqual(result.name, "ORLEN SPÓŁKA AKCYJNA")
        self.assertEqual(result.full_number, "PL7740001454")
        body = json.loads(calls[0].content)
        self.assertEqual(body, {"countryCode": "PL", "vatNumber": "7740001454"})
        self.assertTrue(str(calls[0].url).endswith("/rest-api/check-vat-number"))

    def test_invalid_number_and_dashes(self):
        payload = {"countryCode": "PL", "vatNumber": "1234567890", "valid": False, "name": "---", "address": "---"}
        with patch("packages.ingest.vies.http_client", _mock_client(lambda r: httpx.Response(200, json=payload))):
            result = ViesClient().check("PL", "PL1234567890")
        self.assertFalse(result.valid)
        self.assertEqual(result.name, "")

    def test_member_state_unavailable(self):
        payload = {"actionSucceed": False, "errorWrappers": [{"error": "MS_UNAVAILABLE"}]}
        with patch("packages.ingest.vies.http_client", _mock_client(lambda r: httpx.Response(200, json=payload))):
            with self.assertRaises(ViesError) as ctx:
                ViesClient().check("DE", "811569869")
        self.assertEqual(ctx.exception.code, "MS_UNAVAILABLE")

    def test_unknown_country(self):
        with self.assertRaises(ViesError):
            ViesClient().check("US", "123")


class GleifClientTests(SimpleTestCase):
    def test_find_by_krs(self):
        calls: list = []
        payload = _fixture("gleif_registeredAs_0000028860.json")
        with patch("packages.ingest.gleif.http_client", _mock_client(lambda r: httpx.Response(200, json=payload), calls)):
            record = GleifClient().find_by_krs("28860")
        self.assertEqual(record.lei, "259400VVMM70CQREJT74")
        self.assertEqual(record.krs, "0000028860")
        self.assertEqual(record.registration_status, "ISSUED")
        self.assertIn("filter%5Bentity.registeredAs%5D=0000028860", str(calls[0].url))

    def test_search_by_name(self):
        payload = _fixture("gleif_fulltext_orlen.json")
        with patch("packages.ingest.gleif.http_client", _mock_client(lambda r: httpx.Response(200, json=payload))):
            records = GleifClient().search_by_name("ORLEN")
        self.assertGreaterEqual(len(records), 2)
        self.assertTrue(all(r.lei for r in records))
        self.assertEqual(records[0].krs, "0000028860")

    def test_get_404(self):
        with patch("packages.ingest.gleif.http_client", _mock_client(lambda r: httpx.Response(404, json={"errors": []}))):
            with self.assertRaises(GleifNotFound):
                GleifClient().get("259400VVMM70CQREJT74")

    def test_short_name_skips_network(self):
        self.assertEqual(GleifClient().search_by_name("ab"), [])


class CeidgClientTests(SimpleTestCase):
    def setUp(self):
        patcher = patch.dict("os.environ", {"CEIDG_THROTTLE": "0"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_disabled_without_token(self):
        client = CeidgClient(token="")
        self.assertFalse(client.enabled)
        with self.assertRaises(CeidgNotConfigured):
            client.search(name="abc")

    def test_get_by_nip_redacts_private_data(self):
        calls: list = []
        with patch("packages.ingest.ceidg.http_client", _mock_client(lambda r: httpx.Response(200, json=CEIDG_FIRMA), calls)):
            firm, url = CeidgClient(token="t0ken", env="test").get_by_nip("2367852376")
        self.assertEqual(calls[0].headers["Authorization"], "Bearer t0ken")
        self.assertIn("test-dane.biznes.gov.pl/api/ceidg/v3/firma?nip=2367852376", str(calls[0].url))
        self.assertNotIn("t0ken", url)
        self.assertEqual(firm.nip, "2367852376")
        self.assertEqual(firm.city, "Białystok")
        self.assertEqual(firm.status, "AKTYWNY")
        self.assertEqual(firm.pkd_primary["code"], "62.01.Z")
        dumped = json.dumps(firm.raw, ensure_ascii=False)
        for secret in ("Zwierzyniecka", "15-333", "Prywatna", "adam@example.com", "600 000", "AE:PL", "Polska"):
            self.assertNotIn(secret, dumped)
        self.assertNotIn("imie", firm.raw.get("wlasciciel", {}))

    def test_search_by_name_params(self):
        calls: list = []
        with patch("packages.ingest.ceidg.http_client", _mock_client(lambda r: httpx.Response(200, json=CEIDG_FIRMY), calls)):
            firms, count, _ = CeidgClient(token="x").search(name="Integracja", limit=5)
        self.assertEqual(count, 1)
        self.assertEqual(firms[0].status_label, "wykreślona")
        url = str(calls[0].url)
        self.assertTrue(url.startswith("https://dane.biznes.gov.pl/api/ceidg/v3/firmy?"))
        self.assertIn("nazwa=Integracja", url)
        self.assertIn("limit=5", url)

    def test_204_means_empty(self):
        with patch("packages.ingest.ceidg.http_client", _mock_client(lambda r: httpx.Response(204))):
            firms, count, _ = CeidgClient(token="x").search(name="Nic")
            self.assertEqual((firms, count), ([], 0))
            with self.assertRaises(CeidgNotFound):
                CeidgClient(token="x").get_by_nip("3563457932")

    def test_errors(self):
        for status in (401, 429, 500):
            with patch("packages.ingest.ceidg.http_client", _mock_client(lambda r, s=status: httpx.Response(s))):
                with self.assertRaises(CeidgError) as ctx:
                    CeidgClient(token="x").search(nip="3563457932")
                self.assertEqual(ctx.exception.status_code, status)

    def test_redact_whitelist(self):
        out = redact_ceidg({"nazwa": "X", "telefon": "1", "email": "a@b", "adresDzialalnosci": {"ulica": "u", "miasto": "M"}})
        self.assertEqual(out, {"nazwa": "X", "adresDzialalnosci": {"miasto": "M"}, "wlasciciel": {}})
