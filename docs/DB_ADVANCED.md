# Advanced database features

Four PostgreSQL features added on top of the trigger/constraint layer, plus hands-on transaction demos and a read-only
reporting login. The installed features use migrations `0009`-`0011` (SQL lives in `sql/`, applied idempotently).

| Feature | SQL | Migration | Operate with |
|---|---|---|---|
| Materialized views | `sql/materialized_views.sql` | `0010` | `refresh_materialized_views`, `explain_report` |
| Row-level security | `sql/row_level_security.sql` | `0011` | `install_rls` |
| Audit-log partitioning | `sql/auditlog_partitioning.sql` | `0009` | `auditlog_partitions` |
| Backup / restore | - (`pg_dump` / `pg_restore`) | - | `db_backup`, `db_restore` |

## 1. Materialized views

`mv_avg_clearance_time_by_port`, `mv_duty_revenue_by_month`, `mv_shipment_volume_daily`, `mv_inspection_outcome_summary`
are pre-aggregated copies of the plain views of the same name (without the `mv_` prefix). Each has a unique index, so
`REFRESH MATERIALIZED VIEW CONCURRENTLY` never blocks readers.

* `/api/analytics/clearance_time_by_port/` and `/api/analytics/duty_revenue_by_month/` read the materialized copies
  (same JSON columns). Set `ANALYTICS_USE_MATERIALIZED_VIEWS=False` to read the live views instead.
* **Staleness:** the data is as old as the last refresh. Celery beat refreshes every 10 minutes
  (`customs.refresh_materialized_views`); `seed_demo` refreshes once; `python manage.py refresh_materialized_views` on demand.
* `flagged_shipments_summary` and `model_accuracy_log` stay plain views: they are row lists that must be current.
* **Evidence:** `python manage.py explain_report --rows 60000 --write` loads synthetic rows inside a transaction that is
  rolled back, runs `EXPLAIN (ANALYZE, BUFFERS)` on each live view vs. its materialized copy and on audit-log
  partition pruning, and writes [PERFORMANCE_EXPLAIN.md](PERFORMANCE_EXPLAIN.md). It needs `DEBUG=True` and the table owner
  (it disables user triggers for the load). Numbers are machine-dependent and comparative.

## 2. Row-level security (defence in depth)

`customs_shipment` has `ENABLE` + `FORCE ROW LEVEL SECURITY` and one policy, `shipment_visibility`, mirroring
`services/access.visible_shipments`: staff see everything; traders see rows owned by themselves or their organization;
inspectors see shipments with their own (or an unclaimed pending) inspection; anything else sees nothing.

The application tells PostgreSQL who is acting through three transaction-local settings (`app.rls_role`,
`app.rls_user_id`, `app.rls_org_id`), set by `AuditUserMiddleware` for portal requests and by `AuditJWTAuthentication`
for API requests (`customs/db.py: set_rls_context`).

**Read this before relying on it:**

1. **Superusers and `BYPASSRLS` roles ignore RLS.** The default Docker stack connects as the database owner/superuser, so
   the policy is installed but *inert* there. It protects you only when the web process uses an ordinary role:
   ```bash
   python manage.py install_rls --create-app-role customs_app --password '<secret>'   # DML only, no BYPASSRLS, audit log append-only
   ```
   then run the web/worker processes with `POSTGRES_USER=customs_app` while migrations keep running as the owner.
   `install_rls` prints a warning when the current connection bypasses RLS.
2. **Unset context = trusted.** Celery workers, `manage.py`, migrations and `psql` set no `app.rls_role`; they see all rows,
   because they have no end-user identity. A request path that forgot to set the context would therefore fail *open*;
   that is why the application-layer checks remain the primary control.
3. Only `customs_shipment` is covered. Related tables (declarations, documents, ...) are still filtered by the
   application layer.

The test-suite exercises the policy by switching to a throw-away ordinary role inside a rolled-back transaction
(`customs/tests/test_db_advanced.py::RowLevelSecurityTests`).

## 3. Audit-log partitioning

`customs_auditlog` is `PARTITION BY RANGE (changed_at)`, one partition per month plus a `DEFAULT` partition, so the
ever-growing trail keeps small indexes and the planner skips months outside a `changed_at` filter. The append-only trigger
is cloned onto every partition; the primary key is `(id, changed_at)` (PostgreSQL requires the partition key in unique
constraints; Django only uses `id`).

* The migration copies existing history, keeps the id sequence going, and is a no-op if the table is already partitioned.
* Partitions for the next 3 months are created by the web entrypoint, by Celery beat on the 1st of each month, and by
  `python manage.py auditlog_partitions [--ahead N | --list]`. A missing partition never breaks writes: rows go to the
  default partition. (A month that already has rows in the default partition is skipped with a warning.)
