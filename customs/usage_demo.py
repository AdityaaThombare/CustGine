"""API for the Redis-coordinated, persisted multi-role usage demo."""
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from customs.models import UsageDemoSession, User
from customs_project.celery import app as celery_app

ACTIVE_KEY = "customs:usage-demo:active"
LOCK_TTL = 60 * 60 * 6
TASKS = [
    "Five role accounts file shipments with varied declaration data",
    "Importer edits a declaration and uploads supporting documents",
    "Importer removes a temporary declaration; exporter uploads documents",
    "Customs officer claims both cases",
    "DRI analyst records a risk review",
    "Officer reviews importer documents",
    "Officer reviews exporter documents",
    "Officer assesses import duty",
    "Officer routes import to inspection",
    "Officer assesses and routes export to inspection",
    "Inspector claims both inspections",
    "Inspector records passing results",
    "Importer records sandbox duty payment",
    "Exporter records sandbox duty payment",
    "Officer adds internal release notes",
    "Officer releases both shipments",
]


def _elapsed(session, now=None):
    now = now or timezone.now()
    end = session.paused_at if session.status == UsageDemoSession.Status.PAUSED else now
    return max(0, (end - session.started_at).total_seconds() - session.paused_seconds)


def _serialize(session, user):
    if session is None:
        return {"available": True, "session": None}
    events = list(session.events.select_related("shipment").values(
        "id", "sequence", "actor_name", "role", "action", "tab", "detail",
        "shipment__shipment_ref", "created_at",
    ))
    return {
        "available": True,
        "session": {
            "id": session.pk,
            "status": session.status,
            "elapsed_seconds": min(50, round(_elapsed(session), 1)),
            "duration_seconds": 50,
            "current_step": session.current_step,
            "total_steps": len(TASKS),
            "next_task": TASKS[session.current_step] if session.status == UsageDemoSession.Status.RUNNING and session.current_step < len(TASKS) else "",
            "is_owner": session.owner_id == user.pk,
            "error": session.error,
            "actors": {role: name for role, name in session.actors.items() if not role.startswith("_")},
            "tasks": TASKS,
            "events": [{
                "id": row["id"], "sequence": row["sequence"], "actor_name": row["actor_name"],
                "role": row["role"], "action": row["action"], "tab": row["tab"],
                "detail": row["detail"], "shipment_ref": row["shipment__shipment_ref"],
                "created_at": row["created_at"],
            } for row in events],
            "updated_at": session.events.order_by("-created_at").values_list("created_at", flat=True).first() or session.created_at,
        },
    }


class UsageDemoView(APIView):
    """GET monitors the active/recent run; POST starts one (never for admin)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.effective_role == User.Role.ADMIN:
            session = UsageDemoSession.objects.filter(status__in=[
                UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED,
            ]).first() or UsageDemoSession.objects.first()
            return Response(_serialize(session, request.user))
        session = UsageDemoSession.objects.filter(status__in=[
            UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED,
        ]).first() or UsageDemoSession.objects.first()
        return Response(_serialize(session, request.user))

    def post(self, request):
        redis_url = getattr(settings, "REDIS_URL", "")
        if not redis_url or redis_url.startswith("memory"):
            return Response({"detail": "The live demo needs Redis and the Celery worker. Start the Docker demo stack."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)

        active = UsageDemoSession.objects.filter(status__in=[
            UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED,
        ]).first()
        if active:
            return Response(_serialize(active, request.user), status=status.HTTP_409_CONFLICT)
        try:
            if not cache.add(ACTIVE_KEY, "starting", timeout=30):
                active_id = cache.get(ACTIVE_KEY)
                if active_id == "starting":
                    return Response({"detail": "Another demo is starting. Try again in a moment."}, status=status.HTTP_409_CONFLICT)
                active = UsageDemoSession.objects.filter(pk=active_id, status__in=[
                    UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED,
                ]).first()
                if active:
                    return Response(_serialize(active, request.user), status=status.HTTP_409_CONFLICT)
                cache.delete(ACTIVE_KEY)
                if not cache.add(ACTIVE_KEY, "starting", timeout=30):
                    return Response({"detail": "Another demo is starting. Try again in a moment."}, status=status.HTTP_409_CONFLICT)
        except Exception:
            return Response({"detail": "Redis is unavailable; the live demo could not start."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        try:
            with transaction.atomic():
                session = UsageDemoSession.objects.create(owner=request.user)
                cache.set(ACTIVE_KEY, session.pk, timeout=LOCK_TTL)
                cache.set(f"customs:usage-demo:{session.pk}:state", {"status": session.status}, timeout=LOCK_TTL)
            celery_app.send_task("customs.run_usage_demo_step", args=[session.pk], countdown=1)
        except Exception:
            try:
                cache.delete(ACTIVE_KEY)
            except Exception:
                pass
            if "session" in locals():
                UsageDemoSession.objects.filter(pk=session.pk).update(
                    status=UsageDemoSession.Status.FAILED,
                    error="Could not queue the demo with Redis/Celery.", ended_at=timezone.now(),
                )
            return Response({"detail": "The demo could not be queued. Check that Redis and the Celery worker are running."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(_serialize(session, request.user), status=status.HTTP_202_ACCEPTED)


class UsageDemoControlView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        operation = request.data.get("action")
        with transaction.atomic():
            session = UsageDemoSession.objects.select_for_update().filter(
                status__in=[UsageDemoSession.Status.RUNNING, UsageDemoSession.Status.PAUSED],
            ).first()
            if session is None:
                return Response({"detail": "There is no active demo to control."}, status=status.HTTP_404_NOT_FOUND)
            if session.owner_id != user.pk:
                return Response({"detail": "Only the person who started the demo can pause or stop it."},
                                status=status.HTTP_403_FORBIDDEN)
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
                return Response({"detail": "Choose pause, resume or stop."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            state_key = f"customs:usage-demo:{session.pk}:state"
            cache.set(state_key, {"status": session.status}, timeout=LOCK_TTL)
            if session.status == UsageDemoSession.Status.STOPPED:
                cache.delete(ACTIVE_KEY)
            elif operation == "resume":
                celery_app.send_task("customs.run_usage_demo_step", args=[session.pk], countdown=1)
        except Exception:
            return Response({"detail": "Redis is unavailable; the control change may take a moment to reach the worker."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(_serialize(session, user))
