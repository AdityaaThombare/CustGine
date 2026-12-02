"""Validated, auditable runtime settings.

Values are stored in SystemSetting (row-audited by a DB trigger) and fall back
to the Django settings value. Every key has a type and range so an admin cannot
save a nonsensical threshold.
"""
from django.conf import settings
from django.core.exceptions import ValidationError

from customs.models import SystemSetting

DEFINITIONS = {
    "RISK_SCORE_INSPECTION_THRESHOLD": {
        "type": float, "min": 0.05, "max": 0.99,
        "label": "Risk-score threshold for the high-risk flag",
        "help": "Shipments scoring at or above this are flagged high-risk and must pass an inspection "
                "(or have the flag cleared by an analyst) before clearance. Lower = more inspections.",
    },
    "ASSESSMENT_SLA_DAYS": {
        "type": int, "min": 1, "max": 30,
        "label": "Assessment SLA (days)",
        "help": "Shipments under assessment longer than this are shown as overdue.",
    },
    "HS_SUGGESTION_MIN_CONFIDENCE": {
        "type": float, "min": 0.0, "max": 0.95,
        "label": "Minimum HS-suggestion confidence",
        "help": "Suggestions below this are shown as low confidence and the user is asked to verify.",
    },
}


def get_setting(key):
    if key not in DEFINITIONS:
        raise KeyError(key)
    row = SystemSetting.objects.filter(key=key).only("value").first()
    if row is not None:
        return DEFINITIONS[key]["type"](row.value)
    return DEFINITIONS[key]["type"](getattr(settings, key))


def all_settings():
    stored = {s.key: s for s in SystemSetting.objects.select_related("updated_by")}
    out = []
    for key, d in DEFINITIONS.items():
        row = stored.get(key)
        out.append({
            "key": key, **{k: d[k] for k in ("label", "help", "min", "max")},
            "value": d["type"](row.value) if row else d["type"](getattr(settings, key)),
            "is_default": row is None,
            "updated_by": row.updated_by if row else None,
            "updated_at": row.updated_at if row else None,
        })
    return out


def set_setting(key, raw, user):
    d = DEFINITIONS.get(key)
    if d is None:
        raise ValidationError(f"Unknown setting {key}.")
    try:
        value = d["type"](raw)
    except (TypeError, ValueError):
        raise ValidationError(f"{d['label']}: enter a valid {d['type'].__name__}.")
    if not (d["min"] <= value <= d["max"]):
        raise ValidationError(f"{d['label']} must be between {d['min']} and {d['max']}.")
    from customs.db import set_db_actor
    set_db_actor(user.username)
    SystemSetting.objects.update_or_create(key=key, defaults={"value": value, "updated_by": user})
    return value
