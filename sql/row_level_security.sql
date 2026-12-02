-- =============================================================================
-- Row-level security on customs_shipment (defence in depth behind
-- customs.services.access.visible_shipments).
--
-- The application publishes who is acting through three transaction-local
-- settings (customs.db.set_rls_context, called by customs.middleware and the
-- JWT authenticator):
--     app.rls_role     effective role (ADMIN, INSPECTOR, IMPORTER, ... or ANONYMOUS)
--     app.rls_user_id  numeric user id
--     app.rls_org_id   numeric organization id, or empty
--
--   * app.rls_role unset/empty  -> TRUSTED context (migrations, Celery workers,
--     manage.py, psql). All rows visible; those paths have no end-user identity.
--   * staff roles                -> all rows (same as the application layer)
--   * inspector                  -> shipments with one of their own inspections
--                                   or an unclaimed pending one
--   * traders                    -> shipments owned by themselves or, when they
--                                   belong to an organization, by that organization
--   * anything else (incl. ANONYMOUS) -> no rows
--
-- IMPORTANT: PostgreSQL superusers and BYPASSRLS roles ignore RLS entirely. The
-- policy only takes effect when the web process connects as an ordinary role;
-- see `manage.py install_rls --create-app-role` and docs/DB_ADVANCED.md.
--
-- IDEMPOTENT.
-- =============================================================================

CREATE OR REPLACE FUNCTION rls_ctx(setting text) RETURNS text AS $$
    SELECT NULLIF(current_setting(setting, true), '')
$$ LANGUAGE sql STABLE;

DROP POLICY IF EXISTS shipment_visibility ON customs_shipment;
CREATE POLICY shipment_visibility ON customs_shipment
    FOR ALL
    USING (
        rls_ctx('app.rls_role') IS NULL
        OR rls_ctx('app.rls_role') IN ('CUSTOMS_OFFICER', 'DRI_ANALYST', 'ADMIN')
        OR (rls_ctx('app.rls_role') = 'INSPECTOR' AND EXISTS (
                SELECT 1 FROM customs_inspection i
                 WHERE i.shipment_id = customs_shipment.id
                   AND (i.inspector_id = rls_ctx('app.rls_user_id')::bigint
                        OR (i.inspector_id IS NULL AND i.result = 'PENDING'))))
        OR (rls_ctx('app.rls_role') IN ('IMPORTER', 'EXPORTER', 'IMPORTER_EXPORTER') AND EXISTS (
                SELECT 1 FROM customs_user owner
                 WHERE owner.id = customs_shipment.importer_exporter_id
                   AND (owner.id = rls_ctx('app.rls_user_id')::bigint
                        OR (rls_ctx('app.rls_org_id') IS NOT NULL
                            AND owner.organization_id = rls_ctx('app.rls_org_id')::bigint))))
    );

ALTER TABLE customs_shipment ENABLE ROW LEVEL SECURITY;
ALTER TABLE customs_shipment FORCE ROW LEVEL SECURITY;      -- applies to the table owner too (not to superusers)
