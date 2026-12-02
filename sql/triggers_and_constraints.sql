-- =============================================================================
-- Unified Customs & Trade Logistics Clearing Engine
-- Workflow enforcement, integrity guards, audit logging, duty computation and
-- analytics views — PostgreSQL / PL/pgSQL.   CURRENT (v2) CANONICAL DEFINITION.
--
-- This file is IDEMPOTENT: every object is CREATE OR REPLACE / DROP ... IF
-- EXISTS first, so it can be applied repeatedly to a clean or an existing
-- database. Ways it is applied:
--   * automatically by migration customs/0006_db_rules_v2
--   * on demand, e.g. after restoring a dump:  python manage.py install_db_rules
-- The frozen original (v1) used by migration 0002 lives in sql/versions/.
-- To change DB rules later, edit this file AND add a new migration that runs it.
--
-- Why triggers AND application code: the Django services validate for good
-- error messages; PostgreSQL is the final authority, so integrity holds even
-- under direct SQL access, a buggy client, or a forgotten permission check.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. WORKFLOW ENFORCEMENT
--    FILED -> UNDER_ASSESSMENT -> (MORE_INFO_REQUIRED <->) -> INSPECTION_PENDING
--    or DUTY_PENDING -> DUTY_PAID -> CLEARED, with REJECTED reachable from any
--    non-terminal state. Entering each state additionally requires its
--    business pre-conditions (assessed duty, passed inspection, payment...).
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION enforce_shipment_workflow()
RETURNS TRIGGER AS $$
DECLARE
    is_valid_transition BOOLEAN;
    n_decl INT;
    n_assessed INT;
    n_fail INT;
    n_pass INT;
    n_pending INT;
    total_due NUMERIC(16, 2);
    paid_total NUMERIC(16, 2);
