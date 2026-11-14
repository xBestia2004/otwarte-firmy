"""Wczytaj przykładowy podmiot (ORLEN S.A., KRS 0000028860).

Najpierw próbuje żywego API KRS; gdy jest niedostępne, bierze fixture
z katalogu fixtures/ (oznaczony w interfejsie jako dane przykładowe).
"""

from django.core.management.base import BaseCommand

from companies.models import Company
from companies.services import load_example_orlen


class Command(BaseCommand):
    help = "Wczytuje przykładowy odpis (ORLEN, KRS 0000028860), jeśli baza jest pusta lub na żądanie."

    def add_arguments(self, parser):
        parser.add_argument(
            "--if-empty",
            action="store_true",
            help="Nic nie rób, jeśli w bazie jest już jakikolwiek podmiot.",
        )
        parser.add_argument("--force", action="store_true", help="Nadpisz istniejący rekord ORLEN-u.")

    def handle(self, *args, **options):
        if options["if_empty"] and Company.objects.exists():
            self.stdout.write("Baza nie jest pusta, pomijam wczytywanie przykładu.")
            return
        company = load_example_orlen(force=options["force"] or not options["if_empty"])
        flag = " (dane przykładowe z fixture)" if company.is_example else ""
        self.stdout.write(self.style.SUCCESS(f"{company.name}, KRS {company.krs}{flag}"))
        self.stdout.write(f"Profil: {company.get_absolute_url()}")
