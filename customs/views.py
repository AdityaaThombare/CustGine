"""REST API (JWT). Every endpoint is deny-by-default:

* the queryset is scoped by customs.services.access (an out-of-scope id is a 404),
* the role gate is explicit per action (customs.permissions),
* all state changes go through customs.services.workflow, which also enforces the
  business rules; PostgreSQL triggers are the final backstop.
Importers/exporters never receive risk scores, flags, reasons or inspection findings.
"""
from django.conf import settings
from django.db import connection
from django.http import FileResponse
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from django_filters.rest_framework import DjangoFilterBackend

from . import permissions as P
from .ml import hs_suggester
from .models import (
    AuditLog, Declaration, DutyAssessment, HSCode, MLPredictionLog, Payment, Shipment,
)
from .serializers import (
    AssessInputSerializer, AssignInputSerializer, AuditLogSerializer, CommentInputSerializer,
    DeclarationSerializer, DocumentReviewSerializer, DocumentSerializer, DocumentUploadSerializer,
    DutyAssessmentSerializer, HSCodeSerializer, HSCodeSuggestionResultSerializer, HSCodeSuggestRequestSerializer,
    InspectionAssignSerializer, InspectionRecordSerializer, InspectionSerializer, InspectionTraderSerializer,
    MessageInputSerializer, MLPredictionLogSerializer, NotificationSerializer, PaymentSerializer,
    ReasonInputSerializer, RiskReviewInputSerializer, RiskReviewSerializer, RouteInputSerializer,
    ShipmentCommentSerializer, ShipmentCreateSerializer, ShipmentEventSerializer, ShipmentListSerializer,
    ShipmentSerializer, ShipmentTraderListSerializer, ShipmentTraderSerializer, ShipmentUpdateSerializer,
    UserProfileSerializer,
)
from .services import access, ml_monitoring, workflow


class HSCodeViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only tariff reference. Edits happen in the admin portal."""
    queryset = HSCode.objects.all()
    serializer_class = HSCodeSerializer
    permission_classes = [P.IsAnyRole]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["chapter", "is_restricted"]
    search_fields = ["hs_code", "description"]


class ShipmentViewSet(viewsets.ModelViewSet):
    http_method_names = ["get", "post", "patch", "head", "options"]   # no PUT / DELETE: records are never deleted
    permission_classes = [P.IsAnyRole]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["status", "direction", "port_of_entry"]
    search_fields = ["shipment_ref", "carrier_name"]
    ordering_fields = ["created_at", "status"]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get_queryset(self):
        user = self.request.user
        qs = access.visible_shipments(user).select_related("importer_exporter", "importer_exporter__organization")
        if self.action != "list":
            qs = qs.prefetch_related("declarations__hs_code", "declarations__duty_assessment", "inspections", "payments")
        if not user.is_trader:
            qp = self.request.query_params
            if qp.get("fraud_flag") in ("true", "false", "True", "False", "1", "0"):
                qs = qs.filter(fraud_flag=qp["fraud_flag"].lower() in ("true", "1"))
            if qp.get("risk_min"):
                try:
                    qs = qs.filter(risk_score__gte=float(qp["risk_min"]))
                except ValueError:
                    raise ValidationError({"risk_min": "Must be a number."})
        return qs

    def get_serializer_class(self):
        trader = self.request.user.is_trader
        if self.action == "create":
            return ShipmentCreateSerializer
        if self.action in ("update", "partial_update"):
            return ShipmentUpdateSerializer
        if self.action == "list":
            return ShipmentTraderListSerializer if trader else ShipmentListSerializer
        return ShipmentTraderSerializer if trader else ShipmentSerializer

    def get_permissions(self):
        if self.action in ("create", "partial_update", "update", "respond_info", "pay"):
            return [P.IsTrader()]
        if self.action in ("assess", "request_info", "route", "reject", "release", "reclassify", "order_inspection"):
            return [P.IsCustomsOfficer()]
        if self.action == "assign":
            return [P.IsOfficerOrAdmin()]
        if self.action in ("rescore",):
            return [P.IsOfficerOrAnalystOrAdmin()]
        if self.action == "risk_review":
            return [P.IsDRIAnalyst()]
        return super().get_permissions()

    # -- create / update --------------------------------------------------
    def create(self, request, *args, **kwargs):
        ser = ShipmentCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        if d.get("direction", "IMPORT") not in request.user.allowed_directions:
            raise PermissionDenied("Your account cannot file shipments in that direction.")
        shipment = Shipment.objects.create(importer_exporter=request.user, **d)
        workflow._event(shipment, workflow.EV.FILED, request.user, "Shipment created (awaiting declaration lines).",
                        to_status=Shipment.Status.FILED)
        return Response(ShipmentCreateSerializer(shipment).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        shipment = self.get_object()
        if shipment.status not in (Shipment.Status.FILED, Shipment.Status.MORE_INFO_REQUIRED):
            raise ValidationError({"detail": "Shipment details can only be edited before assessment or while information is requested."})
        ser = ShipmentUpdateSerializer(shipment, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ShipmentUpdateSerializer(shipment).data)

    # -- reads ---------------------------------------------------------------
    @action(detail=True, methods=["get"])
    def timeline(self, request, pk=None):
        shipment = self.get_object()
        events = shipment.events.select_related("actor")
        if request.user.is_trader:
            events = events.filter(is_internal=False)
        return Response(ShipmentEventSerializer(events, many=True).data)

    @action(detail=True, methods=["get", "post"])
    def comments(self, request, pk=None):
        shipment = self.get_object()
        if request.method == "POST":
            ser = CommentInputSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            c = workflow.add_comment(request.user, shipment, ser.validated_data["body"], ser.validated_data["internal"])
            return Response(ShipmentCommentSerializer(c).data, status=status.HTTP_201_CREATED)
        qs = shipment.comments.select_related("author")
        if request.user.is_trader:
            qs = qs.filter(is_internal=False)
        return Response(ShipmentCommentSerializer(qs, many=True).data)

    @action(detail=True, methods=["get", "post"], parser_classes=[MultiPartParser, FormParser])
    def documents(self, request, pk=None):
        shipment = self.get_object()
        if request.method == "POST":
            ser = DocumentUploadSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            doc = workflow.upload_document(request.user, shipment, ser.validated_data["doc_type"], ser.validated_data["file"])
            return Response(DocumentSerializer(doc).data, status=status.HTTP_201_CREATED)
        docs = access.visible_documents(request.user).filter(shipment=shipment).select_related("uploaded_by")
        return Response(DocumentSerializer(docs, many=True).data)

    # -- trader actions -------------------------------------------------------
    @action(detail=True, methods=["post"])
    def respond_info(self, request, pk=None):
        ser = MessageInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        s = workflow.respond_info(request.user, self.get_object(), ser.validated_data["message"])
        return Response({"status": s.status})

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """SANDBOX payment: no money moves; amount is the server-side assessment."""
        pay = workflow.pay_sandbox(request.user, self.get_object())
        return Response(PaymentSerializer(pay).data)

    # -- officer actions ------------------------------------------------------
    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        ser = AssignInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        s = workflow.assign_officer(self.get_object(), request.user, ser.validated_data["officer"])
        return Response({"assigned_officer": s.assigned_officer_id})

    @action(detail=True, methods=["post"])
    def assess(self, request, pk=None):
        ser = AssessInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        adj = {int(k): v for k, v in ser.validated_data.get("adjustments", {}).items()}
        s = workflow.assess_shipment(request.user, self.get_object(), adj, ser.validated_data["remarks"])
        return Response(ShipmentSerializer(Shipment.objects.get(pk=s.pk)).data)

    @action(detail=True, methods=["post"])
    def route(self, request, pk=None):
        ser = RouteInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        d = ser.validated_data
        s = workflow.route_after_assessment(request.user, self.get_object(), order_inspection=d["order_inspection"],
                                            inspection_type=d.get("inspection_type"), reason=d["reason"])
        return Response({"status": s.status})

    @action(detail=True, methods=["post"])
    def request_info(self, request, pk=None):
        ser = MessageInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        s = workflow.request_info(request.user, self.get_object(), ser.validated_data["message"])
        return Response({"status": s.status})

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        ser = ReasonInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        s = workflow.reject_shipment(request.user, self.get_object(), ser.validated_data["reason"])
        return Response({"status": s.status})

    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        s = workflow.release_shipment(request.user, self.get_object(), request.data.get("remarks", ""))
        return Response({"status": s.status})

    @action(detail=True, methods=["post"])
    def order_inspection(self, request, pk=None):
        ser = RouteInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        d = ser.validated_data
        insp = workflow.order_additional_inspection(request.user, self.get_object(), d.get("inspection_type"), d["reason"])
        return Response(InspectionSerializer(insp).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reclassify(self, request, pk=None):
        shipment = self.get_object()
        try:
            decl = shipment.declarations.get(pk=request.data.get("declaration"))
        except (Declaration.DoesNotExist, ValueError, TypeError):
            raise ValidationError({"declaration": "Unknown declaration for this shipment."})
        workflow.reclassify_declaration(request.user, decl, request.data.get("hs_code", ""), request.data.get("reason", ""))
        return Response(DeclarationSerializer(Declaration.objects.get(pk=decl.pk)).data)

    # -- analyst / scoring -----------------------------------------------------
    @action(detail=True, methods=["post"])
    def risk_review(self, request, pk=None):
        ser = RiskReviewInputSerializer(data=request.data); ser.is_valid(raise_exception=True)
        s = workflow.record_risk_review(request.user, self.get_object(), ser.validated_data["decision"], ser.validated_data["notes"])
        return Response(RiskReviewSerializer(s.risk_reviews.first()).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def rescore(self, request, pk=None):
        """Re-run ML screening (advisory output only)."""
        shipment = self.get_object()
        if not shipment.declarations.exists():
            return Response({"detail": "Cannot score a shipment without declarations."}, status=status.HTTP_400_BAD_REQUEST)
        from customs.tasks import score_shipment_risk_task
        try:
            score_shipment_risk_task.apply_async(args=[shipment.id], retry=False)
        except Exception:
            score_shipment_risk_task.apply(args=[shipment.id])
        return Response(ShipmentSerializer(Shipment.objects.get(pk=shipment.pk)).data)


class DeclarationViewSet(viewsets.ModelViewSet):
    """Traders add/edit lines only while the shipment is open for editing and
    un-assessed; officers change classification via /shipments/{id}/reclassify/."""
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    serializer_class = DeclarationSerializer
    permission_classes = [P.IsAnyRole]
    EDITABLE = (Shipment.Status.FILED, Shipment.Status.MORE_INFO_REQUIRED, Shipment.Status.UNDER_ASSESSMENT)

    def get_permissions(self):
        if self.action in ("create", "partial_update", "destroy"):
            return [P.IsTrader()]
        return super().get_permissions()

    def get_queryset(self):
        return (Declaration.objects.filter(shipment__in=access.visible_shipments(self.request.user).values("pk"))
                .select_related("shipment", "hs_code", "duty_assessment"))

    def perform_create(self, serializer):
        d = serializer.validated_data
        serializer.instance = workflow.add_declaration(
            self.request.user,
            d["shipment"],
            hs_code=d["hs_code"],
            product_description=d["product_description"],
            declared_value_inr=d["declared_value_inr"],
            quantity=d["quantity"],
            unit=d.get("unit", "units"),
        )

    def perform_update(self, serializer):
        serializer.instance = workflow.update_declaration(
            self.request.user, serializer.instance, **serializer.validated_data
        )

    def perform_destroy(self, instance):
        workflow.delete_declaration(self.request.user, instance)


class DutyAssessmentViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only. Assessments are created by officers via /shipments/{id}/assess/;
    duty and IGST are computed by the database from the tariff table."""
    serializer_class = DutyAssessmentSerializer
    permission_classes = [P.IsAnyRole]

    def get_queryset(self):
        return DutyAssessment.objects.filter(
            declaration__shipment__in=access.visible_shipments(self.request.user).values("pk")
        ).select_related("declaration__shipment", "assessed_by")


class InspectionViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [P.IsAnyRole]

    def get_queryset(self):
        return access.visible_inspections(self.request.user).select_related("shipment", "inspector")

    def get_serializer_class(self):
        return InspectionTraderSerializer if self.request.user.is_trader else InspectionSerializer

    @action(detail=True, methods=["post"], permission_classes=[P.IsInspectorOrOfficerOrAdmin])
    def assign(self, request, pk=None):
        ser = InspectionAssignSerializer(data=request.data); ser.is_valid(raise_exception=True)
        insp = workflow.assign_inspection(request.user, self.get_object(), ser.validated_data["inspector"],
                                          ser.validated_data.get("scheduled_for"))
        return Response(InspectionSerializer(insp).data)

    @action(detail=True, methods=["post"], permission_classes=[P.IsInspector])
    def record(self, request, pk=None):
        ser = InspectionRecordSerializer(data=request.data); ser.is_valid(raise_exception=True)
        d = ser.validated_data
        insp = workflow.record_inspection(request.user, self.get_object(), d["result"], d["notes"], d["checklist"])
        return Response(InspectionSerializer(insp).data)

    @action(detail=True, methods=["post"], permission_classes=[P.IsInspector], parser_classes=[MultiPartParser, FormParser])
    def evidence(self, request, pk=None):
        insp = self.get_object()
        ser = DocumentUploadSerializer(data={"doc_type": "INSPECTION_EVIDENCE", "file": request.data.get("file")})
        ser.is_valid(raise_exception=True)
        doc = workflow.upload_document(request.user, insp.shipment, "INSPECTION_EVIDENCE", ser.validated_data["file"], inspection=insp)
        return Response(DocumentSerializer(doc).data, status=status.HTTP_201_CREATED)


class PaymentViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only. Payments are created by the workflow and completed by the
    SANDBOX endpoint below; clients cannot set amount, status or reference."""
    serializer_class = PaymentSerializer
    permission_classes = [P.IsAnyRole]

    def get_queryset(self):
        return Payment.objects.filter(shipment__in=access.visible_shipments(self.request.user).values("pk")).select_related("shipment")

    @action(detail=True, methods=["post"], permission_classes=[P.IsTrader])
    def mark_completed(self, request, pk=None):
        """Sandbox completion (kept under its old name for existing clients)."""
        payment = self.get_object()
        pay = workflow.pay_sandbox(request.user, payment.shipment)
        return Response(PaymentSerializer(pay).data)


class DocumentViewSet(mixins.RetrieveModelMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = DocumentSerializer
    permission_classes = [P.IsAnyRole]

    def get_queryset(self):
        return access.visible_documents(self.request.user).select_related("uploaded_by")

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        doc = self.get_object()
        resp = FileResponse(doc.file.open("rb"), as_attachment=True, filename=doc.original_filename)
        resp["X-Content-Type-Options"] = "nosniff"
        resp["Cache-Control"] = "private, no-store"
        return resp

    @action(detail=True, methods=["post"], permission_classes=[P.IsCustomsOfficer])
    def review(self, request, pk=None):
        ser = DocumentReviewSerializer(data=request.data); ser.is_valid(raise_exception=True)
        doc = workflow.review_document(request.user, self.get_object(), ser.validated_data["status"], ser.validated_data["comment"])
        return Response(DocumentSerializer(doc).data)


class NotificationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [P.IsAnyRole]

    def get_queryset(self):
        return access.own_notifications(self.request.user)

    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        n = self.get_object(); n.is_read = True; n.save(update_fields=["is_read"])
        return Response(NotificationSerializer(n).data)

    @action(detail=False, methods=["post"])
    def read_all(self, request):
        self.get_queryset().filter(is_read=False).update(is_read=True)
        return Response({"ok": True})


class MLToolsViewSet(viewsets.ViewSet):
    """Stateless ML helpers used while filing a declaration."""
    permission_classes = [P.IsAnyRole]

    @action(detail=False, methods=["post"])
    def suggest_hs_code(self, request):
        req = HSCodeSuggestRequestSerializer(data=request.data)
        req.is_valid(raise_exception=True)
        meta = hs_suggester.suggest_with_meta(req.validated_data["product_description"], top_k=5)
        if request.query_params.get("detail") == "1":
            return Response({**meta, "suggestions": HSCodeSuggestionResultSerializer(meta["suggestions"], many=True).data})
        return Response(HSCodeSuggestionResultSerializer(meta["suggestions"][:3], many=True).data)

    @action(detail=False, methods=["get"])
    def tariff_search(self, request):
        rows = hs_suggester.search_tariff(request.query_params.get("q", ""))
        return Response(HSCodeSerializer(rows, many=True).data)

    @action(detail=False, methods=["post"])
    def test_live_input(self, request):
        """Immediate live-input test across HS, Risk, and ETA models without saving a shipment."""
        from customs.ml.training import live_pipeline
        return Response(_json_safe(live_pipeline.test_live_input(request.data or {})))


class AnalyticsViewSet(viewsets.ViewSet):
    """Cross-organisation reporting views (SQL views in sql/triggers_and_constraints.sql).
    Restricted to analysts and administrators."""
    permission_classes = [P.IsDRIAnalystOrAdmin]

    def _query(self, sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            columns = [c[0] for c in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    @staticmethod
    def _source(plain_view, order_by):
        """Pre-aggregated copy (refreshed by `refresh_materialized_views`, every 10 minutes by Celery beat) unless
        ANALYTICS_USE_MATERIALIZED_VIEWS is switched off; same columns either way."""
        if getattr(settings, "ANALYTICS_USE_MATERIALIZED_VIEWS", True):
            return f"SELECT * FROM mv_{plain_view} ORDER BY {order_by} LIMIT 1000;"
        return f"SELECT * FROM {plain_view} LIMIT 1000;"

    @action(detail=False, methods=["get"])
    def clearance_time_by_port(self, request):
        return Response(self._query(self._source("avg_clearance_time_by_port", "avg_clearance_days DESC")))

    @action(detail=False, methods=["get"])
    def flagged_shipments(self, request):
        return Response(self._query("SELECT * FROM flagged_shipments_summary LIMIT 1000;"))

    @action(detail=False, methods=["get"])
    def duty_revenue_by_month(self, request):
        return Response(self._query(self._source("duty_revenue_by_month", "month DESC")))

    @action(detail=False, methods=["get"])
    def model_accuracy(self, request):
        rows = self._query("SELECT * FROM model_accuracy_log LIMIT 5000;")
        tp = sum(1 for r in rows if r["predicted_fraud_flag"] is True and r["actual_fraud_confirmed"] is True)
        fp = sum(1 for r in rows if r["predicted_fraud_flag"] is True and r["actual_fraud_confirmed"] is False)
        fn = sum(1 for r in rows if r["predicted_fraud_flag"] is False and r["actual_fraud_confirmed"] is True)
        tn = sum(1 for r in rows if r["predicted_fraud_flag"] is False and r["actual_fraud_confirmed"] is False)
        return Response({
            "precision": round(tp / (tp + fp), 4) if (tp + fp) else 0.0,
            "recall": round(tp / (tp + fn), 4) if (tp + fn) else 0.0,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn, "total_samples": len(rows), "rows": rows[:500],
            "caveat": "Labels are inspection outcomes on a biased sample; a FAIL is not proof of wrongdoing.",
        })

    @action(detail=False, methods=["get"])
    def ml_monitoring(self, request):
        return Response({"outcomes": ml_monitoring.outcome_metrics(), "monitoring": _json_safe(ml_monitoring.monitoring_summary())})

    @action(detail=False, methods=["post"])
    def retrain_live(self, request):
        """Trigger live-DB ML retraining (synchronous by default, or ?async=1 via Celery)."""
        from customs.ml.training import live_pipeline
        models_raw = (request.data or {}).get("models")
        models = tuple(m for m in live_pipeline.MODELS if not models_raw or m in models_raw) or live_pipeline.MODELS
        force = bool((request.data or {}).get("force", False))
        promote = bool((request.data or {}).get("promote", True))
        if request.query_params.get("async") == "1":
            from customs.tasks import retrain_live_models_task
            retrain_live_models_task.apply_async(args=["MANUAL", list(models)], kwargs={"force": force, "debounce": False})
            return Response({"queued": True, "models": list(models)}, status=status.HTTP_202_ACCEPTED)
        res = live_pipeline.retrain_from_live_db(
            models=models, trigger="MANUAL", promote=promote, force=force, triggered_by=request.user,
        )
        return Response(_json_safe(res))

    @action(detail=False, methods=["get"])
    def live_test(self, request):
        """Evaluate active ML models on live PostgreSQL data + production replay."""
        from customs.ml.training import live_pipeline
        days = request.query_params.get("days")
        limit = request.query_params.get("limit")
        res = live_pipeline.evaluate_live_data(
            days=int(days) if days and days.isdigit() else None,
            port=request.query_params.get("port") or None,
            direction=request.query_params.get("direction") or None,
            limit=int(limit) if limit and limit.isdigit() else 500,
            record=request.query_params.get("record") == "1",
            triggered_by=request.user,
        )
        return Response(_json_safe(res))

    @action(detail=False, methods=["get"])
    def training_runs(self, request):
        from customs.models import MLTrainingRun
        rows = list(MLTrainingRun.objects.values(
            "id", "trigger", "models_trained", "live_rows", "synthetic_rows",
            "champion_metrics", "challenger_metrics", "live_test_metrics",
            "artifact_versions", "promoted", "notes", "created_at",
        )[:50])
        return Response(_json_safe(rows))


def _json_safe(obj):
    import json
    from django.core.serializers.json import DjangoJSONEncoder
    return json.loads(json.dumps(obj, cls=DjangoJSONEncoder, default=str))


class MLPredictionLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Model inputs/outputs for every case: analysts and administrators only."""
    serializer_class = MLPredictionLogSerializer
    permission_classes = [P.IsDRIAnalystOrAdmin]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["model_name", "is_fallback"]
    ordering_fields = ["predicted_at"]
    queryset = MLPredictionLog.objects.select_related("shipment").order_by("-predicted_at")


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Append-only audit trail: administrators only."""
    serializer_class = AuditLogSerializer
    permission_classes = [P.IsAdminRole]
    queryset = AuditLog.objects.order_by("-changed_at")
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["table_name", "action"]
    search_fields = ["record_id", "changed_by", "table_name"]
    ordering_fields = ["changed_at"]


class UserProfileView(APIView):
    """The authenticated user's own profile (contact + organisation details only)."""
    permission_classes = [P.IsAnyRole]

    def get(self, request):
        return Response(UserProfileSerializer(request.user).data)

    def patch(self, request):
        serializer = UserProfileSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    put = patch
