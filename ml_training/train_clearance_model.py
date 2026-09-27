"""
Trains the clearance-time ETA predictor (Random Forest Regressor).

Features: port (categorical, encoded), origin country (categorical, encoded),
is_restricted, risk_score (re-derived the same way the app would have it at
scoring time), month (seasonality).

Output: ml_training/models/clearance_time_rf.joblib
  -> copy into customs/ml/artifacts/
"""
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, r2_score

DATA_PATH = Path(__file__).resolve().parent / "data" / "synthetic_shipments.csv"
MODEL_OUT_DIR = Path(__file__).resolve().parent / "models"
MODEL_OUT_DIR.mkdir(exist_ok=True)


def build_category_map(series: pd.Series) -> dict:
    """Simple frequency-independent label encoding with an '__unknown__'
    fallback so the inference wrapper never crashes on an unseen category
    (e.g. a new port added after training)."""
    categories = sorted(series.unique())
    mapping = {cat: i + 1 for i, cat in enumerate(categories)}
    mapping["__unknown__"] = 0
    return mapping


def main():
    df = pd.read_csv(DATA_PATH, dtype={"hs_code": str})
    df["value_deviation_ratio"] = df["unit_price"] / df["hs_avg_unit_price"]

    country_risk = df.groupby("origin_country")["is_fraud"].mean().to_dict()
    df["risk_score_approx"] = df["origin_country"].map(country_risk) * 0.5 + \
        (df["value_deviation_ratio"].sub(1).abs().clip(upper=1)) * 0.5

    port_map = build_category_map(df["port_of_entry"])
    origin_map = build_category_map(df["origin_country"])

    df["port_enc"] = df["port_of_entry"].map(port_map)
    df["origin_enc"] = df["origin_country"].map(origin_map)

    feature_cols = ["port_enc", "origin_enc", "is_restricted", "risk_score_approx", "month"]
    X = df[feature_cols].astype(float).values
    y = df["clearance_days"].values

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

    model = RandomForestRegressor(n_estimators=200, max_depth=8, random_state=42)
    model.fit(X_train, y_train)

    preds = model.predict(X_test)
    mae = mean_absolute_error(y_test, preds)
    r2 = r2_score(y_test, preds)
    print(f"Clearance-time model — MAE: {mae:.2f} days, R^2: {r2:.3f}")

    bundle = {
        "model": model,
        "category_maps": {"port_of_entry": port_map, "origin_country": origin_map},
        "feature_order": feature_cols,
        "version": "rf_v1",
    }
    out_path = MODEL_OUT_DIR / "clearance_time_rf.joblib"
    joblib.dump(bundle, out_path)
    print(f"Saved clearance-time model bundle to {out_path}")


if __name__ == "__main__":
    main()
