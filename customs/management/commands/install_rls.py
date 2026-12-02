"""(Re)install the row-level-security policy and optionally create the
non-superuser runtime role that makes it effective.

    python manage.py install_rls                 # policy only (idempotent)
    python manage.py install_rls --check
    python manage.py install_rls --create-app-role customs_app --password ...

Superusers and BYPASSRLS roles ignore RLS, so the policy is enforced only when
the web process connects as an ordinary role such as the one created here.
Migrations must keep running as the owner (POSTGRES_USER); see docs/DB_ADVANCED.md.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from customs.db_rules import check_advanced, read_sql


class Command(BaseCommand):
    help = "Install / verify row-level security on customs_shipment; optionally create a least-privilege app role."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true")
        parser.add_argument("--create-app-role", metavar="NAME", help="Create (or update the password of) a LOGIN role with DML rights only.")
        parser.add_argument("--password", help="Password for --create-app-role (or env APP_ROLE_PASSWORD).")

    def handle(self, *args, **o):
        if not o["check"]:
            with connection.cursor() as cursor:
                cursor.execute(read_sql("row_level_security.sql"))
            self.stdout.write(self.style.SUCCESS("Row-level security policy installed."))
        if o["create_app_role"]:
            self.create_role(o["create_app_role"], o["password"])
        missing = check_advanced()["rls"]
        if missing:
            raise CommandError(f"RLS not enabled and forced on: {missing}")
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
            bypass = cursor.fetchone()[0]
        self.stdout.write(self.style.SUCCESS("RLS is enabled and forced on customs_shipment."))
        if bypass:
            self.stdout.write(self.style.WARNING(
                "The CURRENT database role is a superuser/BYPASSRLS role, so RLS is not enforced for this connection."))

    def create_role(self, name, password):
        import os
        password = password or os.environ.get("APP_ROLE_PASSWORD")
        if not password:
            raise CommandError("--password (or APP_ROLE_PASSWORD) is required with --create-app-role.")
        if not name.replace("_", "").isalnum():
            raise CommandError("Role name must be alphanumeric/underscore.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [name])
            verb = "ALTER" if cursor.fetchone() else "CREATE"
            cursor.execute(f"{verb} ROLE {name} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD %s", [password])
            cursor.execute("SELECT current_database()")
            db = cursor.fetchone()[0]
            cursor.execute(f'GRANT CONNECT ON DATABASE "{db}" TO {name}')
            cursor.execute(f"GRANT USAGE ON SCHEMA public TO {name}")
            cursor.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {name}")
            cursor.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {name}")
            # the audit trail stays append-only for the runtime role, at privilege level too
            cursor.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON customs_auditlog FROM {name}")
            cursor.execute("SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                           "WHERE i.inhparent = 'customs_auditlog'::regclass")
            for (part,) in cursor.fetchall():
                cursor.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON "{part}" FROM {name}')
        self.stdout.write(self.style.SUCCESS(f"Role {name} ready (DML only, no BYPASSRLS, audit log append-only)."))
