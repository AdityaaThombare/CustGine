"""
Core schema for the Unified Customs & Trade Logistics Clearing Engine.

Design notes
------------
- Money fields use DecimalField, never float, to avoid rounding drift in
  duty/valuation figures.
- `Shipment.status` is the single source of truth for workflow state. Valid
  transitions are enforced in the database via triggers
  (see sql/triggers_and_constraints.sql) — NOT only in application code —
  so integrity holds even under direct DB access or a buggy client.
- `risk_score` / `fraud_flag` / `predicted_clearance_days` are ML outputs,
  written back by an async Celery task (see signals.py, tasks.py). They are
  advisory inputs to routing, never the sole authority for duty/legal
  decisions (see README §5).
- `AuditLog` is intentionally append-only: no update()/delete() exposed via
  the ORM manager, and at the DB level the application role has no
  UPDATE/DELETE grant on this table (see sql/triggers_and_constraints.sql).
"""
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator
from django.db import models


# ---------------------------------------------------------------------------
# Users & Roles
# ---------------------------------------------------------------------------
class User(AbstractUser):
    class Role(models.TextChoices):
        IMPORTER_EXPORTER = "IMPORTER_EXPORTER", "Importer / Exporter"
        CUSTOMS_OFFICER = "CUSTOMS_OFFICER", "Customs Officer"
        INSPECTOR = "INSPECTOR", "Inspector"
        DRI_ANALYST = "DRI_ANALYST", "DRI Analyst"
        ADMIN = "ADMIN", "Administrator"

    role = models.CharField(max_length=32, choices=Role.choices, default=Role.IMPORTER_EXPORTER)

    # Real Indian trade identifier for importer/exporter accounts (DGFT-issued).
    iec_code = models.CharField(
        "Import Export Code (IEC)", max_length=10, blank=True, null=True, unique=True,
        help_text="10-digit DGFT-issued Import Export Code; required for Importer/Exporter role."
    )
    organization_name = models.CharField(max_length=255, blank=True)
    phone_number = models.CharField(max_length=15, blank=True)

    # Pluggable-identity-verification hook: in production this would be set
    # by an Aadhaar e-KYC / DSC (Digital Signature Certificate) integration,
    # not implemented here — kept as a boolean + provider field so the
    # verification backend can be swapped without touching the rest of the app.
    identity_verified = models.BooleanField(default=False)
    identity_verification_provider = models.CharField(
        max_length=50, blank=True,
        help_text="e.g. 'aadhaar_ekyc', 'dsc', 'manual' — integration stub."
    )

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.role})"


# ---------------------------------------------------------------------------
# Tariff reference data
# ---------------------------------------------------------------------------
class HSCode(models.Model):
    """Harmonized System tariff code, seeded from the Indian Customs Tariff
    chapter structure (see management command seed_hscodes)."""
    hs_code = models.CharField(max_length=10, primary_key=True)
    description = models.CharField(max_length=500)
    chapter = models.CharField(max_length=4, help_text="2-digit HS chapter, e.g. '85' Electrical machinery")
    duty_rate_percent = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0)])
    igst_rate_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    is_restricted = models.BooleanField(default=False, help_text="Requires additional agency clearance (FSSAI/Plant Quarantine/etc.)")

    class Meta:
        ordering = ["hs_code"]
        indexes = [models.Index(fields=["chapter"])]

    def __str__(self):
        return f"{self.hs_code} — {self.description[:50]}"


# ---------------------------------------------------------------------------
# Shipment (root aggregate — carries workflow status)
# ---------------------------------------------------------------------------
class Shipment(models.Model):
    class Status(models.TextChoices):
        FILED = "FILED", "Filed"
        UNDER_ASSESSMENT = "UNDER_ASSESSMENT", "Under Assessment"
        INSPECTION_PENDING = "INSPECTION_PENDING", "Inspection Pending"
        DUTY_PENDING = "DUTY_PENDING", "Duty Pending"
        DUTY_PAID = "DUTY_PAID", "Duty Paid"
        CLEARED = "CLEARED", "Cleared"
        REJECTED = "REJECTED", "Rejected"

    class Direction(models.TextChoices):
        IMPORT = "IMPORT", "Import"
        EXPORT = "EXPORT", "Export"

    shipment_ref = models.CharField(max_length=30, unique=True, editable=False, help_text="Human-readable reference, e.g. SHP-2026-000123")
    importer_exporter = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="shipments",
        limit_choices_to={"role": User.Role.IMPORTER_EXPORTER},
    )
    direction = models.CharField(max_length=10, choices=Direction.choices, default=Direction.IMPORT)
    carrier_name = models.CharField(max_length=255)
    port_of_entry = models.CharField(max_length=100, help_text="e.g. JNPT Nhava Sheva, ICD Tughlakabad")
    origin_country = models.CharField(max_length=100)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.FILED)

    # ML outputs — written by async task, read by DB trigger + officer UI.
    risk_score = models.FloatField(null=True, blank=True, help_text="0.0-1.0 anomaly/fraud likelihood from ML risk model")
    fraud_flag = models.BooleanField(default=False)
    predicted_clearance_days = models.FloatField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    cleared_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["port_of_entry"]),
            models.Index(fields=["fraud_flag"]),
        ]

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)
        if is_new and not self.shipment_ref:
            from django.utils import timezone
            year = self.created_at.year if self.created_at else timezone.now().year
            self.shipment_ref = f"SHP-{year}-{self.id:06d}"
            super().save(update_fields=['shipment_ref'])

    def __str__(self):
        return self.shipment_ref


