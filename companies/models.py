"""Modele domeny: podmiot, osoby, role, źródła, VAT, PKD, sprzeciw.

Zasada: nie przechowujemy PESEL-i ani danych kontaktowych z rejestrów
(e-mail, telefon). Osoba ma tylko imię, nazwisko (tak jak w otwartym API KRS,
często już zanonimizowane) oraz stabilny skrót SHA-256.
"""

from __future__ import annotations

from django.db import models
from django.urls import reverse
from django.utils import timezone


class Company(models.Model):
    class Registry(models.TextChoices):
        PRZEDSIEBIORCOW = "P", "Rejestr przedsiębiorców"
        STOWARZYSZEN = "S", "Rejestr stowarzyszeń"

    name = models.CharField("nazwa", max_length=512)
    legal_form = models.CharField("forma prawna", max_length=255, blank=True)
    krs = models.CharField("KRS", max_length=10, unique=True, null=True, blank=True, db_index=True)
    nip = models.CharField("NIP", max_length=10, unique=True, null=True, blank=True, db_index=True)
    regon = models.CharField("REGON", max_length=14, blank=True, db_index=True)
    registry = models.CharField("rejestr", max_length=1, choices=Registry.choices, blank=True)
    registered_at = models.DateField("data wpisu do KRS", null=True, blank=True)
    last_entry_at = models.DateField("data ostatniego wpisu", null=True, blank=True)
    last_entry_number = models.PositiveIntegerField("numer ostatniego wpisu", null=True, blank=True)
    registry_court = models.CharField("sąd rejestrowy", max_length=512, blank=True)
    status_in_register = models.CharField("stan pozycji", max_length=64, blank=True)
    bir_typ = models.CharField(
        "typ podmiotu REGON",
        max_length=2,
        blank=True,
        help_text="P/F/LP/LF z BIR (DaneSzukajPodmioty). F i LF to osoby fizyczne.",
    )

    seat_country = models.CharField("kraj siedziby", max_length=64, blank=True)
    seat_voivodeship = models.CharField("województwo", max_length=64, blank=True)
    seat_county = models.CharField("powiat", max_length=64, blank=True)
    seat_commune = models.CharField("gmina", max_length=64, blank=True)
    seat_city = models.CharField("miejscowość", max_length=128, blank=True)
    street = models.CharField("ulica", max_length=128, blank=True)
    building_no = models.CharField("nr domu", max_length=32, blank=True)
    apartment_no = models.CharField("nr lokalu", max_length=32, blank=True)
    postal_code = models.CharField("kod pocztowy", max_length=16, blank=True)
    post_office = models.CharField("poczta", max_length=128, blank=True)
    website = models.URLField("strona www", max_length=512, blank=True)

    share_capital = models.DecimalField(
        "kapitał zakładowy", max_digits=20, decimal_places=2, null=True, blank=True
    )
    share_capital_currency = models.CharField("waluta kapitału", max_length=3, blank=True)

    representation_body = models.CharField("organ reprezentacji", max_length=255, blank=True)
    representation_method = models.TextField("sposób reprezentacji", blank=True)

    krs_snapshot = models.ForeignKey(
        "SourceSnapshot",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="ostatni odpis KRS",
    )
    vat_snapshot = models.ForeignKey(
        "SourceSnapshot",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="ostatni odczyt VAT",
    )
    bir_snapshot = models.ForeignKey(
        "SourceSnapshot",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="ostatni odczyt BIR/REGON",
    )
    ceidg_snapshot = models.ForeignKey(
        "SourceSnapshot",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="ostatni odczyt CEIDG",
    )
    ceidg_status = models.CharField(
        "status w CEIDG",
        max_length=64,
        blank=True,
        help_text="AKTYWNY / ZAWIESZONY / WYKRESLONY / … (API CEIDG v3).",
    )
    ceidg_started_on = models.DateField("data rozpoczęcia działalności (CEIDG)", null=True, blank=True)

    lei = models.CharField("LEI", max_length=20, blank=True, db_index=True)
    lei_status = models.CharField("status rejestracji LEI", max_length=32, blank=True)
    lei_next_renewal = models.DateField("następne odnowienie LEI", null=True, blank=True)
    gleif_snapshot = models.ForeignKey(
        "SourceSnapshot",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="ostatni odczyt GLEIF",
    )

    vies_valid = models.BooleanField("aktywny VAT-UE (VIES)", null=True, blank=True)
    vies_checked_at = models.DateTimeField("sprawdzono w VIES", null=True, blank=True)
    vies_name = models.CharField("nazwa z VIES", max_length=512, blank=True)
    vies_snapshot = models.ForeignKey(
        "SourceSnapshot",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="ostatni odczyt VIES",
    )

    is_example = models.BooleanField(
        "dane przykładowe",
        default=False,
        help_text="Oznacza podmiot wczytany z fixture (do lokalnego uruchomienia).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "podmiot"
        verbose_name_plural = "podmioty"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self) -> str:
        if self.krs:
            return reverse("company-krs", args=[self.krs])
        if self.nip:
            return reverse("company-nip", args=[self.nip])
        if self.regon:
            return reverse("company-regon", args=[self.regon])
        return reverse("home")

    @property
    def is_natural_person(self) -> bool:
        """Osoba fizyczna (CEIDG i podobne): nie pokazujemy adresu ulicznego."""
        return (self.bir_typ or "").upper() in {"F", "LF"}

    @property
    def address_line(self) -> str:
        street = " ".join(p for p in (self.street, self.building_no, self.apartment_no) if p)
        city = " ".join(p for p in (self.postal_code, self.seat_city) if p)
        return ", ".join(p for p in (street, city) if p)

    @property
    def seat_line(self) -> str:
        bits = [self.seat_city, self.seat_commune, self.seat_county, self.seat_voivodeship, self.seat_country]
        # nie powtarzaj tej samej wartości (np. miasto = gmina = powiat)
        out: list[str] = []
        for bit in bits:
            if bit and bit not in out:
                out.append(bit)
        return ", ".join(out)


