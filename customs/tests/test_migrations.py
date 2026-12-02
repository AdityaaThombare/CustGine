"""Migration tests against real PostgreSQL databases, run through manage.py in
a subprocess so the full migration chain (including the RunSQL steps) executes
exactly as it would on deployment.

  * clean install: empty database -> latest, no model drift, rules present
  * upgrade: a database built at the ORIGINAL schema (migration 0003, v1
    triggers) holding legacy rows -> latest; nothing lost, ownership kept,
    new objects installed, old data still satisfies the v2 rules
"""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg2
from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)


def _conn(dbname):
    d = settings.DATABASES["default"]
    c = psycopg2.connect(dbname=dbname, user=d["USER"], password=d["PASSWORD"], host=d["HOST"], port=d["PORT"])
    c.autocommit = True
    return c


class _ScratchDb(SimpleTestCase):
    def setUp(self):
        self.name = f"customs_mig_{uuid.uuid4().hex[:10]}"
        with _conn("postgres").cursor() as cur:
            cur.execute(f'CREATE DATABASE "{self.name}"')
        self.addCleanup(self._drop)

    def _drop(self):
        with _conn("postgres").cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", [self.name])
            cur.execute(f'DROP DATABASE IF EXISTS "{self.name}"')

    def manage(self, *args):
        env = {**os.environ, "POSTGRES_DB": self.name, "DEBUG": "True", "REDIS_URL": "", "DJANGO_SETTINGS_MODULE": "customs_project.settings_dev"}
        env.pop("PYTHONPATH", None)
        r = subprocess.run([sys.executable, "manage.py", *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, f"manage.py {' '.join(args)} failed:\n{r.stdout[-1500:]}\n{r.stderr[-2500:]}")
        return r.stdout

    def sql(self, query, params=None):
        with _conn(self.name).cursor() as cur:
            cur.execute(query, params)
            return cur.fetchall() if cur.description else None


class CleanInstallTests(_ScratchDb):
    def test_empty_database_migrates_to_latest_with_rules_and_no_drift(self):
        self.manage("migrate", "--noinput")
        self.manage("makemigrations", "--check", "--dry-run")
        self.manage("install_db_rules", "--check")
        self.manage("install_db_rules")                # idempotent re-apply on a populated schema
        self.manage("check")
        triggers = {r[0] for r in self.sql("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")}
        for t in ("trg_enforce_shipment_workflow", "trg_guard_payment", "trg_audit_user_update", "trg_protect_audit_log"):
            self.assertIn(t, triggers)
        self.assertGreaterEqual(self.sql("SELECT count(*) FROM customs_port")[0][0], 5)
        self.assertEqual(self.sql("SELECT count(*) FROM customs_port WHERE name='ICD Tughlakabad'")[0][0], 0)


class UpgradeFromOriginalSchemaTests(_ScratchDb):
    def test_legacy_database_upgrades_without_losing_or_breaking_data(self):
        self.manage("migrate", "customs", "0003", "--noinput")          # the schema the project shipped with
        self.assertEqual(self.sql("SELECT count(*) FROM information_schema.columns WHERE table_name='customs_shipment' AND column_name='assigned_officer_id'")[0][0], 0)
        user = ("INSERT INTO customs_user (password, is_superuser, username, first_name, last_name, email, is_staff, is_active, date_joined, role, "
                "iec_code, organization_name, phone_number, identity_verified, identity_verification_provider) "
                "VALUES ('x', false, %s, '', '', '', false, true, now(), %s, %s, %s, '', false, '') RETURNING id")
        imp = self.sql(user, ["legacy_imp", "IMPORTER_EXPORTER", "LEGACY0001", "Legacy Imports Ltd"])[0][0]
        imp2 = self.sql(user, ["legacy_noorg", "IMPORTER_EXPORTER", None, ""])[0][0]
        off = self.sql(user, ["legacy_officer", "CUSTOMS_OFFICER", None, ""])[0][0]
        self.sql("INSERT INTO customs_hscode (hs_code, description, chapter, duty_rate_percent, igst_rate_percent, is_restricted) VALUES ('84713010','Laptops','84',10,18,false)")
        ship = ("INSERT INTO customs_shipment (shipment_ref, importer_exporter_id, direction, carrier_name, port_of_entry, origin_country, status, fraud_flag, created_at, updated_at) "
                "VALUES (%s, %s, 'IMPORT', 'Legacy Carrier', 'Odd Legacy Port', 'Japan', 'FILED', false, now(), now()) RETURNING id")
        cleared = self.sql(ship, ["SHP-2024-000001", imp])[0][0]
        filed = self.sql(ship, ["SHP-2024-000002", imp2])[0][0]
        decl = self.sql("INSERT INTO customs_declaration (shipment_id, hs_code_id, product_description, declared_value_inr, quantity, unit, created_at) VALUES (%s,'84713010','laptops',100000,5,'units',now()) RETURNING id", [cleared])[0][0]
        self.sql("UPDATE customs_shipment SET status='UNDER_ASSESSMENT' WHERE id=%s", [cleared])
        self.sql("INSERT INTO customs_dutyassessment (declaration_id, assessed_by_id, assessed_at) VALUES (%s,%s,now())", [decl, off])
        self.sql("UPDATE customs_shipment SET status='DUTY_PENDING' WHERE id=%s", [cleared])
        self.sql("INSERT INTO customs_payment (shipment_id, amount_inr, gateway_reference, status, paid_at, created_at) VALUES (%s, 31800, 'OLD-REF', 'COMPLETED', now(), now())", [cleared])
        self.sql("UPDATE customs_shipment SET status='DUTY_PAID' WHERE id=%s", [cleared])
        self.sql("UPDATE customs_shipment SET status='CLEARED' WHERE id=%s", [cleared])
        self.sql("INSERT INTO customs_mlpredictionlog (model_name, shipment_id, input_features, predicted_value, model_version, predicted_at) VALUES ('RISK_SCORER', %s, '{}', '{\"risk_score\": 0.1}', 'isolation_forest_v1', now())", [cleared])
        self.sql("UPDATE customs_shipment SET port_of_entry='ICD Tughlakabad' WHERE id=%s", [cleared])   # legacy shipment on the retired port
        audit_before = self.sql("SELECT count(*) FROM customs_auditlog")[0][0]
        self.assertGreater(audit_before, 0)

        max_audit_id = self.sql("SELECT max(id) FROM customs_auditlog")[0][0]
        out = self.manage("migrate", "--noinput")
        self.assertIn("0006_db_rules_v2", out)
        self.assertIn("0009_auditlog_partitioning", out)

        # the legacy audit table became a partitioned one: history copied, ids continue, guard intact
        self.assertEqual(self.sql("SELECT relkind FROM pg_class WHERE oid = to_regclass('customs_auditlog')")[0][0], "p")
        self.assertEqual(self.sql("SELECT count(*) FROM customs_auditlog WHERE id <= %s", [max_audit_id])[0][0], audit_before)
        self.sql("UPDATE customs_shipment SET carrier_name = 'after partitioning' WHERE id = %s", [cleared])
        self.assertGreater(self.sql("SELECT max(id) FROM customs_auditlog")[0][0], max_audit_id)
        self.assertEqual(self.sql("SELECT count(*) FROM pg_matviews WHERE matviewname LIKE 'mv_%'")[0][0], 4)

        # nothing lost
        self.assertEqual(self.sql("SELECT status FROM customs_shipment WHERE id=%s", [cleared])[0][0], "CLEARED")
        self.assertEqual(self.sql("SELECT status FROM customs_shipment WHERE id=%s", [filed])[0][0], "FILED")
        self.assertEqual(self.sql("SELECT count(*) FROM customs_dutyassessment")[0][0], 1)
        self.assertGreaterEqual(self.sql("SELECT count(*) FROM customs_auditlog")[0][0], audit_before)
        self.assertEqual(self.sql("SELECT model_version FROM customs_mlpredictionlog")[0][0], "isolation_forest_v1")
        # accounts keep their (legacy combined) role and gain organizations
        roles = dict(self.sql("SELECT username, role FROM customs_user"))
        self.assertEqual(roles["legacy_imp"], "IMPORTER_EXPORTER")
        orgs = dict(self.sql("SELECT u.username, o.name FROM customs_user u JOIN customs_organization o ON o.id=u.organization_id"))
        self.assertEqual(orgs["legacy_imp"], "Legacy Imports Ltd")
        self.assertIn("legacy_noorg", orgs)                        # a name-less trader still gets an organization
        self.assertNotIn("legacy_officer", orgs)                   # staff do not
        self.assertEqual(self.sql("SELECT iec_code FROM customs_organization WHERE name='Legacy Imports Ltd'")[0][0], "LEGACY0001")
        self.assertEqual(self.sql("SELECT count(*) FROM customs_port WHERE name='Odd Legacy Port'")[0][0], 1)
        self.assertEqual(self.sql("SELECT count(*) FROM customs_port WHERE name='ICD Tughlakabad'")[0][0], 0)   # removed from the list ...
        self.assertEqual(self.sql("SELECT port_of_entry FROM customs_shipment WHERE id=%s", [cleared])[0][0], "ICD Tughlakabad")   # ... history intact   # ports seeded from existing shipments
        # new columns have safe defaults on old rows
        self.assertTrue(self.sql("SELECT is_sandbox FROM customs_payment")[0][0])
        self.assertEqual(self.sql("SELECT risk_reasons FROM customs_shipment WHERE id=%s", [cleared])[0][0], [])
        # v2 rules are live, and legacy rows remain updatable
        self.manage("install_db_rules", "--check")
        self.sql("UPDATE customs_shipment SET carrier_name='Renamed after upgrade' WHERE id=%s", [cleared])
        with self.assertRaises(psycopg2.Error):
            self.sql("UPDATE customs_shipment SET status='CLEARED' WHERE id=%s", [filed])      # still an illegal jump
        with self.assertRaises(psycopg2.Error):
            self.sql("UPDATE customs_auditlog SET changed_by='tamper'")
        self.manage("makemigrations", "--check", "--dry-run")
