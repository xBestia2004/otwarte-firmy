"""Bezpłatny raport PDF o podmiocie (fpdf2, czysty Python).

Polskie znaki: osadzamy czcionkę DejaVu Sans z ``companies/fonts`` (licencja
DejaVu, plik LICENSE-DejaVu.txt), więc raport działa tak samo lokalnie i w Dockerze,
bez bibliotek systemowych.
"""

from __future__ import annotations

from pathlib import Path

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_GET
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from companies.export import LICENSE_NOTE, company_payload
from companies.models import Company
from packages.ingest.identifiers import normalize_krs, normalize_nip, only_digits

FONT_DIR = Path(__file__).resolve().parent / "fonts"
TEAL = (17, 94, 89)
GREY = (113, 113, 122)
DARK = (24, 24, 27)


def _fmt_dt(iso: str | None) -> str:
    if not iso:
        return "-"
    return iso.replace("T", " ")[:16]


class _Report(FPDF):
    def __init__(self, generated: str) -> None:
        super().__init__(format="A4")
        self.generated = generated
        self.add_font("DejaVu", "", str(FONT_DIR / "DejaVuSans.ttf"))
        self.add_font("DejaVu", "B", str(FONT_DIR / "DejaVuSans-Bold.ttf"))
        self.set_auto_page_break(auto=True, margin=18)
        self.set_margins(18, 16, 18)
        self.set_title("Raport: Otwarte Firmy")
        self.set_author("Otwarte Firmy (open source, AGPL-3.0)")
        self.set_creator("Otwarte Firmy")

    def footer(self) -> None:
        self.set_y(-13)
        self.set_font("DejaVu", "", 7)
        self.set_text_color(*GREY)
        self.cell(0, 4, f"Otwarte Firmy · wygenerowano {self.generated} · strona {self.page_no()}/{{nb}}", align="C")

    def section(self, title: str) -> None:
        self.ln(3)
        self.set_font("DejaVu", "B", 10)
        self.set_text_color(*TEAL)
        self.cell(0, 6, title.upper(), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(228, 228, 231)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(1.5)
        self.set_text_color(*DARK)

    def row(self, label: str, value: str | None) -> None:
        if value in (None, ""):
            return
        self.set_font("DejaVu", "", 8.5)
        self.set_text_color(*GREY)
        self.cell(48, 5, label)
        self.set_text_color(*DARK)
        self.set_font("DejaVu", "", 9)
        self.multi_cell(0, 5, str(value), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def member(self, name: str, role: str) -> None:
        self.set_font("DejaVu", "B", 9)
        self.multi_cell(0, 4.8, name, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font("DejaVu", "", 8)
        self.set_text_color(*GREY)
        self.multi_cell(0, 4.2, role, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(*DARK)
        self.ln(0.8)

    def source(self, src: dict | None) -> None:
        if not src:
            return
        self.set_font("DejaVu", "", 7)
        self.set_text_color(*GREY)
        text = f"Źródło: {src['rejestr']}, pobrano {_fmt_dt(src['pobrano'])}, {src['url']}"
        self.multi_cell(0, 3.8, text, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(*DARK)


def build_report(company: Company, request: HttpRequest | None = None) -> bytes:
    data = company_payload(company, request)
    generated = timezone.localtime().strftime("%Y-%m-%d %H:%M")
    pdf = _Report(generated)
    pdf.alias_nb_pages()
    pdf.add_page()

    pdf.set_font("DejaVu", "", 8)
    pdf.set_text_color(*TEAL)
    pdf.cell(0, 5, "OTWARTE FIRMY · RAPORT O PODMIOCIE", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("DejaVu", "B", 16)
    pdf.set_text_color(*DARK)
    pdf.multi_cell(0, 8, data["nazwa"], align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("DejaVu", "", 9)
    pdf.set_text_color(*GREY)
    sub = " · ".join(x for x in (data["forma_prawna"], data["siedziba"]["miejscowosc"]) if x)
    if sub:
        pdf.multi_cell(0, 5, sub, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(*DARK)

    ids = data["identyfikatory"]
    pdf.section("Identyfikatory")
    pdf.row("KRS", ids["krs"])
    pdf.row("NIP", ids["nip"])
    pdf.row("REGON", ids["regon"])
    pdf.row("LEI", ids["lei"])
    pdf.row("Profil online", data["profil_url"])

    reg = data["rejestr"]
    pdf.section("Status i rejestr")
    pdf.row("Rejestr", reg["rejestr_krs"])
    pdf.row("Data wpisu do KRS", reg["data_wpisu_krs"])
    pdf.row("Ostatni wpis", reg["ostatni_wpis"])
    pdf.row("Sąd", reg["sad"])
    pdf.row("Status w CEIDG", reg["status_ceidg"])
    seat = data["siedziba"]
    seat_line = ", ".join(x for x in (seat["miejscowosc"], seat["gmina"], seat["powiat"], seat["wojewodztwo"]) if x)
    pdf.row("Siedziba", seat_line)
    if data["osoba_fizyczna"]:
        pdf.row("Adres", "nie publikujemy adresu ulicznego osoby fizycznej (RODO)")
    else:
        pdf.row("Adres", seat["adres"])
    cap = data["kapital"]
    if cap["kwota"]:
        pdf.row("Kapitał zakładowy", f"{cap['kwota']} {cap['waluta'] or ''}".strip())
    pdf.source(reg["zrodlo"])

    rep = data["reprezentacja"]
    if rep["sklad"] or rep["sposob"]:
        pdf.section("Zarząd i organy")
        pdf.row("Sposób reprezentacji", rep["sposob"])
        any_masked = False
        for member in rep["sklad"]:
            name = member["imie_nazwisko"]
            if member["z_odpisu_urzedowego"]:
                name += " (z odpisu urzędowego)"
            any_masked = any_masked or member["zamaskowane_przez_api_krs"]
            role = member["funkcja"] or member["organ"]
            if member["funkcja"] and member["organ"] and member["organ"].casefold() not in role.casefold():
                role = f"{role} ({member['organ'].lower()})"
            if member["zawieszony"]:
                role += ", zawieszony"
            pdf.member(name, role)
        if any_masked:
            pdf.set_font("DejaVu", "", 7.5)
            pdf.set_text_color(*GREY)
            pdf.multi_cell(
                0,
                4,
                "Część imion i nazwisk jest zamaskowana przez otwarte API KRS (Ministerstwo Sprawiedliwości). "
                "Pełny skład organów zawiera odpis z oficjalnej wyszukiwarki: https://wyszukiwarka-krs.ms.gov.pl/",
                align="L",
                new_x=XPos.LMARGIN,
                new_y=YPos.NEXT,
            )
            pdf.set_text_color(*DARK)
        pdf.source(rep["zrodlo"])

    pkd = data["pkd"]
    if pkd["lista"]:
        pdf.section("PKD")
        for item in pkd["lista"]:
            label = item["kod"] + (" (przeważający)" if item["przewazajacy"] else "")
            pdf.row(label, item["opis"] or "-")
        pdf.source(pkd["zrodlo"])

    vat = data["vat"]
    vies = data["vies"]
    lei = data["lei"]
    if vat["status"] or vies["aktywny"] is not None or lei["lei"]:
        pdf.section("VAT, VAT-UE i LEI")
        if vat["status"]:
            pdf.row("Status VAT (biała lista)", f"{vat['status']} (na dzień {vat['na_dzien']})")
            pdf.source(vat["zrodlo"])
        if vies["aktywny"] is not None:
            pdf.row(
                f"VAT-UE {vies['numer'] or ''}".strip(),
                f"{'aktywny' if vies['aktywny'] else 'nieaktywny'} w VIES (sprawdzono {_fmt_dt(vies['sprawdzono'])})",
            )
            pdf.source(vies["zrodlo"])
        if lei["lei"]:
            extra = f", odnowienie {lei['nastepne_odnowienie']}" if lei["nastepne_odnowienie"] else ""
            pdf.row("LEI (GLEIF)", f"{lei['lei']} ({(lei['status'] or '').lower()}{extra})")
            pdf.source(lei["zrodlo"])

    if data["zrodla"]:
        pdf.section("Źródła i daty odczytu")
        for src in data["zrodla"]:
            pdf.row(src["rejestr"], f"pobrano {_fmt_dt(src['pobrano'])}, {src['url']}")

    pdf.ln(4)
    pdf.set_font("DejaVu", "", 7.5)
    pdf.set_text_color(*GREY)
    pdf.multi_cell(
        0,
        4,
        f"Raport wygenerowano {generated} (czas polski). {LICENSE_NOTE} "
        "Kod źródłowy: licencja GNU AGPL-3.0. Nie zawiera numerów PESEL ani danych kontaktowych osób.",
        align="L",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    return bytes(pdf.output())


def _pdf_response(company: Company, request: HttpRequest) -> HttpResponse:
    content = build_report(company, request)
    ident = company.krs or company.nip or company.regon or str(company.pk)
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="otwarte-firmy-{ident}.pdf"'
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def report_krs(request: HttpRequest, krs: str) -> HttpResponse:
    krs = normalize_krs(krs)
    if len(krs) != 10:
        raise Http404("Niepoprawny numer KRS.")
    return _pdf_response(get_object_or_404(Company, krs=krs), request)


@require_GET
def report_nip(request: HttpRequest, nip: str) -> HttpResponse:
    nip = normalize_nip(only_digits(nip))
    if len(nip) != 10:
        raise Http404("Niepoprawny numer NIP.")
    return _pdf_response(get_object_or_404(Company, nip=nip), request)
