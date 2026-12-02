"""Feature construction shared by TRAINING and INFERENCE.

The single function `risk_feature_row` is used by the training pipeline (row
by row over the dataset) and by customs.ml.risk_model (for a live shipment), so
the two can never drift apart. A parity test enforces this.

Leakage rules baked in here:
  * The reference unit price per HS code comes from `fit_reference_tables`,
    which is called on the TRAIN split only (never on validation/test rows and
    never from fraud labels).
  * The origin-country signal is a fixed, documented PRIOR table
    (reference/country_risk.json) - not an average of fraud labels.
"""
import json
import math
from pathlib import Path

import numpy as np

# All features COMPUTED for a shipment (shown to analysts, used for drift stats
# and explanations). The model itself is fitted on the validated subset stored
# in the artifact (bundle["feature_names"]) - see training/risk.py.
RISK_FEATURES = [
    "log_value_ratio",              # ln(declared / expected value at reference unit price)
    "log_declared_value",
    "log_quantity",
    "origin_country_risk",          # prior from reference table (label-independent)
    "importer_prior_flagged_count", # earlier flagged shipments of the same trader
    "is_restricted",
]
# Values shown to humans / stored with the prediction (superset of model inputs).
EXTRA_FEATURES = ["value_deviation_ratio", "ref_missing", "origin_known"]

_REF_DIR = Path(__file__).resolve().parent / "reference"
_prior_cache = None


def load_country_prior():
    global _prior_cache
    if _prior_cache is None:
        data = json.loads((_REF_DIR / "country_risk.json").read_text(encoding="utf-8"))
        tiers = data["tiers"]
        _prior_cache = {
            "version": data["version"],
            "default": float(data["default"]),
            "values": {c.lower(): float(tiers[t]) for c, t in data["countries"].items()},
        }
    return _prior_cache


def origin_prior(country: str):
    prior = load_country_prior()
    key = (country or "").strip().lower()
    if key in prior["values"]:
        return prior["values"][key], True
    return prior["default"], False


def fit_reference_tables(train_df):
    """Median unit price per HS code (and per chapter as fallback), from the
    TRAIN split only."""
    by_hs = train_df.groupby("hs_code")["unit_price"].median().to_dict()
    chapter = train_df["hs_code"].str[:2]
    by_chapter = train_df.assign(_ch=chapter).groupby("_ch")["unit_price"].median().to_dict()
    return {"by_hs": {k: float(v) for k, v in by_hs.items()},
            "by_chapter": {k: float(v) for k, v in by_chapter.items()}}


def reference_unit_price(ref_tables, hs_code):
    code = str(hs_code)
    if code in ref_tables["by_hs"]:
        return ref_tables["by_hs"][code], "hs"
    if code[:2] in ref_tables["by_chapter"]:
        return ref_tables["by_chapter"][code[:2]], "chapter"
    return None, "none"


def risk_feature_row(lines, origin_country, importer_prior_flagged_count, ref_tables):
    """lines: iterable of (hs_code, declared_value_inr, quantity, is_restricted).
    Returns a dict containing RISK_FEATURES plus EXTRA_FEATURES."""
    total_value = 0.0
    total_qty = 0.0
    expected = 0.0
    covered_value = 0.0
    restricted = 0.0
    ref_missing = 0.0
    for hs_code, value, qty, is_restricted in lines:
        value, qty = float(value), float(qty)
        total_value += value
        total_qty += qty
        restricted = max(restricted, 1.0 if is_restricted else 0.0)
        ref, _ = reference_unit_price(ref_tables, hs_code)
        if ref is None:
            ref_missing = 1.0
        else:
            expected += ref * qty
            covered_value += value
    ratio = (covered_value / expected) if expected > 0 else 1.0
    ratio = float(min(max(ratio, 0.05), 20.0))
    prior, known = origin_prior(origin_country)
    return {
        "log_value_ratio": math.log(ratio),
        "log_declared_value": math.log1p(max(total_value, 0.0)),
        "log_quantity": math.log1p(max(total_qty, 0.0)),
        "origin_country_risk": prior,
        "importer_prior_flagged_count": float(min(max(importer_prior_flagged_count, 0), 10)),
        "is_restricted": restricted,
        "value_deviation_ratio": ratio,
        "ref_missing": ref_missing,
        "origin_known": 1.0 if known else 0.0,
    }


