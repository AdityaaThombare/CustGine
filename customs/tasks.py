import logging
import random
import time

from celery import shared_task
from django.db import OperationalError, transaction
from django.utils import timezone

logger = logging.getLogger("customs.ml")


def _run_logged(name, shipment_id, fn):
    """Execute `fn` and record the outcome in TaskRun so failures are visible
    to administrators without digging through worker logs."""
    from customs.models import TaskRun
    run = TaskRun.objects.create(name=name, shipment_id=shipment_id)
    t0 = time.perf_counter()
    try:
        result = fn()
    except Exception as exc:
        TaskRun.objects.filter(pk=run.pk).update(
            status=TaskRun.Status.FAILURE, error=f"{type(exc).__name__}: {exc}"[:2000],
            finished_at=timezone.now(), duration_ms=(time.perf_counter() - t0) * 1000)
        logger.exception("%s failed for shipment %s", name, shipment_id)
        raise
    TaskRun.objects.filter(pk=run.pk).update(
        status=TaskRun.Status.SUCCESS, finished_at=timezone.now(), duration_ms=(time.perf_counter() - t0) * 1000)
    return result


@shared_task(name="customs.score_shipment_risk", autoretry_for=(OperationalError,),
             max_retries=3, retry_backoff=True, retry_jitter=True)
def score_shipment_risk_task(shipment_id: int):
    """ML screening (risk score + clearance-time estimate) for a filed
    shipment. Async so filing never blocks on inference. It records results
    only; it never routes, rejects or clears the shipment."""
    from customs.services.analysis import analyze_shipment
    _run_logged("score_shipment_risk", shipment_id, lambda: analyze_shipment(shipment_id))


@shared_task(name="customs.backfill_ml_outcome")
def backfill_ml_outcome_task(shipment_id: int):
    """Kept for backwards compatibility: writes the latest inspection result
    onto the most recent risk prediction (the workflow service now does this
    inline when an inspection is recorded)."""
    from customs.db import set_db_actor
    from customs.models import Inspection, Shipment
    from customs.services import ml_monitoring
    shipment = Shipment.objects.filter(pk=shipment_id).first()
    if shipment is None:
        return
    last = shipment.inspections.exclude(result=Inspection.Result.PENDING).order_by("-inspected_at").first()
    if last:
        with transaction.atomic():
            set_db_actor("system:ml")
            ml_monitoring.record_inspection_outcome(shipment, last.result)


@shared_task(name="customs.notify_overdue_reviews")
def notify_overdue_reviews_task():
    """Daily: tell officers about shipments that exceeded the assessment SLA."""
    from customs.db import set_db_actor
    from customs.models import Notification, User
    from customs.services.notifications import notify
    from customs.services.queues import overdue_shipments

    def work():
        with transaction.atomic():
            set_db_actor("system:scheduler")
            count = 0
            for s in overdue_shipments().select_related("assigned_officer"):
                targets = [s.assigned_officer] if s.assigned_officer else list(
                    User.objects.filter(role=User.Role.CUSTOMS_OFFICER, is_active=True))
                already = Notification.objects.filter(shipment=s, title__startswith="Overdue:",
                                                      created_at__date=timezone.now().date()).exists()
                if not already:
                    notify(targets, f"Overdue: {s.shipment_ref}", "Assessment SLA exceeded.", s, "DANGER")
                    count += 1
            return count
    return _run_logged("notify_overdue_reviews", None, work)


@shared_task(name="customs.refresh_materialized_views")
def refresh_materialized_views_task():
    """Every 10 minutes: refresh the pre-aggregated analytics (CONCURRENTLY, so readers are never blocked)."""
    from customs.db_rules import refresh_materialized_views
    return _run_logged("refresh_materialized_views", None,
                       lambda: {k: round(v, 3) for k, v in refresh_materialized_views().items()})


