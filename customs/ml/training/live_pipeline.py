"""Live-DB ML retraining, Champion-vs-Challenger promotion, and live-data testing.

Nothing here alters any UI/UX or existing workflow transitions:
  * `retrain_from_live_db()` extracts real PostgreSQL rows via `live_dataset`,
    blends them with the anchor dataset (up-weighting verified live data),
    trains candidate bundles into an isolated staging directory, validates and
    compares Champion vs. Challenger on the live holdout slice, atomically
    swaps promoted bundles into `ML_ARTIFACTS_DIR`, and logs `MLTrainingRun`.
  * `evaluate_live_data()` scores real PostgreSQL shipments (not static files)
    using the currently deployed bundles and combines that with zero-leakage
    production replay metrics from `MLPredictionLog`.
  * `test_live_input()` runs an immediate, stateless prediction across all 3
    deployed models on an arbitrary live input payload.
"""
import datetime as dt
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from django.utils import timezone
from sklearn.metrics import (
    average_precision_score, mean_absolute_error, mean_squared_error, roc_auc_score,
)

from customs.ml import common, features as F, hs_suggester
from customs.ml.training import clearance as clr
from customs.ml.training import dataset as ds
from customs.ml.training import hs as hs_train
from customs.ml.training import live_dataset as lds
from customs.ml.training import pipeline as base_pipeline
from customs.ml.training import risk as risk_train

logger = logging.getLogger("customs.ml")

MODELS = ("hs", "risk", "clearance")


def _same_minor(a: str, b: str) -> bool:
    return a.split(".")[:2] == b.split(".")[:2]


def _validate_bundle_file(kind: str, path: Path) -> tuple[dict | None, str]:
    """Validate schema, sklearn compatibility, and smoke prediction on a staged bundle."""
    try:
        bundle = joblib.load(path)
    except Exception as exc:
        return None, f"unreadable bundle ({type(exc).__name__}: {exc})"
    meta = bundle.get("meta") or {}
    if meta.get("schema_version") != common.SCHEMA_VERSION:
        return None, f"schema_version {meta.get('schema_version')} != {common.SCHEMA_VERSION}"
    if not _same_minor(meta.get("sklearn_version", "0.0"), sklearn.__version__):
        return None, f"sklearn {meta.get('sklearn_version')} != {sklearn.__version__}"
    try:
        if kind == "hs":
            p = bundle["pipeline"].predict_proba(["laptop computer"])[0]
            assert np.isfinite(p).all() and len(p) == len(bundle["classes"])
        elif kind == "risk":
            row = F.risk_feature_row([("84713010", 100000, 10, False)], "Japan", 0, bundle["ref_tables"])
            x = bundle["scaler"].transform(F.feature_vector(row, bundle["feature_names"]))
            raw = -bundle["model"].decision_function(x)[0]
            assert np.isfinite(raw)
        elif kind == "clearance":
            row = pd.DataFrame([{
                "port_of_entry": "JNPT Nhava Sheva", "origin_country": "Japan", "direction": "IMPORT",
                "is_restricted": 0.0, "risk_score": 0.2, "month": 1,
            }])[clr.FEATURES]
            pred = bundle["pipeline"].predict(row)[0]
            assert np.isfinite(pred)
    except Exception as exc:
        return None, f"smoke check failed ({type(exc).__name__}: {exc})"
    return bundle, ""


def _load_dir_bundle(directory: Path, kind: str) -> dict | None:
    path = Path(directory) / common.BUNDLE_FILES[kind]
    if not path.exists():
        return None
    bundle, err = _validate_bundle_file(kind, path)
    if err:
        logger.warning("Champion bundle %s in %s invalid: %s", kind, directory, err)
        return None
    return bundle


