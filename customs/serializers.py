from decimal import Decimal

from rest_framework import serializers

from .models import (
    AuditLog, Declaration, Document, DutyAssessment, HSCode, Inspection, MLPredictionLog, Notification,
    Payment, RiskReview, Shipment, ShipmentComment, ShipmentEvent, User,
)
from .validators import validate_iec


class HSCodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = HSCode
        fields = "__all__"


class DutyAssessmentSerializer(serializers.ModelSerializer):
    total_payable_inr = serializers.ReadOnlyField()
    assessed_by_username = serializers.CharField(source="assessed_by.username", read_only=True)

    class Meta:
        model = DutyAssessment
        fields = ["id", "declaration", "assessed_value_inr", "duty_amount_inr", "igst_amount_inr",
                  "total_payable_inr", "assessed_by", "assessed_by_username", "assessed_at", "updated_at", "remarks"]
        read_only_fields = fields


class DeclarationSerializer(serializers.ModelSerializer):
    hs_code_description = serializers.CharField(source="hs_code.description", read_only=True)
    duty_assessment = DutyAssessmentSerializer(read_only=True)

    class Meta:
        model = Declaration
        fields = [
            "id", "shipment", "hs_code", "hs_code_description",
            "product_description", "declared_value_inr", "quantity", "unit", "created_at",
            "suggested_hs_code", "suggestion_confidence", "duty_assessment",
        ]
        read_only_fields = ["id", "created_at", "suggested_hs_code", "suggestion_confidence", "duty_assessment"]

    def validate_declared_value_inr(self, v):
        if v < 0:
            raise serializers.ValidationError("Declared value cannot be negative.")
        return v

    def validate_quantity(self, v):
        if v <= 0:
            raise serializers.ValidationError("Quantity must be greater than zero.")
        return v


class InspectionSerializer(serializers.ModelSerializer):
    """Staff view (includes findings, checklist)."""
    inspector_username = serializers.CharField(source="inspector.username", read_only=True, default=None)
    shipment_ref = serializers.CharField(source="shipment.shipment_ref", read_only=True)

    class Meta:
        model = Inspection
        fields = ["id", "shipment", "shipment_ref", "inspector", "inspector_username", "requested_by",
                  "inspection_type", "reason", "scheduled_for", "result", "notes", "checklist",
                  "inspected_at", "created_at"]
        read_only_fields = fields


class InspectionTraderSerializer(serializers.ModelSerializer):
    """Importer/exporter view: outcome only - no findings, checklist or inspector identity."""
    class Meta:
        model = Inspection
        fields = ["id", "shipment", "inspection_type", "result", "inspected_at", "created_at"]
        read_only_fields = fields


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = ["id", "shipment", "amount_inr", "gateway_reference", "status", "paid_at", "created_at",
                  "is_sandbox", "receipt_number"]
        read_only_fields = fields


class ShipmentListSerializer(serializers.ModelSerializer):
    """Staff list view (includes risk fields)."""
    importer_exporter_username = serializers.CharField(source="importer_exporter.username", read_only=True)
    organization_name = serializers.CharField(source="importer_exporter.organization.name", read_only=True, default="")

    class Meta:
        model = Shipment
        fields = [
            "id", "shipment_ref", "importer_exporter", "importer_exporter_username", "organization_name",
            "direction", "carrier_name", "port_of_entry", "origin_country", "status",
            "is_demo",
            "risk_score", "fraud_flag", "predicted_clearance_days",
            "predicted_clearance_low", "predicted_clearance_high", "assigned_officer",
            "created_at", "updated_at", "cleared_at",
        ]
        read_only_fields = fields


class ShipmentTraderListSerializer(ShipmentListSerializer):
    """Importer/exporter view: risk score, flag and reasons are never exposed."""
    class Meta(ShipmentListSerializer.Meta):
        fields = [f for f in ShipmentListSerializer.Meta.fields
                  if f not in ("risk_score", "fraud_flag", "assigned_officer", "importer_exporter")]
        read_only_fields = fields