@shared_task(name="customs.ensure_auditlog_partitions")
def ensure_auditlog_partitions_task(months_ahead: int = 3):
    """Monthly: make sure the audit-log partitions for the coming months exist."""
    from datetime import date

    from django.db import connection

    def work():
        first = date.today().replace(day=1)
        y, m = divmod(first.month - 1 + months_ahead, 12)
        with connection.cursor() as cursor:
            cursor.execute("SELECT ensure_auditlog_partitions(%s, %s)", [first, date(first.year + y, m + 1, 1)])
            return cursor.fetchone()[0]
    return _run_logged("ensure_auditlog_partitions", None, work)


@shared_task(name="customs.retrain_live_models")
def retrain_live_models_task(trigger: str = "OUTCOME", models=None, force: bool = False, debounce: bool = True):
    """Retrain ML bundles from live PostgreSQL records + anchor replay buffer,
    evaluate on live holdout rows, and promote only if healthy."""
    from django.conf import settings
    from django.core.cache import cache
    from customs.ml.training import live_pipeline

    if debounce:
        ttl = max(1, int(getattr(settings, "ML_RETRAIN_DEBOUNCE_SECONDS", 30)))
        if not cache.add("customs:ml:retrain_lock", 1, timeout=ttl):
            logger.info("Skipping debounced live ML retrain (%s)", trigger)
            return {"skipped": True, "reason": "debounced"}

    chosen = tuple(models) if models else live_pipeline.MODELS
    return _run_logged(
        "retrain_live_models",
        None,
        lambda: live_pipeline.retrain_from_live_db(models=chosen, trigger=trigger, force=force),
    )


USAGE_DEMO_INTERVAL = 3
USAGE_DEMO_SECONDS = 50


def _usage_demo_actors(session):
    """Resolve the run's passwordless demo identities from its saved roster."""
    from customs.models import User
    usernames = session.actors.get("_usernames", {})
    return {role: User.objects.get(username=username) for role, username in usernames.items()}


def _usage_demo_event(session, sequence, actor, action, tab, detail="", shipment=None):
    from django.db.models import Max
    from customs.models import UsageDemoEvent
    labels = {
        "IMPORTER": "Importer", "EXPORTER": "Exporter", "CUSTOMS_OFFICER": "Customs Officer",
        "INSPECTOR": "Inspector", "DRI_ANALYST": "DRI Analyst",
    }
    if UsageDemoEvent.objects.filter(session=session, sequence=sequence).exists():
        sequence = (UsageDemoEvent.objects.filter(session=session).aggregate(last=Max("sequence"))["last"] or 0) + 1
    UsageDemoEvent.objects.update_or_create(
        session=session, sequence=sequence,
        defaults={"actor_name": actor.get_full_name() or actor.username,
                  "role": labels.get(actor.role, actor.get_role_display()), "action": action,
                  "tab": tab, "detail": detail[:300], "shipment": shipment},
    )


def _usage_demo_file_scenarios(session, actors):
    from django.conf import settings
    from customs.models import HSCode, Port, Shipment
    from customs.services import workflow

    codes = list(HSCode.objects.filter(is_restricted=False).order_by("hs_code")[:20])
    if len(codes) < 2:
        raise RuntimeError("Seed at least two unrestricted HS codes before running the usage demo.")
    allowed = list(getattr(settings, "ALLOWED_TRADE_COUNTRIES", ()))
    if not allowed:
        raise RuntimeError("Configure at least one allowed trade country before running the usage demo.")
    port = Port.objects.filter(is_active=True).order_by("name").values_list("name", flat=True).first()
    if Port.objects.exists() and not port:
        raise RuntimeError("Add an active port before running the usage demo.")
    port = port or "JNPT Nhava Sheva"

    common = {"port_of_entry": port, "origin_country": allowed[0]}
    first_code, second_code = random.sample(codes, 2)
    importer_shipment = workflow.file_shipment(
        actors["IMPORTER"], direction=Shipment.Direction.IMPORT,
        carrier_name=f"Usage Demo Import {session.pk}", **common,
        lines=[{"hs_code": first_code.pk, "product_description": "Demo laptop shipment",
                "declared_value_inr": str(random.randrange(210000, 300001, 5000)),
                "quantity": str(random.choice((8, 10, 12))), "unit": "units"}],
    )
    exporter_shipment = workflow.file_shipment(
        actors["EXPORTER"], direction=Shipment.Direction.EXPORT,
        carrier_name=f"Usage Demo Export {session.pk}", **common,
        lines=[{"hs_code": second_code.pk, "product_description": "Demo cotton garments",
                "declared_value_inr": str(random.randrange(150000, 220001, 5000)),
                "quantity": str(random.choice((40, 50, 60))), "unit": "pieces"}],
    )
    Shipment.objects.filter(pk__in=[importer_shipment.pk, exporter_shipment.pk]).update(is_demo=True)
    return importer_shipment, exporter_shipment


