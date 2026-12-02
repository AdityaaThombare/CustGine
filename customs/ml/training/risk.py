"""Shipment risk / anomaly model: train, calibrate and evaluate.

Method
------
* Unsupervised Isolation Forest fitted on TRAIN-split features only. Fraud labels
  are never used to build features or to fit the forest.
* The raw anomaly score is mapped to a 0-1 "risk score" by its percentile rank
  in the TRAIN score distribution (robust, and independent of any label).
* VALIDATION labels are used for two evaluation-side decisions only: the
  recommended flag threshold (max F1) and an isotonic calibration of score ->
  probability (so the anomaly score and a probability are kept distinct).
* TEST labels are used once, to report metrics.
* Comparison baselines on the same split: the transparent rule score, and a
  supervised logistic regression (reference only: real deployments lack clean labels).
"""
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, confusion_matrix,
                             precision_recall_fscore_support, roc_auc_score)
from sklearn.preprocessing import StandardScaler

from customs.ml import features as F

SEED = 42

# Candidate feature subsets for the Isolation Forest. Chosen on VALIDATION ROC-AUC only.
# Absolute value / quantity are kept as contextual features for explanations but
# empirically add noise to an unsupervised forest (see the report's feature_selection).
CANDIDATE_SUBSETS = {
    "all_features": list(F.RISK_FEATURES),
    "no_absolute_value_or_quantity": ["log_value_ratio", "origin_country_risk", "importer_prior_flagged_count", "is_restricted"],
    "ratio_origin_history": ["log_value_ratio", "origin_country_risk", "importer_prior_flagged_count"],
    "ratio_only": ["log_value_ratio"],
}


def fit_forest(f_train, cols):
    scaler = StandardScaler().fit(f_train[cols].values)
    Xtr = scaler.transform(f_train[cols].values)
    forest = IsolationForest(n_estimators=300, contamination="auto", random_state=SEED, n_jobs=1).fit(Xtr)
    score_ref = np.sort(-forest.decision_function(Xtr))
    return {"model": forest, "scaler": scaler, "score_ref": score_ref, "feature_names": list(cols)}


def build_feature_frame(df, ref_tables):
    """Row-by-row through the SAME function used at inference time."""
    import pandas as pd
    rows = [
        F.risk_feature_row(
            [(r.hs_code, r.declared_value_inr, r.quantity, r.is_restricted)],
            r.origin_country, r.importer_prior_flagged_count, ref_tables)
        for r in df.itertuples(index=False)
    ]
    return pd.DataFrame(rows, index=df.index)


def percentile_score(score_ref, raw):
    """Fraction of training raw-scores below `raw` (0 = most normal, 1 = most anomalous)."""
    return np.searchsorted(score_ref, raw, side="right") / float(len(score_ref))


def score_frame(bundle, feats):
    X = bundle["scaler"].transform(feats[bundle["feature_names"]].values)
    raw = -bundle["model"].decision_function(X)
    return percentile_score(bundle["score_ref"], raw)


