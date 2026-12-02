"""Orchestrates training + evaluation and writes machine- and human-readable
reports next to the versioned artifacts."""
import datetime as dt
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from customs.ml import common
from customs.ml.training import clearance as clr
from customs.ml.training import dataset as ds
from customs.ml.training import hs as hs_train
from customs.ml.training import risk as risk_train

logger = logging.getLogger("customs.ml")

MODELS = ("hs", "risk", "clearance")


def _fmt(v):
    return f"{v:.3f}" if isinstance(v, float) else str(v)


def _md_table(rows, headers):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(_fmt(r.get(h)) for h in headers) + " |")
    return "\n".join(out)


def render_markdown(kind, rep):
    head = [f"# {common.MODEL_LABELS[kind]} - evaluation report", "",
            f"- Model version: `{rep['version']}`", f"- Trained: {rep['trained_at']}",
            f"- Dataset: `{rep['dataset']['name']}` ({rep['dataset']['rows']} rows, seed {rep['dataset']['seed']}, "
            f"sha256 `{rep['dataset']['sha256'][:12]}...`)",
            "- **SYNTHETIC DATA** - metrics describe how well the model recovers simulated patterns; "
            "they are NOT real-world customs accuracy.", "",
            f"Split sizes: train {rep['n_train']}, validation {rep['n_val']}, test {rep['n_test']}.", ""]
    body = []
    if kind == "hs":
        t = rep["test"]
        body += ["## Held-out test metrics (chosen model: " + rep["chosen"] + ")", "",
                 f"top-1 {t['top1']:.3f} - top-3 {t['top3']:.3f} - top-5 {t['top5']:.3f} - macro precision {t['macro_precision']:.3f} - "
                 f"macro recall {t['macro_recall']:.3f} - macro F1 {t['macro_f1']:.3f}", "",
                 f"Exact-duplicate rate between test and train descriptions: {rep['test_exact_duplicate_rate']:.1%} "
                 "(inflates accuracy; see `top1_on_novel_text`).", "",
                 "### Candidates", ""]
        rows = []
        for name, c in rep["candidates"].items():
            rows.append({"model": name, "val top1": c["validation"]["top1"], "test top1": c["test"]["top1"],
                         "test top3": c["test"]["top3"], "novel-text top1": c["test"]["top1_on_novel_text"]})
        body += [_md_table(rows, ["model", "val top1", "test top1", "test top3", "novel-text top1"]), "",
                 "Selection rule: " + rep["selection_rule"], ""]
    elif kind == "risk":
        iso = rep["isolation_forest"]; a = iso["at_recommended_threshold"]
        body += ["## Held-out test metrics", "",
                 f"ROC-AUC {iso['roc_auc']:.3f} - PR-AUC {iso['pr_auc']:.3f} (prevalence {iso['prevalence']:.3f})", "",
                 f"At the recommended threshold {rep['recommended_threshold']:.3f}: precision {a['precision']:.3f}, recall {a['recall']:.3f}, "
                 f"F1 {a['f1']:.3f}, flag rate {a['flag_rate']:.3f}; confusion {a['confusion_matrix']}", "",
                 f"Recall if only the top 10% highest-scoring shipments were inspected: {iso['recall_at_top10pct']:.3f}", "",
                 "### Comparison with baselines (same split)", ""]
        rows = [{"model": "Isolation Forest (deployed)", "roc_auc": iso["roc_auc"], "pr_auc": iso["pr_auc"], "recall@10%": iso["recall_at_top10pct"]}]
        for name, b in rep["baselines"].items():
            rows.append({"model": name, "roc_auc": b["roc_auc"], "pr_auc": b["pr_auc"], "recall@10%": b["recall_at_top10pct"]})
        body += [_md_table(rows, ["model", "roc_auc", "pr_auc", "recall@10%"]), "",
                 "### Calibration (score -> fraud rate, synthetic labels)", "",
                 f"Brier: calibrated {rep['calibration']['brier_calibrated']:.4f} - uncalibrated score {rep['calibration']['brier_uncalibrated_score']:.4f} - "
                 f"prevalence-only {rep['calibration']['brier_prevalence_only']:.4f}", ""]
        fs = rep["feature_selection"]
        body += ["### Feature-subset selection (validation ROC-AUC; test untouched)", "",
                 _md_table([{"subset": c["subset"] + (" (chosen)" if c["subset"] == fs["chosen"] else ""),
                             "validation_roc_auc": c["validation_roc_auc"]} for c in fs["candidates"]],
                           ["subset", "validation_roc_auc"]), ""]
        body += ["### Leakage controls", ""] + [f"- {x}" for x in rep["leakage_controls"]] + [""]
    else:
        t = rep["test"]
        body += ["## Held-out test metrics", "",
                 f"MAE {t['mae']:.2f} days - RMSE {t['rmse']:.2f} days - R2 {t['r2']:.3f}", "",
                 "Baselines (test): " + "; ".join(f"{k} MAE {v['mae']:.2f}" for k, v in rep["baselines_test"].items()), "",
                 "### Interval calibration", ""]
        for k, v in rep["interval_calibration"].items():
            body.append(f"- {k}: +/-{v['half_width_days']:.2f} days -> empirical test coverage {v['empirical_test_coverage']:.1%} (nominal {v['nominal']:.0%})")
        body += ["", "### Error by port", "", _md_table(rep["error_analysis"]["by_port"], ["port_of_entry", "n", "mae"]), ""]
    body += ["## Limitations", ""] + [f"- {x}" for x in rep["limitations"]] + [""]
    return "\n".join(head + body)


