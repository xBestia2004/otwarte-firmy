.PHONY: help up down logs ps migrate example fetch run check test shell clean env

help:
	@echo "Otwarte Firmy - typowe komendy"
	@echo "  make env       - skopiuj .env.example do .env (jeśli brak)"
	@echo "  make up        - docker compose up --build (web, db, redis, worker, beat)"
	@echo "  make down      - zatrzymaj kontenery"
	@echo "  make logs      - logi na żywo"
	@echo "  make migrate   - migracje (w kontenerze web)"
	@echo "  make example   - wczytaj przykładowy odpis (ORLEN, KRS 0000028860)"
	@echo "  make fetch KRS=0000028860  - pobierz podmiot na żywo z API KRS"
	@echo "  make run       - lokalnie, bez Dockera (SQLite, venv)"
	@echo "  make check     - python manage.py check + testy"
	@echo "  make test      - testy jednostkowe"
	@echo "  make shell     - django shell w kontenerze"
	@echo "  make clean     - usuń venv, sqlite i pliki tymczasowe"

env:
	@test -f .env || cp .env.example .env
	@echo ".env gotowy"

up: env
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f

ps:
	docker compose ps

migrate:
	docker compose exec web python manage.py migrate

example:
	docker compose exec web python manage.py load_example

fetch:
	docker compose exec web python manage.py fetch_company --krs $(KRS)

shell:
	docker compose exec web python manage.py shell

# --- tryb bez Dockera (SQLite) ---

venv/.stamp: requirements.txt requirements-dev.txt
	python3 -m venv .venv
	.venv/bin/pip install -U pip
	.venv/bin/pip install -r requirements-dev.txt
	@mkdir -p venv
	@touch venv/.stamp

run: env venv/.stamp
	DEBUG=1 DATABASE_URL= .venv/bin/python manage.py migrate
	DEBUG=1 DATABASE_URL= .venv/bin/python manage.py load_example --if-empty
	DEBUG=1 DATABASE_URL= .venv/bin/python manage.py runserver 0.0.0.0:8000

check: env venv/.stamp
	DEBUG=1 DATABASE_URL= .venv/bin/python manage.py check
	DEBUG=1 DATABASE_URL= .venv/bin/python manage.py makemigrations --check --dry-run
	DEBUG=1 DATABASE_URL= .venv/bin/python manage.py test companies packages.ingest

test: env venv/.stamp
	DEBUG=1 DATABASE_URL= .venv/bin/python manage.py test companies packages.ingest

clean:
	rm -rf .venv venv db.sqlite3 staticfiles htmlcov .pytest_cache .ruff_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
