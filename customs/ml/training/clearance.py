"""Clearance-time estimate: train, quantify uncertainty and evaluate.

Model : OneHot(port, origin, direction) + numeric(is_restricted, risk_score, month)
        -> RandomForestRegressor   (Random Forest retained as the baseline model)
Inputs are exactly what is known at inference time. `risk_score` comes from the
risk model (an out-of-sample score for validation/test rows).
Unseen ports / countries: the one-hot encoder ignores unknown categories.
Uncertainty: split-conformal absolute-residual bands calibrated on VALIDATION,
with empirical coverage reported on TEST.
"""
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

SEED = 42
CATEGORICAL = ["port_of_entry", "origin_country", "direction"]
NUMERIC = ["is_restricted", "risk_score", "month"]
FEATURES = CATEGORICAL + NUMERIC
MIN_DAYS = 0.5


def frame_for(df, risk_scores):
    out = df[["port_of_entry", "origin_country", "direction", "month"]].copy()
    out["is_restricted"] = df["is_restricted"].astype(float).values
    out["risk_score"] = np.asarray(risk_scores, dtype=float)
    return out[FEATURES]


def make_pipeline():
    pre = ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL),
        ("num", "passthrough", NUMERIC),
    ])
    rf = RandomForestRegressor(n_estimators=300, max_depth=10, min_samples_leaf=5, random_state=SEED, n_jobs=1)
    return Pipeline([("pre", pre), ("rf", rf)])


def _reg_metrics(y, pred):
    return {"mae": float(mean_absolute_error(y, pred)),
            "rmse": float(np.sqrt(mean_squared_error(y, pred))),
            "r2": float(r2_score(y, pred))}


def risk_band(score, threshold):
    return np.where(score >= threshold, "flagged", np.where(score >= 0.5, "elevated", "normal"))


def train_and_evaluate(df, split, risk_scores, risk_threshold, sample_weight_col=None):
    """risk_scores: Series/array aligned to df.index from the risk model."""
    risk_scores = pd.Series(np.asarray(risk_scores, dtype=float), index=df.index)
    masks = {s: (split == s).values for s in ("train", "val", "test")}
    X = {s: frame_for(df[m], risk_scores[m]) for s, m in masks.items()}
    y = {s: df.loc[m, "clearance_days"].values for s, m in masks.items()}
    fit_kw = {}
    if sample_weight_col and sample_weight_col in df.columns:
        fit_kw["rf__sample_weight"] = df.loc[masks["train"], sample_weight_col].astype(float).values

    pipe = make_pipeline().fit(X["train"], y["train"], **fit_kw)
    pred_val = pipe.predict(X["val"])
    pred_test = np.maximum(pipe.predict(X["test"]), MIN_DAYS)

    resid_val = np.abs(y["val"] - pred_val)
    n = len(resid_val)
    interval = {}
    for level in (0.8, 0.9):
        k = min(n - 1, int(np.ceil((n + 1) * level)) - 1)
        interval[f"q{int(level * 100)}"] = float(np.sort(resid_val)[k])

    coverage = {}
    for name, q in interval.items():
        inside = np.abs(y["test"] - pred_test) <= q
        coverage[name] = {"half_width_days": q, "nominal": int(name[1:]) / 100.0, "empirical_test_coverage": float(inside.mean())}

    baselines = {}
    for name, strat in (("mean", "mean"), ("median", "median")):
        d = DummyRegressor(strategy=strat).fit(X["train"], y["train"])
        baselines[f"dummy_{name}"] = _reg_metrics(y["test"], d.predict(X["test"]))

    test_df = df[masks["test"]].copy()
    test_df["abs_err"] = np.abs(y["test"] - pred_test)
    test_df["band"] = risk_band(risk_scores[masks["test"]].values, risk_threshold)

    def by(col):
        g = test_df.groupby(col)["abs_err"].agg(["count", "mean"]).reset_index()
        return [{col: str(r[col]), "n": int(r["count"]), "mae": float(r["mean"])} for _, r in g.iterrows()
                if r["count"] >= 5]

    # robustness: score unseen categories to prove the encoder tolerates them
    probe = X["test"].head(3).copy()
    probe["port_of_entry"] = "Port That Did Not Exist At Training"
    probe["origin_country"] = "Atlantis"
    unseen_ok = bool(np.isfinite(pipe.predict(probe)).all())

    bundle = {"pipeline": pipe, "feature_names": FEATURES, "interval": interval,
              "known_ports": sorted(df["port_of_entry"].unique()),
              "known_origins": sorted(df["origin_country"].unique())}
    report = {
        "model": "clearance",
        "n_train": int(len(y["train"])), "n_val": int(len(y["val"])), "n_test": int(len(y["test"])),
        "test": _reg_metrics(y["test"], pred_test),
        "baselines_test": baselines,
        "interval_calibration": coverage,
        "interval_method": "split-conformal: +/- q-th quantile of absolute residuals on the validation split",
        "error_analysis": {"by_port": by("port_of_entry"), "by_direction": by("direction"), "by_risk_band": by("band")},
        "handles_unseen_categories": unseen_ok,
        "feature_names": FEATURES,
        "limitations": [
            "Synthetic clearance times; real durations depend on queues, holidays, agency responses and strikes not modelled here.",
            "risk_score input is itself a model output; errors in it propagate into the estimate.",
            "The output is an ESTIMATE with an empirical band, not a guaranteed delivery date.",
        ],
    }
    return bundle, report