def feature_vector(features: dict, names=None) -> np.ndarray:
    return np.array([[float(features[f]) for f in (names or RISK_FEATURES)]])


def feature_stats(frame):
    """Training-set distribution summary, used for explanations and drift checks."""
    out = {}
    for f in RISK_FEATURES + ["value_deviation_ratio"]:
        col = frame[f].astype(float)
        out[f] = {"mean": float(col.mean()), "std": float(col.std(ddof=0) or 1.0),
                  "p01": float(col.quantile(0.01)), "p05": float(col.quantile(0.05)),
                  "p95": float(col.quantile(0.95)), "p99": float(col.quantile(0.99))}
    return out


def explain_risk(features: dict, stats: dict, hs_code_label: str = ""):
    """Rule/feature based reasons for a flagged shipment. These describe
    statistical unusualness only - they are not findings of wrongdoing."""
    reasons = []
    ratio = features["value_deviation_ratio"]
    if features.get("ref_missing"):
        reasons.append({"feature": "reference", "severity": "info",
                        "text": "No reference unit price exists for part of this declaration, so the value check was skipped for it."})
    if ratio <= 0.7:
        reasons.append({"feature": "value_deviation_ratio", "severity": "high" if ratio <= 0.5 else "medium",
                        "text": f"Declared value is {abs(1 - ratio) * 100:.0f}% below the reference unit price for this HS code (ratio {ratio:.2f})."})
    elif ratio >= 1.4:
        reasons.append({"feature": "value_deviation_ratio", "severity": "high" if ratio >= 1.8 else "medium",
                        "text": f"Declared value is {abs(ratio - 1) * 100:.0f}% above the reference unit price for this HS code (ratio {ratio:.2f})."})
    prior = features["origin_country_risk"]
    if features.get("origin_known") and prior >= 0.35:
        reasons.append({"feature": "origin_country_risk", "severity": "medium",
                        "text": "Trade-partner country carries an elevated prior risk rating (indicative placeholder table, not evidence)."})
    elif not features.get("origin_known"):
        reasons.append({"feature": "origin_country_risk", "severity": "info",
                        "text": "Trade-partner country is not in the prior-risk table; a neutral default was used."})
    n = features["importer_prior_flagged_count"]
    if n >= 2:
        reasons.append({"feature": "importer_prior_flagged_count", "severity": "medium",
                        "text": f"The trader has {int(n)} earlier shipments that were flagged high-risk or failed inspection."})
    s = stats.get("log_declared_value")
    if s and features["log_declared_value"] > s["p99"]:
        reasons.append({"feature": "log_declared_value", "severity": "medium",
                        "text": "Total declared value is in the top 1% of the training population."})
    q = stats.get("log_quantity")
    if q and (features["log_quantity"] > q["p99"] or features["log_quantity"] < q["p01"]):
        reasons.append({"feature": "log_quantity", "severity": "low",
                        "text": "Quantity is unusual compared with the training population."})
    return reasons


def rule_based_score(features: dict) -> float:
    """Transparent 0-1 score used (a) as the documented fallback when no
    trained artifact is usable and (b) as a comparison baseline in the risk
    evaluation report. Mirrors the reasons shown to analysts."""
    ratio = features["value_deviation_ratio"]
    score = 0.0
    if ratio <= 0.5 or ratio >= 1.8:
        score += 0.45
    elif ratio <= 0.7 or ratio >= 1.4:
        score += 0.25
    score += 0.25 * min(features["origin_country_risk"] / 0.40, 1.0)
    score += min(0.30, 0.10 * features["importer_prior_flagged_count"])
    return float(min(max(score, 0.0), 1.0))
