from django.conf import settings


def site(request):
    return {
        "site_name": getattr(settings, "SITE_NAME", "Otwarte Firmy"),
        "site_tagline": getattr(settings, "SITE_TAGLINE", ""),
    }