BEGIN
    -- No-op updates (status unchanged) always pass through.
    IF NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;

    is_valid_transition := (OLD.status, NEW.status) IN (
        ('FILED', 'UNDER_ASSESSMENT'),
        ('UNDER_ASSESSMENT', 'MORE_INFO_REQUIRED'),
        ('UNDER_ASSESSMENT', 'INSPECTION_PENDING'),
        ('UNDER_ASSESSMENT', 'DUTY_PENDING'),
        ('UNDER_ASSESSMENT', 'REJECTED'),
        ('MORE_INFO_REQUIRED', 'UNDER_ASSESSMENT'),
        ('MORE_INFO_REQUIRED', 'REJECTED'),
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

    SELECT COUNT(*) INTO n_decl FROM customs_declaration WHERE shipment_id = NEW.id;

    SELECT COUNT(*) FILTER (WHERE result = 'FAIL'),
           COUNT(*) FILTER (WHERE result = 'PASS'),
           COUNT(*) FILTER (WHERE result = 'PENDING')
      INTO n_fail, n_pass, n_pending
      FROM customs_inspection WHERE shipment_id = NEW.id;

    SELECT COUNT(*), COALESCE(SUM(da.duty_amount_inr + da.igst_amount_inr), 0)
      INTO n_assessed, total_due
      FROM customs_dutyassessment da
      JOIN customs_declaration d ON d.id = da.declaration_id
     WHERE d.shipment_id = NEW.id;

    -- Filing needs at least one commodity line.
    IF NEW.status = 'UNDER_ASSESSMENT' AND OLD.status = 'FILED' AND n_decl = 0 THEN
        RAISE EXCEPTION 'Cannot assess shipment %: it has no declarations.', NEW.shipment_ref;
    END IF;

    IF NEW.status = 'INSPECTION_PENDING' AND n_decl = 0 THEN
        RAISE EXCEPTION 'Cannot route shipment % to inspection: it has no declarations.', NEW.shipment_ref;
    END IF;

    -- Duty can only be demanded once every commodity line has a (trigger-
    -- computed) assessment and no inspection is failed or still open.
    IF NEW.status = 'DUTY_PENDING' THEN
        IF n_decl = 0 OR n_assessed <> n_decl THEN
            RAISE EXCEPTION 'Cannot move shipment % to DUTY_PENDING: every declaration needs a duty assessment (% of % assessed).',
                NEW.shipment_ref, n_assessed, n_decl;
        END IF;
        IF n_fail > 0 THEN
            RAISE EXCEPTION 'Cannot move shipment % to DUTY_PENDING: a failed inspection exists.', NEW.shipment_ref;
        END IF;
        IF n_pending > 0 THEN
            RAISE EXCEPTION 'Cannot move shipment % to DUTY_PENDING: an inspection is still open.', NEW.shipment_ref;
        END IF;
        IF OLD.status = 'INSPECTION_PENDING' AND n_pass = 0 THEN
            RAISE EXCEPTION 'Cannot move shipment % out of INSPECTION_PENDING without a passed inspection.', NEW.shipment_ref;
        END IF;
        IF NEW.fraud_flag = TRUE AND n_pass = 0 THEN
            RAISE EXCEPTION 'Cannot move high-risk shipment % to DUTY_PENDING without a passed inspection (or an analyst review that clears the flag).', NEW.shipment_ref;
        END IF;
    END IF;

    -- Duty must have been paid in full (sandbox payments included) to be marked paid.
    IF NEW.status = 'DUTY_PAID' THEN
        SELECT COALESCE(SUM(amount_inr), 0) INTO paid_total
          FROM customs_payment WHERE shipment_id = NEW.id AND status = 'COMPLETED';
        IF ABS(paid_total - total_due) > 0.01 THEN
            RAISE EXCEPTION 'Cannot mark shipment % duty-paid: completed payments (%) do not match assessed duty (%).',
                NEW.shipment_ref, paid_total, total_due;
        END IF;
    END IF;

    -- Hard guarantees for the terminal CLEARED state.
    IF NEW.status = 'CLEARED' THEN
        IF NOT EXISTS (SELECT 1 FROM customs_payment WHERE shipment_id = NEW.id AND status = 'COMPLETED') THEN
            RAISE EXCEPTION 'Cannot CLEAR shipment %: no completed payment on record.', NEW.shipment_ref;
        END IF;
        IF n_fail > 0 THEN
            RAISE EXCEPTION 'Cannot CLEAR shipment %: a failed inspection exists.', NEW.shipment_ref;
        END IF;
        IF NEW.fraud_flag = TRUE AND n_pass = 0 THEN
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


-- Role / ownership validation for shipments: the owner must be a trader whose
-- role permits the shipment direction; an assigned officer must be an officer.
CREATE OR REPLACE FUNCTION validate_shipment_parties()
RETURNS TRIGGER AS $$
DECLARE
    owner_role TEXT;
    officer_role TEXT;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.importer_exporter_id IS NOT DISTINCT FROM OLD.importer_exporter_id
       AND NEW.direction = OLD.direction
       AND NEW.assigned_officer_id IS NOT DISTINCT FROM OLD.assigned_officer_id THEN
        RETURN NEW;
    END IF;

    SELECT role INTO owner_role FROM customs_user WHERE id = NEW.importer_exporter_id;
    IF owner_role IS NULL OR owner_role NOT IN ('IMPORTER_EXPORTER', 'IMPORTER', 'EXPORTER') THEN
        RAISE EXCEPTION 'Shipment owner must be an importer/exporter account (got %).', COALESCE(owner_role, 'unknown');
    END IF;
    IF owner_role = 'IMPORTER' AND NEW.direction <> 'IMPORT' THEN
        RAISE EXCEPTION 'Importer accounts may only own IMPORT shipments.';
    END IF;
    IF owner_role = 'EXPORTER' AND NEW.direction <> 'EXPORT' THEN
        RAISE EXCEPTION 'Exporter accounts may only own EXPORT shipments.';
    END IF;

    IF NEW.assigned_officer_id IS NOT NULL THEN
        SELECT role INTO officer_role FROM customs_user WHERE id = NEW.assigned_officer_id;
        IF officer_role IS DISTINCT FROM 'CUSTOMS_OFFICER' THEN
            RAISE EXCEPTION 'Only a customs officer can be assigned to a shipment (got %).', COALESCE(officer_role, 'unknown');
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_shipment_parties ON customs_shipment;
CREATE TRIGGER trg_validate_shipment_parties
    BEFORE INSERT OR UPDATE ON customs_shipment
    FOR EACH ROW
    EXECUTE FUNCTION validate_shipment_parties();


-- -----------------------------------------------------------------------------
-- 2. DECLARATION GUARD — commodity lines are frozen once assessment is done
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION guard_declaration()
RETURNS TRIGGER AS $$
DECLARE
    ship_id BIGINT;
    ship_status TEXT;
BEGIN
    ship_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.shipment_id ELSE NEW.shipment_id END;
    SELECT status INTO ship_status FROM customs_shipment WHERE id = ship_id;

    IF ship_status IS NOT NULL AND ship_status NOT IN ('FILED', 'UNDER_ASSESSMENT', 'MORE_INFO_REQUIRED') THEN
        RAISE EXCEPTION 'Declarations cannot be changed while the shipment is %.', ship_status;
    END IF;

    IF TG_OP = 'UPDATE' AND (
           NEW.hs_code_id <> OLD.hs_code_id
        OR NEW.declared_value_inr <> OLD.declared_value_inr
        OR NEW.quantity <> OLD.quantity)
       AND EXISTS (SELECT 1 FROM customs_dutyassessment WHERE declaration_id = OLD.id) THEN
        RAISE EXCEPTION 'Declaration % already has a duty assessment; withdraw the assessment before changing value, quantity or HS code.', OLD.id;
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_guard_declaration ON customs_declaration;
CREATE TRIGGER trg_guard_declaration
    BEFORE INSERT OR UPDATE OR DELETE ON customs_declaration
    FOR EACH ROW
    EXECUTE FUNCTION guard_declaration();


-- -----------------------------------------------------------------------------
-- 3. DUTY ASSESSMENT — computed from the tariff table, never trusted from input
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION compute_duty_assessment()
RETURNS TRIGGER AS $$
DECLARE
    ship_id BIGINT;
    ship_status TEXT;
    decl_declared_value NUMERIC(14, 2);
    tariff_duty_rate NUMERIC(5, 2);
    tariff_igst_rate NUMERIC(5, 2);
    calc_duty NUMERIC(14, 2);
    calc_igst NUMERIC(14, 2);
    officer_role TEXT;
BEGIN
    SELECT d.shipment_id, d.declared_value_inr, h.duty_rate_percent, h.igst_rate_percent, s.status
      INTO ship_id, decl_declared_value, tariff_duty_rate, tariff_igst_rate, ship_status
      FROM customs_declaration d
      JOIN customs_hscode h ON h.hs_code = d.hs_code_id
      JOIN customs_shipment s ON s.id = d.shipment_id
     WHERE d.id = NEW.declaration_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Declaration % or its HS code not found in tariff table.', NEW.declaration_id;
    END IF;

    IF ship_status NOT IN ('UNDER_ASSESSMENT', 'MORE_INFO_REQUIRED', 'INSPECTION_PENDING', 'DUTY_PENDING') THEN
        RAISE EXCEPTION 'Duty cannot be assessed while the shipment is %.', ship_status;
    END IF;

    IF EXISTS (SELECT 1 FROM customs_payment WHERE shipment_id = ship_id AND status = 'COMPLETED') THEN
        RAISE EXCEPTION 'Duty assessment is locked: a payment has already been completed for this shipment.';
    END IF;

    SELECT role INTO officer_role FROM customs_user WHERE id = NEW.assessed_by_id;
    IF officer_role IS DISTINCT FROM 'CUSTOMS_OFFICER' THEN
        RAISE EXCEPTION 'Only a customs officer can record a duty assessment (got %).', COALESCE(officer_role, 'unknown');
    END IF;

    IF NEW.assessed_value_inr IS NULL THEN
        NEW.assessed_value_inr := decl_declared_value;
    END IF;
    IF NEW.assessed_value_inr < 0 THEN
        RAISE EXCEPTION 'Assessed value cannot be negative.';
    END IF;

    calc_duty := ROUND((NEW.assessed_value_inr * tariff_duty_rate / 100.0), 2);
    calc_igst := ROUND(((NEW.assessed_value_inr + calc_duty) * tariff_igst_rate / 100.0), 2);

    IF NEW.duty_amount_inr IS NOT NULL AND ABS(NEW.duty_amount_inr - calc_duty) > 0.01 THEN
        RAISE EXCEPTION 'Supplied duty_amount_inr (%) differs from computed tariff duty (%) by more than 0.01',
            NEW.duty_amount_inr, calc_duty;
    END IF;
    IF NEW.igst_amount_inr IS NOT NULL AND ABS(NEW.igst_amount_inr - calc_igst) > 0.01 THEN
        RAISE EXCEPTION 'Supplied igst_amount_inr (%) differs from computed tariff IGST (%) by more than 0.01',
            NEW.igst_amount_inr, calc_igst;
    END IF;

    NEW.duty_amount_inr := calc_duty;
    NEW.igst_amount_inr := calc_igst;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_compute_duty_assessment ON customs_dutyassessment;
CREATE TRIGGER trg_compute_duty_assessment
    BEFORE INSERT OR UPDATE ON customs_dutyassessment
    FOR EACH ROW
    EXECUTE FUNCTION compute_duty_assessment();


CREATE OR REPLACE FUNCTION guard_assessment_delete()
RETURNS TRIGGER AS $$
DECLARE
    ship_id BIGINT;
    ship_status TEXT;
BEGIN
    SELECT d.shipment_id, s.status INTO ship_id, ship_status
      FROM customs_declaration d JOIN customs_shipment s ON s.id = d.shipment_id
     WHERE d.id = OLD.declaration_id;
    IF ship_status IS NOT NULL THEN
        IF ship_status NOT IN ('UNDER_ASSESSMENT', 'MORE_INFO_REQUIRED', 'INSPECTION_PENDING', 'DUTY_PENDING') THEN
            RAISE EXCEPTION 'A duty assessment cannot be withdrawn while the shipment is %.', ship_status;
        END IF;
        IF EXISTS (SELECT 1 FROM customs_payment WHERE shipment_id = ship_id AND status = 'COMPLETED') THEN
            RAISE EXCEPTION 'Duty assessment is locked: a payment has already been completed for this shipment.';
        END IF;
    END IF;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_guard_assessment_delete ON customs_dutyassessment;
CREATE TRIGGER trg_guard_assessment_delete
    BEFORE DELETE ON customs_dutyassessment
    FOR EACH ROW
    EXECUTE FUNCTION guard_assessment_delete();


-- -----------------------------------------------------------------------------
-- 4. INSPECTIONS — results are final; a FAIL rejects the shipment in the DB
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION guard_inspection()
RETURNS TRIGGER AS $$
DECLARE
    ship_status TEXT;
    inspector_role TEXT;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.result <> 'PENDING' THEN
            RAISE EXCEPTION 'Inspection % is already recorded as % and can no longer be changed.', OLD.id, OLD.result;
        END IF;
    ELSE
        SELECT status INTO ship_status FROM customs_shipment WHERE id = NEW.shipment_id;
        IF ship_status NOT IN ('UNDER_ASSESSMENT', 'MORE_INFO_REQUIRED', 'INSPECTION_PENDING', 'DUTY_PENDING', 'DUTY_PAID') THEN
            RAISE EXCEPTION 'An inspection cannot be opened while the shipment is %.', ship_status;
        END IF;
    END IF;

    IF NEW.inspector_id IS NOT NULL THEN
        SELECT role INTO inspector_role FROM customs_user WHERE id = NEW.inspector_id;
        IF inspector_role IS DISTINCT FROM 'INSPECTOR' THEN
            RAISE EXCEPTION 'Only an inspector can be assigned to an inspection (got %).', COALESCE(inspector_role, 'unknown');
        END IF;
    END IF;

    IF NEW.result <> 'PENDING' THEN
        IF NEW.inspector_id IS NULL THEN
            RAISE EXCEPTION 'An inspection result needs an assigned inspector.';
        END IF;
        IF NEW.inspected_at IS NULL THEN
            NEW.inspected_at := now();
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_guard_inspection ON customs_inspection;
CREATE TRIGGER trg_guard_inspection
    BEFORE INSERT OR UPDATE ON customs_inspection
    FOR EACH ROW
    EXECUTE FUNCTION guard_inspection();


CREATE OR REPLACE FUNCTION reject_shipment_on_failed_inspection()
RETURNS TRIGGER AS $$
BEGIN
    UPDATE customs_shipment
       SET status = 'REJECTED', updated_at = now()
     WHERE id = NEW.shipment_id
       AND status IN ('UNDER_ASSESSMENT', 'MORE_INFO_REQUIRED', 'INSPECTION_PENDING', 'DUTY_PENDING', 'DUTY_PAID');
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_reject_on_failed_inspection ON customs_inspection;
CREATE TRIGGER trg_reject_on_failed_inspection
    AFTER INSERT OR UPDATE ON customs_inspection
    FOR EACH ROW
    WHEN (NEW.result = 'FAIL')
    EXECUTE FUNCTION reject_shipment_on_failed_inspection();


-- -----------------------------------------------------------------------------
-- 5. PAYMENTS — a payment may only complete for the exact assessed amount
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION guard_payment()
RETURNS TRIGGER AS $$
DECLARE
    ship_status TEXT;
    total_due NUMERIC(16, 2);
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.status = 'COMPLETED'
       AND (NEW.status <> OLD.status OR NEW.amount_inr <> OLD.amount_inr OR NEW.shipment_id <> OLD.shipment_id) THEN
        RAISE EXCEPTION 'Payment % is completed and can no longer be altered.', OLD.id;
    END IF;

    IF NEW.status = 'COMPLETED' AND (TG_OP = 'INSERT' OR OLD.status <> 'COMPLETED') THEN
        SELECT status INTO ship_status FROM customs_shipment WHERE id = NEW.shipment_id;
        IF ship_status IS DISTINCT FROM 'DUTY_PENDING' THEN
            RAISE EXCEPTION 'A payment can only be completed while the shipment is DUTY_PENDING (currently %).', COALESCE(ship_status, 'unknown');
        END IF;

        SELECT COALESCE(SUM(da.duty_amount_inr + da.igst_amount_inr), 0) INTO total_due
          FROM customs_dutyassessment da
          JOIN customs_declaration d ON d.id = da.declaration_id
         WHERE d.shipment_id = NEW.shipment_id;

        IF ABS(NEW.amount_inr - total_due) > 0.01 THEN
            RAISE EXCEPTION 'Payment amount (%) does not match the assessed duty and IGST (%).', NEW.amount_inr, total_due;
        END IF;
        IF NEW.paid_at IS NULL THEN
            NEW.paid_at := now();
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_guard_payment ON customs_payment;
CREATE TRIGGER trg_guard_payment
    BEFORE INSERT OR UPDATE ON customs_payment
    FOR EACH ROW
    EXECUTE FUNCTION guard_payment();


-- -----------------------------------------------------------------------------
-- 6. RISK REVIEWS — only DRI analysts record them
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION validate_risk_review()
RETURNS TRIGGER AS $$
DECLARE
    analyst_role TEXT;
BEGIN
    SELECT role INTO analyst_role FROM customs_user WHERE id = NEW.analyst_id;
    IF analyst_role IS DISTINCT FROM 'DRI_ANALYST' THEN
        RAISE EXCEPTION 'Only a DRI analyst can record a risk review (got %).', COALESCE(analyst_role, 'unknown');
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_risk_review ON customs_riskreview;
CREATE TRIGGER trg_validate_risk_review
    BEFORE INSERT ON customs_riskreview
    FOR EACH ROW
    EXECUTE FUNCTION validate_risk_review();


-- -----------------------------------------------------------------------------
-- 7. AUDIT LOG — append-only, populated purely by triggers
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION write_audit_log()
RETURNS TRIGGER AS $$
DECLARE
    actor TEXT;
    rec_id TEXT;
BEGIN
    -- changed_at uses clock_timestamp() (not now()) so rows written in one transaction keep their order.
    -- The app sets this per transaction via set_config('app.current_user', ...)
    -- (customs.middleware / customs.db / customs.auth); falls back to the DB
    -- session user if not set.
    BEGIN
        actor := current_setting('app.current_user', true);
    EXCEPTION WHEN OTHERS THEN
        actor := NULL;
    END;
    IF actor IS NULL OR actor = '' THEN
        actor := session_user;
    END IF;

    IF TG_OP = 'DELETE' THEN
        rec_id := COALESCE(to_jsonb(OLD) ->> 'id', to_jsonb(OLD) ->> 'hs_code');
        INSERT INTO customs_auditlog (table_name, record_id, action, old_value, new_value, changed_by, changed_at)
        VALUES (TG_TABLE_NAME, rec_id, 'DELETE', to_jsonb(OLD) - 'password', NULL, actor, clock_timestamp());
        RETURN OLD;
    END IF;

    rec_id := COALESCE(to_jsonb(NEW) ->> 'id', to_jsonb(NEW) ->> 'hs_code');
    IF TG_OP = 'INSERT' THEN
        INSERT INTO customs_auditlog (table_name, record_id, action, old_value, new_value, changed_by, changed_at)
        VALUES (TG_TABLE_NAME, rec_id, 'INSERT', NULL, to_jsonb(NEW) - 'password', actor, clock_timestamp());
    ELSE
        INSERT INTO customs_auditlog (table_name, record_id, action, old_value, new_value, changed_by, changed_at)
        VALUES (TG_TABLE_NAME, rec_id, 'UPDATE', to_jsonb(OLD) - 'password', to_jsonb(NEW) - 'password', actor, clock_timestamp());
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Every table whose history matters for compliance / RTI purposes.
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

DROP TRIGGER IF EXISTS trg_audit_document ON customs_document;
CREATE TRIGGER trg_audit_document
    AFTER INSERT OR UPDATE OR DELETE ON customs_document
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_riskreview ON customs_riskreview;
CREATE TRIGGER trg_audit_riskreview
    AFTER INSERT OR UPDATE OR DELETE ON customs_riskreview
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_systemsetting ON customs_systemsetting;
CREATE TRIGGER trg_audit_systemsetting
    AFTER INSERT OR UPDATE OR DELETE ON customs_systemsetting
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_hscode ON customs_hscode;
CREATE TRIGGER trg_audit_hscode
    AFTER INSERT OR UPDATE OR DELETE ON customs_hscode
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_port ON customs_port;
CREATE TRIGGER trg_audit_port
    AFTER INSERT OR UPDATE OR DELETE ON customs_port
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_organization ON customs_organization;
CREATE TRIGGER trg_audit_organization
    AFTER INSERT OR UPDATE OR DELETE ON customs_organization
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

-- Users: only security-relevant changes are audited (not last_login noise);
-- the password hash is stripped from the audit payload by write_audit_log().
DROP TRIGGER IF EXISTS trg_audit_user_insert ON customs_user;
CREATE TRIGGER trg_audit_user_insert
    AFTER INSERT ON customs_user
    FOR EACH ROW EXECUTE FUNCTION write_audit_log();

DROP TRIGGER IF EXISTS trg_audit_user_update ON customs_user;
CREATE TRIGGER trg_audit_user_update
    AFTER UPDATE ON customs_user
    FOR EACH ROW
    WHEN (OLD.role IS DISTINCT FROM NEW.role
          OR OLD.is_active IS DISTINCT FROM NEW.is_active
          OR OLD.is_superuser IS DISTINCT FROM NEW.is_superuser
          OR OLD.is_staff IS DISTINCT FROM NEW.is_staff
          OR OLD.organization_id IS DISTINCT FROM NEW.organization_id
          OR OLD.password IS DISTINCT FROM NEW.password)
    EXECUTE FUNCTION write_audit_log();

-- Append-only protection
CREATE OR REPLACE FUNCTION prevent_audit_log_modification()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'customs_auditlog is append-only: % operations are prohibited.', TG_OP;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_protect_audit_log ON customs_auditlog;
CREATE TRIGGER trg_protect_audit_log
    BEFORE UPDATE OR DELETE ON customs_auditlog
    FOR EACH ROW
    EXECUTE FUNCTION prevent_audit_log_modification();

-- Privilege-level protection for a NON-superuser application role named
-- customs_user (a superuser/owner can always bypass privileges — the trigger
-- above is what protects against those). Skipped if that role does not exist.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'customs_user') THEN
        REVOKE UPDATE, DELETE ON customs_auditlog FROM customs_user;
        GRANT INSERT, SELECT ON customs_auditlog TO customs_user;
    END IF;