def _atomic_copy(src: Path, dst: Path) -> None:
    """Copy via a temp file inside `dst.parent` then `os.replace` so readers
    never observe a partially written `.joblib` or `.json` file."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", dir=str(dst.parent))
    os.close(fd)
    try:
        shutil.copyfile(src, tmp_name)
        os.replace(tmp_name, dst)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _promote_staging(staging_dir: Path, target_dir: Path, models: tuple[str, ...]) -> None:
    for kind in models:
        fname = common.BUNDLE_FILES[kind]
        src = staging_dir / fname
        if src.exists():
            _atomic_copy(src, target_dir / fname)
        for ext in ("json", "md"):
            rsrc = staging_dir / "reports" / f"{kind}_report.{ext}"
            if rsrc.exists():
                _atomic_copy(rsrc, target_dir / "reports" / f"{kind}_report.{ext}")

    # Merge manifest entries with any untouched model entries in target_dir.
    staged_manifest = staging_dir / "manifest.json"
    staged_data = json.loads(staged_manifest.read_text()) if staged_manifest.exists() else {"models": {}}
    target_manifest_path = target_dir / "manifest.json"
    existing = json.loads(target_manifest_path.read_text()) if target_manifest_path.exists() else {"models": {}}
    existing.setdefault("models", {}).update(staged_data.get("models", {}))
    existing["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    fd, tmp_m = tempfile.mkstemp(prefix=".manifest.", dir=str(target_dir))
    os.close(fd)
    try:
        Path(tmp_m).write_text(json.dumps(existing, indent=2, default=str))
        os.replace(tmp_m, target_manifest_path)
    except Exception:
        if os.path.exists(tmp_m):
            os.unlink(tmp_m)
        raise
    common.clear_cache()


def evaluate_bundle_on_frame(
    kind: str,
    bundle: dict | None,
    df: pd.DataFrame,
    *,
    risk_bundle: dict | None = None,
    threshold: float | None = None,
) -> dict:
    """Evaluate one model bundle (`hs`, `risk`, `clearance`) on a dataframe of records."""
    if bundle is None:
        return {"available": False, "n": 0, "reason": "model bundle unavailable"}
    if df.empty:
        return {"available": True, "n": 0, "reason": "no matching rows"}

    if kind == "hs":
        X = df["product_description"].astype(str)
        y = df["hs_code"].astype(str).values
        proba = bundle["pipeline"].predict_proba(X)
        classes = np.asarray(bundle["pipeline"].classes_, dtype=str)
        top1 = hs_train.topk_accuracy(proba, classes, y, 1)
        top3 = hs_train.topk_accuracy(proba, classes, y, 3)
        top5 = hs_train.topk_accuracy(proba, classes, y, min(5, len(classes)))
        pred = classes[proba.argmax(axis=1)]
        conf = proba.max(axis=1)
        misses = []
        for idx in np.where(pred != y)[0][:10]:
            row = df.iloc[idx]
            misses.append({
                "shipment_ref": row.get("shipment_ref", ""),
                "description": str(row["product_description"])[:120],
                "actual": str(y[idx]),
                "predicted": str(pred[idx]),
                "confidence": round(float(conf[idx]), 4),
            })
        return {
            "available": True,
            "model_version": (bundle.get("meta") or {}).get("version"),
            "n": int(len(df)),
            "top1": round(top1, 4),
            "top3": round(top3, 4),
            "top5": round(top5, 4),
            "mean_confidence": round(float(conf.mean()), 4),
            "misses": misses,
        }

    if kind == "risk":
        sub = df[df["risk_verified"]] if "risk_verified" in df.columns else df
        if sub.empty:
            return {"available": True, "n": 0, "reason": "no inspection/analyst-labelled rows yet"}
        feats = risk_train.build_feature_frame(sub, bundle["ref_tables"])
        scores = risk_train.score_frame(bundle, feats)
        y = sub["is_fraud"].values.astype(bool)
        thr = float(threshold if threshold is not None else bundle.get("recommended_threshold", 0.85))
        pred = scores >= thr
        tp = int((pred & y).sum())
        fp = int((pred & ~y).sum())
        fn = int((~pred & y).sum())
        tn = int((~pred & ~y).sum())
        has_both = bool(y.any() and (~y).any())
        roc_auc = round(float(roc_auc_score(y, scores)), 4) if has_both else None
        pr_auc = round(float(average_precision_score(y, scores)), 4) if has_both else None
        misses = []
        for idx in np.where(pred != y)[0][:10]:
            row = sub.iloc[idx]
            misses.append({
                "shipment_ref": row.get("shipment_ref", ""),
                "actual_flag": bool(y[idx]),
                "predicted_flag": bool(pred[idx]),
                "risk_score": round(float(scores[idx]), 4),
                "origin_country": str(row["origin_country"]),
            })
        return {
            "available": True,
            "model_version": (bundle.get("meta") or {}).get("version"),
            "n": int(len(sub)),
            "positives": int(y.sum()),
            "threshold": round(thr, 4),
            "roc_auc": roc_auc,
            "pr_auc": pr_auc,
            "precision": round(tp / (tp + fp), 4) if (tp + fp) else None,
            "recall": round(tp / (tp + fn), 4) if (tp + fn) else None,
            "flag_rate": round(float(pred.mean()), 4),
            "confusion_matrix": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
            "misses": misses,
        }

    # clearance
    sub = df[df["clearance_days"].notna()]
    if sub.empty:
        return {"available": True, "n": 0, "reason": "no cleared shipments yet"}
    if risk_bundle is not None:
        feats = risk_train.build_feature_frame(sub, risk_bundle["ref_tables"])
        r_scores = risk_train.score_frame(risk_bundle, feats)
    else:
        r_scores = np.full(len(sub), 0.25, dtype=float)
    X = clr.frame_for(sub, r_scores)
    pred = np.maximum(bundle["pipeline"].predict(X), clr.MIN_DAYS)
    y = sub["clearance_days"].astype(float).values
    errs = np.abs(y - pred)
    q80 = float((bundle.get("interval") or {}).get("q80", 2.0))
    worst_idx = np.argsort(-errs)[:10]
    misses = [
        {
            "shipment_ref": sub.iloc[i].get("shipment_ref", ""),
            "port": str(sub.iloc[i]["port_of_entry"]),
            "actual_days": round(float(y[i]), 2),
            "predicted_days": round(float(pred[i]), 2),
            "abs_error_days": round(float(errs[i]), 2),
        }
        for i in worst_idx
    ]
    return {
        "available": True,
        "model_version": (bundle.get("meta") or {}).get("version"),
        "n": int(len(sub)),
        "mae_days": round(float(mean_absolute_error(y, pred)), 4),
        "rmse_days": round(float(np.sqrt(mean_squared_error(y, pred))), 4),
        "within_q80_rate": round(float((errs <= q80).mean()), 4),
        "misses": misses,
    }


def _passes_promotion_gate(models, champ_metrics: dict, chal_metrics: dict) -> tuple[bool, str]:
    reasons = []
    for kind in models:
        ch = champ_metrics.get(kind) or {}
        cl = chal_metrics.get(kind) or {}
        if not cl.get("available"):
            return False, f"Challenger {kind} failed validation."
        if not ch.get("available") or ch.get("n", 0) == 0 or cl.get("n", 0) == 0:
            continue
        if kind == "hs" and ch.get("top1") is not None and cl.get("top1") is not None:
            if cl["top1"] < ch["top1"] - 0.02:
                return False, f"HS top-1 regressed ({cl['top1']:.3f} < {ch['top1']:.3f} - 0.02)."
            reasons.append(f"hs top1 {ch['top1']:.3f}->{cl['top1']:.3f}")
        elif kind == "risk" and ch.get("roc_auc") is not None and cl.get("roc_auc") is not None:
            if cl["roc_auc"] < ch["roc_auc"] - 0.03:
                return False, f"Risk ROC-AUC regressed ({cl['roc_auc']:.3f} < {ch['roc_auc']:.3f} - 0.03)."
            reasons.append(f"risk auc {ch['roc_auc']:.3f}->{cl['roc_auc']:.3f}")
        elif kind == "clearance" and ch.get("mae_days") is not None and cl.get("mae_days") is not None:
            if cl["mae_days"] > ch["mae_days"] + 0.35:
                return False, f"Clearance MAE regressed ({cl['mae_days']:.2f}d > {ch['mae_days']:.2f}d + 0.35d)."
            reasons.append(f"clearance mae {ch['mae_days']:.2f}d->{cl['mae_days']:.2f}d")
    return True, "Promoted (" + (", ".join(reasons) if reasons else "passed validation") + ")."


def retrain_from_live_db(
    *,
    models: tuple[str, ...] = MODELS,
    trigger: str = "MANUAL",
    include_unverified_hs: bool = True,
    anchor_path: Path | str = ds.DEFAULT_DATA_PATH,
    out_dir: Path | str | None = None,
    promote: bool = True,
    force: bool = False,
    triggered_by=None,
    live_weight: float = 3.0,
) -> dict:
    """Query live DB records + anchor replay buffer, train staged models, run
    Champion-vs-Challenger live holdout testing, and atomically promote if healthy."""
    from customs.models import MLTrainingRun
    from customs.services.config import get_setting

    models = tuple(m for m in MODELS if m in models)
    target_dir = Path(out_dir) if out_dir else common.artifact_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    threshold = get_setting("RISK_SCORE_INSPECTION_THRESHOLD")

    df, split, ds_meta = lds.build_hybrid_dataset(
        anchor_path=anchor_path, live_weight=live_weight, include_unverified_hs=include_unverified_hs,
    )
    if df.empty:
        raise ValueError("No training data available in live DB or anchor dataset.")

    trained_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    data_sig = f"live{ds_meta['live_rows']}-syn{ds_meta['synthetic_rows']}"
    prov = {
        "name": f"live_db+anchor ({ds_meta['live_rows']} live / {ds_meta['synthetic_rows']} anchor)",
        "sha256": common.sha256_file(anchor_path) if anchor_path and Path(anchor_path).exists() else "live_only",
        "rows": int(len(df)),
        "seed": ds.SPLIT_SEED,
        "generator": "live_db_hybrid_v1",
        "columns": list(ds.REQUIRED_COLUMNS),
        "synthetic": ds_meta["live_rows"] == 0,
        "live_rows": ds_meta["live_rows"],
        "synthetic_rows": ds_meta["synthetic_rows"],
    }

    with tempfile.TemporaryDirectory(prefix="ml_stage_") as tmp:
        stage_dir = Path(tmp)
        order = list(models)
        risk_bundle_stage = None
        if "clearance" in order and "risk" not in order:
            risk_bundle_stage = _load_dir_bundle(target_dir, "risk")
            if risk_bundle_stage is None:
                order.insert(0, "risk")

        manifest_entries = {}
        staged_bundles = {}
        versions = {}

        for kind in order:
            if kind == "hs":
                pipe, rep = hs_train.train_and_evaluate(df, split, sample_weight_col="sample_weight")
                bundle = {"pipeline": pipe, "classes": [str(c) for c in pipe.classes_], "suggested_min_confidence": 0.30}
            elif kind == "risk":
                df_risk = df[df["risk_verified"]].copy()
                sp_risk = split.loc[df_risk.index]
                bundle, rep, _ = risk_train.train_and_evaluate(df_risk, sp_risk)
                risk_bundle_stage = bundle
            else:
                df_clr = df[df["clearance_days"].notna()].copy()
                sp_clr = split.loc[df_clr.index]
                feats = risk_train.build_feature_frame(df_clr, risk_bundle_stage["ref_tables"])
                scores = pd.Series(risk_train.score_frame(risk_bundle_stage, feats), index=df_clr.index)
                bundle, rep = clr.train_and_evaluate(
                    df_clr, sp_clr, scores, risk_bundle_stage["recommended_threshold"], sample_weight_col="sample_weight",
                )

            version = common.make_version(kind, trained_at, data_sig)
            path = common.save_bundle(kind, bundle, version=version, trained_at=trained_at, dataset=prov, out_dir=stage_dir)
            rep.update(version=version, trained_at=trained_at.isoformat(), dataset=prov, seed=ds.SPLIT_SEED,
                       artifact=path.name, artifact_sha256=common.sha256_file(path))
            base_pipeline.write_report(kind, rep, stage_dir)
            manifest_entries[kind] = {
                "file": path.name, "version": version, "trained_at": trained_at.isoformat(),
                "sha256": rep["artifact_sha256"], "dataset_sha256": prov["sha256"],
                "live_rows": ds_meta["live_rows"], "synthetic_rows": ds_meta["synthetic_rows"],
            }
            versions[kind] = version
            staged_bundles[kind] = bundle

        common.write_manifest(manifest_entries, stage_dir)

        # Validate every staged artifact before evaluating.
        valid_ok = True
        invalid_reason = ""
        for kind in order:
            loaded, err = _validate_bundle_file(kind, stage_dir / common.BUNDLE_FILES[kind])
            if err:
                valid_ok = False
                invalid_reason = f"Staged {kind} failed validation: {err}"
                break
            staged_bundles[kind] = loaded

        # Build holdout evaluation frame: prefer newest live test rows, else combined test rows.
        live_test = df[(df["source"] == "live") & (split == "test")]
        live_all = df[df["source"] == "live"]
        eval_df = live_test if len(live_test) >= 5 else df[split == "test"]

        champ_bundles = {k: _load_dir_bundle(target_dir, k) for k in ("hs", "risk", "clearance")}
        champ_risk = champ_bundles.get("risk")
        chal_risk = staged_bundles.get("risk") or champ_risk

        champ_metrics, chal_metrics, live_slice_metrics = {}, {}, {}
        for kind in models:
            champ_metrics[kind] = evaluate_bundle_on_frame(
                kind, champ_bundles.get(kind), eval_df, risk_bundle=champ_risk, threshold=threshold,
            )
            chal_metrics[kind] = evaluate_bundle_on_frame(
                kind, staged_bundles.get(kind), eval_df, risk_bundle=chal_risk, threshold=threshold,
            )
            if not live_all.empty:
                live_slice_metrics[kind] = evaluate_bundle_on_frame(
                    kind, staged_bundles.get(kind), live_all, risk_bundle=chal_risk, threshold=threshold,
                )

        if not valid_ok:
            do_promote, note = False, invalid_reason
        elif not promote:
            do_promote, note = False, "Staging only (promote=False)."
        elif force:
            do_promote, note = True, "Promoted (forced)."
        else:
            do_promote, note = _passes_promotion_gate(models, champ_metrics, chal_metrics)

        if do_promote:
            _promote_staging(stage_dir, target_dir, tuple(order))

    run = MLTrainingRun.objects.create(
        trigger=trigger if trigger in MLTrainingRun.Trigger.values else MLTrainingRun.Trigger.MANUAL,
        models_trained=list(order),
        live_rows=ds_meta["live_rows"],
        synthetic_rows=ds_meta["synthetic_rows"],
        champion_metrics=champ_metrics,
        challenger_metrics=chal_metrics,
        live_test_metrics=live_slice_metrics,
        artifact_versions=versions,
        promoted=do_promote,
        notes=note,
        triggered_by=triggered_by,
    )
    logger.info("Live ML retrain #%s (%s): promoted=%s live_rows=%s — %s",
                run.pk, trigger, do_promote, ds_meta["live_rows"], note)
    return {
        "training_run_id": run.pk,
        "promoted": do_promote,
        "notes": note,
        "dataset": ds_meta,
        "versions": versions,
        "champion_metrics": champ_metrics,
        "challenger_metrics": chal_metrics,
        "live_test_metrics": live_slice_metrics,
    }


def evaluate_live_data(
    *,
    days: int | None = None,
    port: str | None = None,
    direction: str | None = None,
    limit: int = 500,
    record: bool = False,
    triggered_by=None,
) -> dict:
    """Run live-data evaluation directly on PostgreSQL records (not static CSVs),
    alongside zero-leakage Production Replay metrics from MLPredictionLog."""
    from customs.models import MLTrainingRun
    from customs.services import ml_monitoring
    from customs.services.config import get_setting

    live_df = lds.extract_live_data(
        include_unverified_hs=True, include_tariff_catalog=False,
        days=days, port=port, direction=direction, limit=limit,
    )
    hs_bundle, _ = common.load_bundle("hs")
    risk_bundle, _ = common.load_bundle("risk")
    clr_bundle, _ = common.load_bundle("clearance")
    threshold = get_setting("RISK_SCORE_INSPECTION_THRESHOLD")

    hs_verified_df = live_df[live_df["hs_verified"]] if not live_df.empty else live_df
    results = {
        "filters": {"days": days, "port": port, "direction": direction, "limit": limit},
        "live_rows": int(len(live_df)),
        "hs_all": evaluate_bundle_on_frame("hs", hs_bundle, live_df),
        "hs_verified": evaluate_bundle_on_frame("hs", hs_bundle, hs_verified_df),
        "risk": evaluate_bundle_on_frame("risk", risk_bundle, live_df, threshold=threshold),
        "clearance": evaluate_bundle_on_frame("clearance", clr_bundle, live_df, risk_bundle=risk_bundle),
        "production_replay": ml_monitoring.outcome_metrics(),
        "evaluated_at": timezone.now().isoformat(),
    }
    if record:
        MLTrainingRun.objects.create(
            trigger=MLTrainingRun.Trigger.LIVE_TEST,
            models_trained=list(MODELS),
            live_rows=int(len(live_df)),
            synthetic_rows=0,
            live_test_metrics={
                "hs_all": results["hs_all"],
                "hs_verified": results["hs_verified"],
                "risk": results["risk"],
                "clearance": results["clearance"],
            },
            artifact_versions={
                "hs": ((hs_bundle or {}).get("meta") or {}).get("version"),
                "risk": ((risk_bundle or {}).get("meta") or {}).get("version"),
                "clearance": ((clr_bundle or {}).get("meta") or {}).get("version"),
            },
            promoted=False,
            notes="Live DB evaluation run",
            triggered_by=triggered_by,
        )
    return results


def test_live_input(payload: dict, *, threshold: float | None = None) -> dict:
    """Immediate live-input testing across all 3 active models without writing a Shipment."""
    from customs.models import HSCode
    from customs.services.config import get_setting

    desc = (payload.get("product_description") or "").strip()
    hs_code = (payload.get("hs_code") or "").strip()
    value = float(payload.get("declared_value_inr") or 0)
    qty = float(payload.get("quantity") or 1)
    origin = (payload.get("origin_country") or "Japan").strip()
    port = (payload.get("port_of_entry") or "JNPT Nhava Sheva").strip()
    direction = (payload.get("direction") or "IMPORT").strip().upper()
    prior_flagged = int(payload.get("importer_prior_flagged_count") or 0)

    hs_meta = hs_suggester.suggest_with_meta(desc, top_k=5) if desc else {"suggestions": [], "source": "none", "model_version": None, "note": ""}
    if not hs_code and hs_meta["suggestions"]:
        hs_code = hs_meta["suggestions"][0]["hs_code"]

    hs_obj = HSCode.objects.filter(pk=hs_code).first() if hs_code else None
    is_restricted = bool(hs_obj.is_restricted) if hs_obj else bool(payload.get("is_restricted", False))

    if threshold is None:
        threshold = get_setting("RISK_SCORE_INSPECTION_THRESHOLD")
    risk_bundle, risk_status = common.load_bundle("risk")
    ref = risk_bundle["ref_tables"] if risk_bundle else {"by_hs": {}, "by_chapter": {}}
    feats = F.risk_feature_row([(hs_code or "00000000", value, max(qty, 1e-6), is_restricted)], origin, prior_flagged, ref)

    if risk_bundle is None:
        r_score = F.rule_based_score(feats)
        risk_out = {
            "risk_score": round(r_score, 4),
            "fraud_flag": r_score >= threshold,
            "calibrated_probability": None,
            "reasons": F.explain_risk(feats, {}),
            "model_version": "rule_based_fallback_v1",
            "is_fallback": True,
            "fallback_reason": risk_status["reason"],
            "features": feats,
        }
    else:
        x = risk_bundle["scaler"].transform(F.feature_vector(feats, risk_bundle["feature_names"]))
        raw = -risk_bundle["model"].decision_function(x)[0]
        r_score = float(np.searchsorted(risk_bundle["score_ref"], raw, side="right") / len(risk_bundle["score_ref"]))
        cal = float(risk_bundle["calibrator"].predict([r_score])[0]) if risk_bundle.get("calibrator") is not None else None
        risk_out = {
            "risk_score": round(r_score, 4),
            "fraud_flag": r_score >= threshold,
            "calibrated_probability": None if cal is None else round(cal, 4),
            "reasons": F.explain_risk(feats, risk_bundle.get("stats", {})),
            "model_version": risk_bundle["meta"]["version"],
            "is_fallback": False,
            "fallback_reason": "",
            "features": feats,
        }

    clr_bundle, clr_status = common.load_bundle("clearance")
    month = int(payload.get("month") or timezone.now().month)
    if clr_bundle is None:
        days = 3.0 + 4.0 * risk_out["risk_score"] + (2.0 if is_restricted else 0.0)
        eta_out = {
            "predicted_days": round(days, 1),
            "low": round(days * 0.7, 1),
            "high": round(days * 1.5, 1),
            "model_version": "heuristic_fallback_v1",
            "is_fallback": True,
            "fallback_reason": clr_status["reason"],
        }
    else:
        row = pd.DataFrame([{
            "port_of_entry": port, "origin_country": origin, "direction": direction,
            "is_restricted": float(is_restricted), "risk_score": float(risk_out["risk_score"]), "month": month,
        }])[clr.FEATURES]
        pred = max(float(clr_bundle["pipeline"].predict(row)[0]), clr.MIN_DAYS)
        q = float(clr_bundle["interval"]["q80"])
        if port not in clr_bundle["known_ports"] or origin not in clr_bundle["known_origins"]:
            q *= 1.5
        eta_out = {
            "predicted_days": round(pred, 1),
            "low": round(max(pred - q, clr.MIN_DAYS), 1),
            "high": round(pred + q, 1),
            "model_version": clr_bundle["meta"]["version"],
            "is_fallback": False,
            "fallback_reason": "",
        }

    return {
        "input_used": {
            "product_description": desc, "hs_code": hs_code, "declared_value_inr": value,
            "quantity": qty, "origin_country": origin, "port_of_entry": port,
            "direction": direction, "is_restricted": is_restricted,
        },
        "hs_suggestions": hs_meta,
        "risk": risk_out,
        "clearance_eta": eta_out,
    }
