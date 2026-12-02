"""Administrator workspace: users, organisations, reference data, workload,
analytics, validated settings, audit log, system health, ML models, reports."""
import json
from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import TruncDate, TruncMonth
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from customs.models import (
    AuditLog, DutyAssessment, HSCode, Inspection, Organization, Port, Shipment, TaskRun, User,
)
from customs.services import ml_monitoring, workflow
from customs.services.config import all_settings, set_setting
from customs.services.queues import overdue_shipments
from customs.usage_demo import _serialize
from customs.usage_demo_service import UsageDemoError, control_session, current_session, start_session
from portal import forms as PF
from portal.helpers import csv_response, paginate
from portal.mixins import RoleRequiredMixin
from portal.views.staff import model_context

R = User.Role
S = Shipment.Status

PERMISSION_MATRIX = [
    ("File shipments & declarations", {"IMPORTER": "imports", "EXPORTER": "exports", "IMPORTER_EXPORTER": "both"}),
    ("View own organisation's shipments", {"IMPORTER": "imports", "EXPORTER": "exports", "IMPORTER_EXPORTER": "both"}),
    ("Upload documents / respond to requests / pay (sandbox)", {"IMPORTER": "yes", "EXPORTER": "yes", "IMPORTER_EXPORTER": "yes"}),
    ("View all shipments", {"CUSTOMS_OFFICER": "yes", "DRI_ANALYST": "yes", "ADMIN": "yes"}),
    ("View risk score, reasons, ML logs", {"CUSTOMS_OFFICER": "score+reasons", "DRI_ANALYST": "yes", "ADMIN": "yes"}),
    ("Assess duty, route, request info, reject, release", {"CUSTOMS_OFFICER": "yes"}),
    ("Review / accept documents", {"CUSTOMS_OFFICER": "yes"}),
    ("Assign officers", {"CUSTOMS_OFFICER": "own cases", "ADMIN": "yes"}),
    ("Inspection queue, record pass/fail, attach evidence", {"INSPECTOR": "yes"}),
    ("Assign / schedule inspections", {"CUSTOMS_OFFICER": "yes", "INSPECTOR": "claim", "ADMIN": "yes"}),
    ("Risk review decisions", {"DRI_ANALYST": "yes"}),
    ("Model performance pages", {"DRI_ANALYST": "yes", "ADMIN": "yes"}),
    ("Manage users, organisations, ports, tariff, settings", {"ADMIN": "yes"}),
    ("Audit log, system health, reports", {"ADMIN": "yes"}),
]


class AdminBase(RoleRequiredMixin):
    roles = (R.ADMIN,)


def _days(qs):
    d = qs.filter(status=S.CLEARED, cleared_at__isnull=False).aggregate(
        a=Avg(ExpressionWrapper(F("cleared_at") - F("created_at"), output_field=DurationField())))["a"]
    return round(d.total_seconds() / 86400, 1) if d else None


class Home(AdminBase, View):
    def get(self, request):
        return render(request, "portal/admin/dashboard.html", dashboard_payload())


def dashboard_payload():
    sh = Shipment.objects.all()
    revenue = DutyAssessment.objects.filter(declaration__shipment__status=S.CLEARED).aggregate(
        d=Sum("duty_amount_inr"), i=Sum("igst_amount_inr"))
    mon = ml_monitoring.monitoring_summary(7)
    return {
        "kpis": [
            ("Shipments", sh.count(), f"{sh.filter(direction='IMPORT').count()} imports / {sh.filter(direction='EXPORT').count()} exports"),
            ("In progress", sh.exclude(status__in=[S.CLEARED, S.REJECTED]).count(), ""),
            ("Cleared", sh.filter(status=S.CLEARED).count(), f"avg {_days(sh) or '-'} days"),
            ("Duty + IGST (cleared)", f"INR {((revenue['d'] or 0) + (revenue['i'] or 0)):,.0f}", "sandbox payments"),
            ("Overdue", overdue_shipments().count(), "past assessment SLA"),
            ("High-risk flagged", sh.filter(fraud_flag=True).count(), ""),
            ("Active users", User.objects.filter(is_active=True).count(), f"{Organization.objects.count()} organisations"),
            ("Task failures (7d)", mon["task_failures"], "background jobs"),
        ],
        "charts": analytics_data(),
        "recent_failures": mon["recent_failures"],
    }


class UsageDemo(AdminBase, View):
    """Session-authenticated controls for the admin portal's live demo card."""

    def get(self, request):
        payload = _serialize(current_session(), request.user)
        if request.GET.get("metrics") == "1":
            dashboard = dashboard_payload()
            payload["dashboard"] = {"kpis": dashboard["kpis"], "charts": dashboard["charts"]}
        return JsonResponse(payload)

    def post(self, request):
        action = request.POST.get("action", "")
        try:
            session = start_session(request.user) if action == "start" else control_session(request.user, action)
        except UsageDemoError as exc:
            return JsonResponse({"detail": exc.detail}, status=exc.status_code)
        return JsonResponse(_serialize(session, request.user), status=202 if action == "start" else 200)


