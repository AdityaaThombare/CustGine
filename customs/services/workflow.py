"""Application-level workflow service.

Every state-changing action in the portals and the REST API goes through a
function here. Each one:
  1. checks the actor's role and object-level permission (deny by default),
  2. validates the business pre-conditions and gives a readable error,
  3. performs the change inside one transaction with a row lock,
  4. writes a ShipmentEvent (timeline) and Notifications.

PostgreSQL remains the final authority: the triggers in
sql/triggers_and_constraints.sql re-check the legal transitions and money
rules, and any database refusal is surfaced here as a WorkflowError rather
than being worked around.

ML output is advisory throughout. Nothing here rejects or clears a shipment
because of a score; every such move is a human action recorded against an actor.
"""
import functools
import logging
import re
import uuid
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.utils import timezone

from customs.db import set_db_actor
from customs.models import (
    Declaration, Document, DutyAssessment, HSCode, Inspection, Notification, Payment, Port,
    RiskReview, Shipment, ShipmentComment, ShipmentEvent, User,
)
from customs.services import documents as docsvc
from customs.services.countries import allowed_countries, canonical_country
from customs.services.access import visible_shipments
from customs.services.dispatch import dispatch_after_commit
from customs.services.notifications import notify, notify_role, notify_trader

logger = logging.getLogger("customs.workflow")

S = Shipment.Status
EV = ShipmentEvent.Kind
LEVEL = Notification.Level

TERMINAL = (S.CLEARED, S.REJECTED)

FRIENDLY_CONSTRAINTS = {
    "chk_inspection_fail_has_notes": "A failed inspection must include an explanation.",
    "chk_quantity_positive": "Quantity must be greater than zero.",
    "chk_declared_value_positive": "Declared value cannot be negative.",
    "uq_declaration_shipment_hs_product": "This product line is already declared on the shipment.",
}


class WorkflowError(Exception):
    """A business-rule violation with a message safe to show to the user."""


def _clean_db_message(exc: Exception) -> str:
    text = str(exc)
    for name, friendly in FRIENDLY_CONSTRAINTS.items():
        if name in text:
            return friendly
    first = text.strip().splitlines()[0] if text.strip() else "The database rejected this change."
    # Only messages raised deliberately by our triggers are surfaced verbatim.
    if re.match(r"^(Cannot|Illegal|Duty|A |An |Only |Payment|Inspection|Declaration|Declarations|Shipment|Importer|Exporter|Supplied|Assessed)", first):
        return first
    logger.warning("Unrecognised database error: %s", first)
    return "The change was rejected by the database integrity rules."