* **Retention:** do not `DELETE` (the guard forbids it). To archive an old month: `pg_dump -t customs_auditlog_y2025m01 ...`
  then `ALTER TABLE customs_auditlog DETACH PARTITION customs_auditlog_y2025m01`. That is a deliberate administrator action
  outside the application.

## 4. Backup and restore

```bash
docker compose exec web python manage.py db_backup --keep 14      # -> /app/backups (named volume `backups`)
docker compose exec web python manage.py db_restore /app/backups/customs_<db>_<stamp>.dump --verify
docker compose exec web python manage.py db_restore <dump> --target-db customs_restored
# destructive, after `docker compose stop web celery_worker celery_beat`:
docker compose run --rm web python manage.py db_restore <dump> --in-place --yes
```

* `db_backup` runs `pg_dump -Fc` and writes a JSON manifest (SHA-256, PostgreSQL/pg_dump versions, last migration,
  per-table row counts before/after the dump). `--keep N` prunes older backups.
* `db_restore` verifies the checksum, restores with `pg_restore`, re-applies the PL/pgSQL rules and audit-log privileges
  (the dump deliberately omits owners/privileges so any role can restore it), then checks row counts, workflow triggers,
  materialized views, partitioning, RLS and that the audit log still refuses `UPDATE`. `--verify` does all of that in a
  throw-away database and drops it: schedule it to prove your backups actually restore.
* The Docker image installs `postgresql-client-16` from the PostgreSQL apt repository: `pg_dump` cannot dump a server newer
  than itself, so the client major version must match the `postgres:16` service.
* **Not covered:** uploaded documents live in the `private_media` volume, not in the database; back that up separately
  (e.g. `docker run --rm -v customs-portal_private_media:/d -v $PWD:/b alpine tar czf /b/media.tgz -C /d .`). A logical dump
  is a point-in-time snapshot; for point-in-time *recovery* enable WAL archiving (`archive_mode=on`,
  `archive_command`) and take base backups with `pg_basebackup`, which is outside this project's tooling.

## 5. Deadlocks and lock ordering demo

Run `python manage.py dbms_demo deadlock` against PostgreSQL. It opens two separate database sessions and uses
transaction-scoped advisory locks, so it does not modify application tables:

1. Each session takes one lock, then requests the lock held by the other. PostgreSQL detects the deadlock and aborts
   one transaction; the other proceeds after the aborted transaction releases its lock.
2. The command repeats the work with both sessions requesting the locks in the same sorted order. One may wait, but
   there is no cycle and both complete.

This illustrates why application code should lock records in a consistent order and should catch/retry a transaction
when PostgreSQL reports a deadlock. The demo uses random advisory-lock keys and has a 15-second guard against hanging.

## 6. Transaction isolation demo

Run `python manage.py dbms_demo isolation`. The command creates a uniquely named scratch table, uses two independent
sessions to update/read the same row, and drops the table when it finishes:

* Under **READ COMMITTED**, the reader sees the newly committed value on its second query in the same transaction.
* Under **REPEATABLE READ**, the reader keeps the original snapshot for the whole transaction and sees the original
  value again. A new transaction would then see the committed update.

The scratch table is temporary-purpose but created in the `public` schema, so run the command with a database account
that can create and drop tables there. It is intended for a development/demo database, not production traffic.

## 7. Read-only reporting login

The management command creates PostgreSQL login `viewer` and sets its role comment/display label to **Anjali**. It is
not a Django app account. The password is read from `DEMO_PASSWORD` and never printed. Set it to the same shared demo
password used by the demo accounts, then run as the database owner:

```bash
# Local shell, after making the existing DEMO_PASSWORD available in this process:
python manage.py create_reporting_role

# Docker Compose, when DEMO_PASSWORD is present in the service environment:
docker compose exec web python manage.py create_reporting_role
```

`viewer` gets `CONNECT`, schema `USAGE`, and `SELECT` only on the aggregate reporting views and their materialized
copies: clearance time by port, duty revenue by month, daily shipment volume, and inspection outcome counts. It gets
no privileges on raw user, declaration, document, shipment, payment, or audit tables; no application-data write or
persistent schema-creation privileges; and no RLS bypass. The command removes existing direct table/sequence grants and role memberships before applying these
report-only grants. It refuses to alter a `viewer` role that already owns a database object, because ownership itself
confers power that cannot be removed by revoking grants.

The shared demo password is suitable only for a local/demo environment. Do not use this login on a production database;
use a separate strong reporting password and review the reporting views for the data that environment permits.
Materialized views are refreshed by the existing scheduled job, so their figures can lag by up to the refresh interval.
If migrations recreate a materialized view, rerun `create_reporting_role` to restore its SELECT grant. Verify the login
with `psql -h localhost -U viewer -d <database>` and a read query such as `SELECT * FROM mv_shipment_volume_daily;`.
