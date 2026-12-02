# Setup and operations

The [README](README.md) is the overview; this file is the step-by-step runbook.

## 1. Prerequisites
* Docker + Docker Compose v2 (recommended), **or** Python 3.11/3.12, PostgreSQL 14+ (16 tested) and optionally Redis 7.
* PostgreSQL is mandatory: the workflow rules are PL/pgSQL. SQLite/MySQL are not supported and tests refuse to pretend otherwise.

## 2. Docker
Windows: just double-click `Launch Customs Portal.bat` (stop with `Stop Customs Portal.bat`). It does everything below and opens the browser.
```bash
./start.sh --demo        # or .\start.ps1 -Demo on Windows PowerShell
```
`scripts/init_env.py` (run by the launcher; safe to re-run) creates `.env` from `.env.example` with generated
`SECRET_KEY` and `POSTGRES_PASSWORD`, or - if `.env` exists - only appends missing keys and replaces values that
are still placeholders. Real values are never overwritten or printed. Note: Postgres stores its password in the
`pgdata` volume on first start, so changing `POSTGRES_PASSWORD` later needs `./start.sh reset` (deletes the DB).
Change ports with `WEB_PORT`, `HTTP_PORT`, `DB_PUBLISH_PORT` in `.env`. Manual: `python scripts/init_env.py && docker compose up --build`.
| URL | What |
|---|---|
| `http://localhost:8000/` | portals + REST API (gunicorn) |
| `http://localhost/` | nginx: proxies portals/API, serves the legacy React SPA at `/` |
| `http://localhost:8000/healthz` | health JSON (database, rules, cache, broker, ML artifacts) |
| `http://localhost:8000/admin/` | Django Admin (supplementary; operational records are read-only there) |

The web container waits for the database, runs `migrate` (which installs the triggers/views), verifies them with
`install_db_rules --check`, collects static files and checks the ML artifacts (a failure only warns: documented
fallbacks stay active). **Migrations are never auto-generated at startup.**
Production: `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build` (strong secrets required; see README).

## 3. Local development
```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export POSTGRES_DB=customs_engine POSTGRES_USER=customs_user POSTGRES_PASSWORD=... POSTGRES_HOST=localhost
python manage.py migrate
python manage.py seed_demo --password 'choose-one'    # or omit --password to have one generated
python manage.py runserver
```
`manage.py` uses `customs_project.settings_dev` (DEBUG on, console e-mail so password-reset links print in the terminal,
Celery eager). Set `DJANGO_SETTINGS_MODULE=customs_project.settings` to try production settings locally (needs a real `SECRET_KEY`).
Then sign in at `http://localhost:8000/accounts/login/` with any `demo_*` account (list in the README).

With Redis: set `REDIS_URL=redis://localhost:6379/0` and start `celery -A customs_project worker -l info` (+ `beat` for the daily overdue notice).

## 4. Database rules
```bash
python manage.py install_db_rules          # (re)install triggers/constraints/views from sql/triggers_and_constraints.sql (idempotent)
python manage.py install_db_rules --check  # verify only
```
Upgrading an existing database: `python manage.py migrate` (see README "Database rules, migrations"). A tested path exists from the original schema (migration 0003) with legacy data.

## 5. ML
```bash
python manage.py ml_generate_data && python manage.py ml_train && python manage.py ml_evaluate && python manage.py ml_check_artifacts
```
Artifacts + reports land in `customs/ml/artifacts/` (`reports/*.md|json`, `manifest.json`) and overwrite existing
filenames in place. Always back up `customs/ml/artifacts/` (or train to a staging `--out` directory) before
replacing live models. See the full [ML Operator Runbook (update & rollback)](docs/ML.md#operator-runbook-manual-model-updates-and-rollback).

## 6. Tests and checks
```bash
python manage.py test customs                 # 153 tests, ~2 min (needs a PostgreSQL role that can CREATE DATABASE)
python manage.py check && python manage.py makemigrations --check --dry-run
python manage.py benchmark                    # needs seeded data
```

## 7. Troubleshooting
| Symptom | Cause / fix |
|---|---|
| `ImproperlyConfigured: SECRET_KEY is missing or weak` | production settings with a placeholder key: set a real one, or use `settings_dev` locally |
| Login works in the browser but POST returns 403 "Origin checking failed" | behind a proxy on a custom host/port: add the origin to `CSRF_TRUSTED_ORIGINS` and forward `Host` with its port |
| Pages say "ML suggestions unavailable ... fallback" | artifacts missing/incompatible: `ml_check_artifacts`, then `ml_train` |
| `Illegal shipment status transition` / `Cannot move shipment ... to DUTY_PENDING` | working as intended: the database refuses a step whose pre-conditions are not met; the portal shows the message |
| Uploads rejected | allowed: PDF, PNG, JPG, XLSX, DOCX up to `MAX_UPLOAD_MB` (10); content must match the extension |
| Charts blank | Chart.js comes from cdnjs; offline machines show a text notice instead (tables remain) |
| `seed_demo` refuses to run | DEBUG is off; it is dev-only (use `settings_dev`) |
