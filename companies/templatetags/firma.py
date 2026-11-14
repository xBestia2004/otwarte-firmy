from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def pl_money(value, currency="PLN"):
    if value is None or value == "":
        return "-"
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return str(value)
    formatted = f"{amount:,.2f}"
    if "." in formatted:
        whole, frac = formatted.rsplit(".", 1)
    else:
        whole, frac = formatted, "00"
    whole = whole.replace(",", " ")
    suffix = f" {currency}" if currency else ""
    return f"{whole},{frac}{suffix}"


@register.filter
def pl_ident(value, kind=""):
    if not value:
        return "-"
    text = str(value)
    if kind.lower() == "krs":
        return text.zfill(10)
    return text
