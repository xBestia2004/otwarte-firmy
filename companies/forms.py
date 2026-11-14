from django import forms
from django.urls import reverse

from companies.models import Objection
from packages.ingest.identifiers import normalize_krs, only_digits


class SearchForm(forms.Form):
    q = forms.CharField(
        label="Szukaj",
        max_length=255,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Nazwa, NIP, KRS, REGON, LEI lub VAT-UE",
                "autocomplete": "off",
                "name": "q",
                "id": "q",
                "class": (
                    "w-full rounded-xl border border-zinc-300 bg-white px-4 py-3 text-base "
                    "text-zinc-900 placeholder:text-zinc-400 shadow-sm "
                    "focus:border-teal-700 focus:outline-none focus:ring-2 focus:ring-teal-700/20 "
                    "dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 "
                    "dark:placeholder:text-zinc-500"
                ),
            }
        ),
    )


    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pisanie w polu → szybkie wyszukiwanie lokalne (HX-Trigger: „q”).
        # Zatwierdzenie formularza → pełne wyszukiwanie z rejestrami (HX-Trigger: „szukaj-form”).
        self.fields["q"].widget.attrs.update(
            {
                "hx-get": reverse("search-partial"),
                "hx-trigger": "keyup changed delay:300ms",
                "hx-target": "#wyniki",
            }
        )


class FetchForm(forms.Form):
    krs = forms.CharField(
        label="Numer KRS",
        max_length=16,
        widget=forms.TextInput(
            attrs={
                "placeholder": "np. 0000028860",
                "inputmode": "numeric",
                "class": (
                    "w-full rounded-xl border border-zinc-300 bg-white px-4 py-3 text-base "
                    "text-zinc-900 placeholder:text-zinc-400 "
                    "focus:border-teal-700 focus:outline-none focus:ring-2 focus:ring-teal-700/20 "
                    "dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
                ),
            }
        ),
    )

    def clean_krs(self) -> str:
        value = normalize_krs(only_digits(self.cleaned_data["krs"]))
        if len(value) != 10:
            raise forms.ValidationError("Podaj 10-cyfrowy numer KRS.")
        return value


class ObjectionForm(forms.ModelForm):
    class Meta:
        model = Objection
        fields = ["full_name", "email", "company_krs", "message"]
        labels = {
            "full_name": "Imię i nazwisko",
            "email": "E-mail do kontaktu",
            "company_krs": "Numer KRS podmiotu (opcjonalnie)",
            "message": "Treść sprzeciwu",
        }
        widgets = {
            "full_name": forms.TextInput(attrs={"class": "field"}),
            "email": forms.EmailInput(attrs={"class": "field"}),
            "company_krs": forms.TextInput(attrs={"class": "field", "placeholder": "np. 0000028860"}),
            "message": forms.Textarea(attrs={"class": "field", "rows": 6}),
        }

    def clean_company_krs(self) -> str:
        raw = self.cleaned_data.get("company_krs") or ""
        if not raw.strip():
            return ""
        value = normalize_krs(raw)
        if len(value) != 10:
            raise forms.ValidationError("Jeśli podajesz KRS, niech ma 10 cyfr.")
        return value
