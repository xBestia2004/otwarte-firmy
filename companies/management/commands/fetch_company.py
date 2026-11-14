"""Pobierz podmiot z oficjalnych rejestrów (KRS i/lub BIR/REGON) i zapisz go."""

from django.core.management.base import BaseCommand, CommandError

from companies.services import fetch_and_store, fetch_and_store_by_identifier, load_example_orlen
from packages.ingest.bir import BirAPIError, BirNotFound
from packages.ingest.identifiers import normalize_krs, normalize_nip, normalize_regon, only_digits
from packages.ingest.krs import KrsAPIError, KrsNotFound


class Command(BaseCommand):
    help = "Pobiera podmiot z BIR/REGON i (gdy jest KRS) odpis z API KRS, plus status VAT."

    def add_arguments(self, parser):
        parser.add_argument("--krs", help="Numer KRS (10 cyfr).")
        parser.add_argument("--nip", help="Numer NIP (10 cyfr), najpierw BIR, potem ewentualnie KRS.")
        parser.add_argument("--regon", help="Numer REGON (9 albo 14 cyfr).")
        parser.add_argument(
            "--from-fixture",
            action="store_true",
            help="Wczytaj przykładowy odpis ORLEN (KRS 0000028860) z fixtures/, bez API.",
        )
        parser.add_argument(
            "--no-vat",
            action="store_true",
            help="Pomiń zapytanie do białej listy VAT.",
        )

    def handle(self, *args, **options):
        if options["from_fixture"]:
            company = load_example_orlen(force=True)
            self.stdout.write(self.style.SUCCESS(f"Wczytano fixture: {company.name} (KRS {company.krs})"))
            return

        krs = normalize_krs(options.get("krs") or "")
        nip = normalize_nip(only_digits(options.get("nip") or ""))
        if nip and len(nip) != 10:
            nip = ""
        regon = normalize_regon(options.get("regon") or "")
        include_vat = not options["no_vat"]
        if sum(bool(x) for x in (krs, nip, regon)) != 1:
            raise CommandError("Podaj dokładnie jeden z: --krs, --nip, --regon albo --from-fixture.")

        try:
            if nip:
                company = fetch_and_store_by_identifier(nip=nip, include_vat=include_vat)
            elif regon:
                company = fetch_and_store_by_identifier(regon=regon, include_vat=include_vat)
            else:
                try:
                    company = fetch_and_store(krs, include_vat=include_vat)
                except KrsNotFound:
                    company = fetch_and_store_by_identifier(krs=krs, include_vat=include_vat)
        except (BirNotFound, KrsNotFound) as exc:
            raise CommandError(str(exc)) from exc
        except (BirAPIError, KrsAPIError) as exc:
            raise CommandError(
                f"{exc}\nMożesz wczytać przykładowe dane: python manage.py fetch_company --from-fixture"
            ) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Zapisano: {company.name} "
                f"(KRS {company.krs or '-'}, NIP {company.nip or '-'}, REGON {company.regon or '-'})"
            )
        )
        self.stdout.write(company.get_absolute_url())
