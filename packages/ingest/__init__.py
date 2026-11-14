"""Klienci i parsery oficjalnych, otwartych rejestrów.

Źródła:
- KRS (Ministerstwo Sprawiedliwości): api-krs.ms.gov.pl, bez klucza
- Biała lista VAT (Ministerstwo Finansów): wl-api.mf.gov.pl, bez klucza
- BIR/REGON (GUS): BIR 1.1 (SOAP); bez własnego klucza używamy środowiska testowego
"""

from packages.ingest.bir import BirAPIError, BirAuthError, BirClient, BirEntity, BirNotFound
from packages.ingest.krs import KrsAPIError, KrsClient, KrsNotFound
from packages.ingest.parser_krs import ParsedCompany, parse_odpis_aktualny
from packages.ingest.vat import VatClient, VatNotFound

__all__ = [
    "BirAPIError",
    "BirAuthError",
    "BirClient",
    "BirEntity",
    "BirNotFound",
    "KrsAPIError",
    "KrsClient",
    "KrsNotFound",
    "ParsedCompany",
    "VatClient",
    "VatNotFound",
    "parse_odpis_aktualny",
]
