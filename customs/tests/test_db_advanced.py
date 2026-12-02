"""Materialized views, audit-log partitioning and row-level security, tested against real PostgreSQL."""
import json
import shutil
from datetime import date

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.test import TestCase, override_settings

from customs import db_rules
from customs.db import clear_rls_context, set_rls_context
from customs.models import AuditLog, Inspection, User
from .factories import PASSWORD, BaseTestCase, make_org, make_user


def rows(sql, params=None):
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


class MaterializedViewTests(BaseTestCase):
    def test_all_views_exist_and_have_unique_indexes_for_concurrent_refresh(self):
        self.assertEqual(db_rules.check_advanced()["materialized_views"], [])
        for mv in db_rules.MATERIALIZED_VIEWS:
            unique = rows("SELECT count(*) FROM pg_indexes i JOIN pg_index x ON x.indexrelid = (i.schemaname||'.'||i.indexname)::regclass "
                          "WHERE i.tablename = %s AND x.indisunique", [mv])
            self.assertGreaterEqual(unique[0][0], 1, mv)

    def test_stale_until_refreshed_then_equal_to_the_live_view(self):
        before = rows("SELECT count(*) FROM mv_duty_revenue_by_month")[0][0]
        self.to_cleared()
        # a materialized view is a snapshot: the new assessment is invisible until the refresh
        self.assertEqual(rows("SELECT coalesce(sum(assessment_count),0) FROM mv_duty_revenue_by_month")[0][0], 0)
        self.assertGreater(rows("SELECT sum(assessment_count) FROM duty_revenue_by_month")[0][0], 0)
        db_rules.refresh_materialized_views()
        for live, mv, order in [("duty_revenue_by_month", "mv_duty_revenue_by_month", "month"),
                                ("avg_clearance_time_by_port", "mv_avg_clearance_time_by_port", "port_of_entry"),
                                ("shipment_volume_daily", "mv_shipment_volume_daily", "day, direction"),
                                ("inspection_outcome_summary", "mv_inspection_outcome_summary", "inspection_type, result")]:
            self.assertEqual(rows(f"SELECT * FROM {live} ORDER BY {order}"), rows(f"SELECT * FROM {mv} ORDER BY {order}"), live)
        self.assertGreaterEqual(rows("SELECT count(*) FROM mv_duty_revenue_by_month")[0][0], before + 1)

    def test_api_serves_the_materialized_copy_unless_switched_off(self):
        from rest_framework.test import APIClient
        self.to_cleared()
        client = APIClient()
        client.force_authenticate(self.admin)
        url = "/api/analytics/duty_revenue_by_month/"
        self.assertEqual(client.get(url).json(), [])                       # snapshot not refreshed yet
        db_rules.refresh_materialized_views()
        self.assertEqual(len(client.get(url).json()), 1)
        with override_settings(ANALYTICS_USE_MATERIALIZED_VIEWS=False):
            self.assertEqual(len(client.get(url).json()), 1)               # live view, same columns
        self.assertEqual(set(client.get("/api/analytics/clearance_time_by_port/").json()[0]),
                         {"port_of_entry", "cleared_shipment_count", "avg_clearance_days"})

    def test_refresh_command_runs_outside_a_transaction_concurrently(self):
        # CONCURRENTLY is refused inside a transaction block; the helper must fall back, not fail
        self.assertTrue(connection.in_atomic_block)
        self.assertEqual(set(db_rules.refresh_materialized_views()), set(db_rules.MATERIALIZED_VIEWS))


