"""Shared Redis/Celery controls for the live multi-role usage demonstration."""
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from customs.models import UsageDemoSession
from customs_project.celery import app as celery_app

ACTIVE_KEY = "customs:usage-demo:active"
LOCK_TTL = 60 * 60 * 6


class UsageDemoError(Exception):
    def __init__(self, detail, status_code=400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def current_session():
    active_statuses = (UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED)
    return UsageDemoSession.objects.filter(status__in=active_statuses).first() or UsageDemoSession.objects.first()


def start_session(user):
    redis_url = getattr(settings, "REDIS_URL", "")
    if not redis_url or redis_url.startswith("memory"):
        raise UsageDemoError("The live demo needs Redis and the Celery worker. Start the Docker demo stack.", 503)

    active_statuses = (UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED)
    active = UsageDemoSession.objects.filter(status__in=active_statuses).first()
    if active:
        raise UsageDemoError("A demo is already running.", 409)

    try:
        if not cache.add(ACTIVE_KEY, "starting", timeout=30):
            active_id = cache.get(ACTIVE_KEY)
            if active_id == "starting":
                raise UsageDemoError("Another demo is starting. Try again in a moment.", 409)
            active = UsageDemoSession.objects.filter(pk=active_id, status__in=active_statuses).first()
            if active:
                raise UsageDemoError("A demo is already running.", 409)
            cache.delete(ACTIVE_KEY)
            if not cache.add(ACTIVE_KEY, "starting", timeout=30):
                raise UsageDemoError("Another demo is starting. Try again in a moment.", 409)
    except UsageDemoError:
        raise
    except Exception as exc:
        raise UsageDemoError("Redis is unavailable; the live demo could not start.", 503) from exc

    session = None
    try:
        with transaction.atomic():
            session = UsageDemoSession.objects.create(owner=user)
            cache.set(ACTIVE_KEY, session.pk, timeout=LOCK_TTL)
            cache.set(f"customs:usage-demo:{session.pk}:state", {"status": session.status}, timeout=LOCK_TTL)
        celery_app.send_task("customs.run_usage_demo_step", args=[session.pk], countdown=1)
        return session
    except Exception as exc:
        try:
            cache.delete(ACTIVE_KEY)
        except Exception:
            pass
        if session is not None:
            UsageDemoSession.objects.filter(pk=session.pk).update(
                status=UsageDemoSession.Status.FAILED,
                error="Could not queue the demo with Redis/Celery.", ended_at=timezone.now(),
            )
        raise UsageDemoError("The demo could not be queued. Check that Redis and the Celery worker are running.", 503) from exc


def control_session(user, operation):
    with transaction.atomic():
        session = UsageDemoSession.objects.select_for_update().filter(
            status__in=(UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED),
        ).first()
        if session is None:
            raise UsageDemoError("There is no active demo to control.", 404)
        if session.owner_id != user.pk:
            raise UsageDemoError("Only the person who started the demo can pause or stop it.", 403)

        now = timezone.now()
        if operation == "pause" and session.status == UsageDemoSession.Status.RUNNING:
            session.status = UsageDemoSession.Status.PAUSED
            session.paused_at = now
            session.save(update_fields=["status", "paused_at"])
        elif operation == "resume" and session.status == UsageDemoSession.Status.PAUSED:
            paused_for = max(0, (now - session.paused_at).total_seconds())
            session.paused_seconds += paused_for
            if session.next_step_at:
                session.next_step_at += timedelta(seconds=paused_for)
            session.paused_at = None
            session.status = UsageDemoSession.Status.RUNNING
            session.save(update_fields=["status", "paused_at", "paused_seconds", "next_step_at"])
        elif operation == "stop":
            session.status = UsageDemoSession.Status.STOPPED
            session.ended_at = now
            session.save(update_fields=["status", "ended_at"])
        else:
            raise UsageDemoError("Choose pause, resume or stop.", 400)

    try:
        state_key = f"customs:usage-demo:{session.pk}:state"
        cache.set(state_key, {"status": session.status}, timeout=LOCK_TTL)
        if session.status == UsageDemoSession.Status.STOPPED:
            cache.delete(ACTIVE_KEY)
        elif operation == "resume":
            celery_app.send_task("customs.run_usage_demo_step", args=[session.pk], countdown=1)
    except Exception as exc:
        raise UsageDemoError("Redis is unavailable; the control change may take a moment to reach the worker.", 503) from exc
    return session
