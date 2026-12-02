"""EXPLAIN (ANALYZE, BUFFERS) evidence for the materialized views and the
partitioned audit log.

    python manage.py explain_report                       # existing data, print only
    python manage.py explain_report --rows 50000 --write  # synthetic volume, writes docs/PERFORMANCE_EXPLAIN.md

--rows N loads N synthetic shipments (+ declarations, duty assessments) and 2N
audit rows INSIDE A TRANSACTION THAT IS ALWAYS ROLLED BACK, so nothing is
kept. It briefly disables the user triggers on the affected tables (needs the
table owner; takes a lock), so it refuses to run unless DEBUG is on.
"""
import json
import random
from datetime import date, datetime, timezone as dt_tz
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from customs.db_rules import refresh_materialized_views
from customs.models import Declaration, DutyAssessment, HSCode, Shipment, User

PAIRS = [
    ("Clearance time by port", "SELECT * FROM avg_clearance_time_by_port", "SELECT * FROM mv_avg_clearance_time_by_port ORDER BY avg_clearance_days DESC"),
    ("Duty revenue by month", "SELECT * FROM duty_revenue_by_month", "SELECT * FROM mv_duty_revenue_by_month ORDER BY month DESC"),
    ("Daily shipment volume", "SELECT * FROM shipment_volume_daily", "SELECT * FROM mv_shipment_volume_daily ORDER BY day DESC"),
]
PORTS = ["JNPT Nhava Sheva", "Chennai Port", "Bengaluru Air Cargo", "Mundra Port", "Kolkata Port", "Delhi Air Cargo", "Cochin Port", "Visakhapatnam"]
DOCS_PATH = Path(settings.BASE_DIR) / "docs" / "PERFORMANCE_EXPLAIN.md"


class _Rollback(Exception):
    pass


def explain(sql, runs=3):
    """Best-of-N EXPLAIN (ANALYZE, BUFFERS); returns a summary dict plus the text plan."""
    best = None
    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)       # warm-up
        for _ in range(runs):
            cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)
            raw = cursor.fetchone()[0]
            doc = json.loads(raw) if isinstance(raw, str) else raw
            if best is None or doc[0]["Execution Time"] < best[0]["Execution Time"]:
                best = doc
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql)
        text = "\n".join(r[0] for r in cursor.fetchall())
    plan = best[0]["Plan"]
    return {"exec_ms": best[0]["Execution Time"], "plan_ms": best[0]["Planning Time"], "node": plan["Node Type"],
            "rows": plan.get("Actual Rows"), "hit": plan.get("Shared Hit Blocks", 0), "read": plan.get("Shared Read Blocks", 0),
            "relations": sorted(_relations(plan)), "text": text}


def _relations(node):
    out = set()
    if "Relation Name" in node:
        out.add(node["Relation Name"])
    for child in node.get("Plans", []):
        out |= _relations(child)
    return out


