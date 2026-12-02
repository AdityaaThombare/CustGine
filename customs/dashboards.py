"""Statistics endpoints (/api/statistics/...). Every aggregate is computed over
the caller's visible shipments, so an importer sees only their organisation's
figures and staff see the roles' scope. Risk statistics are staff-only."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from customs.models import DutyAssessment, Declaration, Inspection, Payment, Shipment
from customs.permissions import IsAnyRole, IsOfficerOrAnalystOrAdmin
from customs.services import access
from customs.services.config import get_setting

S = Shipment.Status


@api_view(["GET"])
@permission_classes([IsAnyRole])
def shipment_statistics(request):
    """GET /api/statistics/shipments/"""
    qs = access.visible_shipments(request.user)
    today = timezone.now().date()
    last_30 = today - timedelta(days=30)
    total = qs.count()
    cleared = qs.filter(status=S.CLEARED).count()
    pending = qs.filter(status__in=[S.FILED, S.UNDER_ASSESSMENT, S.MORE_INFO_REQUIRED, S.INSPECTION_PENDING, S.DUTY_PENDING, S.DUTY_PAID]).count()
    by_status = list(qs.values("status").annotate(count=Count("id")))
    total_value = Declaration.objects.filter(shipment__in=qs.values("pk")).aggregate(t=Sum("declared_value_inr"))["t"] or Decimal("0")
    counts = {r["day"]: r["count"] for r in
              qs.filter(created_at__date__gte=last_30).annotate(day=TruncDate("created_at")).values("day").annotate(count=Count("id")) if r["day"]}
    daily = [{"date": (today - timedelta(days=i)).isoformat(), "count": counts.get(today - timedelta(days=i), 0)} for i in range(29, -1, -1)]
    return Response({
        "total": total, "total_shipments": total, "today": qs.filter(created_at__date=today).count(),
        "cleared": cleared, "cleared_shipments": cleared, "pending": pending,
        "clearance_rate": round(cleared / total * 100, 1) if total else 0,
        "total_value": str(total_value), "by_status": by_status, "status_breakdown": by_status, "daily": daily,
    })


@api_view(["GET"])
@permission_classes([IsOfficerOrAnalystOrAdmin])
def risk_analytics(request):
    """GET /api/statistics/risk/ - staff only (importers never see risk data)."""
    qs = access.visible_shipments(request.user)
    thr = get_setting("RISK_SCORE_INSPECTION_THRESHOLD")
    mid = round(thr * 0.55, 3)
    bands = [("LOW", Q(risk_score__lt=mid)), ("MEDIUM", Q(risk_score__gte=mid, risk_score__lt=thr)), ("HIGH", Q(risk_score__gte=thr))]
    dist = []
    for name, cond in bands:
        sub = qs.filter(cond)
        dist.append({"risk_category": name, "count": sub.count(), "avg_score": round(float(sub.aggregate(a=Avg("risk_score"))["a"] or 0), 3)})
    c = {d["risk_category"]: d["count"] for d in dist}
    return Response({
        "low": c["LOW"], "medium": c["MEDIUM"], "high": c["HIGH"], "flagged": qs.filter(fraud_flag=True).count(),
        "risk_distribution": dist, "high_risk_shipments": c["HIGH"], "threshold": thr,
        "average_risk_score": float(qs.aggregate(a=Avg("risk_score"))["a"] or 0),
    })


@api_view(["GET"])
@permission_classes([IsAnyRole])
def payment_analytics(request):
    """GET /api/statistics/payments/ - sandbox payments only; scoped."""
    pay = Payment.objects.filter(shipment__in=access.visible_shipments(request.user).values("pk"))
    rows = pay.values("status").annotate(total=Sum("amount_inr"), count=Count("id"))
    return Response({
        "payment_breakdown": [{"status": p["status"], "total": str(p["total"] or 0), "count": p["count"]} for p in rows],
        "total_amount": str(pay.aggregate(t=Sum("amount_inr"))["t"] or Decimal("0")),
        "total_collected": str(pay.filter(status=Payment.PaymentStatus.COMPLETED).aggregate(t=Sum("amount_inr"))["t"] or Decimal("0")),
        "sandbox": True,
    })


@api_view(["GET"])
@permission_classes([IsAnyRole])
def inspection_analytics(request):
    """GET /api/statistics/inspections/"""
    ins = access.visible_inspections(request.user)
    total = ins.count()
    passed = ins.filter(result=Inspection.Result.PASS_).count()
    return Response({
        "result_breakdown": list(ins.values("result").annotate(count=Count("id"))),
        "total_inspections": total, "pass_rate": (passed / total * 100) if total else 0,
    })


@api_view(["GET"])
@permission_classes([IsAnyRole])
def performance_metrics(request):
    """GET /api/statistics/performance/"""
    qs = access.visible_shipments(request.user)
    today = timezone.now().date()
    d7, d30 = today - timedelta(days=7), today - timedelta(days=30)
    weekly = qs.filter(created_at__date__gte=d7).count()
    weekly_cleared = qs.filter(status=S.CLEARED, cleared_at__date__gte=d7).count()
    monthly_duty = DutyAssessment.objects.filter(declaration__shipment__in=qs.filter(created_at__date__gte=d30).values("pk")).aggregate(t=Sum("duty_amount_inr"))["t"] or Decimal("0")
    avg_days = qs.filter(predicted_clearance_days__isnull=False).aggregate(a=Avg("predicted_clearance_days"))["a"]
    return Response({
        "avg_days": round(float(avg_days), 1) if avg_days is not None else None,
        "weekly": {"shipments": weekly, "cleared": weekly_cleared, "clearance_rate": (weekly_cleared / weekly * 100) if weekly else 0},
        "monthly": {"shipments": qs.filter(created_at__date__gte=d30).count(), "total_duty": str(monthly_duty)},
    })
