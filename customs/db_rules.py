"""Single entry point for installing the PostgreSQL rules (triggers,
constraints, views). The SQL file is idempotent, so this is safe to call from
a migration, from `manage.py install_db_rules`, or after restoring a dump."""
from pathlib import Path

from django.db import connection

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"
SQL_PATH = SQL_DIR / "triggers_and_constraints.sql"

REQUIRED_TRIGGERS = [
    "trg_enforce_shipment_workflow", "trg_validate_shipment_parties", "trg_guard_declaration",
    "trg_compute_duty_assessment", "trg_guard_assessment_delete", "trg_guard_inspection",
    "trg_reject_on_failed_inspection", "trg_guard_payment", "trg_validate_risk_review",
    "trg_audit_shipment", "trg_audit_declaration", "trg_audit_dutyassessment",
    "trg_audit_inspection", "trg_audit_payment", "trg_audit_document", "trg_audit_riskreview",
    "trg_audit_systemsetting", "trg_audit_user_insert", "trg_audit_user_update",
    "trg_protect_audit_log",
]
REQUIRED_VIEWS = [
    "avg_clearance_time_by_port", "flagged_shipments_summary", "duty_revenue_by_month",
    "model_accuracy_log", "shipment_volume_daily", "inspection_outcome_summary",
]


MATERIALIZED_VIEWS = [
    "mv_avg_clearance_time_by_port", "mv_duty_revenue_by_month",
    "mv_shipment_volume_daily", "mv_inspection_outcome_summary",
]
RLS_TABLES = ["customs_shipment"]


def read_sql(name: str = "triggers_and_constraints.sql") -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def apply_db_rules():
    if connection.vendor != "postgresql":
        raise RuntimeError("The workflow rules are PL/pgSQL and require PostgreSQL.")
    with connection.cursor() as cursor:
        cursor.execute(read_sql())


def check_db_rules():
    """Returns (missing_triggers, missing_views)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
        have_t = {r[0] for r in cursor.fetchall()}
        cursor.execute("SELECT viewname FROM pg_views WHERE schemaname = current_schema()")
        have_v = {r[0] for r in cursor.fetchall()}
    return ([t for t in REQUIRED_TRIGGERS if t not in have_t],
            [v for v in REQUIRED_VIEWS if v not in have_v])


def refresh_materialized_views(concurrently=None):
    """Refreshes every analytics materialized view; returns {name: seconds}.

    CONCURRENTLY (readers are never blocked) cannot run inside a transaction
    block, so it is used only when autocommit is on unless `concurrently` is
    given explicitly."""
    import time
    if concurrently is None:
        concurrently = not connection.in_atomic_block
    timings = {}
    with connection.cursor() as cursor:
        for name in MATERIALIZED_VIEWS:
            t0 = time.perf_counter()
            cursor.execute(f"REFRESH MATERIALIZED VIEW {'CONCURRENTLY ' if concurrently else ''}{name}")
            timings[name] = time.perf_counter() - t0
    return timings


def check_advanced():
    """Returns {'materialized_views': [missing], 'rls': [tables without forced RLS],
    'auditlog_partitioned': bool}."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT matviewname FROM pg_matviews WHERE schemaname = current_schema()")
        have = {r[0] for r in cursor.fetchall()}
        cursor.execute("SELECT relname FROM pg_class WHERE relrowsecurity AND relforcerowsecurity "
                       "AND relnamespace = current_schema()::regnamespace")
        rls = {r[0] for r in cursor.fetchall()}
        cursor.execute("SELECT relkind FROM pg_class WHERE oid = to_regclass('customs_auditlog')")
        row = cursor.fetchone()
    return {"materialized_views": [m for m in MATERIALIZED_VIEWS if m not in have],
            "rls": [t for t in RLS_TABLES if t not in rls],
            "auditlog_partitioned": bool(row and row[0] == "p")}
