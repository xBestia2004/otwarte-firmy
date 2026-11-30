"""Ustawienia Django: Otwarte Firmy.

Konfiguracja idzie ze zmiennych środowiskowych (plik .env).
Jeśli DATABASE_URL jest puste, używamy SQLite (wygodne do pracy bez Dockera).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: list[str] | None = None) -> list[str]:
    raw = os.environ.get(name)
    if not raw:
        return list(default or [])
    return [part.strip() for part in raw.split(",") if part.strip()]


SECRET_KEY = _env("SECRET_KEY", "dev-only-zmien-mnie-przed-produkcja")
DEBUG = _env_bool("DEBUG", False)
if not DEBUG and SECRET_KEY.startswith(("dev-only", "zmien-mnie")):
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("Ustaw własny SECRET_KEY w .env przed uruchomieniem z DEBUG=0.")
ALLOWED_HOSTS = _env_list("ALLOWED_HOSTS", ["localhost", "127.0.0.1", "0.0.0.0", "testserver"])
CSRF_TRUSTED_ORIGINS = _env_list("CSRF_TRUSTED_ORIGINS", ["http://localhost:8000", "http://127.0.0.1:8000"])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "companies",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "otwarte_firmy.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "companies.context_processors.site",
            ],
        },
    }
]

WSGI_APPLICATION = "otwarte_firmy.wsgi.application"
ASGI_APPLICATION = "otwarte_firmy.asgi.application"

# --- Baza ------------------------------------------------------------------
# Pusty DATABASE_URL = SQLite (db.sqlite3 w katalogu projektu).
DATABASE_URL = _env("DATABASE_URL")


def _database_from_url(url: str) -> dict:
    if not url:
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    parsed = urlparse(url)
    engine_map = {
        "postgres": "django.db.backends.postgresql",
        "postgresql": "django.db.backends.postgresql",
        "postgresql+psycopg": "django.db.backends.postgresql",
        "sqlite": "django.db.backends.sqlite3",
    }
    scheme = parsed.scheme
    engine = engine_map.get(scheme)
    if engine is None:
        raise ValueError(f"Nieobsługiwany DATABASE_URL: {scheme}")
    if engine.endswith("sqlite3"):
        name = parsed.path.lstrip("/") or str(BASE_DIR / "db.sqlite3")
        return {"ENGINE": engine, "NAME": name}
    return {
        "ENGINE": engine,
        "NAME": parsed.path.lstrip("/"),
        "USER": parsed.username or "",
        "PASSWORD": parsed.password or "",
        "HOST": parsed.hostname or "",
        "PORT": str(parsed.port or "5432"),
    }


DATABASES = {"default": _database_from_url(DATABASE_URL)}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]

LANGUAGE_CODE = "pl"
TIME_ZONE = "Europe/Warsaw"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Pliki leżą w companies/static/: znajduje je AppDirectoriesFinder.
STATICFILES_DIRS: list = []
if DEBUG:
    STORAGES = {
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}
    }
else:
    STORAGES = {
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"}
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Celery ----------------------------------------------------------------
REDIS_URL = _env("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = _env("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = _env("CELERY_RESULT_BACKEND", REDIS_URL)
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = _env_bool("CELERY_TASK_ALWAYS_EAGER", default=not bool(DATABASE_URL))
CELERY_BEAT_SCHEDULE = {
    "nocny-biuletyn-krs": {
        "task": "companies.tasks.refresh_from_bulletin",
        "schedule": 60 * 60 * 24,  # raz na dobę; dokładny crontab można dodać później
    }
}

# --- Projekt ---------------------------------------------------------------
SITE_NAME = "Otwarte Firmy"
SITE_TAGLINE = "Jawne dane z oficjalnych rejestrów."
FIXTURES_DIR = BASE_DIR / "fixtures"

# Po pobraniu odpisu KRS / wyniku BIR dociągamy VIES (VAT-UE) i GLEIF (LEI).
# W testach domyślnie wyłączone: żadnych zapytań do sieci.
TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"
ENRICH_EU_ON_FETCH = _env_bool("ENRICH_EU_ON_FETCH", default=True) and not TESTING

# Publiczne REST API: limit zapytań na adres IP w oknie (sekundy). 0 = bez limitu.
API_RATE_LIMIT = int(_env("API_RATE_LIMIT", "60") or 60)
API_RATE_WINDOW = int(_env("API_RATE_WINDOW", "60") or 60)
# Za reverse proxy (nginx, Traefik) ustaw 1, żeby limit liczył IP z X-Forwarded-For.
API_TRUST_X_FORWARDED_FOR = _env_bool("API_TRUST_X_FORWARDED_FOR", default=False)
# Czy API może dociągać nieznane podmioty na żywo z KRS / BIR / CEIDG.
API_LIVE_LOOKUP = _env_bool("API_LIVE_LOOKUP", default=True) and not TESTING

# Wyszukiwanie po nazwie w CEIDG/GLEIF (sieć). W testach domyślnie wyłączone.
EXTERNAL_SEARCH_ENABLED = _env_bool("EXTERNAL_SEARCH_ENABLED", default=True) and not TESTING

# Wyszukiwarka: ile sekund trzymać w cache wyniki CEIDG/GLEIF po nazwie.
EXTERNAL_SEARCH_CACHE_SECONDS = int(_env("EXTERNAL_SEARCH_CACHE_SECONDS", "900") or 900)
