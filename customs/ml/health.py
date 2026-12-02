"""Artifact compatibility checks (used by `manage.py ml_check_artifacts`, the
health endpoint and the admin model page). Verifies each artifact loads, has
the expected schema/feature order and can produce a prediction."""
import pandas as pd

from customs.ml import common
from customs.ml import features as F


def check_all():
    results = []
    for kind in common.BUNDLE_FILES:
        bundle, status = common.load_bundle(kind)
        item = {"kind": kind, "label": common.MODEL_LABELS[kind], "ok": False, "version": None, "problems": []}
        if bundle is None:
            item["problems"].append(status["reason"])
            results.append(item)
            continue
        item["version"] = bundle["meta"]["version"]
        item["trained_at"] = bundle["meta"]["trained_at"]
        try:
            if kind == "hs":
                p = bundle["pipeline"].predict_proba(["laptop computer"])
                assert p.shape[1] == len(bundle["classes"])
            elif kind == "risk":
                if not set(bundle["feature_names"]) <= set(F.RISK_FEATURES):
                    item["problems"].append("feature list differs from code (retrain required)")
                row = F.risk_feature_row([("84713010", 100000, 10, False)], "China", 0, bundle["ref_tables"])
                bundle["model"].decision_function(bundle["scaler"].transform(F.feature_vector(row, bundle["feature_names"])))
            else:
                from customs.ml.training.clearance import FEATURES
                if bundle["feature_names"] != FEATURES:
                    item["problems"].append("feature list differs from code (retrain required)")
                bundle["pipeline"].predict(pd.DataFrame([{
                    "port_of_entry": "x", "origin_country": "y", "direction": "IMPORT",
                    "is_restricted": 0.0, "risk_score": 0.5, "month": 1}])[FEATURES])
        except Exception as exc:  # noqa: BLE001 - report any failure as a problem
            item["problems"].append(f"smoke prediction failed: {type(exc).__name__}: {exc}")
        item["ok"] = not item["problems"]
        results.append(item)
    return results
