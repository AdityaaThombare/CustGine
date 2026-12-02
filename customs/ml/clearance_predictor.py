"""Inference wrapper for the clearance-time estimate
(training lives in customs/ml/training/clearance.py).

The output is an ESTIMATE with an empirical band (split-conformal, calibrated
on a held-out validation set), never a guaranteed delivery date.
"""
import logging
import time

import pandas as pd
from django.utils import timezone

from customs.ml.common import load_bundle
from customs.ml.training.clearance import FEATURES, MIN_DAYS

logger = logging.getLogger("customs.ml")

FALLBACK_VERSION = "heuristic_fallback_v1"


def predict_clearance_days(shipment, risk_score: float, risk_threshold: float = 0.85) -> dict:
    t0 = time.perf_counter()
    bundle, status = load_bundle("clearance")
    is_restricted = any(d.hs_code.is_restricted for d in shipment.declarations.select_related("hs_code"))
    month = (shipment.created_at or timezone.now()).month
    factors = []
    if is_restricted:
        factors.append("Restricted goods need extra agency clearance, which adds time.")
    if risk_score >= risk_threshold:
        factors.append("A high risk score usually means an inspection, which adds time.")
    factors.append(f"Port: {shipment.port_of_entry}; direction: {shipment.get_direction_display().lower()}.")

    if bundle is None:
        days = 3.0 + 4.0 * risk_score + (2.0 if is_restricted else 0.0)
        return {"predicted_days": round(days, 1), "low": round(days * 0.7, 1), "high": round(days * 1.5, 1),
                "model_version": FALLBACK_VERSION, "is_fallback": True, "fallback_reason": status["reason"],
                "factors": factors, "latency_ms": (time.perf_counter() - t0) * 1000,
                "note": "Rough heuristic - the trained estimator is unavailable."}

    row = pd.DataFrame([{
        "port_of_entry": shipment.port_of_entry, "origin_country": shipment.origin_country,
        "direction": shipment.direction, "is_restricted": float(is_restricted),
        "risk_score": float(risk_score), "month": month,
    }])[FEATURES]
    pred = max(float(bundle["pipeline"].predict(row)[0]), MIN_DAYS)
    q = bundle["interval"]["q80"]
    note = "Estimate only - not a guaranteed date. The range is where about 80% of comparable past cases fell."
    unseen = shipment.port_of_entry not in bundle["known_ports"] or shipment.origin_country not in bundle["known_origins"]
    if unseen:
        q *= 1.5
        factors.append("This port or country was not seen when the model was trained, so the range is widened.")
    return {"predicted_days": round(pred, 1), "low": round(max(pred - q, MIN_DAYS), 1), "high": round(pred + q, 1),
            "model_version": bundle["meta"]["version"], "is_fallback": False, "fallback_reason": "",
            "factors": factors, "latency_ms": (time.perf_counter() - t0) * 1000, "note": note}
