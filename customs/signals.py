import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Declaration, Shipment

logger = logging.getLogger("customs.signals")


@receiver(post_save, sender=Declaration)
def submit_on_first_declaration(sender, instance: Declaration, created, **kwargs):
    """A shipment becomes 'under assessment' when its first commodity line is
    filed (this also covers clients that use the REST API step by step).
    ML screening is queued by the workflow service after the transaction
    commits, so it sees every line of the declaration."""
    if created and instance.shipment.status == Shipment.Status.FILED:
        from customs.services import workflow
        workflow.submit_for_assessment(instance.shipment)
