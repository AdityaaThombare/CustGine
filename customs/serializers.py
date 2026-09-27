from rest_framework import serializers
from .models import (
    User, HSCode, Shipment, Declaration, DutyAssessment,
    Inspection, Payment, MLPredictionLog, AuditLog,
)


class HSCodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = HSCode
        fields = "__all__"


class DutyAssessmentSerializer(serializers.ModelSerializer):
    total_payable_inr = serializers.ReadOnlyField()
    assessed_by_username = serializers.CharField(source="assessed_by.username", read_only=True)

    class Meta:
        model = DutyAssessment
        fields = "__all__"
        read_only_fields = ["assessed_by", "assessed_at"]


class DeclarationSerializer(serializers.ModelSerializer):
    hs_code_description = serializers.CharField(source="hs_code.description", read_only=True)
    duty_assessment = DutyAssessmentSerializer(read_only=True)

    class Meta:
        model = Declaration
        fields = [
            "id", "shipment", "hs_code", "hs_code_description",
            "product_description", "declared_value_inr", "quantity", "unit", "created_at",
            "duty_assessment",
        ]
        read_only_fields = ["id", "created_at", "duty_assessment"]


class InspectionSerializer(serializers.ModelSerializer):
    inspector_username = serializers.CharField(source="inspector.username", read_only=True)

    class Meta:
        model = Inspection
        fields = [
            "id", "shipment", "inspector", "inspector_username",
            "inspection_type", "result", "notes", "inspected_at", "created_at",
        ]
        read_only_fields = ["inspector", "created_at"]


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = "__all__"
        read_only_fields = ["created_at"]


class ShipmentSerializer(serializers.ModelSerializer):
    declarations = DeclarationSerializer(many=True, read_only=True)
    inspections = InspectionSerializer(many=True, read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)
    importer_exporter_username = serializers.CharField(source="importer_exporter.username", read_only=True)

    class Meta:
        model = Shipment
        fields = [
            "id", "shipment_ref", "importer_exporter", "importer_exporter_username",
            "direction", "carrier_name",
            "port_of_entry", "origin_country", "status",
            "risk_score", "fraud_flag", "predicted_clearance_days",
            "created_at", "updated_at", "cleared_at",
            "declarations", "inspections", "payments",
        ]
        read_only_fields = [
            "id", "shipment_ref", "status", "risk_score", "fraud_flag",
            "predicted_clearance_days", "created_at", "updated_at", "cleared_at",
        ]


class ShipmentListSerializer(serializers.ModelSerializer):
    importer_exporter_username = serializers.CharField(source="importer_exporter.username", read_only=True)

    class Meta:
        model = Shipment
        fields = [
            "id", "shipment_ref", "importer_exporter", "importer_exporter_username",
            "direction", "carrier_name",
            "port_of_entry", "origin_country", "status",
            "risk_score", "fraud_flag", "predicted_clearance_days",
            "created_at", "updated_at", "cleared_at",
        ]
        read_only_fields = fields


class ShipmentCreateSerializer(serializers.ModelSerializer):
    """Slim serializer used on initial filing — status is always FILED,
    ML fields are populated asynchronously afterward."""
    importer_exporter = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(), required=False
    )

    class Meta:
        model = Shipment
        fields = ["id", "shipment_ref", "importer_exporter", "direction", "carrier_name", "port_of_entry", "origin_country"]
        read_only_fields = ["id", "shipment_ref"]


class MLPredictionLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = MLPredictionLog
        fields = "__all__"


class HSCodeSuggestRequestSerializer(serializers.Serializer):
    product_description = serializers.CharField(max_length=500)


class HSCodeSuggestionResultSerializer(serializers.Serializer):
    hs_code = serializers.CharField()
    description = serializers.CharField()
    confidence = serializers.FloatField()


class UserProfileSerializer(serializers.ModelSerializer):
    role_display = serializers.CharField(source="get_role_display", read_only=True)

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



class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = '__all__'
