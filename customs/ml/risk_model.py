"""
Inference-time wrapper around the offline-trained Isolation Forest risk
model (see ml_training/train_risk_model.py).

Design:
- The trained artifact is a single joblib bundle containing the fitted
  IsolationForest, a StandardScaler, the feature name order, min/max bounds
  used to normalize the raw anomaly score into a 0-1 "risk_score", and two
  lookup tables (historical average declared value per HS code, and a
  country risk table) computed at training time from the synthetic dataset.
- If the artifact hasn't been trained/copied into place yet (e.g. fresh dev
  checkout before running ml_training/), this module falls back to a
  transparent rule-based score so the rest of the system (workflow routing,
  API) keeps functioning rather than hard-failing. This fallback is logged
  clearly so it's never mistaken for the trained model in a demo.
"""
import logging
import os
from pathlib import Path

import joblib
import numpy as np

logger = logging.getLogger("customs.ml")

ARTIFACT_FILENAME = "risk_isolation_forest.joblib"

_bundle_cache = None


def _artifact_path():
    env_dir = os.environ.get("ML_ARTIFACTS_DIR")
    if env_dir and Path(env_dir).exists():
        return Path(env_dir) / ARTIFACT_FILENAME
    return Path(__file__).resolve().parent / "artifacts" / ARTIFACT_FILENAME


def _load_bundle():
    global _bundle_cache
    if _bundle_cache is not None:
        return _bundle_cache
    path = _artifact_path()
    if path.exists():
        _bundle_cache = joblib.load(path)
        logger.info("Loaded trained risk model from %s", path)
    else:
        _bundle_cache = None
        logger.warning(
            "Risk model artifact not found at %s — using rule-based fallback. "
            "Run ml_training/train_risk_model.py and copy the .joblib file "
            "into customs/ml/artifacts/ to enable the trained model.", path
        )
    return _bundle_cache


def compute_features(shipment) -> dict:
    """Builds the feature dict for one Shipment instance (Django model) from
    its declarations + importer history. Import is local to avoid a
    hard Django dependency when this module is used standalone (e.g. from
    the training scripts for sanity checks)."""
    declarations = list(shipment.declarations.all())
    total_value = float(sum(d.declared_value_inr for d in declarations)) if declarations else 0.0
    total_qty = float(sum(d.quantity for d in declarations)) if declarations else 1.0
    unit_price = total_value / total_qty if total_qty else 0.0

    primary_hs = declarations[0].hs_code_id if declarations else None

    bundle = _load_bundle()
    hs_avg_value = (bundle or {}).get("hs_avg_value", {})
    country_risk = (bundle or {}).get("country_risk", {})

    hs_avg = hs_avg_value.get(primary_hs, total_value or 1.0)
    value_deviation_ratio = (total_value / hs_avg) if hs_avg else 1.0

    origin_risk = country_risk.get(shipment.origin_country, 0.3)

    importer_prior_flagged_count = float(
        shipment.importer_exporter.shipments.filter(fraud_flag=True)
        .exclude(id=shipment.id).count()
    )

    return {
        "declared_value_inr": total_value,
        "quantity": total_qty,
        "unit_price": unit_price,
        "value_deviation_ratio": value_deviation_ratio,
        "origin_country_risk": origin_risk,
        "importer_prior_flagged_count": importer_prior_flagged_count,
    }


def _rule_based_fallback(features: dict) -> float:
    """Transparent, explainable fallback used only when no trained model is
    present. Roughly: big deviation from HS-code historical value, risky
    origin country, and importer history of fraud flags all push the score up."""
    score = 0.0
    dev = features["value_deviation_ratio"]
    if dev < 0.5 or dev > 2.0:
        score += 0.4
    score += 0.3 * features["origin_country_risk"]
    score += min(0.3, 0.1 * features["importer_prior_flagged_count"])
    return float(np.clip(score, 0.0, 1.0))


def score_shipment(shipment, threshold: float = 0.65) -> dict:
    """Returns {"risk_score": float, "fraud_flag": bool, "features": dict,
    "model_version": str} for a given Shipment instance."""
    features = compute_features(shipment)
    bundle = _load_bundle()

    if bundle is None:
        risk_score = _rule_based_fallback(features)
        version = "rule_based_fallback_v0"
    else:
        feature_order = bundle["feature_names"]
        x = np.array([[features[f] for f in feature_order]])
        x_scaled = bundle["scaler"].transform(x)
        raw_score = bundle["model"].decision_function(x_scaled)[0]  # higher = more normal
        # invert + min-max normalize using training-time bounds so 0=normal,1=anomalous
        score_min, score_max = bundle["score_min"], bundle["score_max"]
        inverted = -raw_score
        risk_score = float(np.clip((inverted - score_min) / (score_max - score_min + 1e-9), 0.0, 1.0))
        version = bundle.get("version", "isolation_forest_v1")

    return {
        "risk_score": round(risk_score, 4),
        "fraud_flag": risk_score >= threshold,
        "features": features,
        "model_version": version,
    }