class ShipmentSerializer(ShipmentListSerializer):
    declarations = DeclarationSerializer(many=True, read_only=True)
    inspections = InspectionSerializer(many=True, read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)

    class Meta(ShipmentListSerializer.Meta):
        fields = ShipmentListSerializer.Meta.fields + ["risk_reasons", "declarations", "inspections", "payments"]
        read_only_fields = fields


class ShipmentTraderSerializer(ShipmentTraderListSerializer):
    declarations = DeclarationSerializer(many=True, read_only=True)
    inspections = InspectionTraderSerializer(many=True, read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)

    class Meta(ShipmentTraderListSerializer.Meta):
        fields = ShipmentTraderListSerializer.Meta.fields + ["declarations", "inspections", "payments"]
        read_only_fields = fields


class ShipmentCreateSerializer(serializers.ModelSerializer):
    """Filing input. The owner is always the authenticated trader and the
    status is always FILED - neither can be supplied by the client."""
    class Meta:
        model = Shipment
        fields = ["id", "shipment_ref", "direction", "carrier_name", "port_of_entry", "origin_country"]
        read_only_fields = ["id", "shipment_ref"]

    def validate_origin_country(self, value):
        return _check_country(value)


def _check_country(value):
    from .services.countries import allowed_countries, canonical_country
    c = canonical_country(value)
    if c is None:
        raise serializers.ValidationError("Trade is currently accepted only with: " + ", ".join(allowed_countries()) + ".")
    return c


class ShipmentUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shipment
        fields = ["carrier_name", "port_of_entry", "origin_country"]

    def validate_origin_country(self, value):
        return _check_country(value)


class ShipmentEventSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = ShipmentEvent
        fields = ["id", "kind", "actor_name", "from_status", "to_status", "message", "is_internal", "created_at"]
        read_only_fields = fields

    def get_actor_name(self, obj):
        return (obj.actor.get_full_name() or obj.actor.username) if obj.actor else "System"


class ShipmentCommentSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = ShipmentComment
        fields = ["id", "kind", "author_name", "body", "is_internal", "created_at"]
        read_only_fields = ["id", "kind", "author_name", "created_at"]

    def get_author_name(self, obj):
        return obj.author.get_full_name() or obj.author.username


class CommentInputSerializer(serializers.Serializer):
    body = serializers.CharField(max_length=2000)
    internal = serializers.BooleanField(required=False, default=False)


class MessageInputSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=2000)


class AssessInputSerializer(serializers.Serializer):
    # declaration id -> assessed value. Duty/IGST are NOT accepted: the database computes them.
    adjustments = serializers.DictField(child=serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal('0')),
                                        required=False)
    remarks = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class RouteInputSerializer(serializers.Serializer):
    order_inspection = serializers.BooleanField(required=False, default=False)
    inspection_type = serializers.ChoiceField(choices=Inspection.InspectionType.choices, required=False)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class ReasonInputSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000)


class AssignInputSerializer(serializers.Serializer):
    officer = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(role=User.Role.CUSTOMS_OFFICER, is_active=True))


class RiskReviewInputSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=RiskReview.Decision.choices)
    notes = serializers.CharField(max_length=2000)


class RiskReviewSerializer(serializers.ModelSerializer):
    analyst_name = serializers.CharField(source="analyst.username", read_only=True)

    class Meta:
        model = RiskReview
        fields = ["id", "shipment", "analyst_name", "decision", "notes", "risk_score_at_review", "model_version", "created_at"]
        read_only_fields = fields


class InspectionRecordSerializer(serializers.Serializer):
    result = serializers.ChoiceField(choices=[("PASS", "Pass"), ("FAIL", "Fail")])
    notes = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    checklist = serializers.DictField(child=serializers.BooleanField(), required=False, default=dict)


class InspectionAssignSerializer(serializers.Serializer):
    inspector = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(role=User.Role.INSPECTOR, is_active=True))
    scheduled_for = serializers.DateTimeField(required=False, allow_null=True)


