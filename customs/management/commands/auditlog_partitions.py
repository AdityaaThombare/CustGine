"""Maintenance for the month-partitioned customs_auditlog.

    python manage.py auditlog_partitions               # create partitions for this and the next 3 months, then list
    python manage.py auditlog_partitions --ahead 6
    python manage.py auditlog_partitions --list        # list only
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

LIST_SQL = """
SELECT c.relname,
       pg_get_expr(c.relpartbound, c.oid) AS bound,
       pg_total_relation_size(c.oid) AS bytes
  FROM pg_inherits i
  JOIN pg_class c ON c.oid = i.inhrelid
 WHERE i.inhparent = 'customs_auditlog'::regclass
 ORDER BY c.relname
"""


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


class Command(BaseCommand):
    help = "Create upcoming monthly partitions of customs_auditlog and list the existing ones."

    def add_arguments(self, parser):
        parser.add_argument("--ahead", type=int, default=3, help="Months ahead of the current month to prepare (default 3).")
        parser.add_argument("--list", action="store_true", help="Only list partitions.")

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            cursor.execute("SELECT relkind FROM pg_class WHERE oid = to_regclass('customs_auditlog')")
            row = cursor.fetchone()
            if not row or row[0] != "p":
                raise CommandError("customs_auditlog is not partitioned; run `manage.py migrate` first.")
            if not options["list"]:
                today = date.today().replace(day=1)
                cursor.execute("SELECT ensure_auditlog_partitions(%s, %s)", [today, add_months(today, options["ahead"])])
                self.stdout.write(self.style.SUCCESS(f"Created {cursor.fetchone()[0]} new partition(s)."))
            cursor.execute("SELECT count(*) FROM customs_auditlog_default")
            in_default = cursor.fetchone()[0]
            cursor.execute(LIST_SQL)
            parts = cursor.fetchall()
        for name, bound, size in parts:
            self.stdout.write(f"  {name:<34} {bound:<70} {size / 1024:8.0f} kB")
        self.stdout.write(f"{len(parts)} partitions (incl. default); {in_default} row(s) in the default partition.")
        if in_default:
            self.stdout.write(self.style.WARNING("Rows in the default partition are valid but not pruned by month; "
                                                 "they come from dates outside every monthly partition."))