def _threshold_metrics(y, score, thr):
    pred = score >= thr
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[False, True]).ravel()
    p, r, f, _ = precision_recall_fscore_support(y, pred, average="binary", zero_division=0, pos_label=True)
    return {"threshold": float(thr), "precision": float(p), "recall": float(r), "f1": float(f),
            "specificity": float(tn / (tn + fp)) if (tn + fp) else None,
            "flag_rate": float(pred.mean()),
            "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)}}


def _best_f1_threshold(y, score):
    best, best_f = 0.5, -1.0
    for thr in np.unique(np.round(score, 3)):
        pred = score >= thr
        tp = int(((pred) & (y)).sum()); fp = int((pred & ~y).sum()); fn = int((~pred & y).sum())
        denom = 2 * tp + fp + fn
        f = (2 * tp / denom) if denom else 0.0
        if f > best_f:
            best_f, best = f, float(thr)
    return best


def _ranking_metrics(y, score):
    y = np.asarray(y, dtype=bool)
    order = np.argsort(-score)
    out = {"roc_auc": float(roc_auc_score(y, score)), "pr_auc": float(average_precision_score(y, score)),
           "prevalence": float(y.mean())}
    for pct in (5, 10, 20):
        k = max(1, int(round(len(y) * pct / 100)))
        caught = int(y[order[:k]].sum())
        out[f"recall_at_top{pct}pct"] = float(caught / y.sum()) if y.sum() else None
        out[f"precision_at_top{pct}pct"] = float(caught / k)
    return out


def _slice_report(frame, y, flagged, column):
    out = []
    for key, idx in frame.groupby(column).groups.items():
        pos = [frame.index.get_loc(i) for i in idx]
        yy, ff = y[pos], flagged[pos]
        out.append({column: str(key), "n": int(len(pos)), "fraud_rate": float(yy.mean()),
                    "flag_rate": float(ff.mean()),
                    "recall": float((ff & yy).sum() / yy.sum()) if yy.sum() else None})
    return sorted(out, key=lambda r: -r["n"])


def train_and_evaluate(df, split):
    train, val, test = (df[split == s] for s in ("train", "val", "test"))

    ref_tables = F.fit_reference_tables(train)
    f_train = build_feature_frame(train, ref_tables)
    f_val = build_feature_frame(val, ref_tables)
    f_test = build_feature_frame(test, ref_tables)

    y_val_sel = val["is_fraud"].values.astype(bool)
    selection = []
    best_name, best_auc = None, -1.0
    for name, cols in CANDIDATE_SUBSETS.items():
        cand = fit_forest(f_train, cols)
        auc = float(roc_auc_score(y_val_sel, score_frame(cand, f_val)))
        selection.append({"subset": name, "features": cols, "validation_roc_auc": auc})
        # fewer features win ties within 0.002 AUC
        if auc > best_auc + 0.002 or (abs(auc - best_auc) <= 0.002 and best_name and len(cols) < len(CANDIDATE_SUBSETS[best_name])):
            best_name, best_auc = name, max(auc, best_auc)
    bundle = fit_forest(f_train, CANDIDATE_SUBSETS[best_name])
    bundle.update({"ref_tables": ref_tables, "country_prior": F.load_country_prior(),
                   "stats": F.feature_stats(f_train)})
    scaler = bundle["scaler"]

    s_train = score_frame(bundle, f_train)
    s_val = score_frame(bundle, f_val)
    s_test = score_frame(bundle, f_test)
    y_val = val["is_fraud"].values.astype(bool)
    y_test = test["is_fraud"].values.astype(bool)

    thr = _best_f1_threshold(y_val, s_val)
    calibrator = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(s_val, y_val)
    bundle["recommended_threshold"] = thr
    bundle["calibrator"] = calibrator

    # ---- baselines -------------------------------------------------------
    rule_val = np.array([F.rule_based_score(r) for r in f_val.to_dict("records")])
    rule_test = np.array([F.rule_based_score(r) for r in f_test.to_dict("records")])
    rule_thr = _best_f1_threshold(y_val, rule_val)

    lr = LogisticRegression(class_weight="balanced", max_iter=2000, random_state=SEED)
    lr.fit(scaler.transform(f_train[bundle['feature_names']].values), train["is_fraud"].values.astype(bool))
    lr_val = lr.predict_proba(scaler.transform(f_val[bundle['feature_names']].values))[:, 1]
    lr_test = lr.predict_proba(scaler.transform(f_test[bundle['feature_names']].values))[:, 1]
    lr_thr = _best_f1_threshold(y_val, lr_val)

    flagged_test = s_test >= thr
    cal_test = calibrator.predict(s_test)
    cal_bins = []
    edges = np.linspace(0, 1, 6)
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (s_test >= lo) & (s_test < hi if hi < 1 else s_test <= hi)
        if m.sum():
            cal_bins.append({"score_range": [float(lo), float(hi)], "n": int(m.sum()),
                             "observed_fraud_rate": float(y_test[m].mean()),
                             "mean_calibrated_probability": float(cal_test[m].mean())})

    ranking = _ranking_metrics(y_test, s_test)
    report = {
        "model": "risk",
        "method": "Isolation Forest (unsupervised, fit on train split only)",
        "n_train": int(len(train)), "n_val": int(len(val)), "n_test": int(len(test)),
        "label_use": "Labels are used only to pick the flag threshold + calibration on the validation split and to score the test split; never as features or training targets.",
        "recommended_threshold": thr,
        "isolation_forest": {**ranking, "at_recommended_threshold": _threshold_metrics(y_test, s_test, thr)},
        "baselines": {
            "rule_based": {**_ranking_metrics(y_test, rule_test), "at_val_threshold": _threshold_metrics(y_test, rule_test, rule_thr)},
            "supervised_logistic_regression": {
                "note": "Reference only - uses fraud labels, which real deployments rarely have in clean form.",
                **_ranking_metrics(y_test, lr_test), "at_val_threshold": _threshold_metrics(y_test, lr_test, lr_thr)},
        },
        "calibration": {
            "method": "isotonic regression of risk score -> fraud rate, fit on validation split (SYNTHETIC labels)",
            "brier_calibrated": float(brier_score_loss(y_test, cal_test)),
            "brier_uncalibrated_score": float(brier_score_loss(y_test, s_test)),
            "brier_prevalence_only": float(brier_score_loss(y_test, np.full(len(y_test), y_test.mean()))),
            "bins": cal_bins,
        },
        "error_analysis": {
            "by_port": _slice_report(test[["port_of_entry"]], y_test, flagged_test, "port_of_entry"),
            "by_origin": _slice_report(test[["origin_country"]], y_test, flagged_test, "origin_country"),
            "by_direction": _slice_report(test[["direction"]], y_test, flagged_test, "direction"),
        },
        "feature_names": bundle["feature_names"],
        "feature_selection": {"criterion": "validation ROC-AUC (test split untouched)", "chosen": best_name, "candidates": selection},
        "leakage_controls": [
            "Reference unit prices are medians from the train split only.",
            "Origin-country signal is a fixed prior table (reference/country_risk.json), not an average of fraud labels.",
            "Scaler, forest and score-percentile table are fit on the train split only.",
            "Training and inference share customs.ml.features.risk_feature_row (parity test).",
        ],
        "limitations": [
            "Synthetic data: results show recovery of simulated patterns, not real fraud-detection accuracy.",
            "Inspection outcomes in production are biased toward flagged shipments (selection bias).",
            "Country priors are illustrative placeholders; with a real table the origin feature would behave differently.",
            "The anomaly score is a ranking aid. It is not a probability of fraud and is not evidence of wrongdoing.",
        ],
    }
    return bundle, report, {"train": s_train}
