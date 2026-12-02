"""Run a Celery task after the surrounding DB transaction commits, falling
back to running it inline if the broker is unreachable (so a Redis outage
degrades to slower requests, never to silently-unscored shipments)."""
import logging

from django.db import transaction

logger = logging.getLogger("customs.workflow")


def dispatch_after_commit(task, *args):
    def _run():
        try:
            task.apply_async(args=args, retry=False)
        except Exception as exc:  # broker down, serializer error...
            logger.warning("Broker unavailable for %s (%s) - running inline.", task.name, exc)
            try:
                task.apply(args=args)
            except Exception:
                logger.exception("Inline run of %s failed", task.name)
    transaction.on_commit(_run)