class CompanyIdentifier(models.Model):
    class Kind(models.TextChoices):
        KRS = "krs", "KRS"
        NIP = "nip", "NIP"
        REGON = "regon", "REGON"
        LEI = "lei", "LEI"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="identifiers")
    kind = models.CharField("rodzaj", max_length=8, choices=Kind.choices)
    value = models.CharField("wartość", max_length=20, db_index=True)

    class Meta:
        verbose_name = "identyfikator"
        verbose_name_plural = "identyfikatory"
        unique_together = ("kind", "value")
        indexes = [models.Index(fields=["kind", "value"])]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.value}"


class Person(models.Model):
    """Osoba występująca w organach albo wśród wspólników.

    Tylko imię, nazwisko i nieodwracalny skrót, bez PESEL, telefonu, e-maila.
    """

    stable_hash = models.CharField("stabilny identyfikator", max_length=64, unique=True)
    given_name = models.CharField("imię", max_length=255, blank=True)
    family_name = models.CharField("nazwisko", max_length=255, blank=True)
    display_name = models.CharField("nazwa wyświetlana", max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "osoba"
        verbose_name_plural = "osoby"
        ordering = ["family_name", "given_name"]

    def __str__(self) -> str:
        return self.display_name


class SourceSnapshot(models.Model):
    class Source(models.TextChoices):
        KRS = "krs", "Otwarte API KRS (MS)"
        VAT = "vat", "Biała lista VAT (MF)"
        BIR = "bir", "BIR/REGON (GUS)"
        CEIDG = "ceidg", "CEIDG"
        VIES = "vies", "VIES"
        GLEIF = "gleif", "GLEIF"

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="snapshots", null=True, blank=True
    )
    source = models.CharField("źródło", max_length=16, choices=Source.choices)
    retrieved_at = models.DateTimeField("data odczytu", default=timezone.now)
    url = models.URLField("adres źródła", max_length=1024)
    raw = models.JSONField("surowe dane (po redakcji)", default=dict, blank=True)
    note = models.CharField("uwaga", max_length=255, blank=True)

    class Meta:
        verbose_name = "zrzut źródła"
        verbose_name_plural = "zrzuty źródeł"
        ordering = ["-retrieved_at"]
        indexes = [models.Index(fields=["source", "retrieved_at"])]

    def __str__(self) -> str:
        return f"{self.get_source_display()} @ {self.retrieved_at:%Y-%m-%d %H:%M}"


