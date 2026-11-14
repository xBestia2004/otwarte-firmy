"""Uzupełnij pełne imiona i nazwiska członków organów z URZĘDOWEGO odpisu KRS.

Otwarte API KRS maskuje dane osób (np. „I******* F*****”). Pełny odpis jest
bezpłatny w oficjalnej wyszukiwarce KRS: https://wyszukiwarka-krs.ms.gov.pl/
Pobierz go ręcznie (przeglądarką), a potem przepisz osoby tą komendą.
Każde imię i nazwisko jest sprawdzane z maską z API (pierwsza litera, długość).

Przykłady:
  python manage.py uzupelnij_zarzad 0000028860                 # tryb interaktywny
  python manage.py uzupelnij_zarzad 0000028860 \\
      --osoba "PREZES ZARZĄDU=Jan Kowalski" --stan-na 2026-11-14
"""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from companies.models import Company, OfficialPersonName, Role, matches_mask
from packages.ingest.identifiers import normalize_krs


def _split_name(full: str) -> tuple[str, str]:
    parts = full.strip().split()
    if len(parts) < 2:
        raise CommandError(f"Podaj imię i nazwisko: „{full}”.")
    return " ".join(parts[:-1]), parts[-1]


class Command(BaseCommand):
    help = "Przepisz pełne imiona i nazwiska organów z urzędowego odpisu KRS (bez PESEL)."

    def add_arguments(self, parser):
        parser.add_argument("krs")
        parser.add_argument(
            "--osoba",
            action="append",
            default=[],
            help='„FUNKCJA=Imię Nazwisko” (np. "PREZES ZARZĄDU=Jan Kowalski"); można powtarzać.',
        )
        parser.add_argument("--stan-na", dest="stan_na", help="Data stanu odpisu (RRRR-MM-DD).")

    def handle(self, *args, **opts):
        krs = normalize_krs(opts["krs"])
        company = Company.objects.filter(krs=krs).first()
        if company is None:
            raise CommandError(f"Brak podmiotu KRS {krs} w bazie, najpierw: manage.py fetch_company {krs}")
        odpis_date = date.fromisoformat(opts["stan_na"]) if opts.get("stan_na") else None
        roles = list(Role.objects.filter(company=company).select_related("person").order_by("body", "function"))
        masked = [r for r in roles if "*" in (r.person.display_name or "")]
        if not masked:
            self.stdout.write("Brak zamaskowanych osób w tym podmiocie.")
            return

        provided: dict[str, list[str]] = {}
        for item in opts["osoba"]:
            if "=" not in item:
                raise CommandError(f"Zły format --osoba: „{item}”. Użyj „FUNKCJA=Imię Nazwisko”.")
            fn, name = item.split("=", 1)
            provided.setdefault(fn.strip().casefold(), []).append(name.strip())

        saved = 0
        for role in masked:
            person = role.person
            label = f"{role.function or role.body}: {person.display_name}"
            candidates = provided.get((role.function or "").casefold(), [])
            full = ""
            for cand in candidates:
                given, family = _split_name(cand)
                if matches_mask(given, person.given_name) and matches_mask(family, person.family_name):
                    full = cand
                    candidates.remove(cand)
                    break
            if not full and not opts["osoba"]:
                full = input(f"{label} → pełne imię i nazwisko z odpisu (Enter = pomiń): ").strip()
            if not full:
                continue
            given, family = _split_name(full)
            if not (matches_mask(given, person.given_name) and matches_mask(family, person.family_name)):
                self.stderr.write(self.style.ERROR(f"„{full}” nie pasuje do maski {person.display_name}, pomijam."))
                continue
            OfficialPersonName.objects.update_or_create(
                company=company,
                body=role.body,
                function=role.function,
                masked_given_name=person.given_name,
                masked_family_name=person.family_name,
                defaults={"given_name": given, "family_name": family, "odpis_date": odpis_date},
            )
            saved += 1
            self.stdout.write(self.style.SUCCESS(f"✓ {label} → {given} {family}"))
        self.stdout.write(f"Zapisano: {saved} z {len(masked)} zamaskowanych osób.")
