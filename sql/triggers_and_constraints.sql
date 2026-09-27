-- =============================================================================
-- Unified Customs & Trade Logistics Clearing Engine
-- Workflow enforcement, audit logging, and analytics — PostgreSQL / PL/pgSQL
--
-- Run AFTER `python manage.py migrate` has created the Django-generated
-- tables (customs_shipment, customs_declaration, customs_dutyassessment,
-- customs_inspection, customs_payment, customs_auditlog, ...).
--
-- Apply with:
--   psql -U <user> -d <db> -f sql/triggers_and_constraints.sql
-- or:
--   docker-compose exec web python manage.py dbshell < sql/triggers_and_constraints.sql
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. WORKFLOW ENFORCEMENT
--    A shipment's `status` may only move along legal transitions, and the
--    terminal CLEARED state additionally requires: a completed payment,
--    no failed inspection, and (if the shipment was ever fraud-flagged) at
--    least one passed inspection. This holds even if the application layer
--    has a bug or someone edits the row directly in psql.
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION enforce_shipment_workflow()
RETURNS TRIGGER AS $$
DECLARE
    is_valid_transition BOOLEAN;
    has_completed_payment BOOLEAN;
    has_failed_inspection BOOLEAN;
    has_passed_inspection BOOLEAN;
BEGIN
    -- No-op updates (status unchanged) always pass through.
    IF NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;

    -- Allowed (from_status, to_status) pairs.
    is_valid_transition := (OLD.status, NEW.status) IN (
        ('FILED', 'UNDER_ASSESSMENT'),
        ('UNDER_ASSESSMENT', 'INSPECTION_PENDING'),
        ('UNDER_ASSESSMENT', 'DUTY_PENDING'),
        ('UNDER_ASSESSMENT', 'REJECTED'),
        ('INSPECTION_PENDING', 'DUTY_PENDING'),
        ('INSPECTION_PENDING', 'REJECTED'),
        ('DUTY_PENDING', 'DUTY_PAID'),
        ('DUTY_PENDING', 'REJECTED'),
        ('DUTY_PAID', 'CLEARED'),
        ('DUTY_PAID', 'REJECTED')
    );

    IF NOT is_valid_transition THEN
        RAISE EXCEPTION 'Illegal shipment status transition: % -> % (shipment_ref=%)',
            OLD.status, NEW.status, NEW.shipment_ref;
    END IF;

    -- Extra hard-guarantee specifically for the terminal CLEARED state.
    IF NEW.status = 'CLEARED' THEN
        SELECT EXISTS (
            SELECT 1 FROM customs_payment
            WHERE shipment_id = NEW.id AND status = 'COMPLETED'
        ) INTO has_completed_payment;

        SELECT EXISTS (
            SELECT 1 FROM customs_inspection
            WHERE shipment_id = NEW.id AND result = 'FAIL'
        ) INTO has_failed_inspection;

        SELECT EXISTS (
            SELECT 1 FROM customs_inspection
            WHERE shipment_id = NEW.id AND result = 'PASS'
        ) INTO has_passed_inspection;

        IF NOT has_completed_payment THEN
            RAISE EXCEPTION 'Cannot CLEAR shipment %: no completed payment on record.', NEW.shipment_ref;
        END IF;

        IF has_failed_inspection THEN
            RAISE EXCEPTION 'Cannot CLEAR shipment %: a failed inspection exists.', NEW.shipment_ref;
        END IF;

        IF NEW.fraud_flag = TRUE AND NOT has_passed_inspection THEN
            RAISE EXCEPTION 'Cannot CLEAR shipment %: shipment was fraud-flagged and requires a passed inspection.', NEW.shipment_ref;
        END IF;

        NEW.cleared_at := now();
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_enforce_shipment_workflow ON customs_shipment;
CREATE TRIGGER trg_enforce_shipment_workflow
    BEFORE UPDATE ON customs_shipment
    FOR EACH ROW
    EXECUTE FUNCTION enforce_shipment_workflow();


-- -----------------------------------------------------------------------------
-- 2. AUDIT LOG — append-only, populated purely by triggers
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION write_audit_log()
RETURNS TRIGGER AS $$
DECLARE
    actor TEXT;
BEGIN
    -- The Django app sets this per-session via SET LOCAL app.current_user
    -- (see customs/middleware or a context manager wrapping request
    -- handling); falls back to the DB session user if not set.
    BEGIN
        actor := current_setting('app.current_user', true);
    EXCEPTION WHEN OTHERS THEN
        actor := NULL;
    END;
    IF actor IS NULL OR actor = '' THEN
        actor := session_user;
    END IF;

    IF TG_OP = 'INSERT' THEN
        INSERT INTO customs_auditlog (table_name, record_id, action, old_value, new_value, changed_by, changed_at)
        VALUES (TG_TABLE_NAME, NEW.id::text, 'INSERT', NULL, row_to_json(NEW), actor, now());
        RETURN NEW;
    ELSIF TG_OP = 'UPDATE' THEN
        INSERT INTO customs_auditlog (table_name, record_id, action, old_value, new_value, changed_by, changed_at)
        VALUES (TG_TABLE_NAME, NEW.id::text, 'UPDATE', row_to_json(OLD), row_to_json(NEW), actor, now());
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        INSERT INTO customs_auditlog (table_name, record_id, action, old_value, new_value, changed_by, changed_at)
        VALUES (TG_TABLE_NAME, OLD.id::text, 'DELETE', row_to_json(OLD), NULL, actor, now());
        RETURN OLD;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- Attach the audit trigger to every table whose history matters for