def write_report(kind, rep, out_dir=None):
    d = Path(out_dir) / "reports" if out_dir else common.reports_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{kind}_report.json").write_text(json.dumps(rep, indent=2, default=str))
    (d / f"{kind}_report.md").write_text(render_markdown(kind, rep), encoding="utf-8")


def run(models=MODELS, data_path=ds.DEFAULT_DATA_PATH, out_dir=None, seed=ds.SPLIT_SEED, log=print):
    """Train+evaluate the requested models. Returns {kind: report}."""
    out_dir = Path(out_dir) if out_dir else common.artifact_dir()
    df = ds.load_dataset(data_path)
    prov = ds.read_provenance(data_path)
    split = ds.assign_splits(df, seed)
    trained_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    reports, manifest = {}, {}

    # the clearance model needs the risk model, so risk is trained first
    order = [m for m in ("hs", "risk", "clearance") if m in models]
    risk_bundle = None
    if "clearance" in order and "risk" not in order:
        risk_bundle, _ = common.load_bundle("risk")
        if risk_bundle is None:
            order.insert(0, "risk")

    for kind in order:
        log(f"[{kind}] training ...")
        if kind == "hs":
            pipe, rep = hs_train.train_and_evaluate(df, split)
            bundle = {"pipeline": pipe, "classes": [str(c) for c in pipe.classes_],
                      "suggested_min_confidence": 0.30}
        elif kind == "risk":
            bundle, rep, _ = risk_train.train_and_evaluate(df, split)
            risk_bundle = bundle
        else:
            ref = risk_bundle["ref_tables"]
            feats = risk_train.build_feature_frame(df, ref)
            scores = pd.Series(risk_train.score_frame(risk_bundle, feats), index=df.index)
            bundle, rep = clr.train_and_evaluate(df, split, scores, risk_bundle["recommended_threshold"])
        version = common.make_version(kind, trained_at, prov["sha256"])
        path = common.save_bundle(kind, bundle, version=version, trained_at=trained_at, dataset=prov, out_dir=out_dir)
        rep.update(version=version, trained_at=trained_at.isoformat(), dataset=prov, seed=seed,
                   artifact=path.name, artifact_sha256=common.sha256_file(path))
        write_report(kind, rep, out_dir)
        manifest[kind] = {"file": path.name, "version": version, "trained_at": trained_at.isoformat(),
                          "sha256": rep["artifact_sha256"], "dataset_sha256": prov["sha256"], "synthetic": True}
        reports[kind] = rep
        log(f"[{kind}] saved {path.name} ({version})")
    common.write_manifest(manifest, out_dir)
    common.clear_cache()
    return reports


def evaluate_artifacts(data_path=ds.DEFAULT_DATA_PATH, seed=ds.SPLIT_SEED):
    """Re-score the DEPLOYED artifacts on the held-out test split and return
    headline metrics. Compared against the stored reports this proves the
    reported numbers are reproducible from the shipped files."""
    from sklearn.metrics import mean_absolute_error, roc_auc_score
    df = ds.load_dataset(data_path)
    split = ds.assign_splits(df, seed)
    test = df[split == "test"]
    out = {}
    bundle, st = common.load_bundle("hs")
    if bundle:
        proba = bundle["pipeline"].predict_proba(test["product_description"].astype(str))
        out["hs"] = {"top1": hs_train.topk_accuracy(proba, bundle["pipeline"].classes_, test["hs_code"], 1),
                     "top3": hs_train.topk_accuracy(proba, bundle["pipeline"].classes_, test["hs_code"], 3)}
    rbundle, _ = common.load_bundle("risk")
    if rbundle:
        feats = risk_train.build_feature_frame(test, rbundle["ref_tables"])
        score = risk_train.score_frame(rbundle, feats)
        out["risk"] = {"roc_auc": float(roc_auc_score(test["is_fraud"].values.astype(bool), score))}
        cbundle, _ = common.load_bundle("clearance")
        if cbundle:
            X = clr.frame_for(test, score)
            pred = np.maximum(cbundle["pipeline"].predict(X), clr.MIN_DAYS)
            out["clearance"] = {"mae": float(mean_absolute_error(test["clearance_days"], pred))}
    return out


def compare_with_reports(measured):
    rows = []
    for kind, metrics in measured.items():
        rep = common.read_report(kind)
        for name, value in metrics.items():
            if not rep:
                rows.append((kind, name, value, None, False)); continue
            if kind == "risk":
                stored = rep["isolation_forest"][name]
            elif kind == "clearance":
                stored = rep["test"][name]
            else:
                stored = rep["test"][name]
            rows.append((kind, name, value, stored, abs(value - stored) < 1e-6))
    return rows
