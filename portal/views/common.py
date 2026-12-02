"""Views shared by all roles: shipment detail + actions, notifications,
private document download, PDF downloads, HS helper API and health check."""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from customs.ml import hs_suggester
from customs.models import (
    Document, MLPredictionLog, Notification, Shipment, ShipmentComment, User,
)
from customs.services import access, documents as docsvc, duty, reports, workflow
from customs.services.queues import overdue_cutoff
from customs.services.workflow import WorkflowError
from portal import forms as F

R = User.Role
S = Shipment.Status

TRADER_HOME = {"IMPORT": "portal:importer_shipments", "EXPORT": "portal:exporter_shipments"}
TIMELINE_STEPS = [
    (S.FILED, "Filed"), (S.UNDER_ASSESSMENT, "Assessment"), (S.INSPECTION_PENDING, "Inspection"),
    (S.DUTY_PENDING, "Duty"), (S.DUTY_PAID, "Paid"), (S.CLEARED, "Cleared"),
]


def _kind(user):
    r = user.effective_role
    if r in User.TRADER_ROLES:
        return "trader"
    return {R.CUSTOMS_OFFICER: "officer", R.INSPECTOR: "inspector", R.DRI_ANALYST: "analyst", R.ADMIN: "admin"}[r]


def _stepper(s):
    """Visual status timeline: done / current / upcoming (+ a terminal rejected marker)."""
    order = [k for k, _ in TIMELINE_STEPS]
    cur = S.UNDER_ASSESSMENT if s.status == S.MORE_INFO_REQUIRED else s.status
    idx = order.index(cur) if cur in order else None
    steps = []
    for i, (k, label) in enumerate(TIMELINE_STEPS):
        if s.status == S.REJECTED:
            state = "done" if k in (S.FILED, S.UNDER_ASSESSMENT) else "skipped"
        elif idx is not None and i < idx:
            state = "done"
        elif idx is not None and i == idx:
            state = "done" if cur == S.CLEARED else "current"
        else:
            state = "todo"
        steps.append({"label": label, "state": state})
    return steps


def detail_context(request, s):
    user = request.user
    kind = _kind(user)
    staff = kind != "trader"
    lines, total = duty.shipment_duty_lines(s)
    docs = access.visible_documents(user).filter(shipment=s).select_related("uploaded_by", "reviewer")
    events = s.events.select_related("actor")
    comments = s.comments.select_related("author")
    if not staff:
        events, comments = events.filter(is_internal=False), comments.filter(is_internal=False)
    inspections = s.inspections.select_related("inspector").prefetch_related("evidence") if staff else s.inspections.all()
    pending_payment = s.payments.filter(status="PENDING").first()
    open_request = comments.filter(kind=ShipmentComment.Kind.INFO_REQUEST).last() if s.status == S.MORE_INFO_REQUIRED else None
    suggestion_rows = []
    if kind in ("officer", "analyst"):
        for d in s.declarations.all():
            suggestion_rows.append({"decl": d, "suggested": d.suggested_hs_code, "conf": d.suggestion_confidence,
                                    "agree": d.suggested_hs_code == d.hs_code_id})
    ctx = {
        "s": s, "kind": kind, "staff": staff, "lines": lines, "total_due": total, "docs": docs, "events": events,
        "comments": comments, "inspections": inspections, "checklist": docsvc.checklist(s),
        "stepper": _stepper(s), "pending_payment": pending_payment, "open_request": open_request,
        "completed_payment": s.payments.filter(status="COMPLETED").first(),
        "suggestion_rows": suggestion_rows,
        "overdue": s.status == S.UNDER_ASSESSMENT and s.created_at < overdue_cutoff(),
        "can_edit_docs": s.status not in (S.CLEARED, S.REJECTED),
        "upload_form": F.DocumentUploadForm(allowed=docsvc.TRADER_UPLOADABLE) if kind == "trader" else None,
        "comment_form": F.CommentForm(), "message_form": F.MessageForm(), "reason_form": F.ReasonForm(),
        "route_form": F.RouteForm(), "review_form": F.RiskReviewForm(), "assign_form": F.OfficerAssignForm(),
        "docreview_form": F.DocReviewForm(), "inspect_assign_form": F.InspectionAssignForm(),
        "inspection_form": F.InspectionRecordForm(),
        "officers": User.objects.filter(role=R.CUSTOMS_OFFICER, is_active=True),
        "mine": s.assigned_officer_id == user.id,
        "unassigned": s.assigned_officer_id is None,
        "back_url": "portal:" + {"trader": "importer_shipments" if s.direction == "IMPORT" else "exporter_shipments",
                                  "officer": "officer_queue", "inspector": "inspector_queue", "analyst": "analyst_queue",
                                  "admin": "admin_workload"}[kind],
    }
    if staff and kind in ("officer", "analyst", "admin"):
        ctx["risk_reviews"] = s.risk_reviews.select_related("analyst")
        ctx["ml_logs"] = MLPredictionLog.objects.filter(shipment=s).exclude(model_name="HS_SUGGESTER").order_by("-predicted_at")[:6]
    return ctx


