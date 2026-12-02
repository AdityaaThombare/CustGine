"""Installs v2 of the PostgreSQL rules (idempotent canonical SQL file):
new MORE_INFO_REQUIRED state, pre-condition guards for DUTY_PENDING/DUTY_PAID,
declaration/assessment/inspection/payment guards, role validation, expanded
audit coverage and extra analytics views.

Reverse is a no-op on purpose: the v2 rules are strictly additive hardening
and the v1 objects they replace are still present in compatible form."""
from django.db import migrations

from customs.db_rules import read_sql


class Migration(migrations.Migration):
    dependencies = [("customs", "0005_backfill_reference_data")]
    operations = [migrations.RunSQL(sql=read_sql(), reverse_sql=migrations.RunSQL.noop)]
