"""Prediction logging, outcome back-filling and monitoring summaries.

Feedback loop implemented here:
  shipment filed -> features built -> predictions logged (model + version)
  -> reviewer/inspector acts -> observed outcome written to `actual_outcome`
  -> summaries below compare predictions with outcomes.

Nothing here retrains or redeploys a model. Retraining is an explicit,
operator-run step (`manage.py ml_train`, then `ml_check_artifacts`).
"""
import math
from datetime import timedelta

from django.db.models import Count
from django.utils import timezone

from customs.ml import common
from customs.models import MLPredictionLog, Shipment, TaskRun

M = MLPredictionLog.ModelName


def log_prediction(model_name, shipment, input_features, predicted_value, version, *,
                   is_fallback=False, latency_ms=None, actual_outcome=None):
    return MLPredictionLog.objects.create(
        model_name=model_name, shipment=shipment, input_features=input_features,
        predicted_value=predicted_value, model_version=version, is_fallback=is_fallback,
        latency_ms=latency_ms, actual_outcome=actual_outcome,
    )


# --------------------------- HS suggestion -----------------------------------
def record_hs_suggestion(shipment, declaration):
    from customs.ml import hs_suggester
    meta = hs_suggester.suggest_with_meta(declaration.product_description, top_k=5)
    sugg = meta["suggestions"]
    codes = [s["hs_code"] for s in sugg]
    top = sugg[0] if sugg else None
    declaration.suggested_hs_code = top["hs_code"] if top else ""
    declaration.suggestion_confidence = top["confidence"] if top else None
    declaration.save(update_fields=["suggested_hs_code", "suggestion_confidence"])
    selected = declaration.hs_code_id
    log_prediction(
        M.HS_SUGGESTER, shipment, {"product_description": declaration.product_description, "declaration_id": declaration.pk},
        {"top": codes, "confidences": [s["confidence"] for s in sugg], "source": meta["source"]},
        meta["model_version"] or "keyword_fallback", is_fallback=meta["source"] != "model",
        latency_ms=meta["latency_ms"],
        actual_outcome={"declaration_id": declaration.pk, "selected_hs_code": selected,
                        "match_top1": bool(codes) and codes[0] == selected,
                        "match_top3": selected in codes[:3]},
    )


def record_hs_final(declaration, final_code):
    """Officer reclassification: store what the customs officer finally decided."""
    log = (MLPredictionLog.objects.filter(model_name=M.HS_SUGGESTER, shipment=declaration.shipment,
                                          input_features__declaration_id=declaration.pk)
           .order_by("-predicted_at").first())
    if not log:
        return
    out = dict(log.actual_outcome or {})
    top = (log.predicted_value or {}).get("top", [])
    out.update(final_hs_code=final_code, final_match_top1=bool(top) and top[0] == final_code,
               final_match_top3=final_code in top[:3])
    log.actual_outcome = out
    log.save(update_fields=["actual_outcome"])


# --------------------------- outcomes ----------------------------------------
def record_inspection_outcome(shipment, result):
    log = (MLPredictionLog.objects.filter(shipment=shipment, model_name=M.RISK_SCORER)
           .order_by("-predicted_at").first())
    if log:
        log.actual_outcome = {"inspection_result": result}
        log.save(update_fields=["actual_outcome"])


def record_clearance_outcome(shipment):
    if not shipment.cleared_at:
        return
    days = (shipment.cleared_at - shipment.created_at).total_seconds() / 86400.0
    log = (MLPredictionLog.objects.filter(shipment=shipment, model_name=M.CLEARANCE_ETA)
           .order_by("-predicted_at").first())
    if log:
        log.actual_outcome = {"actual_days": round(days, 3)}
        log.save(update_fields=["actual_outcome"])


# --------------------------- summaries ---------------------------------------
def _pct(sorted_vals, p):
    if not sorted_vals:
        return None
    return sorted_vals[min(len(sorted_vals) - 1, int(math.ceil(p * len(sorted_vals))) - 1)]


