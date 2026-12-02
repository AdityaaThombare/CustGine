from pathlib import Path
from django.db import migrations


def load_forward_sql():
    sql_path = Path(__file__).resolve().parents[2] / "sql" / "versions" / "v1_initial.sql"
    return sql_path.read_text(encoding="utf-8")


REVERSE_SQL = """
-- Drop views in reverse order
DROP VIEW IF EXISTS model_accuracy_log CASCADE;
DROP VIEW IF EXISTS duty_revenue_by_month CASCADE;
DROP VIEW IF EXISTS flagged_shipments_summary CASCADE;
DROP VIEW IF EXISTS avg_clearance_time_by_port CASCADE;

-- Drop indexes
DROP INDEX IF EXISTS idx_inspection_shipment_id;
DROP INDEX IF EXISTS idx_mlpredictionlog_model_predicted_at;

-- Drop constraints
ALTER TABLE customs_declaration DROP CONSTRAINT IF EXISTS chk_declared_value_positive;
ALTER TABLE customs_declaration DROP CONSTRAINT IF EXISTS chk_quantity_positive;
ALTER TABLE customs_declaration DROP CONSTRAINT IF EXISTS uq_declaration_shipment_hs_product;
ALTER TABLE customs_payment DROP CONSTRAINT IF EXISTS chk_payment_amount_positive;
ALTER TABLE customs_payment DROP CONSTRAINT IF EXISTS chk_payment_completed_paid_at;
ALTER TABLE customs_inspection DROP CONSTRAINT IF EXISTS chk_inspection_result_inspected_at;
ALTER TABLE customs_shipment DROP CONSTRAINT IF EXISTS chk_risk_score_range;

-- Drop triggers
DROP TRIGGER IF EXISTS trg_compute_duty_assessment ON customs_dutyassessment;
DROP TRIGGER IF EXISTS trg_protect_audit_log ON customs_auditlog;
DROP TRIGGER IF EXISTS trg_audit_payment ON customs_payment;
DROP TRIGGER IF EXISTS trg_audit_inspection ON customs_inspection;
DROP TRIGGER IF EXISTS trg_audit_dutyassessment ON customs_dutyassessment;
DROP TRIGGER IF EXISTS trg_audit_declaration ON customs_declaration;
DROP TRIGGER IF EXISTS trg_audit_shipment ON customs_shipment;
DROP TRIGGER IF EXISTS trg_enforce_shipment_workflow ON customs_shipment;

-- Drop functions
DROP FUNCTION IF EXISTS compute_duty_assessment();
DROP FUNCTION IF EXISTS prevent_audit_log_modification();
DROP FUNCTION IF EXISTS write_audit_log();
DROP FUNCTION IF EXISTS enforce_shipment_workflow();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('customs', '0001_initial'),
    ]

    operations = [
        migrations.RunSQL(
            sql=load_forward_sql(),
            reverse_sql=REVERSE_SQL,
        ),
    ]