class Declaration(models.Model):
    """A shipment can (rarely) carry more than one commodity line; each line
    is a Declaration referencing one HS code."""
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="declarations")
    hs_code = models.ForeignKey(HSCode, on_delete=models.PROTECT, related_name="declarations")
    product_description = models.CharField(max_length=500)
    declared_value_inr = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])
    quantity = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(0)])
    unit = models.CharField(max_length=20, default="units")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.shipment.shipment_ref} / {self.hs_code_id}"


class DutyAssessment(models.Model):
    declaration = models.OneToOneField(Declaration, on_delete=models.CASCADE, related_name="duty_assessment")
    assessed_value_inr = models.DecimalField(max_digits=14, decimal_places=2)
    duty_amount_inr = models.DecimalField(max_digits=14, decimal_places=2)
    igst_amount_inr = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    assessed_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="assessments",
        limit_choices_to={"role": User.Role.CUSTOMS_OFFICER},
    )
    assessed_at = models.DateTimeField(auto_now_add=True)

    @property
    def total_payable_inr(self):
        return self.duty_amount_inr + self.igst_amount_inr

    def __str__(self):
        return f"Assessment for {self.declaration}"


class Inspection(models.Model):
    class InspectionType(models.TextChoices):
        DOCUMENT = "DOCUMENT", "Document Check"
        PHYSICAL = "PHYSICAL", "Physical Examination"
        XRAY = "XRAY", "X-Ray Scan"

    class Result(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PASS_ = "PASS", "Pass"
        FAIL = "FAIL", "Fail"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="inspections")
    inspector = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="inspections",
        limit_choices_to={"role": User.Role.INSPECTOR},
    )
    inspection_type = models.CharField(max_length=15, choices=InspectionType.choices)
    result = models.CharField(max_length=10, choices=Result.choices, default=Result.PENDING)
    notes = models.TextField(blank=True)
    inspected_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.shipment.shipment_ref} — {self.inspection_type} ({self.result})"


class Payment(models.Model):
    class PaymentStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="payments")
    amount_inr = models.DecimalField(max_digits=14, decimal_places=2)
    # Real-world integration point: ICEGATE e-payment gateway / Bharatkosh.
    # Simulated here via a stub reference number.
    gateway_reference = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=15, choices=PaymentStatus.choices, default=PaymentStatus.PENDING)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Payment {self.id} for {self.shipment.shipment_ref} ({self.status})"


# ---------------------------------------------------------------------------
# Audit trail — append-only
# ---------------------------------------------------------------------------
class AuditLog(models.Model):
    """Populated exclusively by PostgreSQL triggers (see sql/), not by
    application code, so the trail holds even for direct DB writes."""
    table_name = models.CharField(max_length=100)
    record_id = models.CharField(max_length=50)
    action = models.CharField(max_length=10)  # INSERT / UPDATE / DELETE
    old_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    changed_by = models.CharField(max_length=150, blank=True)
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-changed_at"]
        indexes = [models.Index(fields=["table_name", "record_id"])]

    def __str__(self):
        return f"{self.action} on {self.table_name}#{self.record_id} @ {self.changed_at}"


# ---------------------------------------------------------------------------
# ML prediction log — for model-performance tracking over time
# ---------------------------------------------------------------------------
class MLPredictionLog(models.Model):
    """Every inference call is logged with its predicted value; once the
    real outcome (inspection result) is known, `actual_outcome` is backfilled
    so precision/recall can be computed later (see analytics view in
    sql/triggers_and_constraints.sql and the admin dashboard)."""
    class ModelName(models.TextChoices):
        RISK_SCORER = "RISK_SCORER", "Risk / Fraud Scorer"
        CLEARANCE_ETA = "CLEARANCE_ETA", "Clearance Time Predictor"
        HS_SUGGESTER = "HS_SUGGESTER", "HS Code Suggester"

    model_name = models.CharField(max_length=20, choices=ModelName.choices)
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="ml_predictions", null=True, blank=True)
    input_features = models.JSONField()
    predicted_value = models.JSONField()
    actual_outcome = models.JSONField(null=True, blank=True)
    model_version = models.CharField(max_length=30, default="v1")
    predicted_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.model_name} @ {self.predicted_at}"
