# Źródła danych

Korzystamy wyłącznie z oficjalnych, publicznych rejestrów i ich API:
KRS (MS), BIR/REGON (GUS), CEIDG (MRiT), biała lista VAT (MF), VIES (Komisja Europejska)
i GLEIF (LEI). Kolejne w planach: sprawozdania finansowe (RDF / e-Sprawozdania MF).
**Nie scrapujemy** serwisów komercyjnych (w tym firmy.ai) ani nie kopiujemy ich
treści, układu ani kodu.

## Krajowy Rejestr Sądowy (Ministerstwo Sprawiedliwości)

| | |
|---|---|
| API | https://api-krs.ms.gov.pl |
| Klucz | nie jest potrzebny |
| Odpis aktualny | `GET /api/krs/OdpisAktualny/{krs}?rejestr={P\|S}&format=json` |
| Odpis pełny | `GET /api/krs/OdpisPelny/{krs}?rejestr={P\|S}&format=json` |
| Biuletyn dzienny | `GET /api/Krs/Biuletyn/{RRRR-MM-DD}` |
| Wyszukiwarka dla ludzi (PDF) | https://wyszukiwarka-krs.ms.gov.pl/ |
| Portal Rejestrów Sądowych | https://prs.ms.gov.pl/ |

Rejestr `P` to przedsiębiorcy, `S` to stowarzyszenia, fundacje, SP ZOZ itd.
Klient w razie 404 automatycznie sprawdza drugi rejestr.

Otwarte API zwraca dane osobowe już w postaci zanonimizowanej (maskowane imiona
i nazwiska, zob. sekcja „Imiona i nazwiska członków organów”). Mimo to **usuwamy PESEL
i dane kontaktowe** przed zapisem.

## Biała lista VAT (Ministerstwo Finansów)

| | |
|---|---|
| API | https://wl-api.mf.gov.pl |
| Klucz | nie jest potrzebny (pole `MF_VAT_API_KEY` zostawiamy puste, na zapas) |
| Po NIP | `GET /api/search/nip/{nip}?date=YYYY-MM-DD` |
| Po REGON | `GET /api/search/regon/{regon}?date=YYYY-MM-DD` |
| Wyszukiwarka | https://www.podatki.gov.pl/wykaz-podatnikow-vat-wyszukiwarka |

W MVP zapisujemy status podatnika (czynny / zwolniony / niezatwierdzony), datę
sprawdzenia i adres z wykazu. Numerów rachunków **nie przechowujemy**.

## BIR / REGON (GUS)

| | |
|---|---|
| Usługa | BIR 1.1 (SOAP) |
| Portal i dokumentacja | https://api.stat.gov.pl/Home/RegonApi |
| Instrukcja techniczna (ZIP) | https://api.stat.gov.pl/Content/files/regon/GUS-Regon-UslugaBIRver1.2-dokumentacjaVer1.4.zip |
| Produkcja | https://wyszukiwarkaregon.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc |
| WSDL produkcji | https://wyszukiwarkaregon.stat.gov.pl/wsBIR/wsdl/UslugaBIRzewnPubl-ver11-prod.wsdl |
| Środowisko testowe | https://wyszukiwarkaregontest.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc |
| WSDL testowe | https://wyszukiwarkaregontest.stat.gov.pl/wsBIR/wsdl/UslugaBIRzewnPubl-ver11-test.wsdl |
| Wyszukiwarka dla ludzi | https://wyszukiwarkaregon.stat.gov.pl/appBIR/index.aspx |
| Zmienna | `GUS_BIR_API_KEY` (opcjonalna), `GUS_BIR_ENV` |

Klient `packages/ingest/bir.py` woła wyłącznie metody z oficjalnego WSDL 1.1:

1. `Zaloguj` (`pKluczUzytkownika`): zwraca SID sesji;
2. `DaneSzukajPodmioty` (`pParametryWyszukiwania`: `Nip` / `Krs` / `Regon`);
3. `DanePobierzPelnyRaport` (`pRegon`, `pNazwaRaportu`, np. `BIR11OsPrawna`,
   `BIR11OsFizycznaDzialalnoscCeidg`);
