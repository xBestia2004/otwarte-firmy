from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Otwarte Firmy - administracja"
admin.site.site_title = "Otwarte Firmy"
admin.site.index_title = "Jakość danych i sprzeciwy RODO"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("companies.urls")),
]
