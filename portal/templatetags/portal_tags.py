from django import template

register = template.Library()

STATUS_CLASS = {
    "FILED": "info", "UNDER_ASSESSMENT": "info", "MORE_INFO_REQUIRED": "warn", "INSPECTION_PENDING": "warn",
    "DUTY_PENDING": "warn", "DUTY_PAID": "ok", "CLEARED": "ok", "REJECTED": "bad",
    "PENDING": "warn", "PASS": "ok", "FAIL": "bad", "ACCEPTED": "ok", "COMPLETED": "ok", "FAILED": "bad",
    "REJECTED_DOC": "bad",
}


@register.filter
def status_class(value):
    return STATUS_CLASS.get(str(value), "neutral")


@register.filter
def money(value):
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "-"


@register.filter
def pct(value):
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return "-"


@register.filter
def get_item(d, key):
    try:
        return d.get(key)
    except AttributeError:
        return None


@register.filter
def risk_band(score, threshold=0.85):
    try:
        score, threshold = float(score), float(threshold)
    except (TypeError, ValueError):
        return "none"
    return "high" if score >= threshold else ("elevated" if score >= threshold * 0.6 else "normal")


@register.simple_tag
def qs_with(params, **kw):
    q = params.copy()
    for k, v in kw.items():
        q[k] = v
    return q.urlencode()


@register.filter
def label(text):
    return str(text).replace("_", " ").capitalize()


@register.filter
def attr(obj, name):
    v = getattr(obj, name, "")
    return v() if callable(v) else v
