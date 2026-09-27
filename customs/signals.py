import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Declaration, Shipment, Inspection
from .tasks import score_shipment_risk_task, backfill_ml_outcome_task

logger = logging.getLogger("customs.signals")


@receiver(post_save, sender=Declaration)
def trigger_risk_scoring_on_declaration(sender, instance: Declaration, created, **kwargs):
    """As soon as a declaration is filed against a shipment, kick off async
    ML risk scoring. Using Celery (.delay) means the HTTP request that
    created the declaration returns immediately — inference happens in the
    background and updates the shipment a moment later."""
    if created:
        shipment = instance.shipment
        if shipment.status == Shipment.Status.FILED:
            shipment.status = Shipment.Status.UNDER_ASSESSMENT
            shipment.save(update_fields=["status", "updated_at"])
        logger.info("Declaration created for %s — queuing risk scoring task", shipment.shipment_ref)
        try:
            score_shipment_risk_task.delay(shipment.id)
        except Exception as e:
            logger.warning("Celery not available, running synchronously: %s", e)
            score_shipment_risk_task(shipment.id)


@receiver(post_save, sender=Inspection)
def backfill_outcome_on_inspection_result(sender, instance: Inspection, created, **kwargs):
    """When an inspector records a PASS/FAIL result, feed it back to the ML
    prediction log so model accuracy can be tracked over time, and route the
    shipment onward per the workflow (DB trigger enforces the hard rule;
    this just sets the happy-path status)."""
    if instance.result == Inspection.Result.PENDING:
        return

    shipment = instance.shipment
    if instance.result == Inspection.Result.PASS_ and shipment.status == Shipment.Status.INSPECTION_PENDING:
        shipment.status = Shipment.Status.DUTY_PENDING
        shipment.save(update_fields=["status", "updated_at"])
    elif instance.result == Inspection.Result.FAIL:
        shipment.status = Shipment.Status.REJECTED
        shipment.save(update_fields=["status", "updated_at"])

    try:
        backfill_ml_outcome_task.delay(shipment.id)
    except Exception as e:
        logger.warning("Celery not available, running synchronously: %s", e)
        backfill_ml_outcome_task(shipment.id)