def analytics_data():
    sh = Shipment.objects.all()
    since = timezone.now() - timedelta(days=30)
    vol = {}
    for r in sh.filter(created_at__gte=since).annotate(d=TruncDate("created_at")).values("d", "direction").annotate(n=Count("id")):
        vol.setdefault(r["d"].isoformat(), {"IMPORT": 0, "EXPORT": 0})[r["direction"]] = r["n"]
    days = sorted(vol)
    status = dict(sh.values_list("status").annotate(n=Count("id")))
    rev = list(DutyAssessment.objects.annotate(m=TruncMonth("assessed_at")).values("m").annotate(d=Sum("duty_amount_inr"), i=Sum("igst_amount_inr")).order_by("m"))
    port = list(sh.filter(status=S.CLEARED, cleared_at__isnull=False).values("port_of_entry").annotate(
        a=Avg(ExpressionWrapper(F("cleared_at") - F("created_at"), output_field=DurationField()))).order_by("port_of_entry"))
    insp = dict(Inspection.objects.exclude(result="PENDING").values_list("result").annotate(n=Count("id")))
    risk = list(sh.filter(fraud_flag=True).annotate(m=TruncMonth("created_at")).values("m").annotate(n=Count("id")).order_by("m"))
    return {
        "volume": {"labels": days, "datasets": [{"label": "Imports", "data": [vol[d]["IMPORT"] for d in days]},
                                                {"label": "Exports", "data": [vol[d]["EXPORT"] for d in days]}]},
        "status": {"labels": [dict(S.choices)[k] for k in status], "data": list(status.values())},
        "revenue": {"labels": [r["m"].strftime("%Y-%m") for r in rev], "datasets": [
            {"label": "Duty (INR)", "data": [float(r["d"] or 0) for r in rev]}, {"label": "IGST (INR)", "data": [float(r["i"] or 0) for r in rev]}]},
        "clearance": {"labels": [p["port_of_entry"] for p in port], "data": [round(p["a"].total_seconds() / 86400, 2) for p in port]},
        "inspection": {"labels": list(insp), "data": list(insp.values())},
        "risk": {"labels": [r["m"].strftime("%Y-%m") for r in risk], "data": [r["n"] for r in risk]},
    }


class Analytics(AdminBase, View):
    def get(self, request):
        return render(request, "portal/admin/analytics.html", {"charts": analytics_data()})


# ------------------------------------------------------------------- users
class Users(AdminBase, View):
    def get(self, request):
        qs = User.objects.select_related("organization").order_by("role", "username")
        g = request.GET
        if g.get("role") in User.Role.values:
            qs = qs.filter(role=g["role"])
        if g.get("q"):
            qs = qs.filter(Q(username__icontains=g["q"]) | Q(email__icontains=g["q"]) | Q(organization__name__icontains=g["q"]))
        if g.get("active") in ("0", "1"):
            qs = qs.filter(is_active=g["active"] == "1")
        page, qstr = paginate(request, qs, 20)
        return render(request, "portal/admin/users.html", {"page": page, "qstr": qstr, "roles": User.Role.choices, "params": g,
                                                           "form": PF.AdminUserCreateForm()})

    def post(self, request):
        form = PF.AdminUserCreateForm(request.POST)
        if form.is_valid():
            u = form.save()
            messages.success(request, f"Account {u.username} created ({u.get_role_display()}).")
            return redirect("portal:admin_users")
        page, qstr = paginate(request, User.objects.select_related("organization").order_by("role", "username"), 20)
        return render(request, "portal/admin/users.html", {"page": page, "qstr": qstr, "roles": User.Role.choices, "params": request.GET,
                                                           "form": form, "show_form": True}, status=400)


class UserEdit(AdminBase, View):
    def get(self, request, pk):
        u = get_object_or_404(User, pk=pk)
        return render(request, "portal/admin/user_edit.html", {"u": u, "form": PF.AdminUserEditForm(instance=u)})

    def post(self, request, pk):
        u = get_object_or_404(User, pk=pk)
        form = PF.AdminUserEditForm(request.POST, instance=u)
        if u.pk == request.user.pk and (request.POST.get("role") != u.role or not request.POST.get("is_active")):
            messages.error(request, "You cannot change your own role or suspend your own account.")
        elif form.is_valid():
            if form.cleaned_data["role"] in User.TRADER_ROLES and not form.cleaned_data["organization"]:
                form.add_error("organization", "Importer/exporter accounts need an organization.")
            else:
                form.save()
                messages.success(request, f"{u.username} updated.")
                return redirect("portal:admin_users")
        return render(request, "portal/admin/user_edit.html", {"u": u, "form": form}, status=400)


