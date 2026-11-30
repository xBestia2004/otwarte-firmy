# Otwarte Firmy

[![CI](https://github.com/xBestia2004/otwarte-firmy/actions/workflows/ci.yml/badge.svg)](https://github.com/xBestia2004/otwarte-firmy/actions/workflows/ci.yml)
[![Licencja: AGPL-3.0](https://img.shields.io/badge/licencja-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB.svg)](https://www.python.org/)
[![Django 5](https://img.shields.io/badge/django-5.x-0C4B33.svg)](https://www.djangoproject.com/)
[![Za darmo](https://img.shields.io/badge/cena-0%20z%C5%82-brightgreen.svg)](#dlaczego-za-darmo)

Darmowa, otwartoźródłowa wyszukiwarka polskich firm i organizacji.
Dane biorą się **wyłącznie z oficjalnych rejestrów**: KRS, REGON (BIR), CEIDG,
biała lista VAT, VIES i GLEIF. Każdy fakt ma **datę odczytu** i **link do źródła**.

Bez kont, bez paywalla, bez scrapowania cudzych serwisów.

## Co potrafi

- **Jedno pole wyszukiwania**: nazwa, NIP, KRS, REGON, LEI albo numer VAT-UE
  (np. `DE811569869`). Rodzaj zapytania rozpoznajemy sami (z sumami kontrolnymi).
- **Wyniki z wielu rejestrów naraz**: baza lokalna, CEIDG (jednoosobowe działalności,
  gdy instancja ma token), GLEIF (LEI); bez duplikatów i z plakietką źródła.
- **Profil podmiotu** pod `/krs/<numer>`, `/nip/<numer>`, `/regon/<numer>`, `/lei/<numer>`:
  identyfikatory, siedziba, kapitał, zarząd i organy, PKD, status VAT (biała lista),
  VAT-UE (VIES), LEI (GLEIF), status w CEIDG, lista źródeł z datami.
- **Bezpłatny raport PDF** o każdym podmiocie (`/krs/<numer>/raport.pdf`).
- **Bezpłatne REST API** (`/api/v1/`, JSON, CORS, limit per IP), opis w [docs/api.md](docs/api.md).
- Pobieranie na żywo z otwartego API KRS, BIR 1.1 (GUS), CEIDG v3, VIES i GLEIF.
- Jasny i ciemny motyw, polityka prywatności, formularz sprzeciwu (art. 21 RODO).
- Docker Compose: web, PostgreSQL, Redis, Celery worker i beat.

## Czego świadomie nie ma

- numerów PESEL, telefonów i e-maili z rejestrów (usuwamy je przed zapisem);
- adresów ulicznych osób fizycznych prowadzących działalność;
- numerów rachunków z białej listy VAT;
- jakichkolwiek funkcji płatnych, planów „premium” i limitów poza ochroną przed nadużyciami.

## Szybki start (Docker)

```bash
git clone https://github.com/xBestia2004/otwarte-firmy.git
cd otwarte-firmy
cp .env.example .env
# w .env ustaw własny SECRET_KEY (np. python -c "import secrets; print(secrets.token_urlsafe(50))")
docker compose up --build
```

Wejdź na [http://localhost:8000](http://localhost:8000). Przy pierwszym starcie aplikacja
wczyta przykładowy odpis **ORLEN S.A.** (KRS 0000028860): z żywego API, a gdy jest
niedostępne, z `fixtures/`.

```bash
# kolejny podmiot, na żywo:
docker compose exec web python manage.py fetch_company --krs 0000028860
```

## Szybki start (bez Dockera, SQLite)

Potrzebujesz Pythona 3.12+.

```bash
make run          # tworzy .venv, migruje bazę, wczytuje przykład i startuje serwer
make test         # testy (HTTP rejestrów jest zamockowany)
make check        # manage.py check + kontrola migracji + testy
```

Albo ręcznie:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python manage.py migrate
python manage.py load_example
python manage.py runserver
```

## Klucze do rejestrów (wszystkie bezpłatne, wszystkie opcjonalne)

| Rejestr | Bez klucza | Z kluczem |
|---|---|---|
| Otwarte API KRS (MS) | działa | nie trzeba |
| Biała lista VAT (MF) | działa | nie trzeba |
| VIES (KE) | działa | nie trzeba |
| GLEIF (LEI) | działa | nie trzeba |
| BIR/REGON (GUS) | środowisko **testowe** GUS (dane z 2014 r.) | `GUS_BIR_API_KEY` + `GUS_BIR_ENV=produkcja`; wniosek mailem na `regon_bir@stat.gov.pl` |
| CEIDG (MRiT) | wyłączone, z jasnym komunikatem | `CEIDG_API_TOKEN`; wniosek w e-usłudze [biznes.gov.pl/pl/e-uslugi/00_9999_00](https://www.biznes.gov.pl/pl/e-uslugi/00_9999_00) |

Krok po kroku: [docs/zrodla-danych.md](docs/zrodla-danych.md) i komentarze w `.env.example`.

## Skąd pochodzą dane

| Rejestr | Adres |
|---|---|
| Otwarte API KRS (MS) | https://api-krs.ms.gov.pl |
| Wyszukiwarka KRS (odpisy PDF) | https://wyszukiwarka-krs.ms.gov.pl/ |
| BIR/REGON (GUS), BIR 1.1 | https://api.stat.gov.pl/Home/RegonApi |
| CEIDG, API v3 Hurtowni danych | https://dane.biznes.gov.pl/api/ceidg/v3/ |
| Biała lista VAT (MF) | https://wl-api.mf.gov.pl |
| VIES (Komisja Europejska) | https://ec.europa.eu/taxation_customs/vies/ |
| GLEIF (LEI, dane CC0) | https://api.gleif.org/api/v1 |

Szczegóły endpointów, limitów i redakcji: [docs/zrodla-danych.md](docs/zrodla-danych.md).
Architektura: [docs/architektura.md](docs/architektura.md). API: [docs/api.md](docs/api.md).

## Imiona i nazwiska w zarządzie

Skład organów KRS jest jawny, ale otwarte API KRS zwraca imiona i nazwiska zamaskowane
(np. „I******* F*****”), a pełne „Full API” Ministerstwa Sprawiedliwości wymaga decyzji
administracyjnej ministra. Profil wyjaśnia to i linkuje do oficjalnej wyszukiwarki KRS,
gdzie pełny odpis jest bezpłatny. Operator instancji może przepisać pełne imiona
i nazwiska z urzędowego odpisu poleceniem `python manage.py uzupelnij_zarzad <KRS>`
(każde jest sprawdzane z maską z API). PESEL nigdy nie jest zapisywany.

## RODO w skrócie

Pokazujemy dane z **jawnych rejestrów**. Nie budujemy bazy kontaktowej i nie przechowujemy
PESEL-i. U osób fizycznych prowadzących działalność pokazujemy tylko nazwę firmy,
identyfikatory, status, PKD i miejscowość. Sprzeciw można zgłosić na stronie `/sprzeciw`.

## Stack

Django 5, HTMX, Alpine.js, Tailwind CSS, PostgreSQL, Redis, Celery, httpx, fpdf2.

## Roadmapa

- nocne odświeżanie z biuletynu KRS dla podmiotów, które już mamy;
- sprawozdania finansowe (RDF / e-Sprawozdania MF);
- strony miast i branż, dane strukturalne (JSON-LD);
- kompilacja Tailwindu do produkcji (dziś CDN).

## Współtworzenie

Zgłoszenia i pull requesty są mile widziane. Zasady i sposób uruchomienia testów:
[CONTRIBUTING.md](CONTRIBUTING.md). Najważniejsze: tylko oficjalne źródła, zero funkcji
płatnych, zero danych kontaktowych osób, teksty po polsku.

## Dlaczego za darmo

Dane z publicznych rejestrów powinny być łatwo dostępne dla każdego. Ten projekt nie ma
i nie będzie miał wersji płatnej.

## Licencja

[GNU Affero General Public License v3](LICENSE) (AGPL-3.0-or-later).
Copyright © 2026 Dariusz Kisiel.

AGPL wybraliśmy świadomie: to usługa sieciowa, a licencja zamyka lukę zamkniętych forków
uruchamianych jako „własny serwis” bez udostępnienia kodu.

Czcionka DejaVu Sans w `companies/fonts/` (raport PDF) jest na licencji DejaVu
(zob. `companies/fonts/LICENSE-DejaVu.txt`).
