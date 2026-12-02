"""Logical backup of the whole database with a verifiable manifest.

    python manage.py db_backup                    # -> backups/customs_<db>_<UTC stamp>.dump (+ .json manifest)
    python manage.py db_backup --dir /backups --keep 14

Uses `pg_dump -Fc` (custom format: compressed, restorable selectively and in
parallel). The manifest records a SHA-256, the PostgreSQL / pg_dump versions,
the latest applied migration and per-table row counts, which `db_restore`
checks. Needs the `pg_dump` client binary (the Docker image has it).
Private uploaded documents live in the `private_media` volume, NOT in the
database: back that volume up separately (see docs/DB_ADVANCED.md).
"""
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

COUNT_TABLES = ["customs_user", "customs_organization", "customs_shipment", "customs_declaration", "customs_dutyassessment",
                "customs_inspection", "customs_payment", "customs_document", "customs_auditlog", "customs_mlpredictionlog"]


def pg_env():
    d = settings.DATABASES["default"]
    env = {**os.environ, "PGPASSWORD": str(d.get("PASSWORD") or "")}
    args = ["-h", str(d["HOST"] or "localhost"), "-p", str(d["PORT"] or "5432"), "-U", str(d["USER"])]
    return d, env, args


def require_tool(name):
    path = shutil.which(name)
    if not path:
        raise CommandError(f"`{name}` not found on PATH. Install the PostgreSQL client tools, or run this inside the web container: "
                           f"docker compose exec web python manage.py <command>")
    return path


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def table_counts(cursor):
    counts = {}
    for table in COUNT_TABLES:
        cursor.execute("SELECT to_regclass(%s) IS NOT NULL", [table])
        if cursor.fetchone()[0]:
            cursor.execute(f"SELECT count(*) FROM {table}")
            counts[table] = cursor.fetchone()[0]
    return counts


class Command(BaseCommand):
    help = "pg_dump the database to a timestamped custom-format file with a checksum manifest."

    def add_arguments(self, parser):
        parser.add_argument("--dir", default=str(Path(settings.BASE_DIR) / "backups"), help="Output directory (default ./backups).")
        parser.add_argument("--keep", type=int, default=0, help="Keep only the newest N backups in the directory (0 = keep all).")

    def handle(self, *args, **o):
        pg_dump = require_tool("pg_dump")
        d, env, conn_args = pg_env()
        out_dir = Path(o["dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = out_dir / f"customs_{d['NAME']}_{stamp}.dump"

        with connection.cursor() as cursor:      # counts first: a restore is checked against what the dump should contain
            counts = table_counts(cursor)
            cursor.execute("SHOW server_version")
            server = cursor.fetchone()[0]
            cursor.execute("SELECT name FROM django_migrations WHERE app = 'customs' ORDER BY id DESC LIMIT 1")
            last_migration = (cursor.fetchone() or [""])[0]

        # --no-owner/--no-privileges: restorable by any role; db_restore re-applies the privileges and rules.
        cmd = [pg_dump, *conn_args, "-d", d["NAME"], "-Fc", "--no-owner", "--no-privileges", "-f", str(target)]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            target.unlink(missing_ok=True)
            raise CommandError(f"pg_dump failed: {r.stderr.strip()[-1500:]}")

        with connection.cursor() as cursor:
            counts_after = table_counts(cursor)
        manifest = {
            "file": target.name, "created_utc": stamp, "database": d["NAME"], "server_version": server,
            "pg_dump": subprocess.run([pg_dump, "--version"], capture_output=True, text=True).stdout.strip(),
            "last_customs_migration": last_migration, "size_bytes": target.stat().st_size,
            "sha256": sha256_of(target), "row_counts": counts, "row_counts_after": counts_after,
        }
        target.with_suffix(".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Backup written: {target} ({manifest['size_bytes'] / 1024:.0f} kB, sha256 {manifest['sha256'][:12]}...)"))

        if o["keep"] > 0:
            dumps = sorted(out_dir.glob("customs_*.dump"), key=lambda p: p.name, reverse=True)
            for old in dumps[o["keep"]:]:
                old.unlink()
                old.with_suffix(".json").unlink(missing_ok=True)
                self.stdout.write(f"  pruned {old.name}")
