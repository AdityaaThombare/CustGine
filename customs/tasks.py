import logging

from celery import shared_task
from django.conf import settings
from django.db import transaction

logger = logging.getLogger("customs.ml")


@shared_task(
    name="customs.score_shipment_risk",
    autoretry_for=(Exception,),
    max_retries=3,
    retry_backoff=True,
    retry_jitter=True,
)
def score_shipment_risk_task(shipment_id: int):
    """Runs risk scoring + clearance-time prediction for a shipment, writes
    the results back, logs the prediction for later accuracy tracking, and
    auto-routes the shipment to INSPECTION_PENDING or DUTY_PENDING.

    Run async via Celery so filing a declaration never blocks on model
    inference (important for a customs system under real submission load).
    """
    from customs.models import Shipment, MLPredictionLog
    from customs.ml import risk_model, clearance_predictor

    with transaction.atomic():
        try:
            shipment = Shipment.objects.select_for_update().get(id=shipment_id)
        except Shipment.DoesNotExist:
            logger.warning("score_shipment_risk_task: shipment %s not found", shipment_id)
            return

        if not shipment.declarations.exists():
            logger.info("Shipment %s has no declarations yet — skipping scoring.", shipment.shipment_ref)
            return

        threshold = getattr(settings, "RISK_SCORE_INSPECTION_THRESHOLD", 0.65)
        risk_result = risk_model.score_shipment(shipment, threshold=threshold)
        clearance_result = clearance_predictor.predict_clearance_days(shipment, risk_result["risk_score"])

        shipment.risk_score = risk_result["risk_score"]
        shipment.fraud_flag = risk_result["fraud_flag"]
        shipment.predicted_clearance_days = clearance_result["predicted_days"]

        # Auto-routing — only valid from UNDER_ASSESSMENT; the actual hard
        # guarantee that illegal transitions are impossible lives in the DB
        # trigger layer (sql/triggers_and_constraints.sql), this is just the
        # "happy path" application-level routing.
        if shipment.status == Shipment.Status.UNDER_ASSESSMENT:
            shipment.status = (
                Shipment.Status.INSPECTION_PENDING if risk_result["fraud_flag"]
                else Shipment.Status.DUTY_PENDING
            )
        shipment.save()

        MLPredictionLog.objects.create(
            model_name=MLPredictionLog.ModelName.RISK_SCORER,
            shipment=shipment,
            input_features=risk_result["features"],
            predicted_value={"risk_score": risk_result["risk_score"], "fraud_flag": risk_result["fraud_flag"]},
            model_version=risk_result["model_version"],
        )
        MLPredictionLog.objects.create(
            model_name=MLPredictionLog.ModelName.CLEARANCE_ETA,
            shipment=shipment,
            input_features={"risk_score": risk_result["risk_score"]},
            predicted_value={"predicted_days": clearance_result["predicted_days"]},
            model_version=clearance_result["model_version"],
        )

    logger.info(
        "Shipment %s scored: risk=%.3f fraud_flag=%s eta_days=%.1f -> status=%s",
        shipment.shipment_ref, risk_result["risk_score"], risk_result["fraud_flag"],
        clearance_result["predicted_days"], shipment.status,
    )


@shared_task(name="customs.backfill_ml_outcome")
def backfill_ml_outcome_task(shipment_id: int):
    """Once an inspection result is known, backfill it as `actual_outcome`
    on the most recent RISK_SCORER prediction for this shipment, so
    precision/recall can be computed later (see model_accuracy view)."""
    from customs.models import Shipment, MLPredictionLog, Inspection

    try:
        shipment = Shipment.objects.get(id=shipment_id)
    except Shipment.DoesNotExist:
        return

    last_inspection = shipment.inspections.order_by("-inspected_at").first()
    if not last_inspection or last_inspection.result == Inspection.Result.PENDING:
        return

    prediction = (
        MLPredictionLog.objects
        .filter(shipment=shipment, model_name=MLPredictionLog.ModelName.RISK_SCORER)
        .order_by("-predicted_at")
        .first()
    )
    if prediction:
        prediction.actual_outcome = {"inspection_result": last_inspection.result}
        prediction.save(update_fields=["actual_outcome"])