class Command(BaseCommand):
    help = "EXPLAIN ANALYZE evidence: live view vs materialized view, and partition pruning on the audit log."

    def add_arguments(self, parser):
        parser.add_argument("--rows", type=int, default=0, help="Synthetic shipments to load (rolled back afterwards).")
        parser.add_argument("--write", action="store_true", help="Write the report to docs/PERFORMANCE_EXPLAIN.md.")

    def handle(self, *args, **o):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL required.")
        if o["rows"]:
            if not settings.DEBUG:
                raise CommandError("--rows loads synthetic data and disables triggers; it only runs with DEBUG on.")
            result = None
            try:
                with transaction.atomic():
                    self.load(o["rows"])
                    result = self.measure()
                    raise _Rollback
            except _Rollback:
                pass
            result["note"] = f"{o['rows']:,} synthetic shipments loaded in a transaction that was rolled back."
        else:
            result = self.measure()
            result["note"] = "Measured on the data currently in the database (no synthetic load)."
        report = self.render(result)
        self.stdout.write(report)
        if o["write"]:
            DOCS_PATH.write_text(report, encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"Wrote {DOCS_PATH}"))

    # -- synthetic volume ---------------------------------------------------
    def load(self, n):
        rng = random.Random(7)
        hs = HSCode.objects.first()
        if hs is None:
            raise CommandError("No HS codes found; run `manage.py seed_hscodes` (or seed_demo) first.")
        trader = User.objects.filter(role__in=User.TRADER_ROLES).first() or User.objects.create_user(
            "bench_trader", password=None, role=User.Role.IMPORTER)
        officer = User.objects.filter(role=User.Role.CUSTOMS_OFFICER).first() or User.objects.create_user(
            "bench_officer", password=None, role=User.Role.CUSTOMS_OFFICER)
        with connection.cursor() as cursor:
            for table in ("customs_shipment", "customs_declaration", "customs_dutyassessment"):
                cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        ships = Shipment.objects.bulk_create([
            Shipment(shipment_ref=f"BENCH-{i:08d}", importer_exporter=trader, direction=rng.choice(["IMPORT", "EXPORT"]),
                     carrier_name="Bench", port_of_entry=rng.choice(PORTS), origin_country="Japan")
            for i in range(n)], batch_size=5000)
        decls = Declaration.objects.bulk_create([
            Declaration(shipment=s, hs_code=hs, product_description="bench", declared_value_inr=Decimal("100000"), quantity=Decimal("1"))
            for s in ships], batch_size=5000)
        DutyAssessment.objects.bulk_create([
            DutyAssessment(declaration=d, assessed_value_inr=Decimal("100000"), duty_amount_inr=Decimal("10000"),
                           igst_amount_inr=Decimal("19800"), assessed_by=officer)
            for d in decls], batch_size=5000)
        with connection.cursor() as cursor:
            # spread over ~2 years, about half cleared (auto_now_add fields cannot be set through bulk_create)
            cursor.execute("""
                UPDATE customs_shipment
                   SET created_at = now() - (random() * 730 || ' days')::interval,
                       status = CASE WHEN random() < 0.5 THEN 'CLEARED' WHEN random() < 0.2 THEN 'REJECTED' ELSE 'FILED' END
                 WHERE shipment_ref LIKE 'BENCH-%'""")
            cursor.execute("UPDATE customs_shipment SET cleared_at = created_at + (random() * 12 || ' days')::interval "
                           "WHERE shipment_ref LIKE 'BENCH-%' AND status = 'CLEARED'")
            cursor.execute("""
                UPDATE customs_dutyassessment da SET assessed_at = s.created_at
                  FROM customs_declaration d JOIN customs_shipment s ON s.id = d.shipment_id
                 WHERE da.declaration_id = d.id AND s.shipment_ref LIKE 'BENCH-%'""")
            cursor.execute("SELECT ensure_auditlog_partitions((current_date - 760)::date, (current_date + 90)::date)")
            cursor.execute("""
                INSERT INTO customs_auditlog (table_name, record_id, action, changed_by, changed_at)
                SELECT 'customs_shipment', g::text, 'UPDATE', 'bench', now() - (random() * 730 || ' days')::interval
                  FROM generate_series(1, %s) g""", [n * 2])
            for table in ("customs_shipment", "customs_declaration", "customs_dutyassessment", "customs_auditlog"):
                cursor.execute(f"ANALYZE {table}")

    # -- measurements -------------------------------------------------------
    def measure(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT (SELECT count(*) FROM customs_shipment), (SELECT count(*) FROM customs_dutyassessment), "
                           "(SELECT count(*) FROM customs_auditlog)")
            ships, assessments, audit = cursor.fetchone()
            cursor.execute("SELECT version()")
            version = cursor.fetchone()[0]
        refresh = refresh_materialized_views()
        with connection.cursor() as cursor:
            for name in refresh:
                cursor.execute(f"ANALYZE {name}")
        pairs = [{"name": n, "live": explain(live), "mv": explain(mv)} for n, live, mv in PAIRS]
        month = date.today().replace(day=1).isoformat()
        pruned_sql = (f"SELECT count(*) FROM customs_auditlog WHERE changed_at >= '{month}' "
                      f"AND changed_at < '{month}'::date + interval '1 month'")
        full_sql = "SELECT count(*) FROM customs_auditlog WHERE record_id = '1'"
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_inherits WHERE inhparent = 'customs_auditlog'::regclass")
            n_parts = cursor.fetchone()[0]
        return {"counts": {"shipments": ships, "assessments": assessments, "audit_rows": audit}, "version": version,
                "refresh_ms": {k: round(v * 1000, 1) for k, v in refresh.items()},
                "pairs": pairs, "partitions": n_parts, "pruned": explain(pruned_sql), "unpruned": explain(full_sql)}

    def render(self, r):
        c = r["counts"]
        out = ["# EXPLAIN ANALYZE evidence", "",
               f"_Generated {datetime.now(dt_tz.utc):%Y-%m-%d %H:%M UTC} - {r['version'].split(',')[0]}_", "",
               f"**Data:** {r['note']} At measurement time: {c['shipments']:,} shipments, {c['assessments']:,} duty assessments, "
               f"{c['audit_rows']:,} audit rows. Times are the best of 3 warm runs; they depend on the machine and are "
               "comparative, not capacity figures.", "",
               "## 1. Plain view vs. materialized view", "",
               "| Report | Live view (ms) | Materialized (ms) | Speed-up | Live plan root | MV plan root | Live buffers (hit/read) | MV buffers (hit/read) |",
               "|---|---:|---:|---:|---|---|---:|---:|"]
        for p in r["pairs"]:
            lv, mv = p["live"], p["mv"]
            out.append(f"| {p['name']} | {lv['exec_ms']:.2f} | {mv['exec_ms']:.3f} | {lv['exec_ms'] / max(mv['exec_ms'], 1e-3):.0f}x | "
                       f"{lv['node']} | {mv['node']} | {lv['hit']}/{lv['read']} | {mv['hit']}/{mv['read']} |")
        out += ["", "Refresh cost (paid once per refresh interval instead of on every request): " +
                ", ".join(f"`{k}` {v} ms" for k, v in r["refresh_ms"].items()), ""]
        for p in r["pairs"]:
            out += [f"### {p['name']}", "", "Live view:", "```", p["live"]["text"], "```", "Materialized view:", "```", p["mv"]["text"], "```", ""]
        pr, up = r["pruned"], r["unpruned"]
        out += ["## 2. Audit-log partition pruning", "",
                f"`customs_auditlog` has {r['partitions']} partitions (monthly + default).", "",
                "| Query | Execution (ms) | Partitions scanned |", "|---|---:|---|",
                f"| `changed_at` within the current month | {pr['exec_ms']:.2f} | {len(pr['relations'])}: {', '.join(pr['relations']) or '-'} |",
                f"| `record_id = '1'` (no date filter) | {up['exec_ms']:.2f} | {len(up['relations'])} |", "",
                "Pruned plan:", "```", pr["text"], "```", ""]
        return "\n".join(out)