class AuditPartitioningTests(BaseTestCase):
    def test_table_is_partitioned_and_rows_land_in_the_monthly_partition(self):
        self.assertTrue(db_rules.check_advanced()["auditlog_partitioned"])
        self.file()
        placed = rows("SELECT tableoid::regclass::text, count(*) FROM customs_auditlog GROUP BY 1")
        self.assertTrue(placed)
        month = date.today().strftime("y%Ym%m")
        names = {r[0] for r in placed}
        self.assertTrue(all(n in (f"customs_auditlog_{month}", "customs_auditlog_default") for n in names), names)
        self.assertIn("customs_shipment", set(AuditLog.objects.values_list("table_name", flat=True)))

    def test_append_only_guard_survives_partitioning(self):
        self.file()
        victim = AuditLog.objects.first()
        for sql in ("UPDATE customs_auditlog SET changed_by = 'x' WHERE id = %s", "DELETE FROM customs_auditlog WHERE id = %s"):
            with self.assertRaises(DatabaseError), transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute(sql, [victim.pk])

    def test_ensure_partitions_is_idempotent_and_prunes(self):
        with connection.cursor() as cur:
            cur.execute("SELECT ensure_auditlog_partitions(%s, %s)", [date(2031, 1, 1), date(2031, 3, 1)])
            self.assertEqual(cur.fetchone()[0], 3)
            cur.execute("SELECT ensure_auditlog_partitions(%s, %s)", [date(2031, 1, 1), date(2031, 3, 1)])
            self.assertEqual(cur.fetchone()[0], 0)
            cur.execute("INSERT INTO customs_auditlog (table_name, record_id, action, changed_by, changed_at) "
                        "VALUES ('t', '1', 'INSERT', 'x', '2031-02-10 12:00:00+00') RETURNING tableoid::regclass::text")
            self.assertEqual(cur.fetchone()[0], "customs_auditlog_y2031m02")
            cur.execute("EXPLAIN (FORMAT JSON) SELECT * FROM customs_auditlog WHERE changed_at >= '2031-02-01+00' AND changed_at < '2031-03-01+00'")
            plan = cur.fetchone()[0]
        text = json.dumps(plan)
        self.assertIn("customs_auditlog_y2031m02", text)
        self.assertNotIn("customs_auditlog_y2031m01", text)      # other months pruned
        self.assertNotIn("customs_auditlog_y2031m03", text)

    def test_rows_outside_every_partition_go_to_default_instead_of_failing(self):
        with connection.cursor() as cur:
            cur.execute("INSERT INTO customs_auditlog (table_name, record_id, action, changed_by, changed_at) "
                        "VALUES ('t', '1', 'INSERT', 'x', '1999-01-01+00') RETURNING tableoid::regclass::text")
            self.assertEqual(cur.fetchone()[0], "customs_auditlog_default")

    def test_orm_reads_and_ordering_still_work(self):
        self.file()
        ids = list(AuditLog.objects.values_list("id", flat=True)[:5])
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.assertTrue(AuditLog.objects.filter(table_name="customs_shipment").exists())


