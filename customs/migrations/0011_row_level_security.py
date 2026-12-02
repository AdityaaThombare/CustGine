"""Row-level security policy on customs_shipment (sql/row_level_security.sql)."""
from django.db import migrations

from customs.db_rules import read_sql


class Migration(migrations.Migration):
    dependencies = [("customs", "0010_materialized_views")]
    operations = [migrations.RunSQL(
        sql=read_sql("row_level_security.sql"),
        reverse_sql="ALTER TABLE customs_shipment NO FORCE ROW LEVEL SECURITY; "
                    "ALTER TABLE customs_shipment DISABLE ROW LEVEL SECURITY; "
                    "DROP POLICY IF EXISTS shipment_visibility ON customs_shipment")]