class Orgs(AdminBase, View):
    def get(self, request):
        qs = Organization.objects.annotate(members_n=Count("members", distinct=True), ships=Count("members__shipments", distinct=True)).order_by("name")
        if request.GET.get("q"):
            qs = qs.filter(Q(name__icontains=request.GET["q"]) | Q(iec_code__icontains=request.GET["q"]))
        page, qstr = paginate(request, qs, 20)
        return render(request, "portal/admin/orgs.html", {"page": page, "qstr": qstr, "params": request.GET})

    def post(self, request):
        org = get_object_or_404(Organization, pk=request.POST.get("org"))
        org.is_active = request.POST.get("action") == "activate"
        org.save(update_fields=["is_active"])
        messages.success(request, f"{org.name} {'reactivated' if org.is_active else 'suspended'}.")
        return redirect("portal:admin_orgs")


class Roles(AdminBase, View):
    def get(self, request):
        cols = [(v, l) for v, l in User.Role.choices]
        return render(request, "portal/admin/roles.html", {"cols": cols, "matrix": [(n, [m.get(v, "-") for v, _ in cols]) for n, m in PERMISSION_MATRIX]})


# ------------------------------------------------------- reference data
class _Crud(AdminBase, View):
    model = form_class = None
    list_name = title = ""
    pk_field = "pk"

    def get(self, request, pk=None):
        obj = get_object_or_404(self.model, pk=pk) if pk else None
        page, qstr = paginate(request, self.queryset(request), 20)
        return render(request, "portal/admin/crud.html", self.ctx(request, page, qstr, self.form_class(instance=obj), obj))

    def post(self, request, pk=None):
        obj = get_object_or_404(self.model, pk=pk) if pk else None
        form = self.form_class(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, f"{self.title} saved.")
            return redirect(self.list_name)
        page, qstr = paginate(request, self.queryset(request), 20)
        return render(request, "portal/admin/crud.html", self.ctx(request, page, qstr, form, obj), status=400)

    def ctx(self, request, page, qstr, form, obj):
        return {"page": page, "qstr": qstr, "form": form, "obj": obj, "title": self.title, "list_name": self.list_name,
                "columns": self.columns, "params": request.GET}


class Ports(_Crud):
    model, form_class, list_name, title = Port, PF.PortForm, "portal:admin_ports", "Port"
    columns = [("Name", "name"), ("Code", "code"), ("Type", "port_type"), ("Active", "is_active")]

    def queryset(self, request):
        return Port.objects.all()


class HSCodes(_Crud):
    model, form_class, list_name, title = HSCode, PF.HSCodeForm, "portal:admin_hscodes", "HS code"
    columns = [("HS code", "hs_code"), ("Description", "description"), ("Duty %", "duty_rate_percent"), ("IGST %", "igst_rate_percent"), ("Restricted", "is_restricted")]

    def queryset(self, request):
        q = request.GET.get("q", "")
        return HSCode.objects.filter(Q(hs_code__startswith=q) | Q(description__icontains=q)) if q else HSCode.objects.all()


# --------------------------------------------------------------- workload
class Workload(AdminBase, View):
    def get(self, request):
        officers = User.objects.filter(role=R.CUSTOMS_OFFICER, is_active=True).annotate(
            open_cases=Count("assigned_shipments", filter=~Q(assigned_shipments__status__in=[S.CLEARED, S.REJECTED])),
            done=Count("assigned_shipments", filter=Q(assigned_shipments__status=S.CLEARED))).order_by("-open_cases")
        unassigned = Shipment.objects.filter(assigned_officer__isnull=True, status__in=[S.UNDER_ASSESSMENT, S.MORE_INFO_REQUIRED]).order_by("-fraud_flag", "created_at")
        page, qstr = paginate(request, unassigned, 15)
        return render(request, "portal/admin/workload.html", {"officers": officers, "page": page, "qstr": qstr,
                                                              "officer_list": list(officers), "overdue": overdue_shipments().count()})

    def post(self, request):
        s = get_object_or_404(Shipment, pk=request.POST.get("shipment"))
        f = PF.OfficerAssignForm(request.POST)
        if f.is_valid():
            try:
                workflow.assign_officer(s, request.user, f.cleaned_data["officer"])
                messages.success(request, f"{s.shipment_ref} assigned.")
            except workflow.WorkflowError as e:
                messages.error(request, str(e))
        return redirect("portal:admin_workload")


