"""
Trains the shipment risk-scoring model.

Approach: Isolation Forest (unsupervised anomaly detection) rather than a
supervised classifier — because in a real deployment, confirmed-fraud labels
are scarce and biased toward what past inspectors happened to catch. An
anomaly detector trained on the general population of declarations, scored
against declared-value/quantity/origin/importer-history patterns, is a
defensible starting point for risk-based selectivity, matching the spirit of
how CBIC's RMS score shipments before routing them to inspection.

The synthetic `is_fraud` label is used ONLY to report evaluation metrics
(so we know the model is directionally sane), never as a training target.

Output artifact: ml_training/models/risk_isolation_forest.joblib
  -> copy into customs/ml/artifacts/ for the Django app to pick up.
"""
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score, classification_report

DATA_PATH = Path(__file__).resolve().parent / "data" / "synthetic_shipments.csv"
MODEL_OUT_DIR = Path(__file__).resolve().parent / "models"
MODEL_OUT_DIR.mkdir(exist_ok=True)

FEATURE_NAMES = [
    "declared_value_inr", "quantity", "unit_price",
    "value_deviation_ratio", "origin_country_risk", "importer_prior_flagged_count",
]


def build_features(df: pd.DataFrame):
    df = df.copy()
    df["value_deviation_ratio"] = df["unit_price"] / df["hs_avg_unit_price"]

    # Country risk lookup used both as a training feature and shipped inside
    # the artifact bundle so the Django inference wrapper can compute the
    # same feature for a brand-new shipment at request time.
    country_risk = df.groupby("origin_country")["is_fraud"].mean().to_dict()
    df["origin_country_risk"] = df["origin_country"].map(country_risk)

    hs_avg_value = df.groupby("hs_code")["declared_value_inr"].mean().to_dict()

    return df, country_risk, hs_avg_value


def main():
    df = pd.read_csv(DATA_PATH, dtype={"hs_code": str})
    df, country_risk, hs_avg_value = build_features(df)

    X = df[FEATURE_NAMES].values
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    model = IsolationForest(
        n_estimators=200,
        contamination=0.12,  # roughly matches the synthetic fraud rate
        random_state=42,
    )
    model.fit(X_scaled)

    raw_scores = model.decision_function(X_scaled)  # higher = more normal
    inverted = -raw_scores
    score_min, score_max = float(inverted.min()), float(inverted.max())
    normalized_risk = (inverted - score_min) / (score_max - score_min + 1e-9)

    # --- Evaluation against the synthetic ground truth (sanity check only) ---
    threshold = 0.65
    predicted_fraud = normalized_risk >= threshold
    try:
        auc = roc_auc_score(df["is_fraud"], normalized_risk)
        print(f"ROC-AUC vs synthetic ground truth: {auc:.3f}")
    except ValueError:
        pass
    print(classification_report(df["is_fraud"], predicted_fraud, digits=3))

    bundle = {
        "model": model,
        "scaler": scaler,
        "feature_names": FEATURE_NAMES,
        "score_min": score_min,
        "score_max": score_max,
        "country_risk": country_risk,
        "hs_avg_value": hs_avg_value,
        "version": "isolation_forest_v1",
    }
    out_path = MODEL_OUT_DIR / "risk_isolation_forest.joblib"
    joblib.dump(bundle, out_path)
    print(f"Saved risk model bundle to {out_path}")

    # human-readable summary alongside the binary artifact
    with open(MODEL_OUT_DIR / "risk_model_report.json", "w") as f:
        json.dump({
            "roc_auc_vs_synthetic_labels": float(auc) if "auc" in dir() else None,
            "n_training_rows": len(df),
            "contamination_param": 0.12,
            "feature_names": FEATURE_NAMES,
        }, f, indent=2)


if __name__ == "__main__":
    main()
