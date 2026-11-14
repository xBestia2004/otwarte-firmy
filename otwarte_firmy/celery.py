"""Aplikacja Celery: nocne odświeżanie z biuletynu KRS (na razie zaślepka)."""

from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "otwarte_firmy.settings")

app = Celery("otwarte_firmy")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
