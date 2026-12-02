"""Restore a `db_backup` file, or prove that it restores.

    python manage.py db_restore backups/customs_x.dump --verify
        restore into a throw-away database, run the integrity checks, drop it (non-destructive)
    python manage.py db_restore backups/customs_x.dump --target-db customs_restored
        restore into a NEW database (refuses if it already exists)
    python manage.py db_restore backups/customs_x.dump --in-place --yes
        DESTRUCTIVE: replace the configured database. Stop web / celery first.

After pg_restore the command re-applies the PL/pgSQL rules and the audit-log
privileges (the dump is taken with --no-owner --no-privileges), then checks:
SHA-256 against the manifest, per-table row counts, the append-only trigger,
the workflow triggers, partitioning, materialized views and row-level security.
"""
import json
import subprocess
import uuid
from pathlib import Path

import psycopg2
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from customs.db_rules import MATERIALIZED_VIEWS, REQUIRED_TRIGGERS, read_sql

from .db_backup import pg_env, require_tool, sha256_of, table_counts


def connect(dbname):
    d = settings.DATABASES["default"]
    conn = psycopg2.connect(dbname=dbname, user=d["USER"], password=d["PASSWORD"], host=d["HOST"] or "localhost", port=d["PORT"] or 5432)
    conn.autocommit = True
    return conn


class Command(BaseCommand):
    help = "Restore a db_backup dump into a new database (or verify it restores), then check integrity."

    def add_arguments(self, parser):
        parser.add_argument("dump", help="Path to a .dump file made by db_backup.")
        g = parser.add_mutually_exclusive_group(required=True)
        g.add_argument("--verify", action="store_true", help="Restore into a temporary database, check, then drop it.")
        g.add_argument("--target-db", help="Restore into this NEW database name.")
        g.add_argument("--in-place", action="store_true", help="Replace the configured database (needs --yes).")
        parser.add_argument("--yes", action="store_true", help="Confirm a destructive --in-place restore.")
        parser.add_argument("--keep", action="store_true", help="With --verify: keep the temporary database.")

    def handle(self, *args, **o):
        dump = Path(o["dump"])
        if not dump.is_file():
            raise CommandError(f"{dump} not found.")
        d = settings.DATABASES["default"]
        manifest = self.check_manifest(dump)

        if o["verify"]:
            name = f"{d['NAME']}_verify_{uuid.uuid4().hex[:8]}"
        elif o["in_place"]:
            if not o["yes"]:
                raise CommandError(f"--in-place replaces database '{d['NAME']}'. Re-run with --yes after stopping web/celery.")
            name = d["NAME"]
        else:
            name = o["target_db"]
            if name == d["NAME"]:
                raise CommandError("That is the live database; use --in-place --yes if you really mean it.")

        self.create_database(name, replace=o["in_place"])
        try:
            self.run_restore(dump, name)
            problems = self.verify(name, manifest)
        except Exception:
            if o["verify"] and not o["keep"]:
                self.drop_database(name)
            raise
        if o["verify"] and not o["keep"]:
            self.drop_database(name)
            self.stdout.write(f"Temporary database {name} dropped.")
        if problems:
            raise CommandError("Restore completed but verification FAILED:\n  - " + "\n  - ".join(problems))
        self.stdout.write(self.style.SUCCESS(f"Restore into '{name}' verified." if not o["verify"] else "Backup restores cleanly and passes all checks."))

    # ------------------------------------------------------------------
    def check_manifest(self, dump):
        mf = dump.with_suffix(".json")
        if not mf.is_file():
            self.stdout.write(self.style.WARNING("No manifest next to the dump: checksum and row-count checks are skipped."))
            return None
        manifest = json.loads(mf.read_text(encoding="utf-8"))
        if sha256_of(dump) != manifest["sha256"]:
            raise CommandError("Checksum mismatch: the dump differs from what db_backup wrote (corrupt or modified).")
        self.stdout.write("Checksum OK.")
        return manifest

    def create_database(self, name, replace):
        conn = connect("postgres")
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name])
            exists = cur.fetchone() is not None
            if exists and not replace:
                raise CommandError(f"Database '{name}' already exists; choose a new name.")
            if exists:
                cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()", [name])
                cur.execute(f'DROP DATABASE "{name}"')
            cur.execute(f'CREATE DATABASE "{name}"')
        conn.close()
        self.stdout.write(f"Created database {name}.")

    def drop_database(self, name):
        conn = connect("postgres")
        with conn.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()", [name])
            cur.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.close()

    def run_restore(self, dump, name):
        pg_restore = require_tool("pg_restore")
        _, env, conn_args = pg_env()
        r = subprocess.run([pg_restore, *conn_args, "-d", name, "--no-owner", "--no-privileges", "--exit-on-error", str(dump)],
                           env=env, capture_output=True, text=True)
        if r.returncode != 0:
            raise CommandError(f"pg_restore failed: {r.stderr.strip()[-1500:]}")
        self.stdout.write("pg_restore finished.")
        # privileges and rules are not carried by a --no-privileges dump; the SQL file is idempotent
        conn = connect(name)
        with conn.cursor() as cur:
            cur.execute(read_sql())
        conn.close()
        self.stdout.write("Workflow rules and audit-log privileges re-applied.")

    def verify(self, name, manifest):
        problems = []
        conn = connect(name)
        with conn.cursor() as cur:
            if manifest:
                restored = table_counts(cur)
                after = manifest.get("row_counts_after", manifest["row_counts"])
                for table, before in manifest["row_counts"].items():
                    lo, hi = sorted((before, after.get(table, before)))      # the dump may have caught writes made while it ran
                    if not lo <= restored.get(table, -1) <= hi:
                        problems.append(f"{table}: backup saw {lo}..{hi} rows, restored {restored.get(table)}")
            cur.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
            have = {r[0] for r in cur.fetchall()}
            problems += [f"trigger {t} missing" for t in REQUIRED_TRIGGERS if t not in have]
            cur.execute("SELECT matviewname FROM pg_matviews")
            have_mv = {r[0] for r in cur.fetchall()}
            problems += [f"materialized view {m} missing" for m in MATERIALIZED_VIEWS if m not in have_mv]
            cur.execute("SELECT relkind FROM pg_class WHERE oid = to_regclass('customs_auditlog')")
            row = cur.fetchone()
            if not row or row[0] != "p":
                problems.append("customs_auditlog is not partitioned")
            cur.execute("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid = to_regclass('customs_shipment')")
            row = cur.fetchone()
            if not row or not row[0]:
                problems.append("row-level security is not enabled on customs_shipment")
            # the append-only guard must still bite after a restore
            try:
                cur.execute("SELECT count(*) FROM customs_auditlog")
                if cur.fetchone()[0]:
                    try:
                        cur.execute("UPDATE customs_auditlog SET changed_by = changed_by WHERE id = (SELECT min(id) FROM customs_auditlog)")
                        problems.append("audit log accepted an UPDATE (append-only guard missing)")
                    except psycopg2.Error:
                        pass
            except psycopg2.Error as exc:
                problems.append(f"audit-log probe failed: {exc}")
        conn.close()
        for p in problems:
            self.stdout.write(self.style.ERROR("  " + p))
        if not problems:
            self.stdout.write("Checks passed: row counts, triggers, materialized views, partitioning, RLS, append-only audit log.")
        return problems