@login_required
def shipment_detail(request, pk):
    s = access.get_visible_shipment(request.user, pk, Shipment.objects.select_related("importer_exporter", "assigned_officer"))
    return render(request, "portal/shipment_detail.html", detail_context(request, s))


def _comp_checklist(post):
    return {k: bool(post.get(k)) for k in ("docs_match", "qty_match", "seals_intact", "description_match")}


@login_required
@require_POST
def shipment_action(request, pk, name):
    """Single POST endpoint for workflow actions. Authorisation is enforced
    twice: the shipment must be visible to the user, and the workflow service
    checks the role for the specific action."""
    user = request.user
    s = access.get_visible_shipment(user, pk)
    P = request.POST
    try:
        if name == "upload":
            f = F.DocumentUploadForm(P, request.FILES, allowed=None)
            if not f.is_valid():
                raise WorkflowError("; ".join(sum((list(v) for v in f.errors.values()), [])))
            workflow.upload_document(user, s, f.cleaned_data["doc_type"], f.cleaned_data["file"])
            messages.success(request, "Document uploaded.")
        elif name == "comment":
            f = F.CommentForm(P)
            if not f.is_valid():
                raise WorkflowError("Write a comment first.")
            workflow.add_comment(user, s, f.cleaned_data["body"], f.cleaned_data["internal"])
            messages.success(request, "Comment added.")
        elif name == "respond_info":
            workflow.respond_info(user, s, P.get("message", ""))
            messages.success(request, "Response sent to the customs officer.")
        elif name == "pay":
            pay = workflow.pay_sandbox(user, s)
            messages.success(request, f"Sandbox payment recorded ({pay.receipt_number}). No real money was moved.")
        elif name == "claim":
            workflow.assign_officer(s, user, user)
            messages.success(request, "Shipment assigned to you.")
        elif name == "assign":
            f = F.OfficerAssignForm(P)
            if not f.is_valid():
                raise WorkflowError("Choose an officer.")
            workflow.assign_officer(s, user, f.cleaned_data["officer"])
            messages.success(request, "Shipment assigned.")
        elif name == "assess":
            adj = {}
            for d in s.declarations.all():
                raw = P.get(f"adj_{d.pk}", "").strip()
                if raw:
                    adj[d.pk] = raw
            workflow.assess_shipment(user, s, adj, P.get("remarks", ""))
            messages.success(request, "Duty and IGST computed from the tariff and recorded.")
        elif name == "route":
            f = F.RouteForm(P)
            f.is_valid()
            workflow.route_after_assessment(user, s, order_inspection=bool(P.get("order_inspection")),
                                            inspection_type=P.get("inspection_type") or None, reason=P.get("reason", ""))
            messages.success(request, "Shipment routed.")
        elif name == "order_inspection":
            workflow.order_additional_inspection(user, s, P.get("inspection_type") or None, P.get("reason", ""))
            messages.success(request, "Additional inspection ordered.")
        elif name == "request_info":
            workflow.request_info(user, s, P.get("message", ""))
            messages.success(request, "Request sent to the trader; the shipment is paused until they respond.")
        elif name == "reject":
            workflow.reject_shipment(user, s, P.get("reason", ""))
            messages.warning(request, "Shipment rejected.")
        elif name == "release":
            workflow.release_shipment(user, s, P.get("remarks", ""))
            messages.success(request, "Shipment cleared for release.")
        elif name == "review_doc":
            doc = get_object_or_404(access.visible_documents(user), pk=P.get("document"), shipment=s)
            workflow.review_document(user, doc, P.get("status", ""), P.get("comment", ""))
            messages.success(request, "Document review saved.")
        elif name == "reclassify":
            decl = get_object_or_404(s.declarations, pk=P.get("declaration"))
            workflow.reclassify_declaration(user, decl, P.get("hs_code", "").strip(), P.get("reason", ""))
            messages.success(request, "Classification changed; any existing assessment was withdrawn - assess again.")
        elif name == "assign_inspection":
            insp = get_object_or_404(access.visible_inspections(user), pk=P.get("inspection"), shipment=s)
            if user.role == R.INSPECTOR:
                workflow.assign_inspection(user, insp, user)
            else:
                f = F.InspectionAssignForm(P)
                if not f.is_valid():
                    raise WorkflowError("Choose an inspector (and a valid date/time if scheduling).")
                workflow.assign_inspection(user, insp, f.cleaned_data["inspector"], f.cleaned_data.get("scheduled_for"))
            messages.success(request, "Inspection assignment saved.")
        elif name == "record_inspection":
            insp = get_object_or_404(access.visible_inspections(user), pk=P.get("inspection"), shipment=s)
            workflow.record_inspection(user, insp, P.get("result", ""), P.get("notes", ""), _comp_checklist(P))
            messages.success(request, "Inspection result recorded.")
        elif name == "evidence":
            insp = get_object_or_404(access.visible_inspections(user), pk=P.get("inspection"), shipment=s)
            if "file" not in request.FILES:
                raise WorkflowError("Choose a file.")
            workflow.upload_document(user, s, Document.DocType.INSPECTION_EVIDENCE, request.FILES["file"], inspection=insp)
            messages.success(request, "Evidence attached.")
        elif name == "risk_review":
            f = F.RiskReviewForm(P)
            if not f.is_valid():
                raise WorkflowError("Choose a decision and give your reasoning.")
            workflow.record_risk_review(user, s, f.cleaned_data["decision"], f.cleaned_data["notes"])
            messages.success(request, "Risk review recorded.")
        else:
            raise Http404("Unknown action")
    except WorkflowError as e:
        messages.error(request, str(e))
    except PermissionDenied as e:
        messages.error(request, str(e) or "You are not permitted to do that.")
    return redirect("portal:shipment_detail", pk=s.pk)