4. `Wyloguj` (`pIdentyfikatorSesji`).
5. Pomocniczo `GetValue` (diagnostyka sesji / komunikatów).

SID idzie w nagłówku HTTP `sid`, zgodnie z instrukcją techniczną (rozdz. 3).

Jeśli `GUS_BIR_API_KEY` jest puste, klient automatycznie używa **oficjalnego
środowiska testowego** i opublikowanego klucza testowego z instrukcji
technicznej (rozdz. 2.1): `abcde12345abcde12345`. Baza testowa to pełny REGON
**w stanie z 8.11.2014**, a adresy są zanonimizowane, taki odczyt oznaczamy
w `SourceSnapshot.note`. Klucz produkcyjny uzyskuje się wnioskiem na
`regon_bir@stat.gov.pl`.

### Wyszukiwanie po NIP, KRS i REGON

NIP (albo REGON) → BIR → jeśli raport `BIR11OsPrawna` zawiera numer w rejestrze
przedsiębiorców / stowarzyszeń, pobieramy aktualny odpis z otwartego API KRS
i przekierowujemy na `/krs/<numer>`. Gdy KRS-u nie ma (np. osoba fizyczna z
CEIDG, `Typ=F`, `SilosID=1`), pokazujemy dane z BIR z datą odczytu i linkiem
do źródła.

### Wyszukiwanie po nazwie: ograniczenie BIR

Oficjalna dokumentacja GUS (portal API oraz parametr `ParametryWyszukiwania`
w WSDL) przewiduje wyłącznie identyfikatory: `Krs`, `Krsy`, `Nip`, `Nipy`,
`Regon`, `Regony9zn`, `Regony14zn`. **BIR 1.1 nie umożliwia wyszukiwania po
nazwie.** Nie obchodzimy tego scrapowaniem innych serwisów.

Po nazwie szukamy więc w **lokalnej bazie** oraz (po zatwierdzeniu formularza)
w CEIDG i GLEIF, opisanych niżej. Lokalnie: na PostgreSQL
przez podobieństwo trigramowe (`pg_trgm`, gdy rozszerzenie jest dostępne),
na SQLite przez `icontains`. Żeby trigram działał w Postgresie:

```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm;
```

### Prywatność osób fizycznych

Dla typów `F` i `LF` nie zapisujemy i nie pokazujemy adresu ulicznego
(ulica, numer nieruchomości, lokal, kod pocztowy), telefonu, e-maila,
strony www ani osobnych pól imię/nazwisko z raportów BIR. Zostaje nazwa
działalności (publiczna w REGON) oraz miejscowość / gmina / powiat /
województwo. PESEL, jeśli kiedykolwiek wróci w raporcie, wycina
`packages.ingest.redact`.

## CEIDG: jednoosobowe działalności (MRiT, Hurtownia danych CEIDG)

| | |
|---|---|
| API | API CEIDG v3 Hurtowni danych CEIDG i Biznes.gov.pl |
| Produkcja | https://dane.biznes.gov.pl/api/ceidg/v3/ |
| Test | https://test-dane.biznes.gov.pl/api/ceidg/v3/ (`CEIDG_ENV=test`) |
| Dokumentacja (PDF + OpenAPI „API HD v3.json”) | https://pliki.biznes.gov.pl/akademia/20260422/Dokumentacja_dla_integratorow_API_HD_v3.7z |
| Autoryzacja | nagłówek `Authorization: Bearer <token JWT>` |
| Lista firm | `GET /firmy?nazwa=..&nip=..&regon=..&miasto=..&pkd=..&status=..&page=..&limit=..` |
| Szczegóły | `GET /firma?nip=..`, `GET /firma?regon=..`, `GET /firma/{id}` |
| Limity | 50 zapytań / 3 min oraz 1000 zapytań / 60 min (dokumentacja, rozdz. 3) |
| Zmienna | `CEIDG_API_TOKEN` (opcjonalna), `CEIDG_ENV` |
| Wyszukiwarka dla ludzi | https://www.biznes.gov.pl/pl/wyszukiwarka-firm/ |

