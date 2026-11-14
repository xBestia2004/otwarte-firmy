from django.urls import path

from companies import api, pdf, views

urlpatterns = [
    path("", views.home, name="home"),
    path("szukaj", views.search_partial, name="search-partial"),
    path("pobierz", views.fetch_company, name="fetch-company"),
    path("krs/<str:krs>", views.company_by_krs, name="company-krs"),
    path("nip/<str:nip>", views.company_by_nip, name="company-nip"),
    path("regon/<str:regon>", views.company_by_regon, name="company-regon"),
    path("lei/<str:lei>", views.company_by_lei, name="company-lei"),
    path("krs/<str:krs>/raport.pdf", pdf.report_krs, name="report-krs"),
    path("nip/<str:nip>/raport.pdf", pdf.report_nip, name="report-nip"),
    path("api", views.api_docs, name="api-docs"),
    path("api/v1/", api.index, name="api-index"),
    path("api/v1/firma/krs/<str:krs>", api.firma_krs, name="api-krs"),
    path("api/v1/firma/nip/<str:nip>", api.firma_nip, name="api-nip"),
    path("api/v1/firma/regon/<str:regon>", api.firma_regon, name="api-regon"),
    path("api/v1/szukaj", api.szukaj, name="api-search"),
    path("podmiot/<int:pk>/odswiez", views.refresh_external, name="refresh-external"),
    path("prywatnosc", views.privacy, name="privacy"),
    path("sprzeciw", views.objection, name="objection"),
    path("o-projekcie", views.about, name="about"),
]