# ----------------------------------------------------------------- downloads
@login_required
@require_GET
def download_document(request, pk):
    doc = get_object_or_404(access.visible_documents(request.user), pk=pk)
    resp = FileResponse(doc.file.open("rb"), as_attachment=True, filename=doc.original_filename)
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "private, no-store"
    return resp


@login_required
@require_GET
def shipment_pdf(request, pk, kind):
    s = access.get_visible_shipment(request.user, pk, Shipment.objects.select_related("importer_exporter").prefetch_related("declarations__hs_code", "events"))
    staff = not request.user.is_trader
    if kind == "summary":
        data, name = reports.summary_pdf(s, include_internal=staff), f"{s.shipment_ref}-summary.pdf"
    elif kind == "assessment":
        if not s.declarations.filter(duty_assessment__isnull=False).exists():
            raise Http404("No assessment yet")
        data, name = reports.assessment_pdf(s), f"{s.shipment_ref}-assessment.pdf"
    elif kind == "receipt":
        pay = s.payments.filter(status="COMPLETED").first()
        if pay is None:
            raise Http404("No completed payment")
        data, name = reports.receipt_pdf(s, pay), f"{pay.receipt_number}.pdf"
    else:
        raise Http404
    resp = HttpResponse(data, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


# ------------------------------------------------------------- notifications
@login_required
def notifications(request):
    if request.method == "POST":
        if request.POST.get("all"):
            Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        elif request.POST.get("id"):
            Notification.objects.filter(user=request.user, pk=request.POST["id"]).update(is_read=True)
        nxt = request.POST.get("next")
        if nxt and nxt.startswith("/portal/") and not nxt.startswith("//"):
            return redirect(nxt)
        return redirect("portal:notifications")
    from portal.helpers import paginate
    page, qstr = paginate(request, Notification.objects.filter(user=request.user).select_related("shipment"), 20)
    return render(request, "portal/notifications.html", {"page": page, "qstr": qstr})


# ------------------------------------------------------------------ HS helper
@login_required
@require_POST
def api_hs_suggest(request):
    if request.user.effective_role not in (*User.TRADER_ROLES, R.CUSTOMS_OFFICER):
        raise PermissionDenied
    try:
        text = json.loads(request.body or b"{}").get("description", "")
    except (ValueError, AttributeError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    return JsonResponse(hs_suggester.suggest_with_meta(str(text), top_k=5))


@login_required
@require_GET
def api_hs_search(request):
    rows = hs_suggester.search_tariff(request.GET.get("q", ""))
    return JsonResponse({"results": [
        {"hs_code": h.hs_code, "description": h.description, "duty_rate_percent": float(h.duty_rate_percent),
         "igst_rate_percent": float(h.igst_rate_percent), "is_restricted": h.is_restricted} for h in rows]})


@login_required
@require_GET
def api_duty_preview(request):
    """Indicative duty for a line (the official figure is computed by the officer's assessment)."""
    from decimal import Decimal, InvalidOperation
    from customs.models import HSCode
    try:
        h = HSCode.objects.get(pk=request.GET.get("hs_code", ""))
        value = Decimal(request.GET.get("value", "0"))
    except (HSCode.DoesNotExist, InvalidOperation):
        return JsonResponse({"error": "Unknown HS code or value"}, status=400)
    r = duty.compute_duty(value, h.duty_rate_percent, h.igst_rate_percent)
    return JsonResponse({k: str(v) for k, v in r.items()} | {"indicative": True})


# --------------------------------------------------------------------- health
def healthz(request):
    checks = {}
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
        checks["database"] = True
        from customs.db_rules import check_db_rules
        mt, mv = check_db_rules()
        checks["db_rules"] = not mt and not mv
    except Exception:
        checks["database"] = checks["db_rules"] = False
    try:
        from django.core.cache import cache
        cache.set("healthz", 1, 5)
        checks["cache"] = cache.get("healthz") == 1
    except Exception:
        checks["cache"] = False
    try:
        from django.conf import settings
        if settings.CELERY_BROKER_URL.startswith("redis"):
            import redis
            checks["broker"] = bool(redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=1).ping())
        else:
            checks["broker"] = None   # in-memory / eager: not applicable
    except Exception:
        checks["broker"] = False
    try:
        from customs.ml import health
        checks["ml_artifacts"] = all(r["ok"] for r in health.check_all())
    except Exception:
        checks["ml_artifacts"] = False
    critical = checks["database"] and checks["db_rules"]
    degraded = [k for k, v in checks.items() if v is False]
    status = "ok" if not degraded else ("degraded" if critical else "down")
    return JsonResponse({"status": status, "checks": checks}, status=200 if critical else 503)