class Role(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="roles")
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="roles")
    body = models.CharField("organ", max_length=255)
    function = models.CharField("funkcja", max_length=255, blank=True)
    suspended = models.BooleanField("zawieszony", default=False)
    source_snapshot = models.ForeignKey(
        SourceSnapshot, on_delete=models.SET_NULL, null=True, blank=True, related_name="roles"
    )

    class Meta:
        verbose_name = "funkcja w organie"
        verbose_name_plural = "funkcje w organach"
        ordering = ["body", "function", "person__family_name"]

    def __str__(self) -> str:
        return f"{self.person} - {self.function or self.body} ({self.company})"


def matches_mask(full: str, masked: str) -> bool:
    """Czy pełne imię/nazwisko pasuje do maski z otwartego API KRS (np. „F*****”)?

    API KRS zostawia pierwszą literę i zastępuje resztę gwiazdkami. Sprawdzamy
    pierwszą literę i długość (z odstępami albo bez, na wypadek nazwisk
    dwuczłonowych). Maska bez gwiazdek musi być identyczna.
    """
    full = (full or "").strip()
    masked = (masked or "").strip()
    if not full or not masked:
        return False
    if "*" not in masked:
        return full.casefold() == masked.casefold()
    if full[0].casefold() != masked[0].casefold():
        return False
    candidates = {len(full), len(full.replace(" ", "")), len(full.replace(" ", "").replace("-", ""))}
    return len(masked) in candidates or len(masked.replace(" ", "")) in candidates


