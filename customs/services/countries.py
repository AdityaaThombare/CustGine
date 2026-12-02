"""Allowed trade-partner countries (settings.ALLOWED_TRADE_COUNTRIES, default Japan, USA, South Korea)."""
from django.conf import settings


def allowed_countries():
    return list(settings.ALLOWED_TRADE_COUNTRIES)


def canonical_country(value):
    """Return the configured spelling for `value` (case/space-insensitive) or None if not allowed."""
    v = (value or "").strip().lower()
    for c in allowed_countries():
        if c.lower() == v:
            return c
    return None
