-- =============================================================================
-- customs_auditlog -> RANGE-partitioned by changed_at (one partition per month)
--
-- IDEMPOTENT. Safe to re-run: the conversion block does nothing once the table
-- is already partitioned, and the maintenance function is CREATE OR REPLACE.
--
-- Why: the audit trail only grows. Monthly partitions keep every index small,
-- let the planner skip months outside a changed_at filter (partition pruning),
-- and let an old month be detached and archived as one cheap metadata
-- operation instead of a mass DELETE (which the append-only trigger forbids).
--
-- Notes
--  * PostgreSQL requires the partition key in every unique constraint, so the
--    primary key is (id, changed_at). `id` stays unique in practice because it
--    comes from one identity sequence. Django only needs `id` and never
--    introspects the constraint.
--  * Rows outside every monthly partition land in customs_auditlog_default so
--    an audit insert can never fail because a partition is missing.
--  * Row-level triggers on the parent (the append-only guard) are cloned to
--    every partition automatically (PostgreSQL 13+).
-- =============================================================================

-- Creates any missing monthly partitions covering [p_from, p_to] (inclusive months).
-- Returns the number created. A month that already has rows in the DEFAULT
-- partition is skipped with a WARNING (PostgreSQL cannot create a partition
-- over rows that sit in the default one); those rows stay queryable.
CREATE OR REPLACE FUNCTION ensure_auditlog_partitions(p_from date, p_to date)
RETURNS integer AS $$
DECLARE
    m       date := date_trunc('month', p_from)::date;
    last_m  date := date_trunc('month', p_to)::date;
    lo      timestamptz;
    hi      timestamptz;
    pname   text;
    created integer := 0;
BEGIN
    WHILE m <= last_m LOOP
        pname := format('customs_auditlog_y%sm%s', to_char(m, 'YYYY'), to_char(m, 'MM'));
        lo := m::timestamp AT TIME ZONE 'UTC';
        hi := (m + interval '1 month')::timestamp AT TIME ZONE 'UTC';
        IF to_regclass(quote_ident(pname)) IS NULL THEN
            IF EXISTS (SELECT 1 FROM customs_auditlog_default WHERE changed_at >= lo AND changed_at < hi) THEN
                RAISE WARNING 'partition % skipped: customs_auditlog_default already holds rows in that range', pname;
            ELSE
                EXECUTE format('CREATE TABLE %I PARTITION OF customs_auditlog FOR VALUES FROM (%L) TO (%L)',
                               pname, lo, hi);
                created := created + 1;
            END IF;
        END IF;
        m := (m + interval '1 month')::date;
    END LOOP;
    RETURN created;
END;
$$ LANGUAGE plpgsql;


-- One-time conversion of the plain table created by Django into a partitioned one.
DO $$
DECLARE
    first_day date;
    max_id    bigint;
    pk_name   text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_class WHERE oid = to_regclass('customs_auditlog') AND relkind = 'p') THEN
        RETURN;     -- already partitioned
    END IF;

    ALTER TABLE customs_auditlog RENAME TO customs_auditlog_legacy;
    SELECT conname INTO pk_name FROM pg_constraint
     WHERE conrelid = 'customs_auditlog_legacy'::regclass AND contype = 'p';
    EXECUTE format('ALTER TABLE customs_auditlog_legacy RENAME CONSTRAINT %I TO customs_auditlog_legacy_pkey', pk_name);

    CREATE TABLE customs_auditlog (
        id         bigint        NOT NULL,
        table_name varchar(100)  NOT NULL,
        record_id  varchar(50)   NOT NULL,
        action     varchar(10)   NOT NULL,
        old_value  jsonb         NULL,
        new_value  jsonb         NULL,
        changed_by varchar(150)  NOT NULL,
        changed_at timestamptz   NOT NULL,
        CONSTRAINT customs_auditlog_pkey PRIMARY KEY (id, changed_at)
    ) PARTITION BY RANGE (changed_at);
    CREATE TABLE customs_auditlog_default PARTITION OF customs_auditlog DEFAULT;

    -- months with existing history (a day of slack for time-zone edges) up to 3 months ahead
    SELECT (min(changed_at) - interval '1 day')::date INTO first_day FROM customs_auditlog_legacy;
    PERFORM ensure_auditlog_partitions(COALESCE(first_day, current_date), (current_date + interval '3 months')::date);

    INSERT INTO customs_auditlog (id, table_name, record_id, action, old_value, new_value, changed_by, changed_at)
    SELECT id, table_name, record_id, action, old_value, new_value, changed_by, changed_at
      FROM customs_auditlog_legacy;
    SELECT COALESCE(max(id), 0) INTO max_id FROM customs_auditlog_legacy;

    DROP TABLE customs_auditlog_legacy;     -- takes the old triggers, indexes and sequence with it

    -- same index name Django's model state expects (customs.AuditLog Meta.indexes)
    CREATE INDEX customs_aud_table_n_fd8834_idx ON customs_auditlog (table_name, record_id);
    CREATE INDEX idx_auditlog_changed_at ON customs_auditlog (changed_at DESC, id DESC);
    EXECUTE format(
        'ALTER TABLE customs_auditlog ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (SEQUENCE NAME customs_auditlog_id_seq START WITH %s)',
        max_id + 1);

    CREATE TRIGGER trg_protect_audit_log
        BEFORE UPDATE OR DELETE ON customs_auditlog
        FOR EACH ROW
        EXECUTE FUNCTION prevent_audit_log_modification();

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'customs_user') THEN
        REVOKE UPDATE, DELETE ON customs_auditlog FROM customs_user;
        GRANT INSERT, SELECT ON customs_auditlog TO customs_user;
    END IF;
END $$;