Kody odpowiedzi wg dokumentacji: 200, 204 (brak danych), 400, 401, 403, 404, 429, 500.

### Jak zdobyć bezpłatny token

1. Otwórz e-usługę **„Wniosek o dostęp do raportów CEIDG”**:
   https://www.biznes.gov.pl/pl/e-uslugi/00_9999_00 i kliknij **ROZPOCZNIJ**.
2. Zaloguj się (Profil Zaufany, mObywatel, bankowość elektroniczna, e-dowód).
3. Wybierz, w czyim imieniu składasz wniosek (we własnym albo firmy), uzupełnij dane
   i zaakceptuj oświadczenia o przetwarzaniu danych.
4. Podpisz wniosek **podpisem zaufanym** albo **kwalifikowanym** i wyślij.
5. Po nadaniu dostępu token przychodzi e-mailem od administratora biznes.gov.pl.
   Wpisz go do `.env` jako `CEIDG_API_TOKEN=...` i zrestartuj aplikację.

Bez tokenu serwis działa normalnie, a wyszukiwarka i profil wyraźnie informują,
że CEIDG jest wyłączone (API odpowiada 401 bez tokenu).

### Co robimy z CEIDG

- **Szukanie po nazwie** (`/firmy?nazwa=`) po zatwierdzeniu formularza (Enter albo
  przycisk „Szukaj też w rejestrach”), nie przy każdym naciśnięciu klawisza, z cache
  na 15 minut (`EXTERNAL_SEARCH_CACHE_SECONDS`), żeby nie wyczerpać limitu.
- **Po NIP/REGON**, gdy BIR wskazuje osobę fizyczną albo gdy ani BIR, ani KRS nie
  znalazły podmiotu (`/firma?nip=`). Zapis jako `SourceSnapshot` (źródło `ceidg`).
- Klient pilnuje odstępu ok. 3,6 s między zapytaniami (zalecenie z dokumentacji).

### Prywatność CEIDG

Zapisujemy wyłącznie (lista dozwolonych pól w `packages/ingest/ceidg.py`): nazwę firmy,
NIP, REGON, status, daty, PKD oraz miejscowość, gminę, powiat i województwo miejsca
wykonywania działalności. **Nie zapisujemy**: ulicy, numeru budynku i lokalu, kodu
pocztowego, adresu do korespondencji, telefonu, e-maila, adresu do doręczeń
elektronicznych, obywatelstwa, osobnych pól imię/nazwisko właściciela ani danych
zarządców sukcesyjnych i kuratorów.

## VIES: numer VAT-UE (Komisja Europejska)

| | |
|---|---|
| API | REST „VIES on-the-Web”, bez klucza |
| Sprawdzenie numeru | `POST https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number` z `{"countryCode": "PL", "vatNumber": "7740001454"}` |
| Stan rejestrów państw | `GET https://ec.europa.eu/taxation_customs/vies/rest-api/check-status` |
| Kontrakt (Swagger) | https://ec.europa.eu/assets/taxud/vow-information/swagger_publicVAT.yaml |
| Strona dla ludzi | https://ec.europa.eu/taxation_customs/vies/ |

- Dla polskich podmiotów sprawdzamy `PL` + NIP po pobraniu z KRS/BIR i przyciskiem
  „Sprawdź teraz” na profilu. Wynik: `vies_valid`, data sprawdzenia, zrzut źródła.
- Numer zagraniczny (np. `DE811569869`, `IE6388047V`) wpisany w wyszukiwarkę jest
  sprawdzany na żywo i **nie trafia do bazy**.
- Błędy VIES (`MS_UNAVAILABLE`, `MS_MAX_CONCURRENT_REQ`, `INVALID_INPUT`, ...) pokazujemy
  po polsku. Rejestry niektórych państw bywają chwilowo niedostępne.