END $$;


-- -----------------------------------------------------------------------------
-- 8. INTEGRITY CONSTRAINTS & INDEXES beyond what Django's ORM expresses
-- -----------------------------------------------------------------------------

-- Backfill legacy rows before adding strict check constraints.
UPDATE customs_payment
   SET paid_at = created_at
 WHERE status = 'COMPLETED' AND paid_at IS NULL;

UPDATE customs_inspection
   SET inspected_at = created_at
 WHERE result IN ('PASS', 'FAIL') AND inspected_at IS NULL;

ALTER TABLE customs_declaration DROP CONSTRAINT IF EXISTS chk_declared_value_positive;
ALTER TABLE customs_declaration ADD CONSTRAINT chk_declared_value_positive CHECK (declared_value_inr >= 0);

ALTER TABLE customs_declaration DROP CONSTRAINT IF EXISTS chk_quantity_positive;
ALTER TABLE customs_declaration ADD CONSTRAINT chk_quantity_positive CHECK (quantity > 0);

ALTER TABLE customs_declaration DROP CONSTRAINT IF EXISTS uq_declaration_shipment_hs_product;
ALTER TABLE customs_declaration ADD CONSTRAINT uq_declaration_shipment_hs_product UNIQUE (shipment_id, hs_code_id, product_description);