class RowLevelSecurityTests(BaseTestCase):
    """The test connection is a superuser (RLS-exempt), so the policy is exercised by switching to an
    ordinary role inside the test transaction. Everything is rolled back with the test."""

    ROLE = "customs_rls_probe"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.org_a, cls.org_b = make_org(), make_org()
        cls.a1 = make_user(User.Role.IMPORTER, "rls_a1", org=cls.org_a)
        cls.a2 = make_user(User.Role.IMPORTER, "rls_a2", org=cls.org_a)
        cls.b1 = make_user(User.Role.IMPORTER, "rls_b1", org=cls.org_b)
        cls.solo = User.objects.create_user("rls_solo", password=PASSWORD, role=User.Role.IMPORTER)     # no organization

    def setUp(self):
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [self.ROLE])
            if not cur.fetchone():
                cur.execute(f"CREATE ROLE {self.ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS")
            cur.execute(f"GRANT SELECT, UPDATE ON customs_shipment TO {self.ROLE}")
            cur.execute(f"GRANT SELECT ON customs_inspection, customs_user TO {self.ROLE}")
            cur.execute(f"GRANT INSERT ON customs_auditlog TO {self.ROLE}")        # the audit trigger runs as the caller
        self.sa1 = self.file(trader=self.a1)
        self.sb1 = self.file(trader=self.b1)
        self.ssolo = self.file(trader=self.solo)
        self.addCleanup(self._reset)

    def _reset(self):
        if not connection.needs_rollback:
            with connection.cursor() as cur:
                cur.execute("RESET ROLE")

    def visible(self, role, user_id="", org_id=""):
        with connection.cursor() as cur:
            cur.execute("RESET ROLE")
            cur.execute("SELECT set_config('app.rls_role', %s, true), set_config('app.rls_user_id', %s, true), "
                        "set_config('app.rls_org_id', %s, true)", [role, str(user_id), str(org_id)])
            cur.execute(f"SET LOCAL ROLE {self.ROLE}")
            cur.execute("SELECT id FROM customs_shipment")
            ids = {r[0] for r in cur.fetchall()}
            cur.execute("RESET ROLE")
        return ids

    def test_policy_is_enabled_and_forced(self):
        self.assertEqual(db_rules.check_advanced()["rls"], [])

    def test_trader_sees_own_organization_only(self):
        self.assertEqual(self.visible("IMPORTER", self.a1.pk, self.org_a.pk), {self.sa1.pk})
        self.assertEqual(self.visible("IMPORTER", self.a2.pk, self.org_a.pk), {self.sa1.pk})      # colleague in the same org
        self.assertEqual(self.visible("IMPORTER", self.b1.pk, self.org_b.pk), {self.sb1.pk})
        self.assertEqual(self.visible("IMPORTER", self.solo.pk), {self.ssolo.pk})                 # no org: only their own

    def test_staff_see_all_and_unknown_roles_see_nothing(self):
        everything = {self.sa1.pk, self.sb1.pk, self.ssolo.pk}
        for role in ("CUSTOMS_OFFICER", "DRI_ANALYST", "ADMIN"):
            self.assertTrue(everything <= self.visible(role, self.officer.pk), role)
        self.assertEqual(self.visible("ANONYMOUS"), set())
        self.assertEqual(self.visible("SOMETHING_ELSE", self.a1.pk, self.org_a.pk), set())

    def test_unset_context_is_the_trusted_system_context(self):
        self.assertTrue({self.sa1.pk, self.sb1.pk, self.ssolo.pk} <= self.visible("", "", ""))

    def test_inspector_sees_only_shipments_with_their_inspection(self):
        self.assertEqual(self.visible("INSPECTOR", self.inspector.pk), set())
        Inspection.objects.create(shipment=self.sb1, inspection_type="PHYSICAL")        # unclaimed + pending => visible
        self.assertEqual(self.visible("INSPECTOR", self.inspector.pk), {self.sb1.pk})

    def test_cross_tenant_write_is_a_noop_under_rls(self):
        with connection.cursor() as cur:
            cur.execute("SELECT set_config('app.rls_role', 'IMPORTER', true), set_config('app.rls_user_id', %s, true), "
                        "set_config('app.rls_org_id', %s, true)", [str(self.b1.pk), str(self.org_b.pk)])
            cur.execute(f"SET LOCAL ROLE {self.ROLE}")
            cur.execute("UPDATE customs_shipment SET carrier_name = 'hijacked' WHERE id = %s", [self.sa1.pk])
            self.assertEqual(cur.rowcount, 0)
            cur.execute("UPDATE customs_shipment SET carrier_name = 'mine' WHERE id = %s", [self.sb1.pk])
            self.assertEqual(cur.rowcount, 1)
            cur.execute("RESET ROLE")
        self.sa1.refresh_from_db()
        self.assertNotEqual(self.sa1.carrier_name, "hijacked")

    def test_context_helper_sets_role_user_and_org_and_clears_them(self):
        set_rls_context(self.a1)
        self.assertEqual(rows("SELECT current_setting('app.rls_role'), current_setting('app.rls_user_id'), current_setting('app.rls_org_id')")[0],
                         ("IMPORTER", str(self.a1.pk), str(self.org_a.pk)))
        set_rls_context(None)
        self.assertEqual(rows("SELECT current_setting('app.rls_role')")[0][0], "ANONYMOUS")
        clear_rls_context()
        self.assertEqual(rows("SELECT current_setting('app.rls_role')")[0][0], "")

    def test_portal_request_still_works_with_context_set_by_middleware(self):
        self.client.force_login(self.a1)
        r = self.client.get("/portal/importer/shipments/", HTTP_HOST="localhost")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.sa1.shipment_ref)
        self.assertNotContains(r, self.sb1.shipment_ref)


class BackupToolingTests(TestCase):
    def test_pg_tools_are_discoverable_or_reported_clearly(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        if shutil.which("pg_dump"):
            self.skipTest("pg_dump present; the full backup/restore round trip is covered in test_backup_restore_roundtrip")
        with self.assertRaises(CommandError) as ctx:
            call_command("db_backup", dir=str(settings.BASE_DIR / "private_media_test" / "bk"))
        self.assertIn("pg_dump", str(ctx.exception))
