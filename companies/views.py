from __future__ import annotations

from datetime import timedelta

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from companies.enrich import refresh_external as refresh_external_sources
from companies.export import annotated_roles

from companies.forms import FetchForm, ObjectionForm, SearchForm
from companies.models import Company, Role
from companies.services import (
    fetch_and_store,
    fetch_and_store_by_identifier,
    search_local_companies,
)
from packages.ingest.bir import BirAPIError, BirNotFound
from companies.search import SearchOutcome, hit_from_company, unified_search
from packages.ingest.ceidg import STATUS_LABELS as CEIDG_STATUS_LABELS
from packages.ingest.ceidg import TOKEN_REQUEST_URL, ceidg_enabled
from packages.ingest.gleif import GleifClient, GleifError, GleifNotFound
from packages.ingest.identifiers import (
    detect_query,
    is_valid_lei,
    normalize_krs,
    normalize_lei,
    normalize_nip,
    only_digits,
)
from packages.ingest.krs import KrsAPIError, KrsNotFound


def _query_kind(query: str) -> str:
    """auto-detekcja: nip_or_krs / regon / lei / eu_vat / name."""
    kind, _ = detect_query(query)
    return kind


def _search_queryset(query: str):
    return search_local_companies(query, limit=25)


def _live_lookup(query: str, local) -> tuple[list, str]:
    """Jeśli lokalna baza nic nie dała, a zapytanie to kompletny identyfikator: pytamy BIR/KRS/CEIDG.

    Wyszukiwanie po nazwie NIE idzie do GUS (BIR 1.1 tego nie obsługuje).
    """
    kind, value = detect_query(query)
    error = ""
    results = list(local)
    if results or kind not in {"regon", "nip_or_krs"}:
        return results, error
    digits = only_digits(value)
    try:
        if kind == "regon":
            company = fetch_and_store_by_identifier(regon=digits)
        else:
            try:
                company = fetch_and_store_by_identifier(nip=digits)
            except (BirNotFound, BirAPIError, KrsNotFound, KrsAPIError):
                company = fetch_and_store_by_identifier(krs=normalize_krs(digits))
    except BirNotFound:
        return results, ""
    except (BirAPIError, KrsAPIError, KrsNotFound, ValueError) as exc:
        return results, str(exc)
    else:
        return [company], error


def _run_search(query: str, *, external: bool) -> dict:
    """Wspólna logika strony głównej i fragmentu HTMX."""
    kind = _query_kind(query)
    live_error = ""
    if kind in {"regon", "nip_or_krs"}:
        local = _search_queryset(query)
        companies, live_error = _live_lookup(query, local) if external else (list(local), "")
        outcome = SearchOutcome(query=query, kind=kind, ceidg_enabled=ceidg_enabled())
        outcome.hits = [hit_from_company(c) for c in companies]
    else:
        outcome = unified_search(query, external=external)
    errors = list(outcome.errors)
    if live_error:
        errors.insert(0, live_error)
    return {
        "results": outcome.hits,
        "query": query,
        "query_kind": kind,
        "live_error": "; ".join(errors),
        "outcome": outcome,
        "ceidg_enabled": outcome.ceidg_enabled,
        "ceidg_token_url": TOKEN_REQUEST_URL,
    }


@require_GET
def home(request: HttpRequest) -> HttpResponse:
    form = SearchForm(request.GET or None)
    context: dict = {"results": None, "query": "", "query_kind": "name", "live_error": ""}
    if request.GET.get("q") is not None:
        if form.is_valid():
            context.update(_run_search(form.cleaned_data["q"], external=True))
        else:
            context["results"] = []
    context.update(
        {
            "form": form,
            "fetch_form": FetchForm(),
            "recent": Company.objects.order_by("-updated_at")[:8],
            "ceidg_enabled": ceidg_enabled(),
            "ceidg_token_url": TOKEN_REQUEST_URL,
        }
    )
    return render(request, "companies/home.html", context)


@require_GET
def search_partial(request: HttpRequest) -> HttpResponse:
    """Fragment HTMX. Pisanie (keyup w polu #q) szuka tylko lokalnie i po numerach;
    zewnętrzne rejestry po nazwie (CEIDG, GLEIF, limity zapytań!) pytamy dopiero
    po zatwierdzeniu formularza albo kliknięciu „Szukaj w rejestrach”."""
    query = request.GET.get("q", "")
    form = SearchForm(request.GET or None)
    context: dict = {"results": [], "query": query, "query_kind": _query_kind(query), "live_error": ""}
    if query.strip() and form.is_valid():
        typing = request.headers.get("HX-Trigger") == "q" and request.GET.get("rejestry") != "1"
        cleaned = form.cleaned_data["q"]
        kind = _query_kind(cleaned)
        external = not typing or kind in {"regon", "nip_or_krs"}
        context.update(_run_search(cleaned, external=external))
    context["compact"] = True
    context.setdefault("ceidg_enabled", ceidg_enabled())
    context.setdefault("ceidg_token_url", TOKEN_REQUEST_URL)
    return render(request, "companies/partials/search_results.html", context)


