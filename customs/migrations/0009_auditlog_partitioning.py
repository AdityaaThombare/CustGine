"""Converts customs_auditlog into a table range-partitioned by month (see
sql/auditlog_partitioning.sql). Existing rows are copied across; the model
state is unchanged. Reverse is a no-op: a partitioned table is a valid
implementation of the same model."""
from django.db import migrations

from customs.db_rules import read_sql


class Migration(migrations.Migration):
    dependencies = [("customs", "0008_remove_icd_port")]
    operations = [migrations.RunSQL(sql=read_sql("auditlog_partitioning.sql"), reverse_sql=migrations.RunSQL.noop)]
