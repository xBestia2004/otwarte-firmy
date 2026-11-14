from django.contrib import admin

from companies.models import (
    Company,
    CompanyIdentifier,
    Objection,
    OfficialPersonName,
    Person,
    PkdCode,
    Role,
    Shareholding,
    SourceSnapshot,
    VatStatus,
)


class IdentifierInline(admin.TabularInline):
    model = CompanyIdentifier
    extra = 0


class RoleInline(admin.TabularInline):
    model = Role
    extra = 0
    autocomplete_fields = ("person",)
    raw_id_fields = ("source_snapshot",)


class PkdInline(admin.TabularInline):
    model = PkdCode
    extra = 0


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "krs", "nip", "lei", "legal_form", "seat_city", "is_example", "updated_at")
    search_fields = ("name", "krs", "nip", "regon", "lei")
    list_filter = ("legal_form", "registry", "is_example", "seat_voivodeship")
    inlines = [IdentifierInline, RoleInline, PkdInline]
    readonly_fields = ("created_at", "updated_at")


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ("display_name", "stable_hash")
    search_fields = ("display_name", "given_name", "family_name", "stable_hash")
    readonly_fields = ("stable_hash",)


@admin.register(SourceSnapshot)
class SourceSnapshotAdmin(admin.ModelAdmin):
    list_display = ("source", "company", "retrieved_at", "note")
    list_filter = ("source",)
    search_fields = ("company__name", "company__krs", "url")
    readonly_fields = ("retrieved_at", "raw")


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("person", "function", "body", "company", "suspended")
    list_filter = ("body", "suspended")
    search_fields = ("person__display_name", "company__name", "company__krs")


@admin.register(Shareholding)
class ShareholdingAdmin(admin.ModelAdmin):
    list_display = ("shareholder_name", "company", "share_count", "share_value")
    search_fields = ("shareholder_name", "company__name")


@admin.register(VatStatus)
class VatStatusAdmin(admin.ModelAdmin):
    list_display = ("company", "status", "checked_on")
    list_filter = ("status",)


@admin.register(PkdCode)
class PkdCodeAdmin(admin.ModelAdmin):
    list_display = ("code", "description", "is_primary", "company")
    list_filter = ("is_primary",)
    search_fields = ("code", "description", "company__name")


@admin.register(Objection)
class ObjectionAdmin(admin.ModelAdmin):
    list_display = ("full_name", "email", "company_krs", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("full_name", "email", "company_krs", "message")
    readonly_fields = ("created_at",)


@admin.register(OfficialPersonName)
class OfficialPersonNameAdmin(admin.ModelAdmin):
    """Pełne imiona i nazwiska przepisane z urzędowego odpisu KRS.

    Walidacja (model.clean) sprawdza zgodność z maską z otwartego API KRS.
    """

    list_display = ("given_name", "family_name", "function", "company", "odpis_date", "created_at")
    search_fields = ("given_name", "family_name", "company__name", "company__krs")
    list_filter = ("body",)
    autocomplete_fields = ("company",)