ALTER TABLE customs_payment DROP CONSTRAINT IF EXISTS chk_payment_amount_positive;
ALTER TABLE customs_payment ADD CONSTRAINT chk_payment_amount_positive CHECK (amount_inr >= 0);

ALTER TABLE customs_payment DROP CONSTRAINT IF EXISTS chk_payment_completed_paid_at;
ALTER TABLE customs_payment ADD CONSTRAINT chk_payment_completed_paid_at CHECK (status <> 'COMPLETED' OR paid_at IS NOT NULL);

ALTER TABLE customs_inspection DROP CONSTRAINT IF EXISTS chk_inspection_result_inspected_at;
ALTER TABLE customs_inspection ADD CONSTRAINT chk_inspection_result_inspected_at CHECK (result NOT IN ('PASS', 'FAIL') OR inspected_at IS NOT NULL);

-- A failed inspection must carry an explanation (NOT VALID: applies to new
-- rows; pre-existing rows are not retro-validated).
ALTER TABLE customs_inspection DROP CONSTRAINT IF EXISTS chk_inspection_fail_has_notes;
ALTER TABLE customs_inspection ADD CONSTRAINT chk_inspection_fail_has_notes
    CHECK (result <> 'FAIL' OR length(btrim(notes)) > 0) NOT VALID;