-- compliance/RTI purposes.
DROP TRIGGER IF EXISTS trg_audit_shipment ON customs_shipment;
CREATE TRIGGER trg_audit_shipment
    AFTER INSERT OR UPDATE OR DELETE ON customs_shipment
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_declaration ON customs_declaration;
CREATE TRIGGER trg_audit_declaration
    AFTER INSERT OR UPDATE OR DELETE ON customs_declaration
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_dutyassessment ON customs_dutyassessment;
CREATE TRIGGER trg_audit_dutyassessment
    AFTER INSERT OR UPDATE OR DELETE ON customs_dutyassessment
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_inspection ON customs_inspection;
CREATE TRIGGER trg_audit_inspection
    AFTER INSERT OR UPDATE OR DELETE ON customs_inspection
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_payment ON customs_payment;
CREATE TRIGGER trg_audit_payment
    AFTER INSERT OR UPDATE OR DELETE ON customs_payment
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

-- Make the audit log genuinely append-only at the DB privilege level.
REVOKE UPDATE, DELETE ON customs_auditlog FROM customs_user;
GRANT INSERT, SELECT ON customs_auditlog TO customs_user;


-- -----------------------------------------------------------------------------
-- 3. INTEGRITY CONSTRAINTS beyond what Django's ORM expresses
-- -----------------------------------------------------------------------------

ALTER TABLE customs_declaration
    DROP CONSTRAINT IF EXISTS chk_declared_value_positive;
ALTER TABLE customs_declaration
    ADD CONSTRAINT chk_declared_value_positive CHECK (declared_value_inr >= 0);

ALTER TABLE customs_declaration
    DROP CONSTRAINT IF EXISTS chk_quantity_positive;
ALTER TABLE customs_declaration
    ADD CONSTRAINT chk_quantity_positive CHECK (quantity > 0);

ALTER TABLE customs_payment
    DROP CONSTRAINT IF EXISTS chk_payment_amount_positive;
ALTER TABLE customs_payment
    ADD CONSTRAINT chk_payment_amount_positive CHECK (amount_inr >= 0);

ALTER TABLE customs_shipment
    DROP CONSTRAINT IF EXISTS chk_risk_score_range;
ALTER TABLE customs_shipment
    ADD CONSTRAINT chk_risk_score_range CHECK (risk_score IS NULL OR (risk_score >= 0 AND risk_score <= 1));


-- -----------------------------------------------------------------------------
-- 4. ANALYTICS VIEWS — surfaced via /api/analytics/ (see customs/views.py)
-- -----------------------------------------------------------------------------

CREATE OR REPLACE VIEW avg_clearance_time_by_port AS
SELECT
    port_of_entry,
    COUNT(*) AS cleared_shipment_count,
    ROUND(AVG(EXTRACT(EPOCH FROM (cleared_at - created_at)) / 86400.0)::numeric, 2) AS avg_clearance_days
FROM customs_shipment
WHERE status = 'CLEARED' AND cleared_at IS NOT NULL
GROUP BY port_of_entry
ORDER BY avg_clearance_days DESC;

CREATE OR REPLACE VIEW flagged_shipments_summary AS
SELECT
    s.id, s.shipment_ref, s.port_of_entry, s.origin_country,
    s.risk_score, s.status, s.created_at,
    u.username AS importer_exporter, u.organization_name
FROM customs_shipment s
JOIN customs_user u ON u.id = s.importer_exporter_id
WHERE s.fraud_flag = TRUE
ORDER BY s.risk_score DESC;

CREATE OR REPLACE VIEW duty_revenue_by_month AS
SELECT
    date_trunc('month', da.assessed_at) AS month,
    SUM(da.duty_amount_inr) AS total_duty_inr,
    SUM(da.igst_amount_inr) AS total_igst_inr,
    COUNT(*) AS assessment_count
FROM customs_dutyassessment da
GROUP BY date_trunc('month', da.assessed_at)
ORDER BY month DESC;

-- Model performance tracking: compares the risk model's fraud_flag
-- prediction against the eventual inspection outcome, wherever both are
-- known — this is what lets you report precision/recall in your project
-- write-up instead of only "we trained a model."
CREATE OR REPLACE VIEW model_accuracy_log AS
SELECT
    (predicted_value->>'fraud_flag')::boolean AS predicted_fraud_flag,
    CASE
        WHEN actual_outcome->>'inspection_result' = 'FAIL' THEN TRUE
        WHEN actual_outcome->>'inspection_result' = 'PASS' THEN FALSE
        ELSE NULL
    END AS actual_fraud_confirmed,
    model_version,
    predicted_at
FROM customs_mlpredictionlog
WHERE model_name = 'RISK_SCORER' AND actual_outcome IS NOT NULL;