def outcome_metrics():
    """Live metrics from logged predictions that now have an observed outcome."""
    risk = list(MLPredictionLog.objects.filter(model_name=M.RISK_SCORER, actual_outcome__isnull=False)
                .values_list("predicted_value", "actual_outcome"))
    tp = fp = fn = tn = 0
    for pv, ao in risk:
        flagged = bool(pv.get("fraud_flag"))
        failed = ao.get("inspection_result") == "FAIL"
        tp += flagged and failed; fp += flagged and not failed
        fn += (not flagged) and failed; tn += (not flagged) and (not failed)
    eta = list(MLPredictionLog.objects.filter(model_name=M.CLEARANCE_ETA, actual_outcome__isnull=False)
               .values_list("predicted_value", "actual_outcome"))
    errs = [abs(pv["predicted_days"] - ao["actual_days"]) for pv, ao in eta if "predicted_days" in pv and "actual_days" in ao]
    hs = list(MLPredictionLog.objects.filter(model_name=M.HS_SUGGESTER, actual_outcome__isnull=False)
              .values_list("actual_outcome", flat=True))
    user_hs = [o for o in hs if "selected_hs_code" in o]
    officer_hs = [o for o in hs if "final_hs_code" in o]
    return {
        "risk": {
            "labelled": len(risk), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision_denominator": tp + fp, "recall_denominator": tp + fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "caveat": ("Inspected shipments are a selected, biased sample (flagged shipments are inspected far more "
                       "often than unflagged ones). An inspection FAIL is not proof of fraud."),
        },
        "clearance": {
            "labelled": len(errs),
            "mae_days": sum(errs) / len(errs) if errs else None,
            "rmse_days": math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else None,
        },
        "hs": {
            "labelled": len(hs),
            "user_labelled": len(user_hs),
            "user_top1_agreement": sum(1 for o in user_hs if o.get("match_top1")) / len(user_hs) if user_hs else None,
            "user_top3_agreement": sum(1 for o in user_hs if o.get("match_top3")) / len(user_hs) if user_hs else None,
            "officer_labelled": len(officer_hs),
            "officer_top1_agreement": sum(1 for o in officer_hs if o.get("final_match_top1")) / len(officer_hs) if officer_hs else None,
            "officer_top3_agreement": sum(1 for o in officer_hs if o.get("final_match_top3")) / len(officer_hs) if officer_hs else None,
            "officer_corrections": sum(1 for o in officer_hs if o["final_hs_code"] != o.get("selected_hs_code")),
        },
    }


def monitoring_summary(days: int = 30):
    since = timezone.now() - timedelta(days=days)
    scored_states = [s for s in Shipment.Status.values if s != Shipment.Status.FILED]
    unscored = (Shipment.objects.filter(status__in=scored_states, risk_score__isnull=True, declarations__isnull=False)
                .distinct().count())
    per_model = []
    for name, label in M.choices:
        qs = MLPredictionLog.objects.filter(model_name=name, predicted_at__gte=since)
        total = qs.count()
        lat = sorted(qs.exclude(latency_ms__isnull=True).values_list("latency_ms", flat=True))
        per_model.append({
            "model": name, "label": label, "predictions": total,
            "fallback": qs.filter(is_fallback=True).count(),
            "avg_latency_ms": sum(lat) / len(lat) if lat else None, "p95_latency_ms": _pct(lat, 0.95),
            "versions": list(qs.values("model_version").annotate(n=Count("id")).order_by("-n")),
        })
    failures = TaskRun.objects.filter(status=TaskRun.Status.FAILURE, started_at__gte=since)
    return {
        "window_days": days, "unscored_shipments": unscored, "models": per_model,
        "task_failures": failures.count(), "recent_failures": list(failures[:10]),
        "drift": feature_drift(),
    }


def feature_drift(n_recent: int = 200):
    """Compares recent RISK_SCORER input features with the training
    distribution stored in the artifact (z-score of the recent mean)."""
    bundle, status = common.load_bundle("risk")
    if bundle is None:
        return {"available": False, "reason": status["reason"], "features": []}
    recent = list(MLPredictionLog.objects.filter(model_name=M.RISK_SCORER, is_fallback=False)
                  .order_by("-predicted_at").values_list("input_features", flat=True)[:n_recent])
    if len(recent) < 20:
        return {"available": False, "reason": f"only {len(recent)} recent predictions (need 20)", "features": []}
    rows = []
    for f, st in bundle["stats"].items():
        vals = [r[f] for r in recent if f in r]
        if not vals:
            continue
        mean = sum(vals) / len(vals)
        z = (mean - st["mean"]) / ((st["std"] or 1.0) / math.sqrt(len(vals)))
        rows.append({"feature": f, "train_mean": st["mean"], "recent_mean": mean, "z": z, "drifted": abs(z) > 4})
    return {"available": True, "n": len(recent), "features": rows}