ALTER TABLE customs_shipment DROP CONSTRAINT IF EXISTS chk_risk_score_range;
ALTER TABLE customs_shipment ADD CONSTRAINT chk_risk_score_range CHECK (risk_score IS NULL OR (risk_score >= 0 AND risk_score <= 1));

ALTER TABLE customs_shipment DROP CONSTRAINT IF EXISTS chk_predicted_days_nonneg;
ALTER TABLE customs_shipment ADD CONSTRAINT chk_predicted_days_nonneg
    CHECK (predicted_clearance_days IS NULL OR predicted_clearance_days >= 0);

ALTER TABLE customs_document DROP CONSTRAINT IF EXISTS chk_document_size_positive;
ALTER TABLE customs_document ADD CONSTRAINT chk_document_size_positive CHECK (size_bytes > 0 AND version >= 1);

ALTER TABLE customs_riskreview DROP CONSTRAINT IF EXISTS chk_riskreview_notes_present;
ALTER TABLE customs_riskreview ADD CONSTRAINT chk_riskreview_notes_present CHECK (length(btrim(notes)) > 0);

ALTER TABLE customs_shipmentcomment DROP CONSTRAINT IF EXISTS chk_comment_body_present;
ALTER TABLE customs_shipmentcomment ADD CONSTRAINT chk_comment_body_present CHECK (length(btrim(body)) > 0);