def _profile_context(company: Company) -> dict:
    roles_by_body: dict[str, list[Role]] = {}
    any_masked = False
    for role in annotated_roles(company):
        any_masked = any_masked or role.is_masked
        roles_by_body.setdefault(role.body, []).append(role)
    vat = company.vat_statuses.select_related("source_snapshot").first()
    pkd = company.pkd_codes.select_related("source_snapshot").all()
    shareholdings = company.shareholdings.select_related("person", "source_snapshot", "shareholder_company")
    snapshots = company.snapshots.all()[:12]
    return {
        "company": company,
        "roles_by_body": roles_by_body,
        "vat": vat,
        "pkd_primary": [p for p in pkd if p.is_primary],
        "pkd_other": [p for p in pkd if not p.is_primary],
        "shareholdings": shareholdings,
        "snapshots": snapshots,
        "krs_snapshot": company.krs_snapshot,
        "vat_snapshot": company.vat_snapshot or (vat.source_snapshot if vat else None),
        "bir_snapshot": company.bir_snapshot,
        "registry_snapshot": company.krs_snapshot or company.bir_snapshot,
        "is_sole_trader": company.is_natural_person,
        "any_masked": any_masked,
        "ceidg_snapshot": company.ceidg_snapshot,
        "gleif_snapshot": company.gleif_snapshot,
        "vies_snapshot": company.vies_snapshot,
        "ceidg_enabled": ceidg_enabled(),
        "ceidg_token_url": TOKEN_REQUEST_URL,
        "ceidg_status_label": CEIDG_STATUS_LABELS.get(company.ceidg_status, company.ceidg_status.lower()),
        "krs_search_url": "https://wyszukiwarka-krs.ms.gov.pl/",
    }


def _company_by_krs(krs: str) -> Company:
    krs = normalize_krs(krs)
    if len(krs) != 10:
        raise Http404("Niepoprawny numer KRS.")
    return get_object_or_404(Company, krs=krs)


def _company_by_nip(nip: str) -> Company:
    nip = normalize_nip(only_digits(nip))
    if len(nip) != 10:
        raise Http404("Niepoprawny numer NIP.")
    return get_object_or_404(Company, nip=nip)


@require_GET
def company_by_krs(request: HttpRequest, krs: str) -> HttpResponse:
    try:
        company = _company_by_krs(krs)
    except Http404:
        krs_norm = normalize_krs(krs)
        if request.GET.get("pobierz") == "1" and len(krs_norm) == 10:
            # Link z wyszukiwarki (np. wynik GLEIF z numerem KRS): pobierz odpis na żywo.
            try:
                company = fetch_and_store(krs_norm)
            except (KrsNotFound, KrsAPIError):
                pass
            else:
                return redirect(company.get_absolute_url())
        return render(
            request,
            "companies/not_found.html",
            {"kind": "KRS", "value": normalize_krs(krs), "fetch_form": FetchForm(initial={"krs": normalize_krs(krs)})},
            status=404,
        )
    return render(request, "companies/profile.html", _profile_context(company))


@require_GET
def company_by_nip(request: HttpRequest, nip: str) -> HttpResponse:
    nip_norm = normalize_nip(only_digits(nip))
    try:
        company = _company_by_nip(nip)
    except Http404:
        if len(nip_norm) != 10:
            raise
        try:
            company = fetch_and_store_by_identifier(nip=nip_norm)
        except BirNotFound:
            return render(
                request,
                "companies/not_found.html",
                {"kind": "NIP", "value": nip_norm, "tried_live": True},
                status=404,
            )
        except (BirAPIError, KrsAPIError) as exc:
            return render(
                request,
                "companies/not_found.html",
                {"kind": "NIP", "value": nip_norm, "live_error": str(exc), "tried_live": True},
                status=404,
            )
    if company.krs:
        return redirect("company-krs", krs=company.krs)
    return render(request, "companies/profile.html", _profile_context(company))