def action(fn):
    """Run in one transaction; translate DB-rule violations into WorkflowError."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            with transaction.atomic():
                return fn(*args, **kwargs)
        except DatabaseError as exc:
            raise WorkflowError(_clean_db_message(exc)) from exc
        except ValidationError as exc:
            raise WorkflowError("; ".join(exc.messages)) from exc
    return wrapper


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _actor(user):
    set_db_actor(user.username if user else "system:workflow")


def _dispatch_retrain(trigger: str, models: tuple[str, ...], actor=None):
    # Live usage-demo outcomes are synthetic exercises and must never become
    # automatic training labels for the production-facing model pipeline.
    if actor and actor.username.startswith("usage_demo_"):
        return
    from django.conf import settings
    enabled = (
        getattr(settings, "ML_AUTO_RETRAIN_ON_INPUT", False)
        if trigger == "INPUT"
        else getattr(settings, "ML_AUTO_RETRAIN_ON_OUTCOME", False)
    )
    if enabled:
        from customs.tasks import retrain_live_models_task
        dispatch_after_commit(retrain_live_models_task, trigger, list(models))


def _require_role(user, *roles):
    if not (user and user.is_authenticated and user.is_active and user.role in roles):
        raise PermissionDenied("Your role is not permitted to perform this action.")


def _lock(shipment) -> Shipment:
    pk = shipment.pk if isinstance(shipment, Shipment) else shipment
    return (Shipment.objects.select_for_update(of=("self",)).select_related("importer_exporter", "assigned_officer").get(pk=pk))


def _event(shipment, kind, actor, message="", *, from_status="", to_status="", internal=False):
    return ShipmentEvent.objects.create(
        shipment=shipment, kind=kind, actor=actor, message=message[:600],
        from_status=from_status, to_status=to_status, is_internal=internal,
    )


def _change_status(shipment, new_status, actor, kind, message, *, internal=False):
    old = shipment.status
    shipment.status = new_status
    shipment.save(update_fields=["status", "updated_at"])
    if new_status == S.CLEARED:  # cleared_at is stamped by the DB trigger
        shipment.refresh_from_db(fields=["cleared_at"])
    _event(shipment, kind, actor, message, from_status=old, to_status=new_status, internal=internal)


def _require_trader_access(user, shipment):
    if not visible_shipments(user).filter(pk=shipment.pk).exists():
        raise PermissionDenied("You do not have access to this shipment.")


def _officer_gate(shipment, officer):
    """The assigned officer (or any officer if unassigned, who then claims it)."""
    _require_role(officer, User.Role.CUSTOMS_OFFICER)
    if shipment.assigned_officer_id and shipment.assigned_officer_id != officer.id:
        raise PermissionDenied(
            f"This shipment is assigned to {shipment.assigned_officer.get_full_name() or shipment.assigned_officer.username}. "
            "Ask for it to be reassigned first.")
    if shipment.assigned_officer_id is None:
        shipment.assigned_officer = officer
        shipment.assigned_at = timezone.now()
        shipment.save(update_fields=["assigned_officer", "assigned_at", "updated_at"])
        _event(shipment, EV.ASSIGNED, officer, f"Claimed by {officer.get_full_name() or officer.username}.", internal=True)


def total_due(shipment) -> Decimal:
    total = Decimal("0")
    for a in DutyAssessment.objects.filter(declaration__shipment=shipment):
        total += (a.duty_amount_inr or 0) + (a.igst_amount_inr or 0)
    return total


def _all_assessed(shipment) -> bool:
    n = shipment.declarations.count()
    return n > 0 and DutyAssessment.objects.filter(declaration__shipment=shipment).count() == n


def ensure_pending_payment(shipment) -> Payment:
    """Create or re-sync the single pending (sandbox) payment for the assessed total."""
    total = total_due(shipment)
    pay = shipment.payments.filter(status=Payment.PaymentStatus.PENDING).order_by("-id").first()
    if pay is None:
        pay = Payment.objects.create(shipment=shipment, amount_inr=total, is_sandbox=True)
    elif pay.amount_inr != total:
        pay.amount_inr = total
        pay.save(update_fields=["amount_inr"])
    return pay


# ---------------------------------------------------------------------------
# filing & submission
# ---------------------------------------------------------------------------
@action
def file_shipment(actor, *, direction, carrier_name, port_of_entry, origin_country, lines):
    """Create a shipment with its declaration lines for a trader.

    `lines`: [{hs_code, product_description, declared_value_inr, quantity, unit}].
    The HS suggestion stored on each line is recomputed server-side (never
    taken from the client) so model-vs-user monitoring cannot be spoofed.
    """
    if not actor.is_trader:
        raise PermissionDenied("Only importer/exporter accounts can file shipments.")
    if direction not in actor.allowed_directions:
        raise PermissionDenied(f"Your account is not permitted to file {direction.lower()} shipments.")
    if actor.organization is not None and not actor.organization.is_active:
        raise PermissionDenied("Your organization is suspended.")
    country = canonical_country(origin_country)
    if country is None:
        raise WorkflowError("Trade is currently accepted only with: " + ", ".join(allowed_countries()) + ".")
    origin_country = country
    if not lines:
        raise WorkflowError("Add at least one commodity line.")
    if Port.objects.exists() and not Port.objects.filter(name=port_of_entry, is_active=True).exists():
        raise WorkflowError("Select a valid port from the list.")

    _actor(actor)
    shipment = Shipment.objects.create(
        importer_exporter=actor, direction=direction, carrier_name=carrier_name.strip(),
        port_of_entry=port_of_entry, origin_country=origin_country.strip(),
    )
    _event(shipment, EV.FILED, actor, f"{shipment.get_direction_display()} shipment filed with {len(lines)} commodity line(s).",
           to_status=S.FILED)

    from customs.services import ml_monitoring
    for line in lines:
        try:
            hs = HSCode.objects.get(pk=line["hs_code"])
        except HSCode.DoesNotExist:
            raise WorkflowError(f"HS code {line['hs_code']} is not in the tariff reference.")
        decl = Declaration.objects.create(
            shipment=shipment, hs_code=hs,
            product_description=line["product_description"].strip()[:500],
            declared_value_inr=Decimal(line["declared_value_inr"]),
            quantity=Decimal(line["quantity"]), unit=(line.get("unit") or "units")[:20],
        )
        ml_monitoring.record_hs_suggestion(shipment, decl)
    # The first declaration's post_save signal calls submit_for_assessment().
    shipment.refresh_from_db()
    _dispatch_retrain("INPUT", ("hs",), actor)
    return shipment


@action
def submit_for_assessment(shipment, actor=None):
    """FILED -> UNDER_ASSESSMENT; queues ML screening after commit. Idempotent."""
    s = _lock(shipment)
    if s.status != S.FILED:
        return s
    _actor(actor)
    _change_status(s, S.UNDER_ASSESSMENT, actor, EV.STATUS, "Submitted for customs assessment.")
    notify_role(User.Role.CUSTOMS_OFFICER, f"New shipment {s.shipment_ref}",
                f"{s.get_direction_display()} via {s.port_of_entry} awaits assessment.", s)
    from customs.tasks import score_shipment_risk_task
    dispatch_after_commit(score_shipment_risk_task, s.pk)
    return s


# ---------------------------------------------------------------------------
# assignment
# ---------------------------------------------------------------------------
@action
def assign_officer(shipment, actor, officer):
    """Admins may assign anyone; an officer may claim an unassigned shipment
    or hand their own shipment to another officer."""
    s = _lock(shipment)
    if s.status in TERMINAL:
        raise WorkflowError("This shipment is closed.")
    if actor.role == User.Role.ADMIN or actor.is_superuser:
        pass
    elif actor.role == User.Role.CUSTOMS_OFFICER:
        if s.assigned_officer_id not in (None, actor.id):
            raise PermissionDenied("Only the assigned officer or an administrator can reassign this shipment.")
        if s.assigned_officer_id is None and officer.id != actor.id:
            pass  # an officer may also pass an unassigned shipment to a colleague
    else:
        raise PermissionDenied("Your role cannot assign shipments.")
    if officer.role != User.Role.CUSTOMS_OFFICER or not officer.is_active:
        raise WorkflowError("Shipments can only be assigned to an active customs officer.")
    _actor(actor)
    previous = s.assigned_officer
    s.assigned_officer = officer
    s.assigned_at = timezone.now()
    s.save(update_fields=["assigned_officer", "assigned_at", "updated_at"])
    _event(s, EV.ASSIGNED, actor,
           f"Assigned to {officer.get_full_name() or officer.username}"
           + (f" (was {previous.get_full_name() or previous.username})." if previous else "."), internal=True)
    if officer.id != actor.id:
        notify([officer], f"Shipment {s.shipment_ref} assigned to you", "", s)
    return s


# ---------------------------------------------------------------------------
# documents & communication
# ---------------------------------------------------------------------------
@action
def upload_document(actor, shipment, doc_type, uploaded_file, inspection=None):
    s = _lock(shipment)
    _actor(actor)
    if actor.is_trader:
        _require_trader_access(actor, s)
        if s.status in TERMINAL:
            raise WorkflowError("Documents cannot be added to a closed shipment.")
        if doc_type not in docsvc.TRADER_UPLOADABLE:
            raise PermissionDenied("That document type cannot be uploaded by a trader.")
        doc = docsvc.create_document(s, actor, doc_type, uploaded_file)
        _event(s, EV.DOCUMENT, actor, f"Uploaded {doc.get_doc_type_display()} (v{doc.version}).")
        recipients = [s.assigned_officer] if s.assigned_officer else None
        if recipients:
            notify(recipients, f"New document on {s.shipment_ref}", doc.get_doc_type_display(), s)
        return doc
    if actor.role == User.Role.INSPECTOR:
        if inspection is None or inspection.shipment_id != s.pk or inspection.inspector_id != actor.id:
            raise PermissionDenied("Evidence can only be attached to your own inspections.")
        if inspection.result != Inspection.Result.PENDING:
            raise WorkflowError("This inspection is already closed.")
        doc = docsvc.create_document(s, actor, Document.DocType.INSPECTION_EVIDENCE, uploaded_file,
                                     inspection=inspection, is_internal=True)
        _event(s, EV.DOCUMENT, actor, "Inspection evidence attached.", internal=True)
        return doc
    raise PermissionDenied("Your role cannot upload documents.")


@action
def review_document(actor, document, status, comment=""):
    _require_role(actor, User.Role.CUSTOMS_OFFICER)
    if document.is_internal:
        raise PermissionDenied("Internal evidence is not reviewed here.")
    if status not in (Document.ReviewStatus.ACCEPTED, Document.ReviewStatus.REJECTED):
        raise WorkflowError("Choose accept or reject.")
    if status == Document.ReviewStatus.REJECTED and not comment.strip():
        raise WorkflowError("Explain why the document is rejected so the trader can fix it.")
    s = _lock(document.shipment)
    if s.status in TERMINAL:
        raise WorkflowError("This shipment is closed.")
    _actor(actor)
    document.review_status = status
    document.reviewer = actor
    document.reviewer_comment = comment.strip()[:500]
    document.reviewed_at = timezone.now()
    document.save(update_fields=["review_status", "reviewer", "reviewer_comment", "reviewed_at"])
    label = document.get_doc_type_display()
    verb = "accepted" if status == Document.ReviewStatus.ACCEPTED else "rejected"
    _event(s, EV.DOCUMENT, actor, f"{label} (v{document.version}) {verb}." + (f" {comment.strip()}" if comment.strip() else ""))
    notify_trader(s, f"{label} {verb}", comment.strip(),
                  LEVEL.SUCCESS if verb == "accepted" else LEVEL.WARNING)
    return document


@action
def add_comment(actor, shipment, body, internal=False):
    body = (body or "").strip()
    if not body:
        raise WorkflowError("Write a comment first.")
    s = _lock(shipment)
    _actor(actor)
    if actor.is_trader:
        _require_trader_access(actor, s)
        internal = False
    elif actor.role not in (User.Role.CUSTOMS_OFFICER, User.Role.INSPECTOR, User.Role.DRI_ANALYST, User.Role.ADMIN):
        raise PermissionDenied("Your role cannot comment.")
    if actor.role == User.Role.INSPECTOR and not visible_shipments(actor).filter(pk=s.pk).exists():
        raise PermissionDenied("You do not have access to this shipment.")
    c = ShipmentComment.objects.create(shipment=s, author=actor, body=body[:2000], is_internal=internal,
                                       kind=ShipmentComment.Kind.NOTE)
    if not internal:
        if actor.is_trader and s.assigned_officer:
            notify([s.assigned_officer], f"Comment on {s.shipment_ref}", body[:200], s)
        elif not actor.is_trader:
            notify_trader(s, f"New comment on {s.shipment_ref}", body[:200])
    return c


@action
def request_info(officer, shipment, message):
    """Officer asks the trader for more information; shipment pauses in MORE_INFO_REQUIRED."""
    message = (message or "").strip()
    if len(message) < 5:
        raise WorkflowError("Describe what information or documents are needed.")
    s = _lock(shipment)
    _actor(officer)
    _officer_gate(s, officer)
    if s.status != S.UNDER_ASSESSMENT:
        raise WorkflowError(f"Information can only be requested while the shipment is under assessment (currently {s.get_status_display()}).")
    ShipmentComment.objects.create(shipment=s, author=officer, kind=ShipmentComment.Kind.INFO_REQUEST, body=message)
    _change_status(s, S.MORE_INFO_REQUIRED, officer, EV.INFO_REQUEST, f"Information requested: {message[:300]}")
    notify_trader(s, f"Action needed on {s.shipment_ref}", message[:300], LEVEL.WARNING)
    return s


@action
def respond_info(trader, shipment, message):
    message = (message or "").strip()
    if len(message) < 2:
        raise WorkflowError("Write a response (and upload any requested documents first).")
    s = _lock(shipment)
    _actor(trader)
    if not trader.is_trader:
        raise PermissionDenied("Only the trader can respond to an information request.")
    _require_trader_access(trader, s)
    if s.status != S.MORE_INFO_REQUIRED:
        raise WorkflowError("There is no open information request on this shipment.")
    parent = s.comments.filter(kind=ShipmentComment.Kind.INFO_REQUEST).order_by("-created_at").first()
    ShipmentComment.objects.create(shipment=s, author=trader, kind=ShipmentComment.Kind.INFO_RESPONSE,
                                   body=message, parent=parent)
    _change_status(s, S.UNDER_ASSESSMENT, trader, EV.INFO_RESPONSE, "Information provided; assessment resumed.")
    targets = [s.assigned_officer] if s.assigned_officer else list(User.objects.filter(role=User.Role.CUSTOMS_OFFICER, is_active=True))
    notify(targets, f"Response received for {s.shipment_ref}", message[:200], s)
    return s


# ---------------------------------------------------------------------------
# declarations & reclassification
# ---------------------------------------------------------------------------
EDITABLE_DECLARATION_STATUSES = (S.FILED, S.MORE_INFO_REQUIRED, S.UNDER_ASSESSMENT)


def _check_declaration_editable(shipment):
    if shipment.status in TERMINAL:
        raise WorkflowError("Declarations cannot be changed on a closed shipment.")
    if shipment.status not in EDITABLE_DECLARATION_STATUSES:
        raise WorkflowError("Declarations cannot be changed at this stage.")
    if DutyAssessment.objects.filter(declaration__shipment=shipment).exists():
        raise WorkflowError("This shipment already has a duty assessment; contact the officer to reclassify.")


@action
def add_declaration(actor, shipment, *, hs_code, product_description, declared_value_inr, quantity, unit="units"):
    """Add a declaration line and refresh ML screening once committed."""
    if not actor.is_trader:
        raise PermissionDenied("Only importer/exporter accounts can add declarations.")
    s = _lock(shipment)
    _require_trader_access(actor, s)
    _check_declaration_editable(s)
    _actor(actor)
    hs = hs_code if isinstance(hs_code, HSCode) else HSCode.objects.get(pk=hs_code)
    was_filed = s.status == S.FILED
    decl = Declaration.objects.create(
        shipment=s, hs_code=hs,
        product_description=(product_description or "").strip()[:500],
        declared_value_inr=Decimal(declared_value_inr),
        quantity=Decimal(quantity),
        unit=(unit or "units")[:20],
    )
    from customs.services import ml_monitoring
    ml_monitoring.record_hs_suggestion(s, decl)
    # Initial filing triggers post_save -> submit_for_assessment(), which already dispatches scoring.
    if not was_filed:
        from customs.tasks import score_shipment_risk_task
        dispatch_after_commit(score_shipment_risk_task, s.pk)
        _dispatch_retrain("INPUT", ("hs",), actor)
    return decl


@action
def update_declaration(actor, declaration, **updates):
    """Edit an existing declaration line and refresh ML screening if scoring inputs changed."""
    if not actor.is_trader:
        raise PermissionDenied("Only importer/exporter accounts can edit declarations.")
    s = _lock(declaration.shipment)
    _require_trader_access(actor, s)
    _check_declaration_editable(s)
    _actor(actor)
    if "shipment" in updates and updates["shipment"] != s:
        raise WorkflowError("A declaration cannot be moved to another shipment.")

    old_hs = declaration.hs_code_id
    old_desc = declaration.product_description
    old_val = declaration.declared_value_inr
    old_qty = declaration.quantity

    for field in ("hs_code", "product_description", "declared_value_inr", "quantity", "unit"):
        if field in updates:
            setattr(declaration, field, updates[field])
    declaration.save()

    hs_or_desc_changed = (declaration.hs_code_id != old_hs) or (declaration.product_description != old_desc)
    scoring_changed = hs_or_desc_changed or (declaration.declared_value_inr != old_val) or (declaration.quantity != old_qty)
    if hs_or_desc_changed:
        from customs.services import ml_monitoring
        ml_monitoring.record_hs_suggestion(s, declaration)
    if scoring_changed and s.status != S.FILED:
        from customs.tasks import score_shipment_risk_task
        dispatch_after_commit(score_shipment_risk_task, s.pk)
    if hs_or_desc_changed:
        _dispatch_retrain("INPUT", ("hs",), actor)
    return declaration


@action
def delete_declaration(actor, declaration):
    """Delete a declaration line; re-score remaining lines or clear stale predictions if none remain."""
    if not actor.is_trader:
        raise PermissionDenied("Only importer/exporter accounts can delete declarations.")
    s = _lock(declaration.shipment)
    _require_trader_access(actor, s)
    _check_declaration_editable(s)
    _actor(actor)
    declaration.delete()
    if s.declarations.exists():
        if s.status != S.FILED:
            from customs.tasks import score_shipment_risk_task
            dispatch_after_commit(score_shipment_risk_task, s.pk)
    else:
        from customs.services.analysis import clear_shipment_predictions
        clear_shipment_predictions(s)


# ---------------------------------------------------------------------------
# assessment
# ---------------------------------------------------------------------------
@action
def reclassify_declaration(officer, declaration, new_hs_code, reason):
    """Officer corrects the HS code. Any existing assessment is withdrawn
    (the DB refuses to change a classification under a live assessment)."""
    _require_role(officer, User.Role.CUSTOMS_OFFICER)
    if not (reason or "").strip():
        raise WorkflowError("Give a reason for the reclassification.")
    s = _lock(declaration.shipment)
    if s.status not in (S.UNDER_ASSESSMENT, S.MORE_INFO_REQUIRED):
        raise WorkflowError("Classification can only be changed while the shipment is under assessment.")
    _actor(officer)
    _officer_gate(s, officer)
    try:
        hs = HSCode.objects.get(pk=new_hs_code)
    except HSCode.DoesNotExist:
        raise WorkflowError("That HS code is not in the tariff reference.")
    if hs.pk == declaration.hs_code_id:
        raise WorkflowError("The declaration already uses that HS code.")
    old = declaration.hs_code_id
    DutyAssessment.objects.filter(declaration=declaration).delete()
    declaration.hs_code = hs
    declaration.save(update_fields=["hs_code"])
    from customs.services import ml_monitoring
    ml_monitoring.record_hs_final(declaration, hs.pk)
    _event(s, EV.RECLASSIFIED, officer, f"HS code {old} -> {hs.pk} by officer. Reason: {reason.strip()[:300]}")
    notify_trader(s, f"Classification changed on {s.shipment_ref}", f"{old} -> {hs.pk}. {reason.strip()[:200]}", LEVEL.INFO)
    from customs.tasks import score_shipment_risk_task
    dispatch_after_commit(score_shipment_risk_task, s.pk)
    _dispatch_retrain("OUTCOME", ("hs",), officer)
    return declaration


@action
def assess_shipment(officer, shipment, adjustments=None, remarks=""):
    """Create/refresh the duty assessment for every declaration.

    `adjustments` may map declaration id -> a different assessed value (e.g.
    a customs valuation adjustment). Duty and IGST are NEVER taken from the
    caller: the database trigger computes them from the tariff table.
    """
    s = _lock(shipment)
    _actor(officer)
    _officer_gate(s, officer)
    if s.status not in (S.UNDER_ASSESSMENT, S.INSPECTION_PENDING, S.DUTY_PENDING):
        raise WorkflowError(f"Duty cannot be assessed while the shipment is {s.get_status_display()}.")
    if s.payments.filter(status=Payment.PaymentStatus.COMPLETED).exists():
        raise WorkflowError("A payment has already been completed; the assessment is locked.")
    adjustments = adjustments or {}
    decls = list(s.declarations.select_related("hs_code"))
    if not decls:
        raise WorkflowError("The shipment has no declarations to assess.")
    for d in decls:
        raw = adjustments.get(d.pk)
        value = Decimal(raw) if raw not in (None, "") else d.declared_value_inr
        if value < 0:
            raise WorkflowError("Assessed value cannot be negative.")
        existing = DutyAssessment.objects.filter(declaration=d).first()
        if existing:
            existing.assessed_value_inr = value
            existing.duty_amount_inr = None   # forces trigger recomputation
            existing.igst_amount_inr = None
            existing.assessed_by = officer
            existing.remarks = remarks[:500]
            existing.save()
        else:
            DutyAssessment.objects.create(declaration=d, assessed_value_inr=value, assessed_by=officer,
                                          remarks=remarks[:500])
    total = total_due(s)
    if s.status == S.DUTY_PENDING:
        ensure_pending_payment(s)
    _event(s, EV.ASSESSMENT, officer, f"Duty assessed: payable INR {total:,.2f} (duty + IGST).")
    return s


@action
def route_after_assessment(officer, shipment, *, order_inspection=False, inspection_type=None, reason=""):
    """Officer decision after assessment: send to inspection, or demand duty."""
    s = _lock(shipment)
    _actor(officer)
    _officer_gate(s, officer)
    if s.status != S.UNDER_ASSESSMENT:
        raise WorkflowError(f"Only shipments under assessment can be routed (currently {s.get_status_display()}).")
    if not _all_assessed(s):
        raise WorkflowError("Assess every declaration before routing the shipment.")
    missing = docsvc.missing_required(s)
    if missing:
        raise WorkflowError("Required documents outstanding: " + ", ".join(m["label"] for m in missing)
                            + ". Request the missing information from the trader first.")
    if order_inspection:
        itype = inspection_type or Inspection.InspectionType.DOCUMENT
        if itype not in Inspection.InspectionType.values:
            raise WorkflowError("Choose a valid inspection type.")
        _change_status(s, S.INSPECTION_PENDING, officer, EV.STATUS, "Routed to inspection by officer decision.")
        insp = Inspection.objects.create(shipment=s, inspection_type=itype, requested_by=officer,
                                         reason=(reason or "Ordered by assessing officer.")[:500])
        _event(s, EV.INSPECTION, officer, f"{insp.get_inspection_type_display()} ordered. {reason.strip()[:200]}".strip())
        notify_role(User.Role.INSPECTOR, f"Inspection needed: {s.shipment_ref}", insp.get_inspection_type_display(), s)
        notify_trader(s, f"Inspection required for {s.shipment_ref}",
                      "Your goods have been selected for inspection. You will be told the outcome here.", LEVEL.WARNING)
        return s
    if s.fraud_flag:
        raise WorkflowError(
            "This shipment carries a high-risk flag: order an inspection, or ask a DRI analyst to review "
            "and clear the flag, before duty can be demanded.")
    _change_status(s, S.DUTY_PENDING, officer, EV.STATUS, "Assessment complete; duty and IGST payable.")
    ensure_pending_payment(s)
    notify_trader(s, f"Duty payable for {s.shipment_ref}", f"INR {total_due(s):,.2f} (duty + IGST).", LEVEL.WARNING)
    return s


@action
def order_additional_inspection(officer, shipment, inspection_type=None, reason=""):
    """Add a further inspection while the shipment is already awaiting inspection."""
    s = _lock(shipment)
    _actor(officer)
    _officer_gate(s, officer)
    if s.status != S.INSPECTION_PENDING:
        raise WorkflowError("Additional inspections can only be ordered while the shipment is awaiting inspection; "
                            "use the routing decision to send an assessed shipment to inspection.")
    itype = inspection_type or Inspection.InspectionType.PHYSICAL
    if itype not in Inspection.InspectionType.values:
        raise WorkflowError("Choose a valid inspection type.")
    insp = Inspection.objects.create(shipment=s, inspection_type=itype, requested_by=officer,
                                     reason=(reason or "Additional inspection ordered by officer.")[:500])
    _event(s, EV.INSPECTION, officer, f"Additional {insp.get_inspection_type_display()} ordered.")
    notify_role(User.Role.INSPECTOR, f"Inspection needed: {s.shipment_ref}", insp.get_inspection_type_display(), s)
    return insp


@action
def reject_shipment(officer, shipment, reason):
    """Human rejection with a mandatory reason. (An inspection FAIL rejects
    automatically at the database level; an ML score never does.)"""
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise WorkflowError("Give a clear reason for the rejection (at least 10 characters).")
    s = _lock(shipment)
    _actor(officer)
    _officer_gate(s, officer)
    if s.status in TERMINAL:
        raise WorkflowError("This shipment is already closed.")
    if s.status == S.FILED:
        raise WorkflowError("A filed shipment must enter assessment first.")
    _change_status(s, S.REJECTED, officer, EV.REJECTED, f"Rejected by officer: {reason[:400]}")
    notify_trader(s, f"Shipment {s.shipment_ref} rejected", reason[:300], LEVEL.DANGER)
    return s


# ---------------------------------------------------------------------------
# inspections
# ---------------------------------------------------------------------------
@action
def assign_inspection(actor, inspection, inspector, scheduled_for=None):
    """Officers/admins assign any inspector; an inspector may claim an unassigned one."""
    if actor.role == User.Role.INSPECTOR:
        if inspection.inspector_id not in (None, actor.id) or inspector.id != actor.id:
            raise PermissionDenied("Inspectors can only claim unassigned inspections for themselves.")
    elif actor.role not in (User.Role.CUSTOMS_OFFICER, User.Role.ADMIN) and not actor.is_superuser:
        raise PermissionDenied("Your role cannot assign inspections.")
    if inspector.role != User.Role.INSPECTOR or not inspector.is_active:
        raise WorkflowError("Choose an active inspector.")
    locked = Inspection.objects.select_for_update(of=("self",)).select_related("shipment").get(pk=inspection.pk)
    if locked.result != Inspection.Result.PENDING:
        raise WorkflowError("This inspection is already closed.")
    _actor(actor)
    locked.inspector = inspector
    if scheduled_for:
        locked.scheduled_for = scheduled_for
    locked.save(update_fields=["inspector", "scheduled_for"])
    when = f" for {locked.scheduled_for:%d %b %Y %H:%M}" if locked.scheduled_for else ""
    _event(locked.shipment, EV.INSPECTION, actor,
           f"{locked.get_inspection_type_display()} assigned to {inspector.get_full_name() or inspector.username}{when}.",
           internal=True)
    if inspector.id != actor.id:
        notify([inspector], f"Inspection assigned: {locked.shipment.shipment_ref}", locked.get_inspection_type_display(), locked.shipment)
    return locked


@action
def record_inspection(inspector, inspection, result, notes="", checklist=None):
    _require_role(inspector, User.Role.INSPECTOR)
    locked = Inspection.objects.select_for_update(of=("self",)).select_related("shipment").get(pk=inspection.pk)
    if locked.inspector_id not in (None, inspector.id):
        raise PermissionDenied("This inspection is assigned to another inspector.")
    if locked.result != Inspection.Result.PENDING:
        raise WorkflowError("This inspection has already been recorded and cannot be changed.")
    if result not in (Inspection.Result.PASS_, Inspection.Result.FAIL):
        raise WorkflowError("Record the outcome as pass or fail.")
    notes = (notes or "").strip()
    if result == Inspection.Result.FAIL and len(notes) < 10:
        raise WorkflowError("A failed inspection needs an explanation of the findings (at least 10 characters).")
    s = _lock(locked.shipment)
    if s.status not in (S.INSPECTION_PENDING, S.UNDER_ASSESSMENT, S.MORE_INFO_REQUIRED, S.DUTY_PENDING, S.DUTY_PAID):
        raise WorkflowError("The shipment is not in a state that accepts inspection results.")
    _actor(inspector)
    locked.inspector = inspector
    locked.result = result
    locked.notes = notes
    locked.checklist = checklist or {}
    locked.inspected_at = timezone.now()
    locked.save()   # DB trigger auto-rejects the shipment on FAIL
    s.refresh_from_db()
    from customs.services import ml_monitoring
    ml_monitoring.record_inspection_outcome(s, result)
    _dispatch_retrain("OUTCOME", ("risk",), inspector)

    if result == Inspection.Result.FAIL:
        _event(s, EV.INSPECTION, inspector, f"{locked.get_inspection_type_display()} FAILED. Shipment rejected.", from_status="", to_status=s.status)
        _event(s, EV.INSPECTION, inspector, f"Findings: {notes[:400]}", internal=True)
        notify_trader(s, f"Shipment {s.shipment_ref} failed inspection",
                      "The shipment has been rejected. Contact the customs office for details.", LEVEL.DANGER)
        if s.assigned_officer:
            notify([s.assigned_officer], f"Inspection failed: {s.shipment_ref}", notes[:200], s, LEVEL.DANGER)
        return locked

    _event(s, EV.INSPECTION, inspector, f"{locked.get_inspection_type_display()} passed.")
    if notes:
        _event(s, EV.INSPECTION, inspector, f"Inspector notes: {notes[:400]}", internal=True)
    open_left = s.inspections.filter(result=Inspection.Result.PENDING).exists()
    if s.status == S.INSPECTION_PENDING and not open_left:
        if _all_assessed(s):
            _change_status(s, S.DUTY_PENDING, inspector, EV.STATUS, "All inspections passed; duty and IGST payable.")
            ensure_pending_payment(s)
            notify_trader(s, f"Duty payable for {s.shipment_ref}", f"INR {total_due(s):,.2f} (duty + IGST).", LEVEL.WARNING)
        elif s.assigned_officer:
            notify([s.assigned_officer], f"Inspection passed: {s.shipment_ref}", "Assessment is still outstanding.", s)
    return locked


# ---------------------------------------------------------------------------
# risk review (DRI analyst)
# ---------------------------------------------------------------------------
@action
def record_risk_review(analyst, shipment, decision, notes):
    _require_role(analyst, User.Role.DRI_ANALYST)
    notes = (notes or "").strip()
    if len(notes) < 10:
        raise WorkflowError("Document your reasoning (at least 10 characters).")
    if decision not in RiskReview.Decision.values:
        raise WorkflowError("Choose a decision.")
    s = _lock(shipment)
    _actor(analyst)
    version = s.ml_predictions.filter(model_name="RISK_SCORER").order_by("-predicted_at").values_list("model_version", flat=True).first() or ""
    RiskReview.objects.create(shipment=s, analyst=analyst, decision=decision, notes=notes[:2000],
                              risk_score_at_review=s.risk_score, model_version=version)
    label = dict(RiskReview.Decision.choices)[decision]
    _event(s, EV.RISK_REVIEW, analyst, f"Risk review: {label}. {notes[:300]}", internal=True)
    officers = [s.assigned_officer] if s.assigned_officer else list(User.objects.filter(role=User.Role.CUSTOMS_OFFICER, is_active=True))
    if decision == RiskReview.Decision.FALSE_POSITIVE:
        if s.status in TERMINAL:
            raise WorkflowError("The shipment is already closed.")
        if s.inspections.filter(result=Inspection.Result.FAIL).exists():
            raise WorkflowError("A failed inspection exists; the flag cannot be cleared.")
        if s.fraud_flag:
            s.fraud_flag = False
            s.save(update_fields=["fraud_flag", "updated_at"])
        notify(officers, f"Risk flag cleared on {s.shipment_ref}", "An analyst reviewed and explained the alert.", s)
    elif decision == RiskReview.Decision.ESCALATE_INSPECTION:
        notify(officers, f"Analyst recommends inspection: {s.shipment_ref}", notes[:200], s, LEVEL.WARNING)
    elif decision == RiskReview.Decision.REFER_INVESTIGATION:
        notify(officers, f"Analyst referred {s.shipment_ref} for further enquiry", notes[:200], s, LEVEL.WARNING)
    else:
        notify(officers, f"Analyst needs more data on {s.shipment_ref}", notes[:200], s)
    if decision in (RiskReview.Decision.FALSE_POSITIVE, RiskReview.Decision.REFER_INVESTIGATION):
        _dispatch_retrain("OUTCOME", ("risk",), analyst)
    return s


# ---------------------------------------------------------------------------
# payment & release
# ---------------------------------------------------------------------------
@action
def pay_sandbox(trader, shipment):
    """SANDBOX payment: no money moves and no gateway is contacted. The
    amount is taken from the server-side assessment, never from the request."""
    s = _lock(shipment)
    _actor(trader)
    if not trader.is_trader:
        raise PermissionDenied("Only the trader can pay duty.")
    _require_trader_access(trader, s)
    if s.status != S.DUTY_PENDING:
        raise WorkflowError(f"Duty is not payable right now (status: {s.get_status_display()}).")
    if not _all_assessed(s):
        raise WorkflowError("The assessment is incomplete.")
    pay = ensure_pending_payment(s)
    pay = Payment.objects.select_for_update(of=("self",)).get(pk=pay.pk)
    pay.status = Payment.PaymentStatus.COMPLETED
    pay.gateway_reference = f"SANDBOX-{uuid.uuid4().hex[:12].upper()}"
    pay.receipt_number = f"RCPT-{timezone.now():%Y}-{pay.pk:06d}"
    pay.paid_at = timezone.now()
    pay.paid_by = trader
    pay.is_sandbox = True
    pay.save()     # DB trigger re-checks amount == assessed total
    _event(s, EV.PAYMENT, trader, f"Sandbox payment of INR {pay.amount_inr:,.2f} recorded (ref {pay.gateway_reference}). No real funds moved.")
    _change_status(s, S.DUTY_PAID, trader, EV.STATUS, "Duty paid (sandbox); awaiting customs release.")
    notify_role(User.Role.CUSTOMS_OFFICER, f"Duty paid: {s.shipment_ref}", "Ready for release decision.", s)
    return pay


@action
def release_shipment(officer, shipment, remarks=""):
    """Final clearance: an explicit officer action (out-of-charge)."""
    s = _lock(shipment)
    _actor(officer)
    _officer_gate(s, officer)
    if s.status != S.DUTY_PAID:
        raise WorkflowError(f"Only duty-paid shipments can be released (currently {s.get_status_display()}).")
    _change_status(s, S.CLEARED, officer, EV.CLEARED,
                   "Cleared for release." + (f" {remarks.strip()[:200]}" if remarks.strip() else ""))
    from customs.services import ml_monitoring
    ml_monitoring.record_clearance_outcome(s)
    _dispatch_retrain("OUTCOME", ("clearance",), officer)
    notify_trader(s, f"Shipment {s.shipment_ref} cleared", "Your clearance receipt is available to download.", LEVEL.SUCCESS)
    return s
