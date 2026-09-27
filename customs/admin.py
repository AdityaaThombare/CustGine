from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import display

from .models import (
    User, HSCode, Shipment, Declaration, DutyAssessment,
    Inspection, Payment, AuditLog, MLPredictionLog,
)


@admin.register(User)
class UserAdmin(ModelAdmin, DjangoUserAdmin):
    list_display = ("username", "role", "organization_name", "iec_code", "identity_verified", "is_staff")
    list_filter = ("role", "identity_verified")
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("Customs Profile", {
            "fields": (
                "role", "iec_code", "organization_name", "phone_number",
                "identity_verified", "identity_verification_provider",
            ),
        }),
    )


@admin.register(HSCode)
class HSCodeAdmin(ModelAdmin):
    list_display = ("hs_code", "description", "chapter", "duty_rate_percent", "igst_rate_percent", "is_restricted")
    list_filter = ("chapter", "is_restricted")
    search_fields = ("hs_code", "description")


class DeclarationInline(TabularInline):
    model = Declaration
    extra = 0


class InspectionInline(TabularInline):
    model = Inspection
    extra = 0


class PaymentInline(TabularInline):
    model = Payment
    extra = 0


@admin.register(Shipment)
class ShipmentAdmin(ModelAdmin):
    list_display = (
        "shipment_ref", "importer_exporter", "direction", "port_of_entry",
        "status_badge", "risk_score_display", "fraud_badge", "predicted_clearance_days", "created_at",
    )
    list_filter = ("status", "direction", "port_of_entry", "fraud_flag")
    search_fields = ("shipment_ref", "importer_exporter__username", "importer_exporter__organization_name")
    readonly_fields = ("shipment_ref", "risk_score", "fraud_flag", "predicted_clearance_days", "created_at", "updated_at")
    inlines = [DeclarationInline, InspectionInline, PaymentInline]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        user = request.user
        if user.is_superuser or getattr(user, "role", None) in (
            User.Role.CUSTOMS_OFFICER, User.Role.INSPECTOR, User.Role.DRI_ANALYST, User.Role.ADMIN,
        ):
            return qs
        return qs.filter(importer_exporter=user)

    @display(
        description="Status",
        label={
            "FILED": "info",
            "UNDER_ASSESSMENT": "warning",
            "INSPECTION_PENDING": "warning",
            "DUTY_PENDING": "info",
            "DUTY_PAID": "primary",
            "CLEARED": "success",
            "REJECTED": "danger",
        },
    )
    def status_badge(self, obj):
        return obj.status

    @display(description="Fraud Flag", boolean=True)
    def fraud_badge(self, obj):
        return obj.fraud_flag

    @display(description="Risk Score")
    def risk_score_display(self, obj):
        return f"{obj.risk_score:.2f}" if obj.risk_score is not None else "-"


@admin.register(Declaration)
class DeclarationAdmin(ModelAdmin):
    list_display = ("shipment", "hs_code", "product_description", "declared_value_inr", "quantity", "unit")
    search_fields = ("shipment__shipment_ref", "product_description")


@admin.register(DutyAssessment)
class DutyAssessmentAdmin(ModelAdmin):
    list_display = ("declaration", "assessed_value_inr", "duty_amount_inr", "igst_amount_inr", "assessed_by", "assessed_at")


@admin.register(Inspection)
class InspectionAdmin(ModelAdmin):
    list_display = ("shipment", "inspection_type", "result", "inspector", "inspected_at")
    list_filter = ("inspection_type", "result")


@admin.register(Payment)
class PaymentAdmin(ModelAdmin):
    list_display = ("shipment", "amount_inr", "status", "gateway_reference", "paid_at")
    list_filter = ("status",)


@admin.register(AuditLog)
class AuditLogAdmin(ModelAdmin):
    list_display = ("table_name", "record_id", "action", "changed_by", "changed_at")
    list_filter = ("table_name", "action")
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MLPredictionLog)
class MLPredictionLogAdmin(ModelAdmin):
    list_display = ("model_name", "shipment", "model_version", "predicted_at")
    list_filter = ("model_name", "model_version")