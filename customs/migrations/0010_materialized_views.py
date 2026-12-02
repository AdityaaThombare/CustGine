"""Pre-aggregated analytics (sql/materialized_views.sql)."""
from django.db import migrations

from customs.db_rules import read_sql


class Migration(migrations.Migration):
    dependencies = [("customs", "0009_auditlog_partitioning")]
    operations = [migrations.RunSQL(
        sql=read_sql("materialized_views.sql"),
        reverse_sql="DROP MATERIALIZED VIEW IF EXISTS mv_avg_clearance_time_by_port, mv_duty_revenue_by_month, "
                    "mv_shipment_volume_daily, mv_inspection_outcome_summary")]
