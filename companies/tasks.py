"""Zadania Celery. Nocne odświeżanie z biuletynu KRS jest na razie szkicem."""

from __future__ import annotations

import logging
from datetime import date, timedelta

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task
def ingest_krs_number(krs: str) -> str:
    from companies.services import fetch_and_store

    company = fetch_and_store(krs)
    return company.krs or company.name


@shared_task
def refresh_from_bulletin(day_iso: str | None = None) -> str:
    """TODO: pobrać biuletyn dzienny API KRS i odświeżyć zmienione podmioty.

    Plan:
    1. KrsClient().fetch_biuletyn(dzień)
    2. Dla każdego numeru KRS, który mamy w bazie: fetch_and_store
    3. Numery spoza bazy na razie pomijamy (MVP nie buduje pełnego indeksu Polski)
    """
    from packages.ingest.krs import KrsClient

    day = date.fromisoformat(day_iso) if day_iso else date.today() - timedelta(days=1)
    logger.info("refresh_from_bulletin: start dla dnia %s (zaślepka / pierwszy krok)", day)
    try:
        bulletin = KrsClient().fetch_biuletyn(day)
    except Exception as exc:  # noqa: BLE001, w beat nie chcemy wywracać workera
        logger.warning("Nie udało się pobrać biuletynu KRS za %s: %s", day, exc)
        return f"błąd: {exc}"
    # Struktura biuletynu bywa listą lub obiektem: logujemy rozmiar, bez zapisu.
    count = len(bulletin) if isinstance(bulletin, list) else "obiekt"
    logger.info("Biuletyn %s: %s pozycji. Pełna synchronizacja, TODO.", day, count)
    return f"biuletyn {day}: {count} (bez zapisu, TODO)"
