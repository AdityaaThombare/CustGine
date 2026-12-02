"""Inference wrapper for the shipment risk / anomaly model
(training lives in customs/ml/training/risk.py).

What the numbers mean
---------------------
* `risk_score`  : 0-1 anomaly RANK. 0.9 means "more unusual than ~90% of the
  training population". It is NOT a probability and NOT evidence of fraud.
* `calibrated_probability`: isotonic mapping of the score to the fraud rate
  observed on the SYNTHETIC validation set. Meaningful only for synthetic data.
* `fraud_flag`  : risk_score >= configurable threshold. It prioritises human
  review/inspection; a flagged shipment is a case for review, not a finding.

Fallback: if the trained artifact is missing or incompatible, a transparent
rule-based score is used and the result is explicitly marked `is_fallback`.
"""
import logging
import time

import numpy as np

from customs.ml import features as F
from customs.ml.common import load_bundle

logger = logging.getLogger("customs.ml")

FALLBACK_VERSION = "rule_based_fallback_v1"


def prior_flagged_count(shipment) -> int:
    """Earlier shipments of the same trader/organization that were flagged
    high-risk or failed an inspection (same meaning as in training)."""
    from django.db.models import Q
    from customs.models import Shipment
    owner = shipment.importer_exporter
    qs = Shipment.objects.exclude(pk=shipment.pk)
    if shipment.created_at:
        qs = qs.filter(created_at__lt=shipment.created_at)
    qs = qs.filter(importer_exporter__organization_id=owner.organization_id) if owner.organization_id \
        else qs.filter(importer_exporter_id=owner.id)
    return qs.filter(Q(fraud_flag=True) | Q(inspections__result="FAIL")).distinct().count()


def compute_features(shipment, bundle=None) -> dict:
    if bundle is None:
        bundle, _ = load_bundle("risk")
    ref = bundle["ref_tables"] if bundle else {"by_hs": {}, "by_chapter": {}}
    decls = list(shipment.declarations.select_related("hs_code"))
    if not decls:
        raise ValueError("Shipment has no declarations to score.")
    lines = [(d.hs_code_id, d.declared_value_inr, d.quantity, d.hs_code.is_restricted) for d in decls]
    feats = F.risk_feature_row(lines, shipment.origin_country, prior_flagged_count(shipment), ref)
    if not all(np.isfinite(v) for v in feats.values()):
        raise ValueError("Non-finite feature value; refusing to score.")
    return feats


def score_shipment(shipment, threshold: float = None) -> dict:
    """Returns risk_score, fraud_flag, calibrated_probability, reasons,
    features, model_version, is_fallback, fallback_reason, latency_ms."""
    if threshold is None:
        from customs.services.config import get_setting
        threshold = get_setting("RISK_SCORE_INSPECTION_THRESHOLD")
    t0 = time.perf_counter()
    bundle, status = load_bundle("risk")
    features = compute_features(shipment, bundle)

    if bundle is None:
        score = F.rule_based_score(features)
        reasons = F.explain_risk(features, {})
        reasons.insert(0, {"feature": "model", "severity": "info",
                           "text": f"Trained risk model unavailable ({status['reason']}); a transparent rule-based score was used instead."})
        return {"risk_score": round(score, 4), "fraud_flag": score >= threshold, "calibrated_probability": None,
                "reasons": reasons, "features": features, "model_version": FALLBACK_VERSION,
                "is_fallback": True, "fallback_reason": status["reason"],
                "latency_ms": (time.perf_counter() - t0) * 1000}

    x = bundle["scaler"].transform(F.feature_vector(features, bundle["feature_names"]))
    raw = -bundle["model"].decision_function(x)[0]
    score = float(np.searchsorted(bundle["score_ref"], raw, side="right") / len(bundle["score_ref"]))
    calibrated = float(bundle["calibrator"].predict([score])[0]) if bundle.get("calibrator") is not None else None
    flagged = score >= threshold
    reasons = F.explain_risk(features, bundle.get("stats", {}))
    if flagged and not [r for r in reasons if r["severity"] in ("high", "medium")]:
        reasons.append({"feature": "combination", "severity": "info",
                        "text": "No single factor dominates; the combination of features is statistically unusual."})
    return {"risk_score": round(score, 4), "fraud_flag": flagged,
            "calibrated_probability": None if calibrated is None else round(calibrated, 4),
            "reasons": reasons, "features": features,
            "model_version": bundle["meta"]["version"], "is_fallback": False, "fallback_reason": "",
            "latency_ms": (time.perf_counter() - t0) * 1000}
