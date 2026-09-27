"""
Inference wrapper for the clearance-time ETA model
(see ml_training/train_clearance_model.py) — a RandomForestRegressor
predicting expected days-to-clearance for a shipment, shown to
importers/exporters for logistics planning.
"""
import logging
import os
from pathlib import Path

import joblib
import numpy as np

logger = logging.getLogger("customs.ml")

ARTIFACT_FILENAME = "clearance_time_rf.joblib"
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
        logger.info("Loaded clearance-time model from %s", path)
    else:
        _bundle_cache = None
        logger.warning("Clearance-time model artifact not found at %s — using heuristic fallback.", path)
    return _bundle_cache


def _encode_category(bundle, field, value):
    mapping = bundle["category_maps"][field]
    return mapping.get(value, mapping.get("__unknown__", 0))


def predict_clearance_days(shipment, risk_score: float) -> dict:
    bundle = _load_bundle()
    is_restricted = any(d.hs_code.is_restricted for d in shipment.declarations.all())
    month = shipment.created_at.month if shipment.created_at else 1

    if bundle is None:
        # heuristic fallback: base days + penalties for risk/restriction
        base = 3.0
        base += 4.0 * risk_score
        base += 2.0 if is_restricted else 0.0
        return {"predicted_days": round(base, 1), "model_version": "heuristic_fallback_v0"}

    port_enc = _encode_category(bundle, "port_of_entry", shipment.port_of_entry)
    origin_enc = _encode_category(bundle, "origin_country", shipment.origin_country)

    x = np.array([[port_enc, origin_enc, float(is_restricted), risk_score, month]])
    pred = bundle["model"].predict(x)[0]
    return {"predicted_days": round(float(max(pred, 0.5)), 1), "model_version": bundle.get("version", "rf_v1")}