class OfficialPersonName(models.Model):
    """Pełne imię i nazwisko członka organu z URZĘDOWEGO odpisu KRS.

    Otwarte API KRS maskuje imiona i nazwiska (np. „I******* F*****”).
    Pełne dane są jawne (art. 8 ustawy o KRS) i widnieją na odpisie
    pobranym z oficjalnej wyszukiwarki KRS (art. 4 ust. 4a–4aa), ale nie ma
    publicznego API, które by je zwracało (pełne „Full API” wymaga decyzji
    Ministra Sprawiedliwości, art. 4c i n. ustawy o KRS). Dlatego operator
    serwisu może je uzupełnić ręcznie z odpisu urzędowego, każda pozycja jest
    sprawdzana z maską z API (pierwsza litera i długość). Nigdy PESEL.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="official_names")
    body = models.CharField("organ", max_length=255)
    function = models.CharField("funkcja", max_length=255, blank=True)
    masked_given_name = models.CharField("imię z API (maska)", max_length=255)
    masked_family_name = models.CharField("nazwisko z API (maska)", max_length=255)
    given_name = models.CharField("imię (z odpisu urzędowego)", max_length=255)
    family_name = models.CharField("nazwisko (z odpisu urzędowego)", max_length=255)
    source_url = models.URLField(
        "źródło", max_length=512, default="https://wyszukiwarka-krs.ms.gov.pl/"
    )
    source_note = models.CharField(
        "opis źródła",
        max_length=255,
        default="Odpis aktualny KRS pobrany z oficjalnej wyszukiwarki KRS (MS)",
    )
    odpis_date = models.DateField("stan odpisu na dzień", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "pełne imię i nazwisko z odpisu KRS"
        verbose_name_plural = "pełne imiona i nazwiska z odpisów KRS"
        unique_together = ("company", "body", "function", "masked_given_name", "masked_family_name")

    def __str__(self) -> str:
        return f"{self.given_name} {self.family_name} - {self.function or self.body} ({self.company})"

    @property
    def display_name(self) -> str:
        return f"{self.given_name} {self.family_name}".strip()

    def clean(self) -> None:
        from django.core.exceptions import ValidationError

        errors = {}
        if not matches_mask(self.given_name, self.masked_given_name):
            errors["given_name"] = "Imię nie pasuje do maski z API KRS (pierwsza litera i długość)."
        if not matches_mask(self.family_name, self.masked_family_name):
            errors["family_name"] = "Nazwisko nie pasuje do maski z API KRS (pierwsza litera i długość)."
        if errors:
            raise ValidationError(errors)


class Shareholding(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="shareholdings")
    person = models.ForeignKey(
        Person, on_delete=models.SET_NULL, null=True, blank=True, related_name="shareholdings"
    )
    shareholder_name = models.CharField("wspólnik / akcjonariusz", max_length=512)
    shareholder_company = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="holdings",
        verbose_name="wspólnik będący podmiotem",
    )
    share_count = models.CharField("liczba udziałów / akcji", max_length=64, blank=True)
    share_value = models.DecimalField(
        "wartość udziałów", max_digits=20, decimal_places=2, null=True, blank=True
    )
    share_currency = models.CharField("waluta", max_length=3, blank=True)
    source_snapshot = models.ForeignKey(
        SourceSnapshot, on_delete=models.SET_NULL, null=True, blank=True, related_name="shareholdings"
    )

    class Meta:
        verbose_name = "udział / akcjonariat"
        verbose_name_plural = "udziały / akcjonariat"

    def __str__(self) -> str:
        return f"{self.shareholder_name} w {self.company}"


class VatStatus(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="vat_statuses")
    status = models.CharField("status VAT", max_length=64)
    checked_on = models.DateField("na dzień")
    registration_legal_date = models.DateField("data rejestracji VAT", null=True, blank=True)
    address = models.CharField("adres z wykazu", max_length=512, blank=True)
    source_snapshot = models.ForeignKey(
        SourceSnapshot, on_delete=models.SET_NULL, null=True, blank=True, related_name="vat_statuses"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "status VAT"
        verbose_name_plural = "statusy VAT"
        ordering = ["-checked_on", "-created_at"]

    def __str__(self) -> str:
        return f"{self.company} - {self.status} ({self.checked_on})"


class PkdCode(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="pkd_codes")
    code = models.CharField("kod PKD", max_length=16, db_index=True)
    description = models.CharField("opis", max_length=512, blank=True)
    is_primary = models.BooleanField("przeważający", default=False)
    source_snapshot = models.ForeignKey(
        SourceSnapshot, on_delete=models.SET_NULL, null=True, blank=True, related_name="pkd_codes"
    )

    class Meta:
        verbose_name = "kod PKD"
        verbose_name_plural = "kody PKD"
        ordering = ["-is_primary", "code"]

    def __str__(self) -> str:
        mark = "★ " if self.is_primary else ""
        return f"{mark}{self.code} {self.description}".strip()


class Objection(models.Model):
    """Sprzeciw wobec przetwarzania danych (art. 21 RODO)."""

    class Status(models.TextChoices):
        NEW = "new", "nowy"
        IN_PROGRESS = "in_progress", "w toku"
        RESOLVED = "resolved", "rozpatrzony"
        REJECTED = "rejected", "odmowa"

    full_name = models.CharField("imię i nazwisko", max_length=255)
    email = models.EmailField("e-mail do kontaktu")
    company_krs = models.CharField("KRS podmiotu (opcjonalnie)", max_length=10, blank=True)
    person_hash = models.CharField("identyfikator osoby (opcjonalnie)", max_length=64, blank=True)
    message = models.TextField("treść sprzeciwu")
    status = models.CharField("status", max_length=16, choices=Status.choices, default=Status.NEW)
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField("rozpatrzono", null=True, blank=True)
    notes = models.TextField("notatki wewnętrzne", blank=True)

    class Meta:
        verbose_name = "sprzeciw"
        verbose_name_plural = "sprzeciwy"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Sprzeciw {self.full_name} ({self.created_at:%Y-%m-%d})"
