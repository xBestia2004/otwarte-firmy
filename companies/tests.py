from django.test import TestCase
from django.urls import reverse

from packages.ingest.parser_krs import parse_odpis_aktualny
import json
from pathlib import Path
from companies.services import persist_parsed_company


class ExampleProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # W testach zawsze bierzemy fixture, bez sieci.
        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        payload = json.loads((fixtures / "krs_odpis_aktualny_0000028860.json").read_text(encoding="utf-8"))
        parsed = parse_odpis_aktualny(payload)
        cls.company = persist_parsed_company(
            parsed, payload, note="test fixture", is_example=True
        )

    def test_homepage(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Otwarte Firmy")
        self.assertContains(response, "ORLEN")

    def test_search_by_name(self):
        response = self.client.get(reverse("home"), {"q": "Orlen"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "0000028860")

    def test_search_partial_htmx(self):
        response = self.client.get(reverse("search-partial"), {"q": "0000028860"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ORLEN")

    def test_profile_krs_and_nip(self):
        url = reverse("company-krs", args=["0000028860"])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ORLEN")
        self.assertContains(response, "7740001454")
        self.assertContains(response, "Źródło")
        self.assertContains(response, "pobrano")
        self.assertContains(response, "PKD")
        self.assertNotContains(response, "ZARZAD@ORLEN")
        self.assertNotRegex(response.content.decode(), r"PESEL\s*[:.]?\s*[0-9]", msg="profil nie może pokazywać numeru PESEL")

        via_nip = self.client.get(reverse("company-nip", args=["7740001454"]), follow=True)
        self.assertEqual(via_nip.status_code, 200)
        self.assertContains(via_nip, "ORLEN")
        # Kanoniczny adres to /krs/<numer>, gdy KRS jest znany.
        direct = self.client.get(reverse("company-nip", args=["7740001454"]))
        self.assertEqual(direct.status_code, 302)
        self.assertIn("/krs/0000028860", direct["Location"])

    def test_privacy_and_objection_pages(self):
        self.assertEqual(self.client.get(reverse("privacy")).status_code, 200)
        self.assertEqual(self.client.get(reverse("about")).status_code, 200)
        get = self.client.get(reverse("objection"))
        self.assertEqual(get.status_code, 200)
        post = self.client.post(
            reverse("objection"),
            {
                "full_name": "Jan Kowalski",
                "email": "jan@example.com",
                "company_krs": "0000028860",
                "message": "Proszę o weryfikację.",
            },
        )
        self.assertEqual(post.status_code, 302)

    def test_unknown_krs_is_404(self):
        response = self.client.get(reverse("company-krs", args=["0000000001"]))
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Nie mamy jeszcze", status_code=404)


from unittest.mock import patch

from companies.models import Company, SourceSnapshot
from companies.services import fetch_and_store_by_identifier, persist_bir_entity
from packages.ingest.bir import BirEntity, BirNotFound


def _sample_legal_entity(**kwargs) -> BirEntity:
    data = dict(
        typ="P",
        silos_id=6,
        name="ORLEN SPÓŁKA AKCYJNA",
        nip="7740001454",
        regon="610188201",
        krs="0000028860",
        legal_form="SPÓŁKA AKCYJNA",
        city="PŁOCK",
        voivodeship="MAZOWIECKIE",
        street="ul. Chemików",
        building_no="7",
        search={"Typ": "P", "Nip": "7740001454", "Regon": "610188201", "Nazwa": "ORLEN SPÓŁKA AKCYJNA"},
        reports={},
        is_test=True,
    )
    data.update(kwargs)
    return BirEntity(**data)


def _sample_sole_trader(**kwargs) -> BirEntity:
    data = dict(
        typ="F",
        silos_id=1,
        name="JAN TESTOWY USŁUGI",
        nip="1111111111",
        regon="123456789",
        krs="",
        legal_form="osoba fizyczna prowadząca działalność gospodarczą (CEIDG)",
        city="Warszawa",
        voivodeship="MAZOWIECKIE",
        commune="Śródmieście",
        street="",
        building_no="",
        search={
            "Typ": "F",
            "SilosID": "1",
            "Nip": "1111111111",
            "Regon": "123456789",
            "Nazwa": "JAN TESTOWY USŁUGI",
            "Miejscowosc": "Warszawa",
        },
        reports={},
        is_test=True,
    )
    data.update(kwargs)
    return BirEntity(**data)


class BirIntegrationViewTests(TestCase):
    def test_name_search_stays_local_and_explains_limitation(self):
        response = self.client.get(reverse("home"), {"q": "Nieistniejąca Firma XYZ"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "nie wyszukuje po nazwie")
        self.assertContains(response, "Nieistniejąca Firma XYZ")

    def test_name_search_does_not_call_bir(self):
        with patch("companies.views.fetch_and_store_by_identifier") as mocked:
            self.client.get(reverse("search-partial"), {"q": "Orlen"})
            mocked.assert_not_called()

    def test_nip_lookup_redirects_when_bir_returns_krs(self):
        def fake_fetch(*, nip="", krs="", regon="", include_vat=True, note=""):
            parsed_source = persist_bir_entity(_sample_legal_entity())
            # udajemy, że ingest KRS już zapisał numer
            parsed_source.krs = "0000028860"
            parsed_source.save(update_fields=["krs"])
            return parsed_source

        with patch("companies.views.fetch_and_store_by_identifier", side_effect=fake_fetch):
            # nowy NIP, nieobecny w bazie: ten sam numer co ORLEN z fixture,
            # więc najpierw usuńmy konflikt: w tej klasie nie ma fixture.
            response = self.client.get(reverse("company-nip", args=["7740001454"]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/krs/0000028860", response["Location"])

    def test_sole_trader_profile_hides_street_and_shows_bir_source(self):
        company = persist_bir_entity(_sample_sole_trader(street="", building_no=""))
        # nawet gdyby ktoś wcisnął ulicę, profil osoby fizycznej jej nie pokaże
        company.street = "ul. Sekretna"
        company.building_no = "1"
        company.save()
        response = self.client.get(reverse("company-nip", args=["1111111111"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "JAN TESTOWY")
        self.assertContains(response, "BIR/REGON")
        self.assertContains(response, "Adres uliczny osoby fizycznej nie jest przechowywany")
        self.assertNotContains(response, "ul. Sekretna")
        self.assertFalse(SourceSnapshot.objects.filter(company=company, source="bir").count() == 0)

    def test_unknown_nip_after_live_miss_is_404(self):
        with patch(
            "companies.views.fetch_and_store_by_identifier",
            side_effect=BirNotFound("Nie znaleziono podmiotu", 4),
        ):
            response = self.client.get(reverse("company-nip", args=["0000000000"]))
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "0000000000", status_code=404)