CREATE INDEX IF NOT EXISTS idx_inspection_shipment_id ON customs_inspection(shipment_id);
CREATE INDEX IF NOT EXISTS idx_mlpredictionlog_model_predicted_at ON customs_mlpredictionlog(model_name, predicted_at);


-- -----------------------------------------------------------------------------
-- 9. ANALYTICS VIEWS — surfaced via the API and admin portal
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

-- Compares the risk model's high-risk flag with the eventual inspection
-- outcome wherever both are known. NOTE: an inspection FAIL is the best
-- available label but is not proof of wrongdoing, and inspected shipments are
-- a biased sample (they were inspected BECAUSE they were flagged).
CREATE OR REPLACE VIEW model_accuracy_log AS
SELECT
    (predicted_value->>'fraud_flag')::boolean AS predicted_fraud_flag,
    CASE
        WHEN actual_outcome->>'inspection_result' = 'FAIL' THEN TRUE
        WHEN actual_outcome->>'inspection_result' = 'PASS' THEN FALSE
        ELSE NULL
    END AS actual_fraud_confirmed,
    model_version,
    predicted_at,
    shipment_id,
    (predicted_value->>'risk_score')::double precision AS risk_score
FROM customs_mlpredictionlog
WHERE model_name = 'RISK_SCORER' AND actual_outcome IS NOT NULL;

CREATE OR REPLACE VIEW shipment_volume_daily AS
SELECT
    date_trunc('day', created_at)::date AS day,
    direction,
    COUNT(*) AS shipments,
    COUNT(*) FILTER (WHERE status = 'CLEARED') AS cleared,
    COUNT(*) FILTER (WHERE status = 'REJECTED') AS rejected
FROM customs_shipment
GROUP BY date_trunc('day', created_at), direction
ORDER BY day DESC;

CREATE OR REPLACE VIEW inspection_outcome_summary AS
SELECT
    inspection_type,
    result,
    COUNT(*) AS inspection_count
FROM customs_inspection
GROUP BY inspection_type, result;
