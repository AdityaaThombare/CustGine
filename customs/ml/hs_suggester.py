"""HS-code recommendation inference (training: customs/ml/training/hs.py).

Rules:
  * Every suggestion is joined to an actual HSCode row; the model can never
    invent a tariff code. Codes the model knows but the tariff table lacks are dropped.
  * Output is decision support. It is never presented as an official ruling.
  * If the trained model is unavailable, a keyword match against the tariff
    descriptions is returned and labelled as such (confidence = None).
"""
import logging
import re
import time

from django.db.models import Q

from customs.ml.common import load_bundle
from customs.models import HSCode

logger = logging.getLogger("customs.ml")

MAX_TEXT = 500
_WORD = re.compile(r"[a-z0-9]{3,}")


def _row(hs, confidence, low_conf=False):
    return {"hs_code": hs.hs_code, "description": hs.description, "confidence": confidence,
            "low_confidence": bool(low_conf), "duty_rate_percent": float(hs.duty_rate_percent),
            "igst_rate_percent": float(hs.igst_rate_percent), "is_restricted": hs.is_restricted}


def _keyword_fallback(text, top_k):
    tokens = set(_WORD.findall(text.lower()))
    if not tokens:
        return []
    scored = []
    for hs in HSCode.objects.all():
        words = set(_WORD.findall(hs.description.lower()))
        overlap = len(tokens & words)
        if overlap:
            scored.append((overlap / (len(words) ** 0.5), hs))
    scored.sort(key=lambda t: -t[0])
    return [_row(hs, None, True) for _, hs in scored[:top_k]]


def suggest_with_meta(product_description: str, top_k: int = 5, min_confidence: float = None) -> dict:
    """{"suggestions": [...], "source": "model"|"keyword_fallback"|"none",
        "model_version": str|None, "note": str, "latency_ms": float}"""
    text = (product_description or "").strip()[:MAX_TEXT]
    t0 = time.perf_counter()
    if not text:
        return {"suggestions": [], "source": "none", "model_version": None,
                "note": "Enter a product description to get suggestions.", "latency_ms": 0.0}
    if min_confidence is None:
        from customs.services.config import get_setting
        min_confidence = get_setting("HS_SUGGESTION_MIN_CONFIDENCE")

    bundle, status = load_bundle("hs")
    if bundle is not None:
        pipe = bundle["pipeline"]
        proba = pipe.predict_proba([text])[0]
        ranked = sorted(zip(pipe.classes_, proba), key=lambda t: -t[1])[:25]
        by_code = HSCode.objects.in_bulk([c for c, _ in ranked])
        suggestions = [_row(by_code[c], round(float(p), 4), p < min_confidence)
                       for c, p in ranked if c in by_code][:top_k]
        if suggestions:
            note = "Suggestions are decision support, not an official classification. Verify against the tariff."
            if suggestions[0]["low_confidence"]:
                note = "The model is not confident about this description. Check the tariff manually."
            return {"suggestions": suggestions, "source": "model", "model_version": bundle["meta"]["version"],
                    "note": note, "latency_ms": (time.perf_counter() - t0) * 1000}
        reason = "the model's candidates are not in the tariff table"
    else:
        reason = status["reason"]

    suggestions = _keyword_fallback(text, top_k)
    return {"suggestions": suggestions, "source": "keyword_fallback", "model_version": None,
            "note": f"ML suggestions unavailable ({reason}); showing keyword matches against tariff descriptions.",
            "latency_ms": (time.perf_counter() - t0) * 1000}


def suggest_hs_codes(product_description: str, top_k: int = 3) -> list:
    """Back-compat list form used by the REST API and the SPA."""
    return suggest_with_meta(product_description, top_k)["suggestions"]


def search_tariff(query: str, limit: int = 20):
    """Searchable tariff reference (code prefix or description words)."""
    q = (query or "").strip()
    if len(q) < 2:
        return HSCode.objects.none()
    qs = HSCode.objects.filter(Q(hs_code__startswith=q) | Q(description__icontains=q))
    return qs.order_by("hs_code")[:limit]