@require_GET
def company_by_regon(request: HttpRequest, regon: str) -> HttpResponse:
    digits = only_digits(regon)
    if len(digits) not in (9, 14):
        raise Http404("Niepoprawny numer REGON.")
    company = Company.objects.filter(regon__startswith=digits[:9]).first()
    if company is None:
        try:
            company = fetch_and_store_by_identifier(regon=digits)
        except BirNotFound:
            return render(
                request,
                "companies/not_found.html",
                {"kind": "REGON", "value": digits, "tried_live": True},
                status=404,
            )
        except (BirAPIError, KrsAPIError, ValueError) as exc:
            return render(
                request,
                "companies/not_found.html",
                {"kind": "REGON", "value": digits, "live_error": str(exc), "tried_live": True},
                status=404,
            )
    return redirect(company.get_absolute_url()) if (company.krs or company.nip) else render(
        request, "companies/profile.html", _profile_context(company)
    )


@require_GET
def company_by_lei(request: HttpRequest, lei: str) -> HttpResponse:
    """LEI → profil lokalny, odpis KRS (gdy GLEIF zna numer KRS) albo karta z danymi GLEIF."""
    lei = normalize_lei(lei)
    if not is_valid_lei(lei):
        raise Http404("Niepoprawny numer LEI.")
    company = Company.objects.filter(lei=lei).first()
    if company is not None:
        return redirect(company.get_absolute_url())
    try:
        record = GleifClient().get(lei)
    except GleifNotFound:
        return render(request, "companies/not_found.html", {"kind": "LEI", "value": lei, "tried_live": True}, status=404)
    except GleifError as exc:
        return render(
            request,
            "companies/not_found.html",
            {"kind": "LEI", "value": lei, "live_error": str(exc), "tried_live": True},
            status=404,
        )
    if record.krs:
        return redirect(f"{reverse('company-krs', args=[record.krs])}?pobierz=1")
    return render(request, "companies/lei.html", {"record": record, "retrieved_at": timezone.now()})


@require_POST
def refresh_external(request: HttpRequest, pk: int) -> HttpResponse:
    """Odśwież VIES / GLEIF / CEIDG dla profilu (przycisk na profilu)."""
    company = get_object_or_404(Company, pk=pk)
    if company.vies_checked_at and timezone.now() - company.vies_checked_at < timedelta(minutes=10):
        messages.info(request, "Dane z rejestrów UE odświeżano przed chwilą, spróbuj za kilka minut.")
        return redirect(company.get_absolute_url())
    result = refresh_external_sources(company)
    done = [name for name, ok in (("VIES", result["vies"]), ("GLEIF", result["gleif"]), ("CEIDG", result["ceidg"])) if ok]
    if done:
        messages.success(request, "Odświeżono: " + ", ".join(done) + ".")
    else:
        messages.info(request, "Rejestry nie zwróciły nowych danych (albo były niedostępne).")
    return redirect(company.get_absolute_url())


@require_http_methods(["GET", "POST"])
def fetch_company(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        form = FetchForm(request.POST)
        if form.is_valid():
            krs = form.cleaned_data["krs"]
            try:
                company = fetch_and_store(krs)
            except KrsNotFound:
                form.add_error("krs", "Nie znaleziono podmiotu o tym numerze KRS w rejestrze P ani S.")
            except KrsAPIError as exc:
                form.add_error("krs", f"API KRS jest teraz niedostępne: {exc}")
            else:
                messages.success(request, f"Pobrano odpis: {company.name}.")
                return redirect(company.get_absolute_url())
    else:
        form = FetchForm(initial={"krs": request.GET.get("krs", "")})
    return render(request, "companies/fetch.html", {"form": form})


@require_GET
def privacy(request: HttpRequest) -> HttpResponse:
    return render(request, "companies/privacy.html")


@require_http_methods(["GET", "POST"])
def objection(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        form = ObjectionForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(
                request,
                "Sprzeciw został zapisany. Odpowiemy na podany adres e-mail.",
            )
            return redirect("objection")
    else:
        form = ObjectionForm()
    return render(request, "companies/objection.html", {"form": form})


@require_GET
def api_docs(request: HttpRequest) -> HttpResponse:
    from django.conf import settings as dj_settings

    return render(
        request,
        "companies/api_docs.html",
        {
            "rate_limit": dj_settings.API_RATE_LIMIT,
            "rate_window": dj_settings.API_RATE_WINDOW,
            "base": request.build_absolute_uri("/api/v1/"),
        },
    )


@require_GET
def about(request: HttpRequest) -> HttpResponse:
    return render(request, "companies/about.html")
