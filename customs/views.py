from django.db import connection
from django.utils import timezone
from rest_framework import viewsets, status, filters
from rest_framework.views import APIView
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend

from .models import User, HSCode, Shipment, Declaration, DutyAssessment, Inspection, Payment, MLPredictionLog, AuditLog
from .serializers import (
    HSCodeSerializer, ShipmentSerializer, ShipmentCreateSerializer, ShipmentListSerializer,
    DeclarationSerializer, DutyAssessmentSerializer, InspectionSerializer,
    PaymentSerializer, HSCodeSuggestRequestSerializer, HSCodeSuggestionResultSerializer,
    MLPredictionLogSerializer, AuditLogSerializer, UserProfileSerializer,
)
from .permissions import IsImporterExporterOwner, IsCustomsOfficer, IsInspector, IsDRIAnalystOrAdmin
from .ml import hs_suggester


class HSCodeViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only reference data — tariff schedule is maintained by admins
    via Django Admin / seed command, not via the API."""
    queryset = HSCode.objects.all()
    serializer_class = HSCodeSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["chapter", "is_restricted"]
    search_fields = ["hs_code", "description"]


class ShipmentViewSet(viewsets.ModelViewSet):
    serializer_class = ShipmentSerializer
    permission_classes = [IsAuthenticated, IsImporterExporterOwner]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["status", "direction", "port_of_entry", "fraud_flag"]
    search_fields = ["shipment_ref", "carrier_name"]

    def get_queryset(self):
        user = self.request.user
        qs = Shipment.objects.all().select_related("importer_exporter")
        if getattr(self, "action", None) != "list":
            qs = qs.prefetch_related("declarations", "inspections", "payments")
        if user.is_superuser or user.role in IsImporterExporterOwner.STAFF_ROLES:
            return qs
        return qs.filter(importer_exporter=user)

    def get_serializer_class(self):
        if self.action == "create":
            return ShipmentCreateSerializer
        if self.action == "list":
            return ShipmentListSerializer
        return ShipmentSerializer

    def perform_create(self, serializer):
        user = self.request.user
        importer = user
        if (user.is_superuser or user.role in IsImporterExporterOwner.STAFF_ROLES) and "importer_exporter" in serializer.validated_data:
            importer = serializer.validated_data["importer_exporter"]
        serializer.save(importer_exporter=importer)

    @action(detail=True, methods=["post"])
    def rescore(self, request, pk=None):
        """Manually trigger ML risk assessment and ETA prediction."""
        shipment = self.get_object()
        if not shipment.declarations.exists():
            return Response(
                {"detail": "Cannot score a shipment without declarations."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from customs.tasks import score_shipment_risk_task
        try:
            score_shipment_risk_task.delay(shipment.id)
        except Exception:
            score_shipment_risk_task(shipment.id)
        shipment.refresh_from_db()
        return Response(ShipmentSerializer(shipment).data)


class DeclarationViewSet(viewsets.ModelViewSet):
    serializer_class = DeclarationSerializer
    permission_classes = [IsAuthenticated, IsImporterExporterOwner]

    def get_queryset(self):
        user = self.request.user
        qs = Declaration.objects.select_related("shipment", "hs_code")
        if user.is_superuser or user.role in IsImporterExporterOwner.STAFF_ROLES:
            return qs
        return qs.filter(shipment__importer_exporter=user)


class DutyAssessmentViewSet(viewsets.ModelViewSet):
    """Only customs officers may create/edit assessments."""
    serializer_class = DutyAssessmentSerializer

    def get_queryset(self):
        user = self.request.user
        qs = DutyAssessment.objects.select_related("declaration__shipment", "assessed_by")
        if user.is_superuser or user.role in IsImporterExporterOwner.STAFF_ROLES:
            return qs
        return qs.filter(declaration__shipment__importer_exporter=user)

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), IsCustomsOfficer()]
        return [IsAuthenticated()]

    def perform_create(self, serializer):
        assessment = serializer.save(assessed_by=self.request.user)
        # Programmatic link: Automatically generate or synchronize pending Payment for the shipment
        from customs.models import Payment
        shipment = assessment.declaration.shipment
        total = assessment.total_payable_inr
        if total > 0:
            payment, created = Payment.objects.get_or_create(
                shipment=shipment,
                status=Payment.PaymentStatus.PENDING,
                defaults={"amount_inr": total}
            )
            if not created and payment.status == Payment.PaymentStatus.PENDING:
                payment.amount_inr = total
                payment.save(update_fields=["amount_inr"])


class InspectionViewSet(viewsets.ModelViewSet):
    """Only inspectors may create/edit inspection results."""
    serializer_class = InspectionSerializer

    def get_queryset(self):
        user = self.request.user
        qs = Inspection.objects.select_related("shipment", "inspector")
        if user.is_superuser or user.role in IsImporterExporterOwner.STAFF_ROLES:
            return qs
        return qs.filter(shipment__importer_exporter=user)

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), IsInspector()]
        return [IsAuthenticated()]

    def perform_create(self, serializer):
        serializer.save(inspector=self.request.user)


class PaymentViewSet(viewsets.ModelViewSet):
    serializer_class = PaymentSerializer

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), IsCustomsOfficer()]
        return [IsAuthenticated(), IsImporterExporterOwner()]

    def get_queryset(self):
        user = self.request.user
        qs = Payment.objects.select_related("shipment")
        if user.is_superuser or user.role in IsImporterExporterOwner.STAFF_ROLES:
            return qs
        return qs.filter(shipment__importer_exporter=user)

    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated, IsImporterExporterOwner])
    def mark_completed(self, request, pk=None):
        """Simulated ICEGATE e-payment gateway callback. In production this
        would be a webhook from the real payment gateway, not a client call."""
        payment = self.get_object()
        payment.status = Payment.PaymentStatus.COMPLETED
        payment.gateway_reference = request.data.get("gateway_reference", "SIMULATED-REF")
        payment.paid_at = timezone.now()
        payment.save()

        shipment = payment.shipment
        if shipment.status == Shipment.Status.DUTY_PENDING:
            # Check if all inspections passed (or none needed)
            inspections = shipment.inspections.all()
            if not inspections.exists() or all(i.result == "PASS" for i in inspections):
                shipment.status = Shipment.Status.CLEARED
                shipment.cleared_at = timezone.now()
                shipment.save(update_fields=["status", "cleared_at", "updated_at"])
            else:
                shipment.status = Shipment.Status.DUTY_PAID
                shipment.save(update_fields=["status", "updated_at"])

        return Response(PaymentSerializer(payment).data)


class MLToolsViewSet(viewsets.ViewSet):
    """Stateless ML utility endpoints not tied to a single model — HS-code
    suggestion, used while an importer is filling out a declaration."""
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=["post"])
    def suggest_hs_code(self, request):
        req = HSCodeSuggestRequestSerializer(data=request.data)
        req.is_valid(raise_exception=True)
        results = hs_suggester.suggest_hs_codes(req.validated_data["product_description"])
        return Response(HSCodeSuggestionResultSerializer(results, many=True).data)


class AnalyticsViewSet(viewsets.ViewSet):
    """Thin wrappers around the SQL views defined in
    sql/triggers_and_constraints.sql — kept as raw SQL rather than ORM
    aggregation since these are reporting views meant to be queryable
    directly by BI tools too."""
    permission_classes = [IsAuthenticated, IsDRIAnalystOrAdmin]

    def _query(self, sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            columns = [c[0] for c in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    @action(detail=False, methods=["get"])
    def clearance_time_by_port(self, request):
        return Response(self._query("SELECT * FROM avg_clearance_time_by_port LIMIT 1000;"))

    @action(detail=False, methods=["get"])
    def flagged_shipments(self, request):
        return Response(self._query("SELECT * FROM flagged_shipments_summary LIMIT 1000;"))

    @action(detail=False, methods=["get"])
    def duty_revenue_by_month(self, request):
        return Response(self._query("SELECT * FROM duty_revenue_by_month LIMIT 1000;"))


class MLPredictionLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only access to ML prediction logs."""
    serializer_class = MLPredictionLogSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["model_name"]
    ordering_fields = ["predicted_at"]

    def get_queryset(self):
        user = self.request.user
        qs = MLPredictionLog.objects.select_related("shipment").order_by("-predicted_at")
        if user.is_superuser or user.role in IsImporterExporterOwner.STAFF_ROLES:
            return qs
        return qs.filter(shipment__importer_exporter=user)


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only access to the append-only audit log."""
    serializer_class = AuditLogSerializer
    permission_classes = [IsAuthenticated, IsDRIAnalystOrAdmin]
    queryset = AuditLog.objects.order_by("-changed_at")
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["table_name", "action"]
    search_fields = ["record_id", "changed_by", "table_name"]
    ordering_fields = ["changed_at"]


class UserProfileView(APIView):
    """Retrieve and update the authenticated user's profile details."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        serializer = UserProfileSerializer(request.user)
        return Response(serializer.data)

    def patch(self, request):
        serializer = UserProfileSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def put(self, request):
        return self.patch(request)