# ---------------------------------------------------------------- settings
class Settings(AdminBase, View):
    def get(self, request):
        return render(request, "portal/admin/settings.html", {"items": all_settings()})

    def post(self, request):
        try:
            key = request.POST.get("key", "")
            val = set_setting(key, request.POST.get("value"), request.user)
            messages.success(request, f"Saved {key} = {val}. The change is recorded in the audit log.")
        except (ValidationError, KeyError) as e:
            messages.error(request, "; ".join(getattr(e, "messages", [str(e)])))
        return redirect("portal:admin_settings")


# ------------------------------------------------------------------- audit
class Audit(AdminBase, View):
    def qs(self, request):
        qs = AuditLog.objects.all()
        g = request.GET
        if g.get("table"):
            qs = qs.filter(table_name=g["table"])
        if g.get("action") in ("INSERT", "UPDATE", "DELETE"):
            qs = qs.filter(action=g["action"])
        if g.get("q"):
            qs = qs.filter(Q(record_id=g["q"]) | Q(changed_by__icontains=g["q"]))
        return qs

    def get(self, request):
        qs = self.qs(request)
        if request.GET.get("export") == "csv":
            return csv_response("audit-log.csv", ["When", "Table", "Record", "Action", "By"],
                                ((a.changed_at.isoformat(), a.table_name, a.record_id, a.action, a.changed_by) for a in qs[:20000]))
        page, qstr = paginate(request, qs, 30)
        tables = AuditLog.objects.values_list("table_name", flat=True).distinct().order_by("table_name")
        return render(request, "portal/admin/audit.html", {"page": page, "qstr": qstr, "tables": tables, "params": request.GET, "actions": ["INSERT", "UPDATE", "DELETE"]})


# ------------------------------------------------------------------ health
class Health(AdminBase, View):
    def get(self, request):
        from django.conf import settings
        from portal.views.common import healthz
        h = json.loads(healthz(request).content)
        failures = TaskRun.objects.filter(status="FAILURE").order_by("-started_at")[:15]
        runs = TaskRun.objects.order_by("-started_at")[:15]
        summary = list(TaskRun.objects.values("name", "status").annotate(n=Count("id"), avg=Avg("duration_ms")).order_by("name", "status"))
        mon = ml_monitoring.monitoring_summary()
        return render(request, "portal/admin/health.html", {"health": h, "failures": failures, "runs": runs, "summary": summary,
                                                            "monitor": mon, "eager": settings.CELERY_TASK_ALWAYS_EAGER})


class Models(AdminBase, View):
    def get(self, request):
        return render(request, "portal/models.html", {**model_context(), "scope": "admin"})


# ----------------------------------------------------------------- reports
class Reports(AdminBase, View):
    KINDS = {
        "shipments": "All shipments", "revenue": "Duty & IGST by month", "inspections": "Inspection outcomes",
        "clearance": "Clearance time by port", "users": "User accounts", "risk": "High-risk flagged shipments",
    }

    def get(self, request):
        kind = request.GET.get("kind")
        if not kind:
            return render(request, "portal/admin/reports.html", {"kinds": self.KINDS})
        if kind not in self.KINDS:
            return redirect("portal:admin_reports")
        if kind == "shipments":
            from portal.helpers import shipments_csv
            return shipments_csv(Shipment.objects.all(), "shipments.csv", staff=True)
        if kind == "revenue":
            rows = DutyAssessment.objects.annotate(m=TruncMonth("assessed_at")).values_list("m").annotate(d=Sum("duty_amount_inr"), i=Sum("igst_amount_inr"), n=Count("id")).order_by("m")
            return csv_response("revenue.csv", ["Month", "Duty INR", "IGST INR", "Assessments"], ((m.strftime("%Y-%m"), d, i, n) for m, d, i, n in rows))
        if kind == "inspections":
            rows = Inspection.objects.values_list("inspection_type", "result").annotate(n=Count("id")).order_by("inspection_type")
            return csv_response("inspections.csv", ["Type", "Result", "Count"], rows)
        if kind == "clearance":
            rows = Shipment.objects.filter(status=S.CLEARED, cleared_at__isnull=False).values_list("port_of_entry").annotate(
                a=Avg(ExpressionWrapper(F("cleared_at") - F("created_at"), output_field=DurationField())), n=Count("id"))
            return csv_response("clearance-by-port.csv", ["Port", "Avg days", "Cleared"], ((p, round(a.total_seconds() / 86400, 2), n) for p, a, n in rows))
        if kind == "users":
            return csv_response("users.csv", ["Username", "Role", "Organization", "Active", "Joined"],
                                ((u.username, u.role, u.organization.name if u.organization else "", u.is_active, u.date_joined.date()) for u in User.objects.select_related("organization")))
        rows = Shipment.objects.filter(fraud_flag=True).order_by("-risk_score")
        return csv_response("high-risk.csv", ["Reference", "Status", "Port", "Country", "Risk score (anomaly rank, not proof)"],
                            ((s.shipment_ref, s.status, s.port_of_entry, s.origin_country, s.risk_score) for s in rows))
