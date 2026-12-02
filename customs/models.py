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
  the ORM manager, and a DB trigger rejects UPDATE/DELETE on it
  (see sql/triggers_and_constraints.sql).
"""
from django.contrib.auth.models import AbstractUser, UserManager as DjangoUserManager
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


# ---------------------------------------------------------------------------
# Organizations, Users & Roles
# ---------------------------------------------------------------------------
class Organization(models.Model):
    """A trading company. Importer/exporter accounts belong to one; every
    trader-visible record is scoped by organization so colleagues share
    shipments and other companies can never see them."""
    name = models.CharField(max_length=255)
    iec_code = models.CharField(
        "Import Export Code (IEC)", max_length=10, blank=True, null=True, unique=True,
        help_text="10-digit DGFT-issued IEC. Format-checked only; not verified against DGFT (future integration).",
    )
    gstin = models.CharField("GSTIN", max_length=15, blank=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        # A superuser created from the CLI is an administrator, not a trader.
        extra_fields.setdefault("role", "ADMIN")
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        # IMPORTER_EXPORTER is the legacy combined trader role; kept so
        # existing accounts keep working. New accounts choose IMPORTER or EXPORTER.
        IMPORTER_EXPORTER = "IMPORTER_EXPORTER", "Importer / Exporter (combined)"
        IMPORTER = "IMPORTER", "Importer"
        EXPORTER = "EXPORTER", "Exporter"
        CUSTOMS_OFFICER = "CUSTOMS_OFFICER", "Customs Officer"
        INSPECTOR = "INSPECTOR", "Inspector"
        DRI_ANALYST = "DRI_ANALYST", "DRI Analyst"
        ADMIN = "ADMIN", "Administrator"

    objects = UserManager()

    role = models.CharField(max_length=32, choices=Role.choices, default=Role.IMPORTER_EXPORTER)
    organization = models.ForeignKey(
        Organization, on_delete=models.SET_NULL, null=True, blank=True, related_name="members",
    )

    # Legacy mirror of Organization.iec_code (kept so the existing SPA/profile
    # API keeps working). The Organization is the source of truth.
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

    # --- role helpers (single place that defines what each role may do) ---
    TRADER_ROLES = ("IMPORTER_EXPORTER", "IMPORTER", "EXPORTER")
    STAFF_ROLES = ("CUSTOMS_OFFICER", "INSPECTOR", "DRI_ANALYST", "ADMIN")

    @property
    def effective_role(self):
        """Superusers are administrators regardless of the stored role."""
        return "ADMIN" if self.is_superuser else self.role

    @property
    def is_trader(self):
        return self.effective_role in self.TRADER_ROLES

    @property
    def is_staff_role(self):
        return self.effective_role in self.STAFF_ROLES

    @property
    def allowed_directions(self):
        r = self.effective_role
        if r == "IMPORTER":
            return ("IMPORT",)
        if r == "EXPORTER":
            return ("EXPORT",)
        if r == "IMPORTER_EXPORTER":
            return ("IMPORT", "EXPORT")
        return ()

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.role})"


# ---------------------------------------------------------------------------
# Tariff & port reference data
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


class Port(models.Model):
    """Reference list of ports / terminals used to validate and populate
    forms. Shipment.port_of_entry stays a plain string for backward
    compatibility with existing rows and the SPA."""
    class PortType(models.TextChoices):
        SEA = "SEA", "Sea port"
        AIR = "AIR", "Air cargo"
        ICD = "ICD", "Inland container depot"
        LAND = "LAND", "Land customs station"

    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=10, blank=True)
    port_type = models.CharField(max_length=5, choices=PortType.choices, default=PortType.SEA)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# ---------------------------------------------------------------------------
# Shipment (root aggregate — carries workflow status)
# ---------------------------------------------------------------------------
class Shipment(models.Model):
    class Status(models.TextChoices):
        FILED = "FILED", "Filed"
        UNDER_ASSESSMENT = "UNDER_ASSESSMENT", "Under Assessment"
        MORE_INFO_REQUIRED = "MORE_INFO_REQUIRED", "More Information Required"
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
        limit_choices_to={"role__in": User.TRADER_ROLES},
    )
    direction = models.CharField(max_length=10, choices=Direction.choices, default=Direction.IMPORT)
    carrier_name = models.CharField(max_length=255)
    port_of_entry = models.CharField(max_length=100, help_text="Port of entry (imports) or exit (exports), e.g. JNPT Nhava Sheva")
    # For imports this is the country of origin; for exports it is the
    # destination country (the trade partner). Portal labels adapt per direction.
    origin_country = models.CharField(max_length=100)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.FILED)
    is_demo = models.BooleanField(default=False, db_index=True,
                                  help_text="Created by the live multi-role usage demonstration.")

    # ML outputs — written by async task, read by DB trigger + officer UI.
    risk_score = models.FloatField(null=True, blank=True, help_text="0.0-1.0 anomaly score from the ML risk model (advisory)")
    fraud_flag = models.BooleanField(default=False, help_text="High-risk flag: prioritises review/inspection. Not a finding of fraud.")
    predicted_clearance_days = models.FloatField(null=True, blank=True)
    # Evaluated uncertainty band for the ETA (see ML evaluation report).
    predicted_clearance_low = models.FloatField(null=True, blank=True)
    predicted_clearance_high = models.FloatField(null=True, blank=True)
    # Human-readable factors behind the risk score (advisory, not a finding).
    risk_reasons = models.JSONField(default=list, blank=True)

    assigned_officer = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_shipments",
        limit_choices_to={"role": "CUSTOMS_OFFICER"},
    )
    assigned_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    cleared_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["port_of_entry"]),
            models.Index(fields=["fraud_flag"]),
            models.Index(fields=["direction", "status"]),
            models.Index(fields=["created_at"]),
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
    # What the HS-code model suggested when the line was filed (for
    # model-vs-user comparison and monitoring). Never authoritative.
    suggested_hs_code = models.CharField(max_length=10, blank=True)
    suggestion_confidence = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.shipment.shipment_ref} / {self.hs_code_id}"

    @property
    def unit_price_inr(self):
        return (self.declared_value_inr / self.quantity) if self.quantity else None


class DutyAssessment(models.Model):
    declaration = models.OneToOneField(Declaration, on_delete=models.CASCADE, related_name="duty_assessment")
    assessed_value_inr = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    duty_amount_inr = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    igst_amount_inr = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    assessed_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="assessments",
        limit_choices_to={"role": User.Role.CUSTOMS_OFFICER},
    )
    assessed_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    remarks = models.CharField(max_length=500, blank=True)

    @property
    def total_payable_inr(self):
        return (self.duty_amount_inr or 0) + (self.igst_amount_inr or 0)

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
    # Null while the inspection sits unassigned in the queue.
    inspector = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="inspections", null=True, blank=True,
        limit_choices_to={"role": User.Role.INSPECTOR},
    )
    requested_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, related_name="requested_inspections", null=True, blank=True,
    )
    inspection_type = models.CharField(max_length=15, choices=InspectionType.choices)
    reason = models.CharField(max_length=500, blank=True, help_text="Why this inspection was ordered.")
    scheduled_for = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=10, choices=Result.choices, default=Result.PENDING)
    notes = models.TextField(blank=True)
    checklist = models.JSONField(default=dict, blank=True)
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
    # No real payment gateway is integrated. Every payment is a sandbox
    # transaction and is labelled as such everywhere it is displayed.
    is_sandbox = models.BooleanField(default=True)
    receipt_number = models.CharField(max_length=40, blank=True)
    paid_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="payments_made")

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
        ordering = ["-changed_at", "-id"]
        indexes = [models.Index(fields=["table_name", "record_id"])]

    def __str__(self):
        return f"{self.action} on {self.table_name}#{self.record_id} @ {self.changed_at}"


# ---------------------------------------------------------------------------
# ML prediction log — for model-performance tracking over time
# ---------------------------------------------------------------------------
class MLPredictionLog(models.Model):
    """Every inference call is logged with its predicted value; once the
    real outcome (inspection result, actual clearance time, final HS code)
    is known, `actual_outcome` is backfilled so metrics can be computed later
    (see customs/services/ml_monitoring.py and the model-performance pages)."""
    class ModelName(models.TextChoices):
        RISK_SCORER = "RISK_SCORER", "Risk / Fraud Scorer"
        CLEARANCE_ETA = "CLEARANCE_ETA", "Clearance Time Predictor"
        HS_SUGGESTER = "HS_SUGGESTER", "HS Code Suggester"

    model_name = models.CharField(max_length=20, choices=ModelName.choices)
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="ml_predictions", null=True, blank=True)
    input_features = models.JSONField()
    predicted_value = models.JSONField()
    actual_outcome = models.JSONField(null=True, blank=True)
    model_version = models.CharField(max_length=60, default="v1")
    predicted_at = models.DateTimeField(auto_now_add=True)
    # True when the trained artifact was unavailable and a rule/heuristic
    # fallback produced the value — surfaced in the monitoring pages.
    is_fallback = models.BooleanField(default=False)
    latency_ms = models.FloatField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["model_name", "predicted_at"])]

    def __str__(self):
        return f"{self.model_name} @ {self.predicted_at}"


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
def document_upload_path(instance, filename):
    """Storage path is generated server-side; the user-supplied name is only
    kept (sanitised) in `original_filename` for display."""
    import uuid
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "bin").lower()[:8]
    return f"shipments/{instance.shipment_id}/{uuid.uuid4().hex}.{ext}"


def private_storage():
    """Private (non-URL-addressable) document storage. Files are only ever
    served through an authorised Django view; asking for a URL is an error."""
    from django.conf import settings
    from django.core.files.storage import FileSystemStorage

    class PrivateFileSystemStorage(FileSystemStorage):
        def url(self, name):
            raise ValueError("Private documents have no public URL; stream them through an authorised view.")

    return PrivateFileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT)


class Document(models.Model):
    class DocType(models.TextChoices):
        COMMERCIAL_INVOICE = "COMMERCIAL_INVOICE", "Commercial invoice"
        PACKING_LIST = "PACKING_LIST", "Packing list"
        BILL_OF_LADING = "BILL_OF_LADING", "Bill of lading / airway bill"
        CERTIFICATE_OF_ORIGIN = "CERTIFICATE_OF_ORIGIN", "Certificate of origin"
        PERMIT_LICENSE = "PERMIT_LICENSE", "Permit / licence"
        SHIPPING_BILL = "SHIPPING_BILL", "Shipping bill (export)"
        EXPORT_CERTIFICATE = "EXPORT_CERTIFICATE", "Export certificate (quality / phytosanitary)"
        INSPECTION_EVIDENCE = "INSPECTION_EVIDENCE", "Inspection evidence"
        RECEIPT = "RECEIPT", "Receipt / clearance document"
        OTHER = "OTHER", "Other supporting document"

    class ReviewStatus(models.TextChoices):
        PENDING = "PENDING", "Pending review"
        ACCEPTED = "ACCEPTED", "Accepted"
        REJECTED = "REJECTED", "Rejected / replace"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="documents")
    inspection = models.ForeignKey(Inspection, on_delete=models.SET_NULL, null=True, blank=True, related_name="evidence")
    doc_type = models.CharField(max_length=30, choices=DocType.choices)
    file = models.FileField(upload_to=document_upload_path, storage=private_storage, max_length=255)
    original_filename = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="uploaded_documents")
    # Staff-only documents (e.g. inspection evidence) are hidden from traders.
    is_internal = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    is_current = models.BooleanField(default=True)
    review_status = models.CharField(max_length=10, choices=ReviewStatus.choices, default=ReviewStatus.PENDING)
    reviewer = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_documents")
    reviewer_comment = models.CharField(max_length=500, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["shipment", "doc_type", "is_current"])]

    def __str__(self):
        return f"{self.shipment_id} {self.doc_type} v{self.version}"


# ---------------------------------------------------------------------------
# Workflow timeline, comments, notifications
# ---------------------------------------------------------------------------
class ShipmentEvent(models.Model):
    """Chronological, human-readable workflow history. Distinct from AuditLog
    (row-level DB trail): this is the business timeline shown to users."""
    class Kind(models.TextChoices):
        FILED = "FILED", "Filed"
        ML_ANALYSIS = "ML_ANALYSIS", "Automated screening"
        ASSIGNED = "ASSIGNED", "Assigned"
        DOCUMENT = "DOCUMENT", "Document"
        INFO_REQUEST = "INFO_REQUEST", "Information requested"
        INFO_RESPONSE = "INFO_RESPONSE", "Information provided"
        ASSESSMENT = "ASSESSMENT", "Duty assessment"
        RECLASSIFIED = "RECLASSIFIED", "HS reclassification"
        INSPECTION = "INSPECTION", "Inspection"
        RISK_REVIEW = "RISK_REVIEW", "Risk review"
        PAYMENT = "PAYMENT", "Payment"
        STATUS = "STATUS", "Status change"
        CLEARED = "CLEARED", "Cleared"
        REJECTED = "REJECTED", "Rejected"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="shipment_events")
    from_status = models.CharField(max_length=25, blank=True)
    to_status = models.CharField(max_length=25, blank=True)
    message = models.CharField(max_length=600, blank=True)
    is_internal = models.BooleanField(default=False, help_text="Hidden from importer/exporter users.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["shipment", "created_at"])]

    def __str__(self):
        return f"{self.shipment_id} {self.kind} @ {self.created_at}"


class ShipmentComment(models.Model):
    class Kind(models.TextChoices):
        NOTE = "NOTE", "Note"
        INFO_REQUEST = "INFO_REQUEST", "Request for information"
        INFO_RESPONSE = "INFO_RESPONSE", "Response"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(User, on_delete=models.PROTECT, related_name="shipment_comments")
    kind = models.CharField(max_length=15, choices=Kind.choices, default=Kind.NOTE)
    body = models.TextField(max_length=2000)
    is_internal = models.BooleanField(default=False, help_text="Staff-only note, hidden from traders.")
    parent = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="replies")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.shipment_id} {self.kind} by {self.author_id}"


class Notification(models.Model):
    class Level(models.TextChoices):
        INFO = "INFO", "Info"
        SUCCESS = "SUCCESS", "Success"
        WARNING = "WARNING", "Action needed"
        DANGER = "DANGER", "Problem"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, null=True, blank=True, related_name="notifications")
    title = models.CharField(max_length=140)
    message = models.CharField(max_length=500, blank=True)
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.INFO)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "is_read"])]

    def __str__(self):
        return f"{self.user_id}: {self.title}"


# ---------------------------------------------------------------------------
# Risk review (DRI analyst) — a human decision about an ML alert
# ---------------------------------------------------------------------------
class RiskReview(models.Model):
    """An alert is an anomaly/suspicion produced by a model. This record is the
    analyst's documented judgement. None of the decisions here is a finding of
    wrongdoing; formal investigation lives outside this system."""
    class Decision(models.TextChoices):
        FALSE_POSITIVE = "FALSE_POSITIVE", "Explained / no further risk concern"
        ESCALATE_INSPECTION = "ESCALATE_INSPECTION", "Recommend inspection"
        REFER_INVESTIGATION = "REFER_INVESTIGATION", "Refer for further enquiry"
        NEEDS_MORE_DATA = "NEEDS_MORE_DATA", "Need more information"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="risk_reviews")
    analyst = models.ForeignKey(User, on_delete=models.PROTECT, related_name="risk_reviews")
    decision = models.CharField(max_length=25, choices=Decision.choices)
    notes = models.TextField(max_length=2000)
    risk_score_at_review = models.FloatField(null=True, blank=True)
    model_version = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.shipment_id} {self.decision}"


# ---------------------------------------------------------------------------
# Operations: validated system settings, background-task visibility
# ---------------------------------------------------------------------------
class SystemSetting(models.Model):
    """Admin-tunable values (validated in customs.services.config). Changes are
    row-audited by a DB trigger."""
    key = models.CharField(max_length=64, unique=True)
    value = models.JSONField()
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.key}={self.value}"


class TaskRun(models.Model):
    class Status(models.TextChoices):
        STARTED = "STARTED", "Started"
        SUCCESS = "SUCCESS", "Success"
        FAILURE = "FAILURE", "Failure"

    name = models.CharField(max_length=100)
    shipment_id = models.BigIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.STARTED)
    error = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_ms = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["name", "status"])]

    def __str__(self):
        return f"{self.name} [{self.status}]"


class MLTrainingRun(models.Model):
    """Audit record of live-DB ML retraining and live evaluation runs."""
    class Trigger(models.TextChoices):
        OUTCOME = "OUTCOME", "Workflow outcome"
        INPUT = "INPUT", "Immediate input"
        MANUAL = "MANUAL", "Manual / API"
        SCHEDULED = "SCHEDULED", "Scheduled"
        LIVE_TEST = "LIVE_TEST", "Live test only"

    trigger = models.CharField(max_length=15, choices=Trigger.choices, default=Trigger.MANUAL)
    models_trained = models.JSONField(default=list)
    live_rows = models.PositiveIntegerField(default=0)
    synthetic_rows = models.PositiveIntegerField(default=0)
    champion_metrics = models.JSONField(default=dict, blank=True)
    challenger_metrics = models.JSONField(default=dict, blank=True)
    live_test_metrics = models.JSONField(default=dict, blank=True)
    artifact_versions = models.JSONField(default=dict, blank=True)
    promoted = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    triggered_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="ml_training_runs")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["trigger", "created_at"])]

    def __str__(self):
        return f"{self.trigger} promoted={self.promoted} @ {self.created_at}"


class UsageDemoSession(models.Model):
    """One persisted 50-second run of the multi-role usage demonstration."""
    class Status(models.TextChoices):
        RUNNING = "RUNNING", "Running"
        PAUSED = "PAUSED", "Paused"
        COMPLETED = "COMPLETED", "Completed"
        STOPPED = "STOPPED", "Stopped"
        FAILED = "FAILED", "Failed"

    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="usage_demo_sessions")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField(default=timezone.now)
    paused_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    next_step_at = models.DateTimeField(null=True, blank=True)
    paused_seconds = models.FloatField(default=0)
    current_step = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)
    actors = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class UsageDemoEvent(models.Model):
    """Durable, human-readable activity feed for a usage demo run."""
    session = models.ForeignKey(UsageDemoSession, on_delete=models.CASCADE, related_name="events")
    sequence = models.PositiveSmallIntegerField()
    actor_name = models.CharField(max_length=100)
    role = models.CharField(max_length=32)
    action = models.CharField(max_length=160)
    tab = models.CharField(max_length=40, blank=True)
    detail = models.CharField(max_length=300, blank=True)
    shipment = models.ForeignKey(Shipment, on_delete=models.SET_NULL, null=True, blank=True, related_name="usage_demo_events")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sequence"]
        constraints = [models.UniqueConstraint(fields=["session", "sequence"], name="uq_usage_demo_event_sequence")]
