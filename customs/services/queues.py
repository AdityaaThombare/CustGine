"""Work-queue definitions shared by the portals, API and background tasks."""
from datetime import timedelta

from django.db.models import Case, F, IntegerField, Value, When
from django.utils import timezone

from customs.models import Inspection, Shipment
from customs.services.config import get_setting

S = Shipment.Status


def overdue_cutoff():
    return timezone.now() - timedelta(days=get_setting("ASSESSMENT_SLA_DAYS"))


def overdue_shipments(qs=None):
    """Under assessment for longer than the SLA (time waiting on the trader is excluded)."""
    qs = qs if qs is not None else Shipment.objects.all()
    return qs.filter(status=S.UNDER_ASSESSMENT, created_at__lt=overdue_cutoff())


def prioritized(qs):
    """High-risk first, then by score, then oldest. Priority is for ordering
    work - it does not change what any shipment is entitled to."""
    return qs.annotate(
        _flag=Case(When(fraud_flag=True, then=Value(0)), default=Value(1), output_field=IntegerField())
    ).order_by("_flag", F("risk_score").desc(nulls_last=True), "created_at")


def officer_queue(unassigned_only=False):
    qs = Shipment.objects.filter(status=S.UNDER_ASSESSMENT).select_related("importer_exporter", "assigned_officer")
    if unassigned_only:
        qs = qs.filter(assigned_officer__isnull=True)
    return prioritized(qs)


def release_queue():
    return Shipment.objects.filter(status=S.DUTY_PAID).select_related("importer_exporter", "assigned_officer").order_by("updated_at")


def inspector_queue(user):
    from django.db.models import Q
    return (Inspection.objects.filter(result=Inspection.Result.PENDING)
            .filter(Q(inspector=user) | Q(inspector__isnull=True))
            .select_related("shipment", "shipment__importer_exporter", "inspector")
            .order_by("-shipment__fraud_flag", "created_at"))


def analyst_queue():
    """Open alerts: flagged shipments in non-terminal states with no review yet."""
    return (Shipment.objects.filter(fraud_flag=True)
            .exclude(status__in=[S.CLEARED, S.REJECTED])
            .filter(risk_reviews__isnull=True)
            .select_related("importer_exporter").order_by("-risk_score", "created_at"))