class DocumentSerializer(serializers.ModelSerializer):
    uploaded_by_name = serializers.CharField(source="uploaded_by.username", read_only=True)
    doc_type_display = serializers.CharField(source="get_doc_type_display", read_only=True)

    class Meta:
        model = Document
        fields = ["id", "shipment", "doc_type", "doc_type_display", "original_filename", "content_type",
                  "size_bytes", "sha256", "version", "is_current", "review_status", "reviewer_comment",
                  "reviewed_at", "uploaded_by_name", "created_at"]
        read_only_fields = fields


class DocumentUploadSerializer(serializers.Serializer):
    doc_type = serializers.ChoiceField(choices=Document.DocType.choices)
    file = serializers.FileField()


class DocumentReviewSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=[("ACCEPTED", "Accepted"), ("REJECTED", "Rejected")])
    comment = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "shipment", "title", "message", "level", "is_read", "created_at"]
        read_only_fields = ["id", "shipment", "title", "message", "level", "created_at"]


class MLPredictionLogSerializer(serializers.ModelSerializer):
    shipment_ref = serializers.CharField(source="shipment.shipment_ref", read_only=True, default=None)

    class Meta:
        model = MLPredictionLog
        fields = ["id", "model_name", "shipment", "shipment_ref", "input_features", "predicted_value",
                  "actual_outcome", "model_version", "predicted_at", "is_fallback", "latency_ms"]
        read_only_fields = fields


class HSCodeSuggestRequestSerializer(serializers.Serializer):
    product_description = serializers.CharField(max_length=500)


class HSCodeSuggestionResultSerializer(serializers.Serializer):
    hs_code = serializers.CharField()
    description = serializers.CharField()
    confidence = serializers.FloatField(allow_null=True)
    low_confidence = serializers.BooleanField(required=False)
    duty_rate_percent = serializers.FloatField(required=False)
    igst_rate_percent = serializers.FloatField(required=False)
    is_restricted = serializers.BooleanField(required=False)


class UserProfileSerializer(serializers.ModelSerializer):
    """Self-service profile. Role, staff flags and verification status are
    read-only (mass-assignment safe); only contact/organization details are editable."""
    role_display = serializers.CharField(source="get_role_display", read_only=True)
    iec_code = serializers.CharField(required=False, allow_blank=True, allow_null=True, validators=[validate_iec])

    class Meta:
        model = User
        fields = [
            "id", "username", "first_name", "last_name", "email",
            "role", "role_display", "iec_code", "organization_name", "phone_number",
            "identity_verified", "identity_verification_provider",
            "is_superuser", "is_staff", "date_joined",
        ]
        read_only_fields = [
            "id", "username", "role", "role_display", "identity_verified",
            "identity_verification_provider", "is_superuser", "is_staff", "date_joined",
        ]

    def validate_iec_code(self, value):
        value = (value or "").strip().upper() or None
        if value:
            clash = User.objects.filter(iec_code=value).exclude(pk=self.instance.pk).exists()
            from .models import Organization
            org_clash = Organization.objects.filter(iec_code=value).exclude(pk=self.instance.organization_id or 0).exists()
            if clash or org_clash:
                raise serializers.ValidationError("This IEC is already registered to another account.")
        return value

    def update(self, instance, validated_data):
        if not instance.is_trader:   # staff accounts have no IEC / organization of their own
            validated_data.pop("iec_code", None)
        instance = super().update(instance, validated_data)
        org = instance.organization
        if org is not None and instance.is_trader:
            changed = []
            if instance.organization_name and org.name != instance.organization_name:
                org.name = instance.organization_name; changed.append("name")
            if instance.iec_code and org.iec_code != instance.iec_code:
                org.iec_code = instance.iec_code; changed.append("iec_code")
            if changed:
                org.save(update_fields=changed)
        return instance


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = "__all__"
        read_only_fields = [f.name for f in AuditLog._meta.fields]
