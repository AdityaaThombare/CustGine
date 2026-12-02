"""Officer, inspector and DRI-analyst workspaces."""
from datetime import timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q
from django.shortcuts import render
from django.utils import timezone
from django.views import View

from customs.ml import common as mlcommon
from customs.models import DutyAssessment, Inspection, RiskReview, Shipment, User
from customs.services import ml_monitoring, queues
from customs.services.config import get_setting
from portal.helpers import filter_shipments, paginate, shipments_csv
from portal.mixins import RoleRequiredMixin

R = User.Role
S = Shipment.Status


def _avg_days(qs):
    d = qs.filter(status=S.CLEARED, cleared_at__isnull=False).aggregate(
        a=Avg(ExpressionWrapper(F("cleared_at") - F("created_at"), output_field=DurationField())))["a"]
    return round(d.total_seconds() / 86400, 1) if d else None


def _ports():
    return Shipment.objects.values_list("port_of_entry", flat=True).distinct().order_by("port_of_entry")


class OfficerBase(RoleRequiredMixin):
    roles = (R.CUSTOMS_OFFICER,)


class OfficerHome(OfficerBase, View):
    def get(self, request):
        u = request.user
        all_ = Shipment.objects.all()
        pending = queues.officer_queue()
        kpis = [
            ("Pending assessments", pending.count(), "shipments under assessment"),
            ("Unassigned", pending.filter(assigned_officer__isnull=True).count(), "waiting to be claimed"),
            ("High-risk waiting", pending.filter(fraud_flag=True).count(), "flagged for priority review"),
            ("Overdue", queues.overdue_shipments().count(), f"older than {get_setting('ASSESSMENT_SLA_DAYS')} days"),
            ("My assessments", DutyAssessment.objects.filter(assessed_by=u).values("declaration__shipment").distinct().count(), "shipments I assessed"),
            ("Avg clearance (days)", _avg_days(all_) or "-", "filed to cleared"),
            ("Release queue", queues.release_queue().count(), "duty paid, awaiting release"),
        ]
        by_status = dict(all_.values_list("status").annotate(n=Count("id")))
        top = queues.prioritized(pending.filter(Q(assigned_officer=u) | Q(assigned_officer__isnull=True)))[:8]
        ctx = {"kpis": kpis, "top": top,
               "chart": {"labels": [dict(S.choices)[k] for k in by_status], "data": list(by_status.values())},
               "my_open": all_.filter(assigned_officer=u).exclude(status__in=[S.CLEARED, S.REJECTED]).count()}
        return render(request, "portal/officer/dashboard.html", ctx)


class OfficerQueue(OfficerBase, View):
    scope = "queue"
    title = "Assessment queue"

    def get_qs(self, request):
        qs = queues.officer_queue()
        if self.scope == "mine":
            qs = Shipment.objects.filter(assigned_officer=request.user).exclude(status__in=[S.CLEARED, S.REJECTED]) \
                .select_related("importer_exporter", "assigned_officer")
        elif self.scope == "release":
            qs = queues.release_queue()
        elif self.scope == "all":
            qs = Shipment.objects.select_related("importer_exporter", "assigned_officer")
        g = request.GET
        if g.get("age") and g["age"].isdigit():
            qs = qs.filter(created_at__lt=timezone.now() - timedelta(days=int(g["age"])))
        if g.get("assigned") == "none":
            qs = qs.filter(assigned_officer__isnull=True)
        return qs

    def get(self, request):
        qs = self.get_qs(request)
        if self.scope in ("all",) or any(request.GET.get(k) for k in ("q", "status", "port", "origin", "direction", "risk", "risk_min", "sort")):
            qs = filter_shipments(request, qs, staff=True)
        if request.GET.get("export") == "csv":
            return shipments_csv(qs, f"officer-{self.scope}.csv", staff=True)
        page, qstr = paginate(request, qs)
        return render(request, "portal/officer/list.html", {
            "page": page, "qstr": qstr, "title": self.title, "scope": self.scope, "params": request.GET,
            "ports": _ports(), "statuses": Shipment.Status.choices, "sla_cutoff": queues.overdue_cutoff(),
            "sorts": ["newest", "oldest", "ref", "status", "port", "risk"],
        })


class OfficerMine(OfficerQueue):
    scope, title = "mine", "My cases"


class OfficerRelease(OfficerQueue):
    scope, title = "release", "Release queue"


class OfficerAll(OfficerQueue):
    scope, title = "all", "All shipments"


# ------------------------------------------------------------------ inspector
class InspectorBase(RoleRequiredMixin):
    roles = (R.INSPECTOR,)


