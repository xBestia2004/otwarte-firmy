# Architektura

Otwarte Firmy to klasyczna aplikacja Django z cienką warstwą frontu (szablony + HTMX + Alpine)
i osobnym pakietem do pobierania danych z urzędowych API.

## Składniki

```
przeglądarka
    │  HTML, HTMX (wyszukiwarka), Alpine (motyw jasny/ciemny)
    ▼
Django (otwarte_firmy + aplikacja companies)
    │  modele, widoki, polecenia zarządzania
    ▼
PostgreSQL          Redis + Celery (worker, beat)
    ▲
    │  packages/ingest
    │    krs.py      - otwarte API KRS (bez klucza)
    │    vat.py      - biała lista VAT MF (bez klucza)
    │    bir.py      - BIR 1.1 SOAP (GUS); bez klucza = środowisko testowe
    │    ceidg.py    - API CEIDG v3 (MRiT), token JWT; bez tokenu wyłączone
    │    vies.py     - VIES REST (Komisja Europejska), bez klucza
    │    gleif.py    - GLEIF API (LEI, CC0), bez klucza
    │    identifiers - normalizacja, sumy kontrolne, auto-detekcja zapytania
    │    parser_krs  - odpis JSON → struktury domenowe
    │    redact      - usuwanie PESEL-i i kontaktów przed zapisem
    ▼
oficjalne rejestry (MS, MF, GUS, MRiT, KE, GLEIF)
```

## Zasady projektowe

1. **Źródło przy fakcie.** Każda sekcja profilu pokazuje datę odczytu (`retrieved_at`)
   i URL źródła. Surowe odpowiedzi trzymamy w `SourceSnapshot.raw`, już po redakcji.
2. **Żadnych danych, których nie chcemy pokazywać.** Redakcja usuwa PESEL, e-mail,
   telefon i (w MVP) IBAN *zanim* JSON trafi do bazy.
3. **Osoba ≠ PESEL.** Model `Person` ma tylko imię, nazwisko i `stable_hash` (SHA-256).
4. **Jeden język po stronie serwera.** Ingest, joby i widoki są w Pythonie. Django
   daje od razu panel admina do jakości danych i do obsługi sprzeciwów RODO.
5. **Bez paywalla.** W kodzie nie ma planów, limitów ani płatności i nie planujemy ich dodawać.

## Przepływ „pobierz podmiot”

Po numerze KRS:

1. Użytkownik (albo `manage.py fetch_company --krs`) podaje numer KRS.
2. `KrsClient` woła `OdpisAktualny`. Przy 404 próbuje drugiego rejestru (P ↔ S).
3. Odpowiedź jest redagowana, parsowana i zapisywana transakcyjnie
   (`Company`, identyfikatory, osoby, role, PKD, zrzut źródła).
4. Jeśli jest NIP, `VatClient` dopytuje białą listę VAT na dzisiejszą datę.
5. Profil jest dostępny pod `/krs/<numer>` i `/nip/<numer>` (to drugie
   przekierowuje na KRS, gdy numer jest znany).

Po numerze NIP albo REGON:

1. `BirClient` loguje się do BIR 1.1, woła `DaneSzukajPodmioty`, a potem
   pasujący `DanePobierzPelnyRaport`.
2. Gdy w raporcie osoby prawnej jest numer KRS, idziemy ścieżką powyżej.
3. W przeciwnym razie zapisujemy podmiot z BIR (z redakcją adresu osoby
   fizycznej) i pokazujemy profil pod `/nip/<numer>`.

## Wyszukiwarka (companies/search.py)

1. `detect_query` rozpoznaje rodzaj zapytania: NIP/KRS (10 cyfr), REGON (9/14),
   LEI (20 znaków, suma ISO 17442), numer VAT-UE (kod kraju VIES + numer), nazwa.
2. Numery idą do BIR/KRS (i CEIDG, gdy jest token), LEI do GLEIF, VAT-UE do VIES.
3. Nazwa: lokalna baza, a po zatwierdzeniu formularza także CEIDG `/firmy?nazwa=`
   i GLEIF `filter[fulltext]` (tylko siedziba w PL). Pisanie w polu (HTMX, nagłówek
   `HX-Trigger: q`) szuka tylko lokalnie, żeby nie wyczerpywać limitów rejestrów.
4. Wyniki są scalane po NIP / KRS / REGON / LEI i dostają plakietki źródeł
   (baza lokalna, KRS, REGON, CEIDG, GLEIF). Wyniki zewnętrzne trzymamy w cache.

## Uzupełnianie profilu (companies/enrich.py)

Po pobraniu podmiotu z KRS albo BIR dociągamy status VAT-UE (VIES) i LEI (GLEIF),
a dla osób fizycznych dane z CEIDG. Błędy tych rejestrów nie przerywają zapisu.
Przycisk na profilu i polecenie `manage.py odswiez_rejestry` robią to ponownie.

## Publiczne API i raport PDF

- `companies/export.py` buduje jeden słownik danych podmiotu z polem `zrodlo` w każdej sekcji.
- `companies/api.py`: zwykłe widoki Django pod `/api/v1/` (JSON, CORS, limit per IP w cache).
  Opis: [api.md](api.md).
- `companies/pdf.py`: raport PDF przez fpdf2 (czysty Python) z osadzoną czcionką
  DejaVu Sans (`companies/fonts/`), więc polskie znaki działają lokalnie i w Dockerze.

## Pełne imiona i nazwiska organów

Otwarte API KRS maskuje dane osób. Model `OfficialPersonName` przechowuje pełne imię
i nazwisko przepisane przez operatora z urzędowego odpisu (wyszukiwarka KRS),
sprawdzone z maską (`matches_mask`). Szczegóły: [zrodla-danych.md](zrodla-danych.md).

## Cykl życia danych (plan)

Celery Beat raz na dobę ma pobierać **biuletyn dzienny** API KRS i odświeżać
te podmioty, które już mamy w bazie. Zadanie `refresh_from_bulletin` jest na razie
szkicem (pobiera biuletyn, nie zapisuje jeszcze zmian).

## Uruchomienie

- Środowisko docelowe: `docker compose up --build` (web, Postgres, Redis, worker, beat).
- Bez Dockera: SQLite + `make run` (wystarczy do rozwoju frontu i testów).

Szczegóły źródeł: [zrodla-danych.md](zrodla-danych.md).
