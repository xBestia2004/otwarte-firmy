# Publiczne API

Otwarte Firmy udostępniają bezpłatne API tylko do odczytu. Bez klucza, bez rejestracji,
bez planów płatnych. Odpowiedzi są w JSON (UTF-8, polskie nazwy pól).

- Adres bazowy: `https://<twoja-instancja>/api/v1/` (lokalnie `http://localhost:8000/api/v1/`)
- Metody: `GET` (i `OPTIONS` dla preflight CORS)
- CORS: `Access-Control-Allow-Origin: *`, więc API można wołać prosto z przeglądarki
- Strona z opisem w serwisie: `/api`

## Limit zapytań

Domyślnie **60 zapytań na 60 sekund z jednego adresu IP** (stałe okno, licznik w cache Django).

| Nagłówek | Znaczenie |
|---|---|
| `X-RateLimit-Limit` | limit w oknie |
| `X-RateLimit-Remaining` | ile zostało w bieżącym oknie |
| `Retry-After` | (tylko przy 429) za ile sekund spróbować ponownie |

Konfiguracja w `.env`: `API_RATE_LIMIT` (0 = bez limitu), `API_RATE_WINDOW` (sekundy),
`API_TRUST_X_FORWARDED_FOR=1` za reverse proxy. W produkcji z kilkoma procesami
ustaw wspólny cache (np. Redis), żeby limit był liczony globalnie.

## Endpointy

| Endpoint | Opis |
|---|---|
| `GET /api/v1/` | spis endpointów i aktualny limit |
| `GET /api/v1/firma/krs/{krs}` | podmiot po numerze KRS (10 cyfr, zera wiodące można pominąć) |
| `GET /api/v1/firma/nip/{nip}` | podmiot po NIP (10 cyfr, myślniki są ignorowane) |
| `GET /api/v1/firma/regon/{regon}` | podmiot po REGON (9 albo 14 cyfr) |
| `GET /api/v1/szukaj?q={tekst}` | wyszukiwarka: nazwa, NIP, KRS, REGON, LEI albo numer VAT-UE |
| `GET /api/v1/szukaj?q={tekst}&rejestry=1` | jak wyżej, ale po nazwie pyta też CEIDG (jeśli instancja ma token) i GLEIF |

Jeśli podmiotu nie ma jeszcze w bazie, endpointy `firma/...` próbują go pobrać na żywo
z KRS, BIR/REGON i CEIDG (można wyłączyć: `API_LIVE_LOOKUP=0`).

## Przykład

```bash
curl https://<twoja-instancja>/api/v1/firma/krs/0000028860
```

Skrócona odpowiedź:

```json
{
  "wersja_api": "1",
  "wygenerowano": "2026-11-14T01:45:00+01:00",
  "firma": {
    "nazwa": "ORLEN SPÓŁKA AKCYJNA",
    "forma_prawna": "SPÓŁKA AKCYJNA",
    "osoba_fizyczna": false,
    "identyfikatory": {"krs": "0000028860", "nip": "7740001454", "regon": "61018820100000", "lei": "259400VVMM70CQREJT74"},
    "rejestr": {"rejestr_krs": "Rejestr przedsiębiorców", "data_wpisu_krs": "2001-07-19", "zrodlo": {"rejestr": "Otwarte API KRS (MS)", "kod": "krs", "url": "https://api-krs.ms.gov.pl/...", "pobrano": "2026-11-13T00:42:00+01:00", "uwaga": null}},
    "reprezentacja": {
      "organ": "ZARZĄD",
      "sklad": [{"imie_nazwisko": "I******* F*****", "organ": "ZARZĄD", "funkcja": "PREZES ZARZĄDU", "zawieszony": false, "zamaskowane_przez_api_krs": true, "z_odpisu_urzedowego": false}],
      "zrodlo": {"rejestr": "Otwarte API KRS (MS)", "...": "..."}
    },
    "pkd": {"lista": [{"kod": "19.20.Z", "opis": "...", "przewazajacy": true}], "zrodlo": {"...": "..."}},
    "vat": {"status": "Czynny", "na_dzien": "2026-11-13", "zrodlo": {"...": "..."}},
    "vies": {"numer": "PL7740001454", "aktywny": true, "sprawdzono": "2026-11-14T01:41:43+01:00", "zrodlo": {"...": "..."}},
    "lei": {"lei": "259400VVMM70CQREJT74", "status": "ISSUED", "nastepne_odnowienie": "2027-01-04", "zrodlo": {"...": "..."}},
    "zrodla": ["..."],
    "uwaga": "Dane z oficjalnych, publicznych rejestrów (...)"
  }
}
```

Każda sekcja ma pole `zrodlo`: nazwę rejestru, adres URL i datę odczytu (`pobrano`, ISO 8601,
strefa Europe/Warsaw). `null` oznacza, że dane z tego rejestru nie zostały jeszcze pobrane.

## Wyszukiwarka

```bash
curl "https://<twoja-instancja>/api/v1/szukaj?q=orlen&rejestry=1"
```

Pole `rodzaj` mówi, jak rozpoznano zapytanie: `nip_or_krs`, `regon`, `lei`, `eu_vat`, `name`.
Każdy wynik ma listę `zrodla` (`local`, `krs`, `bir`, `ceidg`, `gleif`) i `url` do profilu.
Dla numeru VAT-UE (np. `DE811569869`) wynik VIES jest w polu `vies` i nie jest zapisywany w bazie.

## Błędy

| Kod | Kiedy |
|---|---|
| 400 | zły format numeru albo brak `q` |
| 404 | nie ma takiego podmiotu |
| 405 | metoda inna niż GET/OPTIONS |
| 429 | przekroczony limit zapytań |
| 502 | urzędowy rejestr jest chwilowo niedostępny |

Treść błędu: `{"blad": "opis po polsku", "status": 404}`.

## Prywatność

API zwraca te same dane co profil w serwisie. Nigdy nie zawiera numerów PESEL,
telefonów, e-maili ani adresów ulicznych osób fizycznych prowadzących działalność.

## Raport PDF

Ten sam zestaw danych jest dostępny jako bezpłatny raport PDF:
`/krs/{krs}/raport.pdf` albo `/nip/{nip}/raport.pdf`.
