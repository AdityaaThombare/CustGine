# Customs Clearance Engine

A multi-role customs-clearance and trade-logistics platform built on **Django 5, Django REST Framework,
PostgreSQL (PL/pgSQL workflow rules), Celery/Redis and scikit-learn**. Importers, exporters, customs officers,
inspectors, DRI analysts and administrators each get their own workspace; ML models prioritise and advise, while
deterministic database rules and human decisions stay in charge.

> **Honest status.** This is a final-year-project/demo system. Payments are a **sandbox simulation**; no ICEGATE,
> DGFT, SWIFT, Bharatkosh, e-KYC or other government/financial system is connected. All ML metrics are on
> **synthetic data** and are not real-world accuracy figures. See [Known limitations](#known-limitations).

## Contents
[Quick start](#quick-start) · [Demo accounts](#demo-data-and-accounts) · [Roles](#roles-and-portals) · [Workflow](#shipment-workflow) ·
[Frontend routes](#frontend-routes) · [API](#rest-api) · [ML](#machine-learning) · [Database](#database-rules-migrations-and-installation) ·
[Tests](#tests-and-verification) · [Configuration](#configuration) · [Security & production](#security-and-production) ·
[Known limitations](#known-limitations)

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (diagrams, permission matrix) ·
[docs/ER_DIAGRAM.md](docs/ER_DIAGRAM.md) · [docs/ML.md](docs/ML.md) · [ml_training/DATASET_CARD.md](ml_training/DATASET_CARD.md) · [docs/DB_ADVANCED.md](docs/DB_ADVANCED.md) (materialized views, row-level security, audit-log partitioning, backup/restore) · [SETUP.md](SETUP.md)

## Quick start

### Easiest on Windows: double-click
**`Launch Customs Portal.bat`** starts Docker Desktop if needed, creates/completes `.env`, picks free ports if the defaults are
taken (and remembers them), builds and starts everything, loads demo data on the first run, prints the demo password once
and opens the browser. **`Stop Customs Portal.bat`** stops it (data is kept). Requirements: Docker Desktop and Python 3 (once, for `.env`).

### One command (Docker)
```bash
./start.sh --demo          # Linux / macOS / Git Bash
.\start.ps1 -Demo          # Windows PowerShell
```
It creates or completes `.env` (generates a strong `SECRET_KEY` and DB password; keeps any real value you already
set; never prints secrets), builds and starts db, redis, web, Celery worker + beat and nginx, waits until
`/healthz` is green, and with `--demo` / `-Demo` loads the **development** demo accounts and prints their password once.
Other commands: `./start.sh stop | logs | status | reset` (`reset` deletes the database and uploads, after asking).

* Portals + API: <http://localhost:8000/> (direct) or <http://localhost/> (nginx; also serves the legacy React SPA at `/`)
* Health: <http://localhost:8000/healthz> - Django Admin (supplementary): `/admin/`
* Ports already taken? Set `WEB_PORT`, `HTTP_PORT`, `DB_PUBLISH_PORT` in `.env` (or the environment) and re-run.

Manual equivalent: `python scripts/init_env.py && docker compose up --build`, then
`docker compose exec web python manage.py seed_demo`. The default `.env.example` selects `customs_project.settings_dev`;
for production use `docker-compose.prod.yml` (see [Security & production](#security-and-production)).

### Local (PostgreSQL required; SQLite cannot run the PL/pgSQL rules)
```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export POSTGRES_DB=customs_engine POSTGRES_USER=... POSTGRES_PASSWORD=... POSTGRES_HOST=localhost SECRET_KEY=dev
python manage.py migrate                    # also installs triggers, constraints and views
python manage.py seed_demo                  # prints a generated demo password once
python manage.py runserver                  # manage.py uses customs_project.settings_dev
```
Celery is optional in development: `settings_dev` runs tasks eagerly (inline). With Redis, run
`celery -A customs_project worker -l info` and `celery -A customs_project beat -l info`.

## Demo data and accounts

`python manage.py seed_demo [--password P] [--reset-passwords]` is **deterministic and idempotent** (re-running adds
nothing) and refuses to run when `DEBUG` is off unless `--force`. No password exists in source code: pass
`--password`, set `DEMO_PASSWORD`, or let it generate one and print it once. It builds scenarios through the real
workflow service on a fake clock, so the data obeys every database rule:

| Username | Role | Notes |
|---|---|---|
| `demo_importer`, `demo_importer_colleague` | Importer | same organization (shared shipments) |
| `demo_importer2` | Importer | different organization (isolation demo) |
| `demo_exporter` | Exporter | |
| `demo_trader` | Combined importer/exporter (legacy role) | |
| `demo_officer1`, `demo_officer2` | Customs officer | |
| `demo_inspector1`, `demo_inspector2` | Inspector | |
| `demo_analyst` | DRI analyst | |
| `demo_admin` | Administrator | also staff for Django Admin |

Scenarios (20 shipments): 9 cleared (imports/exports, one after inspection), a **high-risk shipment awaiting analyst
review**, one with an analyst "recommend inspection" and an open inspection, a **failed inspection -> rejected**,
**imports/exports awaiting documents** (information requested), **unpaid duty**, **duty paid awaiting release**, a
scheduled inspection, an **overdue unassigned** case and fresh filings.

## Roles and portals

Public registration creates **only importer or exporter accounts**; the role is validated server-side and extra
POST fields are ignored. Staff accounts are created by an administrator. Authorization is deny-by-default on the
server (role gates, object-level querysets returning 404 for out-of-scope ids, service-layer checks, then database
triggers); hiding a button is never the control. Full matrix: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#roles-and-permissions).

| Portal | What it provides |
|---|---|
| **Importer** `/portal/importer/` | dashboard (totals, in-progress, pending payments, inspections, cleared, needs-attention, charts, ETAs); file imports with **HS-code suggestions + confidence**, manual selection, tariff search and an indicative duty hint; document upload with a per-direction checklist and version history; shipment list with search/filter/sort/pagination/CSV export; detail page with status stepper, itemised duty + IGST, inspection outcome, sandbox payment, comments, timeline, info-request replies, PDF summary/assessment/receipt |
| **Exporter** `/portal/exporter/` | its own dashboard, "New export" flow (destination country, port of exit, shipping bill, export certificates, permits for restricted goods), a compliance guide, and its own lists - not a re-skinned importer page. Directions are enforced server-side |
| **Officer** `/portal/officer/` | risk-prioritised assessment queue with filters (direction, port, origin, risk, age, assignment), claim/assign, document review, **HS reclassification** with declared-vs-suggested comparison, duty assessment (value adjustment only; duty/IGST computed by the DB), request-information, route to inspection or duty, reject with reason, release queue, KPIs (pending, completed, avg processing time, overdue) |
| **Inspector** `/portal/inspector/` | queue (own + unclaimed), claim/schedule, checklist, findings, evidence attachments, pass/fail (fail needs an explanation and rejects the shipment in the database), history |
| **DRI analyst** `/portal/analyst/` | prioritised alert queue with the factors behind each flag, value-deviation and origin indicators, model version and status, historical metrics, analyst decisions with mandatory reasoning, reviewed-case history, **model performance** page. Alerts are *anomalies*, not accusations |
| **Administrator** `/portal/admin/` | users (create/suspend/role), organizations, role matrix, ports, tariff/HS codes, workload & assignment, analytics (volume, revenue, clearance time, inspections, risk flags), validated + audited risk settings, audit-log viewer/CSV, system health + failed tasks, ML versions/metrics/inference stats, CSV reports |

All portals share a responsive layout (sidebar + notification bell), consistent status badges, KPI cards, Chart.js
charts (loaded from cdnjs with an SRI hash; degrade to a message if blocked), confirmation dialogs for sensitive
actions, keyboard-focus styles, skip link, semantic markup and light/dark themes.

## Allowed countries
Filings accept only **Japan, USA and South Korea** as the trade-partner country (origin for imports, destination for exports). It is
enforced in the portal form, the filing service and the REST API; change it with `ALLOWED_TRADE_COUNTRIES` in `.env`. (The
risk and ETA models were trained on 12 simulated countries, which include these three.)

## Shipment workflow

`FILED -> UNDER_ASSESSMENT -> [MORE_INFO_REQUIRED <->] -> INSPECTION_PENDING | DUTY_PENDING -> DUTY_PAID -> CLEARED`, plus
`REJECTED`. The original machine was extended with `MORE_INFO_REQUIRED` (controlled information request). Differences
from the original behaviour: ML screening no longer auto-routes a shipment (an officer assesses and routes it),
and release after payment is an explicit officer action. Diagram and details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#shipment-workflow).

Each transition is a function in `customs/services/workflow.py` that checks role + object access, validates
pre-conditions (documents present, all lines assessed, high-risk flag handled...), takes a row lock, writes a
`ShipmentEvent` (timeline) and notifications, and converts database refusals into readable errors.

**Why rules and ML coexist:** money, legality and auditability must be exactly reproducible, so they are tariff tables,
a trigger transition table and human decisions. ML is used where an error is cheap - ordering work, suggesting a code,
estimating a duration - and is always labelled advisory.

## Frontend routes

| Route | Who |
|---|---|
| `/accounts/login/ · logout/ · register/ · profile/ · password/change/ · password/reset/` | all (register: public) |
| `/portal/` | redirects by role |
| `/portal/importer/` `shipments/` `new/` | importer, combined |
| `/portal/exporter/` `shipments/` `new/` `guide/` | exporter, combined |
| `/portal/officer/` `queue/` `mine/` `release/` `all/` | officer |
| `/portal/inspector/` `queue/` `history/` | inspector |
| `/portal/analyst/` `queue/` `reviewed/` `models/` | analyst |
| `/portal/admin/` `users/` `users/<id>/` `organizations/` `roles/` `ports/` `tariff/` `workload/` `analytics/` `settings/` `audit/` `health/` `models/` `reports/` | admin |
| `/portal/shipments/<id>/` (+ `do/<action>/`, `pdf/<summary\|assessment\|receipt>/`) | any role allowed to see that shipment |
| `/portal/documents/<id>/download/` | authorised viewers only; private storage, `attachment`, `nosniff` |
| `/portal/notifications/` · `/portal/api/hs-suggest/ · hs-search/ · duty-preview/` | authenticated |
| `/healthz` | public: `{"status": ok\|degraded\|down, checks: {database, db_rules, cache, broker, ml_artifacts}}` |

## REST API

JWT (`POST /api/token/`, `/api/token/refresh/`); throttled; paginated. Trader responses never include risk fields or
inspection findings. Out-of-scope ids return 404.

| Endpoint | Methods | Roles |
|---|---|---|
| `/api/shipments/` | GET, POST (file), PATCH (header, before assessment) | all (POST/PATCH traders). No PUT/DELETE |
| `/api/shipments/{id}/` `timeline/` `comments/` `documents/` | GET (+POST comments/documents) | visible shipments |
| `/api/shipments/{id}/` `respond_info/` `pay/` | POST | traders (`pay` is sandbox; amount is server-side) |
| `/api/shipments/{id}/` `assess/` `route/` `request_info/` `reject/` `release/` `order_inspection/` `reclassify/` | POST | officer |
| `/api/shipments/{id}/assign/` | POST | officer, admin |
| `/api/shipments/{id}/risk_review/` | POST | analyst |
| `/api/shipments/{id}/rescore/` | POST | officer, analyst, admin |
| `/api/declarations/` | GET, POST/PATCH/DELETE (traders, only while open and un-assessed) | scoped |
| `/api/duty-assessments/`, `/api/payments/` | GET only | scoped |
| `/api/inspections/` + `{id}/assign/ record/ evidence/` | GET; actions per role | scoped |
| `/api/documents/` + `{id}/download/ review/` | GET; review = officer | scoped |
| `/api/notifications/` + `{id}/read/`, `read_all/` | GET/POST | own |
| `/api/hs-codes/`, `/api/ml-tools/suggest_hs_code/`, `/api/ml-tools/tariff_search/` | GET/POST | all roles |
| `/api/statistics/shipments|payments|inspections|performance/` | GET | scoped to the caller; `risk` is staff-only |
| `/api/analytics/*`, `/api/ml-prediction-logs/` | GET | analyst, admin |
| `/api/audit-logs/` | GET | admin |
| `/api/profile/` | GET, PATCH | self (role, flags, verification read-only) |

**API changes from the original** (security fixes): staff can no longer create shipments on behalf of others; trader
payload/fields are narrowed; payments, assessments and inspections are created by the workflow only; clients cannot
supply duty/IGST/payment amounts or gateway references; `mark_completed` now performs a sandbox payment; analytics,
ML logs and audit logs are role-restricted; DELETE/PUT on shipments are removed.

## Machine learning

Three models (HS recommendation, risk/anomaly, clearance ETA), fully described in [docs/ML.md](docs/ML.md). Key points:
leakage and train/inference mismatches in the original were fixed; training is reproducible; reports carry data
provenance and split sizes; the Isolation Forest is compared with a rule baseline (**the rule baseline is slightly
better on this synthetic data**, and the docs say so); the ETA has a measured 80% range; artifacts are versioned
and compatibility-checked, with explicit fallbacks. Metrics (synthetic, held-out test): HS top-1 0.995; risk ROC-AUC
0.873 / PR-AUC 0.714; ETA MAE 1.19 days.

```bash
python manage.py ml_generate_data && python manage.py ml_train && python manage.py ml_evaluate && python manage.py ml_check_artifacts
python manage.py benchmark          # inference latency + request timings / query counts
```
Monitoring: every prediction is logged with model, version, fallback flag and latency; outcomes are back-filled
(inspection result, actual clearance days, user HS selection, officer HS reclassification); the model-performance pages
keep live monitoring separate from offline synthetic evaluation and show per-metric sample counts and selection-bias
caveats. **There is no automatic retraining**; see the [Operator Runbook in docs/ML.md](docs/ML.md#operator-runbook-manual-model-updates-and-rollback)
for manual retraining, report review, artifact validation, deployment, and rollback.

## Database rules, migrations and installation

PostgreSQL is mandatory. Migrations `0001`-`0007`: schema, **v1 rules** (frozen at `sql/versions/v1_initial.sql`),
portal schema (organizations, documents, events, notifications, reviews, settings, task runs...), data backfill
(an organization per existing trader, ports from existing shipments), **v2 rules**, audit ordering.

* The canonical rules live in `sql/triggers_and_constraints.sql` (idempotent: `CREATE OR REPLACE`/`DROP ... IF EXISTS`).
  Migration `0006` applies them; `python manage.py install_db_rules [--check]` re-applies/verifies them (e.g. after a
  dump restore). To change a rule later, edit that file **and** add a migration that runs it.
* Existing data is never dropped. Legacy `IMPORTER_EXPORTER` accounts keep working (both directions); each gets an
  organization. Views that depend on altered columns are dropped and recreated by the migration chain.
* Trigger summary: [docs/ER_DIAGRAM.md](docs/ER_DIAGRAM.md#database-enforced-rules-postgresql). Audit rows record the real
  actor (`app.current_user` set by middleware, by JWT authentication and by every service call; background jobs use `system:*`).
* The audit log is append-only by trigger (works even for a superuser) and, when a non-superuser application role named
  `customs_user` exists, by `REVOKE UPDATE, DELETE` as well. Database *role design* in production (a non-owner
  application role) is the operator's responsibility.
* PostgreSQL transaction demos: `python manage.py dbms_demo deadlock` and `python manage.py dbms_demo isolation`.
  The read-only reporting login (`viewer`, display label `Anjali`) can be prepared with
  `python manage.py create_reporting_role` after setting `DEMO_PASSWORD`; details and limits are in
  [docs/DB_ADVANCED.md](docs/DB_ADVANCED.md).

## Tests and verification

```bash
python manage.py test customs          # 153 tests (PostgreSQL required; creates test_<db>)
python manage.py ml_check_artifacts && python manage.py ml_evaluate
python manage.py makemigrations --check --dry-run
```
| Area | File | Tests |
|---|---|---|
| PostgreSQL triggers/constraints/audit (direct-SQL bypass attempts) | `test_db_rules.py` | 37 |
| Workflow service lifecycle, roles, info requests, inspections, payment, analyst review | `test_workflow_service.py` | 26 |
| REST API isolation, role gating, mass assignment, exposure | `test_api.py` | 19 |
| Portals: login redirects, 403s, registration safety, every page renders for every role, isolation, uploads, CSRF, N+1 | `test_portal.py` | 31 |
| ML: parity, leakage, reproducibility, fallbacks, incompatible artifacts, monitoring | `test_ml.py` | 26 |
| Security: production settings, headers/cookies, injection/XSS/redirect probes, secret scan | `test_security.py` | 12 |
| Migrations: clean install and **upgrade from the original schema with legacy data** (real subprocess `manage.py migrate`) | `test_migrations.py` | 2 |

Last run in this repository: **153 tests, all passing** (about 2 minutes). The same stack was also verified end to end
with Docker Compose (image build, migrations, healthy web, Celery worker consuming a task published through Redis,
nginx proxying the portals and the SPA) and with a headless-browser walk through filing, HS suggestions, document
upload, officer assessment/routing, sandbox payment and release, plus cross-organization 404 and no JS errors.
Not verified: a real mail server for password reset (console backend only), behaviour under load, the React SPA
against the changed API (it was not modified or re-tested), and any real-world data.

## Configuration

Copy `.env.example` to `.env`; every value has a placeholder. Never commit `.env`.
Settings modules: `customs_project.settings` (production-safe: DEBUG off, wildcard CORS impossible, weak/missing
`SECRET_KEY` refuses to start, HTTPS redirect, secure cookies, HSTS) and `customs_project.settings_dev`
(local/demo/tests: DEBUG on, console e-mail, eager Celery). `manage.py` defaults to dev; `wsgi.py` and Celery default
to production settings. Admin-tunable values (risk threshold, assessment SLA, HS minimum confidence) are stored in
`SystemSetting`, range-validated, and audited by a DB trigger.

## Security and production

Controls in place: server-side RBAC with object-level scoping, CSRF + session cookies (HttpOnly, SameSite=Lax,
Secure in production), login lockout, Django password validators (min length 10), JWT throttling, mass-assignment-safe
serializers, upload allow-list + magic-byte check + size cap + generated storage names + private storage + attachment
downloads, CSV formula neutralisation, escaped templates, closed CORS, no secrets in source (a test scans for them).

Production checklist: `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build`; set a strong
`SECRET_KEY`, DB password, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, SMTP; terminate TLS in front and send
`X-Forwarded-Proto`; do not publish Postgres/Redis; run the app with a non-superuser database role; back up the
`private_media` and `pgdata` volumes; do **not** run `seed_demo`; review `ml_check_artifacts` output.
The original repository history contains placeholder-style development values in its first commit's documentation
and settings defaults; if any of them were ever used on a real system, rotate them.

## Known limitations

* **Sandbox payments only.** No payment gateway, ICEGATE, DGFT/IEC verification, e-KYC/DSC, customs-tariff feed or any government API is integrated (IEC and GSTIN are format-checked only).
* **Synthetic ML data.** HS accuracy is an upper bound; risk and ETA metrics say nothing about real fraud or real clearance times; country priors are placeholders; 110 representative HS codes are modelled, far fewer than the full tariff.
* The anomaly score is a ranking aid; an inspection FAIL is not proof of wrongdoing; live precision/recall are computed on a small, selection-biased sample.
* The React SPA is retained as a legacy JWT client and was not redesigned; some of its pages may show less data under the tightened API.
* Passwords reset by e-mail needs real SMTP settings; file storage is a local volume (no virus scanning, no object store).
* The old `ml_training/models/*.joblib` files are superseded artifacts from the previous schema and are not used (the app reads `customs/ml/artifacts/`).
* Accessibility was designed in (semantic HTML, labels, focus, contrast tokens, skip link) but not audited with assistive technology.

Future integrations (not implemented): ICEGATE/Bharatkosh payment, DGFT IEC lookup, e-KYC/DSC, official tariff and valuation databases, object storage + malware scanning, SSO.
