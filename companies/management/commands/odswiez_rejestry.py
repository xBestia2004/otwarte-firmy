"""Odśwież VIES (VAT-UE), GLEIF (LEI) i (z tokenem) CEIDG dla podmiotów w bazie.

  python manage.py odswiez_rejestry            # wszystkie
  python manage.py odswiez_rejestry --krs 0000028860
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from companies.enrich import refresh_external
from companies.models import Company
from packages.ingest.identifiers import normalize_krs


class Command(BaseCommand):
    help = "Odśwież dane z VIES, GLEIF i CEIDG (gdy ustawiono CEIDG_API_TOKEN)."

    def add_arguments(self, parser):
        parser.add_argument("--krs")
        parser.add_argument("--nip")
        parser.add_argument("--limit", type=int, default=0)

    def handle(self, *args, **opts):
        qs = Company.objects.all().order_by("pk")
        if opts.get("krs"):
            qs = qs.filter(krs=normalize_krs(opts["krs"]))
        if opts.get("nip"):
            qs = qs.filter(nip=opts["nip"])
        if opts.get("limit"):
            qs = qs[: opts["limit"]]
        for company in qs:
            result = refresh_external(company)
            flags = ", ".join(f"{k}={'tak' if v else 'nie'}" for k, v in result.items())
            self.stdout.write(f"{company.name}: {flags}")