class InspectorHome(InspectorBase, View):
    def get(self, request):
        u = request.user
        mine = Inspection.objects.filter(inspector=u)
        kpis = [
            ("Open queue", queues.inspector_queue(u).count(), "assigned to me or unassigned"),
            ("Assigned to me", mine.filter(result="PENDING").count(), "pending"),
            ("Scheduled", mine.filter(result="PENDING", scheduled_for__isnull=False).count(), "with a date"),
            ("Completed", mine.exclude(result="PENDING").count(), "all time"),
            ("Passed", mine.filter(result="PASS").count(), ""),
            ("Failed", mine.filter(result="FAIL").count(), ""),
        ]
        counts = dict(mine.values_list("result").annotate(n=Count("id")))
        return render(request, "portal/inspector/dashboard.html", {
            "kpis": kpis, "next": queues.inspector_queue(u)[:6],
            "chart": {"labels": list(counts), "data": list(counts.values())}})


class InspectorQueue(InspectorBase, View):
    def get(self, request):
        qs = queues.inspector_queue(request.user)
        t = request.GET.get("type")
        if t in Inspection.InspectionType.values:
            qs = qs.filter(inspection_type=t)
        if request.GET.get("mine"):
            qs = qs.filter(inspector=request.user)
        page, qstr = paginate(request, qs)
        return render(request, "portal/inspector/queue.html", {"page": page, "qstr": qstr, "types": Inspection.InspectionType.choices, "params": request.GET})


class InspectorHistory(InspectorBase, View):
    def get(self, request):
        qs = Inspection.objects.filter(inspector=request.user).exclude(result="PENDING").select_related("shipment").order_by("-inspected_at")
        if request.GET.get("result") in ("PASS", "FAIL"):
            qs = qs.filter(result=request.GET["result"])
        page, qstr = paginate(request, qs)
        return render(request, "portal/inspector/history.html", {"page": page, "qstr": qstr, "params": request.GET})


# -------------------------------------------------------------------- analyst
class AnalystBase(RoleRequiredMixin):
    roles = (R.DRI_ANALYST,)


class AnalystHome(AnalystBase, View):
    def get(self, request):
        thr = get_setting("RISK_SCORE_INSPECTION_THRESHOLD")
        flagged = Shipment.objects.filter(fraud_flag=True)
        open_alerts = queues.analyst_queue()
        reviews = RiskReview.objects.all()
        dec = dict(reviews.values_list("decision").annotate(n=Count("id")))
        kpis = [
            ("Open alerts", open_alerts.count(), "flagged, not yet reviewed"),
            ("Reviewed", reviews.count(), "analyst decisions"),
            ("Flagged (all)", flagged.count(), f"score >= {thr:.2f}"),
            ("Recommended inspection", dec.get("ESCALATE_INSPECTION", 0), ""),
            ("Explained / cleared", dec.get("FALSE_POSITIVE", 0), "no further concern"),
            ("Referred", dec.get("REFER_INVESTIGATION", 0), "for further enquiry"),
        ]
        hist = [0] * 10
        for sc in Shipment.objects.filter(risk_score__isnull=False).values_list("risk_score", flat=True):
            hist[min(int(sc * 10), 9)] += 1
        return render(request, "portal/analyst/dashboard.html", {
            "kpis": kpis, "top": open_alerts[:8], "threshold": thr,
            "chart": {"labels": [f"{i/10:.1f}-{(i+1)/10:.1f}" for i in range(10)], "data": hist}})


class AnalystQueue(AnalystBase, View):
    def get(self, request):
        qs = queues.analyst_queue()
        g = request.GET
        if g.get("origin"):
            qs = qs.filter(origin_country__icontains=g["origin"])
        if g.get("port"):
            qs = qs.filter(port_of_entry=g["port"])
        if g.get("status") in Shipment.Status.values:
            qs = qs.filter(status=g["status"])
        try:
            if g.get("risk_min"):
                qs = qs.filter(risk_score__gte=float(g["risk_min"]))
        except ValueError:
            pass
        page, qstr = paginate(request, qs)
        return render(request, "portal/analyst/queue.html", {"page": page, "qstr": qstr, "ports": _ports(),
                                                             "statuses": Shipment.Status.choices, "params": g})


class AnalystReviewed(AnalystBase, View):
    def get(self, request):
        qs = RiskReview.objects.select_related("shipment", "analyst")
        if request.GET.get("decision") in RiskReview.Decision.values:
            qs = qs.filter(decision=request.GET["decision"])
        page, qstr = paginate(request, qs)
        return render(request, "portal/analyst/reviewed.html", {"page": page, "qstr": qstr, "decisions": RiskReview.Decision.choices, "params": request.GET})


def model_context():
    """Everything the model-performance pages show (analyst + admin)."""
    reports = {k: mlcommon.read_report(k) for k in mlcommon.BUNDLE_FILES}
    from customs.ml import health
    return {
        "reports": reports, "manifest": mlcommon.read_manifest(), "artifact_health": health.check_all(),
        "outcomes": ml_monitoring.outcome_metrics(), "monitor": ml_monitoring.monitoring_summary(),
        "labels": mlcommon.MODEL_LABELS,
    }


class AnalystModels(AnalystBase, View):
    def get(self, request):
        return render(request, "portal/models.html", {**model_context(), "base": "portal/base.html", "scope": "analyst"})
