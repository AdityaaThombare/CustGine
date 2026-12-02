"""Create the least-privilege PostgreSQL reporting login.

    DEMO_PASSWORD='<shared-demo-password>' python manage.py create_reporting_role

This creates database role `viewer` (comment/display label: Anjali). It is not
a Django application account and receives SELECT only on curated aggregate
reporting views, not on raw user/shipment tables. It cannot write application
data or create persistent tables/schemas.
"""
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction


class Command(BaseCommand):
    help = "Create or refresh the read-only PostgreSQL reporting login 'viewer' (Anjali)."

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("The reporting login requires PostgreSQL.")
        password = os.environ.get("DEMO_PASSWORD")
        if not password:
            from decouple import config as env_config
            password = env_config("DEMO_PASSWORD", default="")
        if not password:
            raise CommandError("Set DEMO_PASSWORD in .env or the environment; the password is never printed or stored in source.")

        role = connection.ops.quote_name("viewer")
        reporting_views = (
            "avg_clearance_time_by_port", "duty_revenue_by_month",
            "shipment_volume_daily", "inspection_outcome_summary",
            "mv_avg_clearance_time_by_port", "mv_duty_revenue_by_month",
            "mv_shipment_volume_daily", "mv_inspection_outcome_summary",
        )
        with transaction.atomic(), connection.cursor() as cursor:
            for view_name in reporting_views:
                cursor.execute("SELECT to_regclass(%s)", [f"public.{view_name}"])
                if cursor.fetchone()[0] is None:
                    raise CommandError(f"Reporting view {view_name!r} is missing; run migrations first.")

            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", ["viewer"])
            exists = cursor.fetchone() is not None
            if exists:
                cursor.execute("SELECT datname FROM pg_database d JOIN pg_roles r ON r.oid=d.datdba WHERE r.rolname=%s LIMIT 1", ["viewer"])
                owned_database = cursor.fetchone()
                cursor.execute("SELECT nspname FROM pg_namespace n JOIN pg_roles r ON r.oid=n.nspowner WHERE r.rolname=%s AND n.nspname='public'", ["viewer"])
                owned_schema = cursor.fetchone()
                cursor.execute(
                    "SELECT c.relname FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                    "WHERE r.rolname = %s AND c.relnamespace = 'public'::regnamespace LIMIT 1",
                    ["viewer"])
                owned_relation = cursor.fetchone()
                if owned_database or owned_schema or owned_relation:
                    owned = (owned_database or owned_schema or owned_relation)[0]
                    raise CommandError(
                        f"Role viewer owns database object {owned!r}; transfer ownership before making it read-only.")

                # Remove memberships before changing any grants, so the role
                # cannot use SET ROLE to regain broader privileges.
                cursor.execute(
                    "SELECT parent.rolname FROM pg_auth_members m "
                    "JOIN pg_roles parent ON parent.oid = m.roleid "
                    "JOIN pg_roles member ON member.oid = m.member "
                    "WHERE member.rolname = %s", ["viewer"])
                inherited_roles = [row[0] for row in cursor.fetchall()]
                for inherited in inherited_roles:
                    parent = connection.ops.quote_name(inherited)
                    cursor.execute(f"REVOKE {parent} FROM {role}")

            sql = (
                f"ALTER ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB "
                f"NOCREATEROLE NOREPLICATION NOINHERIT PASSWORD %s"
                if exists else
                f"CREATE ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB "
                f"NOCREATEROLE NOREPLICATION NOINHERIT PASSWORD %s"
            )
            cursor.execute(sql, [password])
            cursor.execute("COMMENT ON ROLE viewer IS 'Anjali'")

            cursor.execute("SELECT current_database()")
            database_name = cursor.fetchone()[0]
            database = connection.ops.quote_name(database_name)
            cursor.execute(f"GRANT CONNECT ON DATABASE {database} TO {role}")
            cursor.execute("GRANT USAGE ON SCHEMA public TO viewer")
            cursor.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM viewer")
            cursor.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM viewer")
            for view_name in reporting_views:
                view = connection.ops.quote_name(view_name)
                cursor.execute(f"GRANT SELECT ON {view} TO {role}")

            # Public grants or privileges in another schema can override the
            # intended allow-list. Refuse to finish if the effective role is
            # broader than the curated reporting views.
            cursor.execute(
                "SELECT n.nspname, c.relname FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%' "
                "AND c.relkind IN ('r', 'p', 'v', 'm', 'f') "
                "AND has_table_privilege('viewer', c.oid, 'SELECT') "
                "AND NOT (n.nspname = 'public' AND c.relname = ANY(%s)) LIMIT 1",
                [list(reporting_views)])
            extra_read = cursor.fetchone()
            cursor.execute(
                "SELECT n.nspname, c.relname FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%' "
                "AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND ("
                "has_table_privilege('viewer', c.oid, 'INSERT') OR "
                "has_table_privilege('viewer', c.oid, 'UPDATE') OR "
                "has_table_privilege('viewer', c.oid, 'DELETE') OR "
                "has_table_privilege('viewer', c.oid, 'TRUNCATE') OR "
                "has_table_privilege('viewer', c.oid, 'TRIGGER')) LIMIT 1")
            extra_write = cursor.fetchone()
            cursor.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname NOT IN ('pg_catalog', 'information_schema') "
                "AND nspname NOT LIKE 'pg_%' "
                "AND has_schema_privilege('viewer', oid, 'CREATE') LIMIT 1")
            schema_create = cursor.fetchone()
            cursor.execute("SELECT has_database_privilege('viewer', current_database(), 'CREATE')")
            database_create = cursor.fetchone()[0]
            if extra_read or extra_write or schema_create or database_create:
                problem = extra_read or extra_write
                if problem is None:
                    problem = (schema_create[0], "CREATE privilege") if schema_create else ("database", "CREATE privilege")
                raise CommandError(
                    f"Cannot ensure viewer is report-only: extra effective access to {problem[0]}.{problem[1]}; "
                    "remove public/default grants or memberships, then retry.")

        self.stdout.write(self.style.SUCCESS(
            "PostgreSQL reporting role 'viewer' is ready (display label: Anjali; SELECT on aggregate reporting views only)."))