- U osób fizycznych nie zapisujemy nazwy ani adresu z VIES (mogą wskazywać miejsce zamieszkania).

## GLEIF: identyfikator LEI

| | |
|---|---|
| API | https://api.gleif.org/api/v1 (JSON:API), bez klucza |
| Licencja danych | CC0 |
| Dokumentacja | https://www.gleif.org/en/lei-data/gleif-api |
| Po numerze KRS | `GET /lei-records?filter[entity.registeredAs]=0000028860&filter[entity.legalAddress.country]=PL` |
| Po nazwie | `GET /lei-records?filter[fulltext]=ORLEN&filter[entity.legalAddress.country]=PL` |
| Po LEI | `GET /lei-records/{LEI}` |
| Limit | 60 zapytań na minutę (dokumentacja GLEIF API) |
| Strona rekordu | `https://search.gleif.org/#/record/{LEI}` |

Polski KRS ma w GLEIF kod organu rejestracji `RA000484`, a pole `registeredAs` zawiera
numer KRS, więc LEI łączymy z profilem po numerze KRS. LEI sprawdzamy sumą kontrolną
ISO 17442 (MOD 97-10) już w wyszukiwarce.

## Imiona i nazwiska członków organów (KRS)

Skład zarządu, rady nadzorczej i prokurenci są **jawni** (art. 8 ustawy o KRS), ale:

- **otwarte API KRS** (`api-krs.ms.gov.pl`) zwraca imiona i nazwiska zamaskowane, np.
  „I******* F*****” (zakres danych „z uwzględnieniem przepisów RODO”, komunikat MS
  o uruchomieniu API: https://www.gov.pl/web/sprawiedliwosc/uruchomienie-otwartego-api-krajowego-rejestru-sadowego);
- pełne dane w trybie maszynowym („Full API”, usługi sieciowe Centralnej Informacji KRS)
  dostają wyłącznie podmioty z **decyzją administracyjną Ministra Sprawiedliwości**
  (art. 4c i n. ustawy o KRS; dotyczy głównie podmiotów publicznych). Projekt open source
  nie ma takiej decyzji;
- pełny odpis (z imionami i nazwiskami, bez PESEL w naszym serwisie) jest bezpłatny
  w **oficjalnej wyszukiwarce KRS**: https://wyszukiwarka-krs.ms.gov.pl/ (art. 4 ust. 4a
  i 4aa ustawy o KRS). Wyszukiwarka jest przeznaczona dla ludzi (aplikacja przeglądarkowa
  z ochroną przed automatami), więc **nie pobieramy z niej odpisów automatycznie**;
- raporty BIR dla osób prawnych nie zawierają składu organów, a Monitor Sądowy i Gospodarczy
  nie ma publicznego API.

Dlatego:

1. Profil (i API, i PDF) pokazuje maskę z API KRS z wyjaśnieniem i linkiem do wyszukiwarki KRS.
2. Operator instancji może **ręcznie przepisać** pełne imiona i nazwiska z urzędowego odpisu:
   `python manage.py uzupelnij_zarzad <KRS>` (tryb interaktywny) albo
   `--osoba "PREZES ZARZĄDU=Jan Kowalski" --stan-na RRRR-MM-DD`, ewentualnie w panelu admina
   („Pełne imiona i nazwiska z odpisów KRS”). Każde imię i nazwisko jest sprawdzane z maską
   z API (pierwsza litera i długość). Profil oznacza takie dane jako „z odpisu urzędowego”.
3. Nigdy nie zapisujemy ani nie pokazujemy numerów PESEL.

## Przykładowe dane w repozytorium

W `fixtures/` leży zredagowany odpis aktualny **ORLEN S.A.** (KRS 0000028860)
oraz przykładowa odpowiedź białej listy VAT. Są wyraźnie oznaczone jako
**dane przykładowe**. Służą do uruchomienia profilu, gdy API jest niedostępne.
Polecenie `load_example` najpierw próbuje żywego API, a dopiero w razie błędu
bierze fixture.