def _usage_demo_upload_docs(actor, shipment, direction):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from customs.models import Document
    from customs.services import workflow

    doc_types = [Document.DocType.COMMERCIAL_INVOICE, Document.DocType.PACKING_LIST]
    doc_types.append(Document.DocType.BILL_OF_LADING if direction == "IMPORT" else Document.DocType.SHIPPING_BILL)
    made = []
    pdf = (b"%PDF-1.4\n% Demonstration-only document.\n"
           b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
           b"2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
    for doc_type in doc_types:
        upload = SimpleUploadedFile(f"usage-demo-{doc_type.lower()}.pdf", pdf, content_type="application/pdf")
        made.append(workflow.upload_document(actor, shipment, doc_type, upload))
    return made


@shared_task(name="customs.run_usage_demo_step", ignore_result=True)
def run_usage_demo_step(session_id: int):
    """Run one small workflow step, then enqueue another tick; never sleeps in a worker."""
    from datetime import timedelta
    from django.core.cache import cache
    from django.db import transaction
    from django.utils import timezone
    from customs.models import (
        Declaration, Document, Inspection, Organization, RiskReview, Shipment, UsageDemoSession, User,
    )
    from customs.services import workflow
    from customs_project.celery import app as celery_app
    from customs.usage_demo import ACTIVE_KEY, LOCK_TTL, TASKS

    state_key = f"customs:usage-demo:{session_id}:state"
    tick_lock = f"customs:usage-demo:{session_id}:tick-lock"
    try:
        if not cache.add(tick_lock, 1, timeout=10):
            return
    except Exception:
        logger.exception("Usage demo Redis lock unavailable for session %s", session_id)
        return

    reschedule = None
    try:
        with transaction.atomic():
            session = UsageDemoSession.objects.select_for_update().get(pk=session_id)
            if session.status not in (UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED):
                return
            cache.set(ACTIVE_KEY, session.pk, timeout=LOCK_TTL)
            if session.status == UsageDemoSession.Status.PAUSED:
                reschedule = 1
            else:
                now = timezone.now()
                elapsed = max(0, (now - session.started_at).total_seconds() - session.paused_seconds)
                if session.next_step_at and now < session.next_step_at:
                    reschedule = max(1, min(3, int((session.next_step_at - now).total_seconds())))
                elif session.current_step >= len(TASKS):
                    if elapsed >= USAGE_DEMO_SECONDS:
                        session.status = UsageDemoSession.Status.COMPLETED
                        session.ended_at = now
                        session.save(update_fields=["status", "ended_at"])
                        cache.set(state_key, {"status": session.status}, timeout=LOCK_TTL)
                        cache.delete(ACTIVE_KEY)
                    else:
                        reschedule = 1
                else:
                    actors = _usage_demo_actors(session)
                    payload = session.actors
                    import_id = payload.get("_import_shipment")
                    export_id = payload.get("_export_shipment")
                    import_shipment = Shipment.objects.filter(pk=import_id).first() if import_id else None
                    export_shipment = Shipment.objects.filter(pk=export_id).first() if export_id else None
                    step = session.current_step

                    if step == 0:
                        # Reuse the demo identities and organizations between runs so
                        # repeated previews do not grow the user/org tables.
                        org_import, _ = Organization.objects.get_or_create(name="Usage Demo Imports")
                        org_export, _ = Organization.objects.get_or_create(name="Usage Demo Exports")
                        specs = [
                            ("IMPORTER", User.Role.IMPORTER, org_import, "Demo Importer"),
                            ("EXPORTER", User.Role.EXPORTER, org_export, "Demo Exporter"),
                            ("CUSTOMS_OFFICER", User.Role.CUSTOMS_OFFICER, None, "Demo Customs Officer"),
                            ("INSPECTOR", User.Role.INSPECTOR, None, "Demo Inspector"),
                            ("DRI_ANALYST", User.Role.DRI_ANALYST, None, "Demo Risk Analyst"),
                        ]
                        usernames = {}
                        for role_key, role, organization, name in specs:
                            username = f"usage_demo_{role_key.lower()}"
                            user, _ = User.objects.update_or_create(username=username, defaults={
                                "role": role, "organization": organization,
                                "first_name": "Demo", "last_name": name.removeprefix("Demo "),
                                "is_active": True, "is_staff": False, "is_superuser": False,
                            })
                            if user.has_usable_password():
                                user.set_unusable_password()
                                user.save(update_fields=["password"])
                            usernames[role_key] = username
                        session.actors = {"_usernames": usernames}
                        actors = _usage_demo_actors(session)
                        first, second = _usage_demo_file_scenarios(session, actors)
                        temporary_declaration = workflow.add_declaration(
                            actors["IMPORTER"], first, hs_code=second.declarations.first().hs_code_id,
                            product_description="Temporary demo line awaiting importer correction",
                            declared_value_inr="10000", quantity="1", unit="sample",
                        )
                        payload.update({"_usernames": usernames, "_import_shipment": first.pk,
                                        "_export_shipment": second.pk,
                                        "_temporary_declaration": temporary_declaration.pk})
                        payload.update({
                            role: actors[role].get_full_name() or actors[role].username
                            for role in usernames
                        })
                        session.actors = payload
                        _usage_demo_event(session, step, actors["IMPORTER"], "Filed an import with a laptop declaration.", "Shipments", first.shipment_ref, first)
                        _usage_demo_event(session, step + 1, actors["EXPORTER"], "Filed an export with a cotton-garment declaration.", "Shipments", second.shipment_ref, second)
                        _usage_demo_event(session, step + 2, actors["IMPORTER"], "Added a temporary declaration for review.", "Shipments", "A sample line was added to the import filing.", first)
                        session.current_step += 1
                    elif step == 1:
                        temporary_declaration = Declaration.objects.get(pk=payload["_temporary_declaration"])
                        workflow.update_declaration(
                            actors["IMPORTER"], temporary_declaration,
                            product_description=random.choice(("Laptop accessories sample", "Computer parts sample", "Electronic goods sample")),
                            declared_value_inr=random.choice(("12500", "15000", "17500")),
                            quantity=random.choice(("2", "3", "4")),
                        )
                        _usage_demo_event(session, step, actors["IMPORTER"], "Updated the temporary declaration details.", "Shipments", "Declaration values were edited and saved.", import_shipment)
                        docs = _usage_demo_upload_docs(actors["IMPORTER"], import_shipment, "IMPORT")
                        _usage_demo_event(session, step + 1, actors["IMPORTER"], "Uploaded invoice, packing list and bill of lading.", "Shipments", f"{len(docs)} required documents added.", import_shipment)
                        payload["_import_docs"] = [doc.pk for doc in docs]
                        session.actors = payload
                        session.current_step += 1
                    elif step == 2:
                        temporary_declaration = Declaration.objects.get(pk=payload["_temporary_declaration"])
                        workflow.delete_declaration(actors["IMPORTER"], temporary_declaration)
                        _usage_demo_event(session, step, actors["IMPORTER"], "Removed the temporary declaration after review.", "Shipments", "Only the temporary sample line was deleted; both shipment records remain.", import_shipment)
                        docs = _usage_demo_upload_docs(actors["EXPORTER"], export_shipment, "EXPORT")
                        _usage_demo_event(session, step + 1, actors["EXPORTER"], "Uploaded invoice, packing list and shipping bill.", "Shipments", f"{len(docs)} required documents added.", export_shipment)
                        payload["_export_docs"] = [doc.pk for doc in docs]
                        session.actors = payload
                        session.current_step += 1
                    elif step == 3:
                        workflow.assign_officer(import_shipment, actors["CUSTOMS_OFFICER"], actors["CUSTOMS_OFFICER"])
                        workflow.assign_officer(export_shipment, actors["CUSTOMS_OFFICER"], actors["CUSTOMS_OFFICER"])
                        _usage_demo_event(session, step, actors["CUSTOMS_OFFICER"], "Claimed both cases in the assessment queue.", "Shipments", "Both cases are assigned to the demo officer.", import_shipment)
                        session.current_step += 1
                    elif step == 4:
                        for shipment in (import_shipment, export_shipment):
                            workflow.record_risk_review(actors["DRI_ANALYST"], shipment, RiskReview.Decision.ESCALATE_INSPECTION,
                                                        "Demo analyst reviewed the advisory risk signal and recommends inspection.")
                        _usage_demo_event(session, step, actors["DRI_ANALYST"], "Reviewed advisory risk signals and documented an inspection recommendation.", "ML Logs", "ML output remains advisory; the officer makes the routing decision.", import_shipment)
                        session.current_step += 1
                    elif step in (5, 6):
                        shipment = import_shipment if step == 5 else export_shipment
                        docs_key = "_import_docs" if step == 5 else "_export_docs"
                        for doc in Document.objects.filter(pk__in=payload.get(docs_key, [])):
                            workflow.review_document(actors["CUSTOMS_OFFICER"], doc, Document.ReviewStatus.ACCEPTED, "Demo document check completed.")
                        _usage_demo_event(session, step, actors["CUSTOMS_OFFICER"], "Reviewed and accepted the submitted documents.", "Shipments", "Document checklist satisfied.", shipment)
                        session.current_step += 1
                    elif step == 7:
                        workflow.assess_shipment(actors["CUSTOMS_OFFICER"], import_shipment, remarks="Usage demo assessment.")
                        _usage_demo_event(session, step, actors["CUSTOMS_OFFICER"], "Assessed import duty using the tariff record.", "Shipments", "Duty amounts are calculated by the workflow/database.", import_shipment)
                        session.current_step += 1
                    elif step == 8:
                        workflow.route_after_assessment(actors["CUSTOMS_OFFICER"], import_shipment, order_inspection=True,
                                                        inspection_type=Inspection.InspectionType.PHYSICAL,
                                                        reason="Demonstration physical inspection.")
                        _usage_demo_event(session, step, actors["CUSTOMS_OFFICER"], "Routed the import for physical inspection.", "Shipments", import_shipment.get_status_display(), import_shipment)
                        session.current_step += 1
                    elif step == 9:
                        workflow.assess_shipment(actors["CUSTOMS_OFFICER"], export_shipment, remarks="Usage demo assessment.")
                        workflow.route_after_assessment(actors["CUSTOMS_OFFICER"], export_shipment, order_inspection=True,
                                                        inspection_type=Inspection.InspectionType.DOCUMENT,
                                                        reason="Demonstration document inspection.")
                        _usage_demo_event(session, step, actors["CUSTOMS_OFFICER"], "Assessed and routed the export for document inspection.", "Shipments", export_shipment.get_status_display(), export_shipment)
                        session.current_step += 1
                    elif step == 10:
                        inspections = list(Inspection.objects.filter(shipment__in=[import_shipment, export_shipment], result=Inspection.Result.PENDING))
                        for inspection in inspections:
                            workflow.assign_inspection(actors["INSPECTOR"], inspection, actors["INSPECTOR"])
                        payload["_inspections"] = [inspection.pk for inspection in inspections]
                        session.actors = payload
                        _usage_demo_event(session, step, actors["INSPECTOR"], "Claimed both inspections from the inspection queue.", "Shipments", f"{len(inspections)} inspections assigned.", import_shipment)
                        session.current_step += 1
                    elif step == 11:
                        inspections = Inspection.objects.filter(pk__in=payload.get("_inspections", []))
                        for inspection in inspections:
                            workflow.record_inspection(actors["INSPECTOR"], inspection, Inspection.Result.PASS_,
                                                       "Demo check passed; description and package marks matched.",
                                                       {"identity_checked": True, "marks_matched": True})
                        _usage_demo_event(session, step, actors["INSPECTOR"], "Recorded passing results for both inspections.", "Shipments", "Inspection results are persisted in the shipment records.", import_shipment)
                        session.current_step += 1
                    elif step in (12, 13):
                        shipment = import_shipment if step == 12 else export_shipment
                        trader = actors["IMPORTER"] if step == 12 else actors["EXPORTER"]
                        payment = workflow.pay_sandbox(trader, shipment)
                        _usage_demo_event(session, step, trader, "Recorded a sandbox duty payment.", "Shipments", f"INR {payment.amount_inr:,.2f}; no real money moved.", shipment)
                        session.current_step += 1
                    elif step == 14:
                        workflow.add_comment(actors["CUSTOMS_OFFICER"], import_shipment, "Usage demo: release review completed.", internal=True)
                        workflow.add_comment(actors["CUSTOMS_OFFICER"], export_shipment, "Usage demo: release review completed.", internal=True)
                        _usage_demo_event(session, step, actors["CUSTOMS_OFFICER"], "Added internal release-review notes to both files.", "Shipments", "Internal notes are visible to customs staff.", import_shipment)
                        session.current_step += 1
                    else:
                        workflow.release_shipment(actors["CUSTOMS_OFFICER"], import_shipment, remarks="Usage demo release.")
                        workflow.release_shipment(actors["CUSTOMS_OFFICER"], export_shipment, remarks="Usage demo release.")
                        _usage_demo_event(session, step, actors["CUSTOMS_OFFICER"], "Released both paid shipments.", "Analytics", "Two complete role-based shipment lifecycles are now recorded.", import_shipment)
                        session.current_step += 1

                    session.next_step_at = now + timedelta(seconds=USAGE_DEMO_INTERVAL)
                    session.save(update_fields=["actors", "current_step", "next_step_at"])
                    cache.set(state_key, {"status": session.status, "current_step": session.current_step}, timeout=LOCK_TTL)
                    reschedule = USAGE_DEMO_INTERVAL
    except Exception as exc:
        logger.exception("Usage demo session %s failed", session_id)
        UsageDemoSession.objects.filter(pk=session_id).update(
            status="FAILED", ended_at=timezone.now(), error=f"{type(exc).__name__}: {exc}"[:500],
        )
        try:
            cache.set(state_key, {"status": "FAILED"}, timeout=LOCK_TTL)
            cache.delete(ACTIVE_KEY)
        except Exception:
            pass
    finally:
        try:
            cache.delete(tick_lock)
        except Exception:
            pass
    if reschedule:
        try:
            celery_app.send_task("customs.run_usage_demo_step", args=[session_id], countdown=reschedule)
        except Exception:
            logger.exception("Could not schedule next usage demo tick for session %s", session_id)
            UsageDemoSession.objects.filter(pk=session_id, status="RUNNING").update(
                status="FAILED", ended_at=timezone.now(), error="The demo worker could not schedule the next step.",
            )
