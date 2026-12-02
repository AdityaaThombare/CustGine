"""ML screening of a filed shipment (run by the Celery task).

Produces the risk score + reasons and the clearance-time estimate, stores them
on the shipment, logs every prediction with its model version, and tells the
people who need to know. It deliberately does NOT move the shipment through the
workflow: routing to inspection or to duty is a human officer decision, and a
score never rejects or clears anything.
"""
import logging

from django.db import transaction

from customs.db import set_db_actor
from customs.ml import clearance_predictor, risk_model
from customs.models import MLPredictionLog, RiskReview, Shipment, ShipmentEvent, User
from customs.services import ml_monitoring
from customs.services.config import get_setting
from customs.services.notifications import notify, notify_role

logger = logging.getLogger("customs.ml")


def clear_shipment_predictions(shipment):
    """Clear stored ML predictions when a shipment no longer has any declarations."""
    shipment.risk_score = None
    shipment.fraud_flag = False
    shipment.risk_reasons = []
    shipment.predicted_clearance_days = None
    shipment.predicted_clearance_low = None
    shipment.predicted_clearance_high = None
    shipment.save(update_fields=[
        "risk_score", "fraud_flag", "risk_reasons",
        "predicted_clearance_days", "predicted_clearance_low", "predicted_clearance_high", "updated_at",
    ])
    return shipment


def analyze_shipment(shipment_id: int):
    with transaction.atomic():
        set_db_actor("system:ml")
        shipment = (Shipment.objects.select_for_update(of=("self",)).select_related("importer_exporter", "assigned_officer")
                    .filter(pk=shipment_id).first())
        if shipment is None:
            logger.warning("analyze_shipment: shipment %s not found", shipment_id)
            return None
        if shipment.status in (Shipment.Status.CLEARED, Shipment.Status.REJECTED):
            return shipment
        if not shipment.declarations.exists():
            clear_shipment_predictions(shipment)
            logger.info("Shipment %s has no declarations - cleared stored predictions.", shipment.shipment_ref)
            return shipment

        threshold = get_setting("RISK_SCORE_INSPECTION_THRESHOLD")
        risk = risk_model.score_shipment(shipment, threshold=threshold)
        eta = clearance_predictor.predict_clearance_days(shipment, risk["risk_score"], threshold)

        cleared_by_analyst = shipment.risk_reviews.filter(decision=RiskReview.Decision.FALSE_POSITIVE).exists()
        flag = bool(risk["fraud_flag"]) and not cleared_by_analyst
        newly_flagged = flag and not shipment.fraud_flag

        shipment.risk_score = risk["risk_score"]
        shipment.fraud_flag = flag
        shipment.risk_reasons = risk["reasons"]
        shipment.predicted_clearance_days = eta["predicted_days"]
        shipment.predicted_clearance_low = eta["low"]
        shipment.predicted_clearance_high = eta["high"]
        shipment.save(update_fields=["risk_score", "fraud_flag", "risk_reasons", "predicted_clearance_days",
                                     "predicted_clearance_low", "predicted_clearance_high", "updated_at"])

        ml_monitoring.log_prediction(
            MLPredictionLog.ModelName.RISK_SCORER, shipment, risk["features"],
            {"risk_score": risk["risk_score"], "fraud_flag": flag, "threshold": threshold,
             "calibrated_probability": risk["calibrated_probability"], "reasons": risk["reasons"],
             "analyst_cleared": cleared_by_analyst},
            risk["model_version"], is_fallback=risk["is_fallback"], latency_ms=risk["latency_ms"])
        ml_monitoring.log_prediction(
            MLPredictionLog.ModelName.CLEARANCE_ETA, shipment,
            {"risk_score": risk["risk_score"], "port_of_entry": shipment.port_of_entry,
             "origin_country": shipment.origin_country, "direction": shipment.direction},
            {"predicted_days": eta["predicted_days"], "low": eta["low"], "high": eta["high"]},
            eta["model_version"], is_fallback=eta["is_fallback"], latency_ms=eta["latency_ms"])

        ShipmentEvent.objects.create(
            shipment=shipment, kind=ShipmentEvent.Kind.ML_ANALYSIS, actor=None,
            message="Automated screening and clearance-time estimate completed.")
        ShipmentEvent.objects.create(
            shipment=shipment, kind=ShipmentEvent.Kind.ML_ANALYSIS, actor=None, is_internal=True,
            message=(f"Risk score {risk['risk_score']:.2f} ({risk['model_version']}"
                     f"{', FALLBACK' if risk['is_fallback'] else ''}); "
                     + ("flagged high-risk for review - advisory only." if flag else "not flagged.")))

        if newly_flagged:
            recipients = [shipment.assigned_officer] if shipment.assigned_officer else []
            recipients += list(User.objects.filter(role=User.Role.DRI_ANALYST, is_active=True))
            notify(recipients, f"High-risk flag on {shipment.shipment_ref}",
                   f"Risk score {risk['risk_score']:.2f}. This is a prompt for review, not a finding.", shipment, "WARNING")
            if not shipment.assigned_officer:
                notify_role(User.Role.CUSTOMS_OFFICER, f"High-risk flag on {shipment.shipment_ref}",
                            "Prioritise for assessment.", shipment, "WARNING")
    logger.info("Shipment %s scored: risk=%.3f flag=%s eta=%.1fd (%s)", shipment.shipment_ref,
                risk["risk_score"], flag, eta["predicted_days"], risk["model_version"])
    return shipment
