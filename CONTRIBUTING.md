# Współtworzenie Otwartych Firm

Dziękujemy, że chcesz pomóc. Projekt jest darmowy i otwarty, i taki ma zostać.

## Zasady, od których nie odchodzimy

- Tylko oficjalne rejestry i ich API. Żadnego scrapowania cudzych serwisów.
- Żadnych funkcji płatnych, limitów „premium” ani paywalla.
- Nie zapisujemy PESEL-i, telefonów ani e-maili z odpisów.
- Każdy fakt pokazany użytkownikowi ma datę odczytu i link do źródła.
- Teksty interfejsu i dokumentacji są po polsku.

## Jak zacząć

```bash
cp .env.example .env
docker compose up --build
# albo bez Dockera:
make run
```

Testy: `make test` (albo `python manage.py test`). Testy nie łączą się z siecią:
HTTP rejestrów mockujemy (`httpx.MockTransport`), a odpowiedzi wzorcowe leżą w `fixtures/`.

Nowe źródło danych wkładamy do `packages/ingest/` jako osobny klient + parser,
a zapis do bazy w `companies/services.py` albo `companies/enrich.py`. Surowy JSON zawsze przepuszczamy
przez `packages.ingest.redact.redact`.

## Licencja

Wkład trafia na licencję **AGPL-3.0-or-later**, copyright autorów pozostaje
przy nich; plik LICENSE wskazuje też Dariusza Kisiela jako autora pierwotnego.
