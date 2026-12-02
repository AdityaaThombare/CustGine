-- =============================================================================
-- Materialized analytics views (pre-aggregated copies of the plain views in
-- triggers_and_constraints.sql section 9).
--
-- IDEMPOTENT: each one is dropped and re-created WITH DATA, so a changed
-- definition is picked up by re-applying this file. Refresh with
--     python manage.py refresh_materialized_views
-- (also scheduled by Celery beat). Every view has a UNIQUE index, which is what
-- allows REFRESH MATERIALIZED VIEW CONCURRENTLY (readers are never blocked).
--
-- Only aggregate views are materialized. flagged_shipments_summary and
-- model_accuracy_log are row-level lists that must always be current, so they
-- stay plain views.
-- =============================================================================

DROP MATERIALIZED VIEW IF EXISTS mv_avg_clearance_time_by_port;
CREATE MATERIALIZED VIEW mv_avg_clearance_time_by_port AS
SELECT
    port_of_entry,
    COUNT(*) AS cleared_shipment_count,
    ROUND(AVG(EXTRACT(EPOCH FROM (cleared_at - created_at)) / 86400.0)::numeric, 2) AS avg_clearance_days
FROM customs_shipment
WHERE status = 'CLEARED' AND cleared_at IS NOT NULL
GROUP BY port_of_entry
WITH DATA;
CREATE UNIQUE INDEX uq_mv_clearance_port ON mv_avg_clearance_time_by_port (port_of_entry);

DROP MATERIALIZED VIEW IF EXISTS mv_duty_revenue_by_month;
CREATE MATERIALIZED VIEW mv_duty_revenue_by_month AS
SELECT
    date_trunc('month', da.assessed_at) AS month,
    SUM(da.duty_amount_inr) AS total_duty_inr,
    SUM(da.igst_amount_inr) AS total_igst_inr,
    COUNT(*) AS assessment_count
FROM customs_dutyassessment da
GROUP BY date_trunc('month', da.assessed_at)
WITH DATA;
CREATE UNIQUE INDEX uq_mv_duty_month ON mv_duty_revenue_by_month (month);

DROP MATERIALIZED VIEW IF EXISTS mv_shipment_volume_daily;
CREATE MATERIALIZED VIEW mv_shipment_volume_daily AS
SELECT
    date_trunc('day', created_at)::date AS day,
    direction,
    COUNT(*) AS shipments,
    COUNT(*) FILTER (WHERE status = 'CLEARED') AS cleared,
    COUNT(*) FILTER (WHERE status = 'REJECTED') AS rejected
FROM customs_shipment
GROUP BY date_trunc('day', created_at), direction
WITH DATA;
CREATE UNIQUE INDEX uq_mv_volume_day_dir ON mv_shipment_volume_daily (day, direction);

DROP MATERIALIZED VIEW IF EXISTS mv_inspection_outcome_summary;
CREATE MATERIALIZED VIEW mv_inspection_outcome_summary AS
SELECT
    inspection_type,
    result,
    COUNT(*) AS inspection_count
FROM customs_inspection
GROUP BY inspection_type, result
WITH DATA;
CREATE UNIQUE INDEX uq_mv_inspection_type_result ON mv_inspection_outcome_summary (inspection_type, result);

-- Supports the revenue/clearance aggregates above when the base tables are large.
CREATE INDEX IF NOT EXISTS idx_dutyassessment_assessed_at ON customs_dutyassessment (assessed_at);
CREATE INDEX IF NOT EXISTS idx_shipment_cleared_partial ON customs_shipment (port_of_entry)
    WHERE status = 'CLEARED' AND cleared_at IS NOT NULL;
