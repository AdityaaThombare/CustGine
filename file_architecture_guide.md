# File architecture guide

```
manage.py                      dev entry point (settings_dev)
customs_project/               settings.py (production-safe) · settings_dev.py · urls.py · celery.py · wsgi.py
customs/                       core domain app
  models.py                    schema (Organization, User, Shipment, Declaration, DutyAssessment, Inspection, Payment,
                               Document, ShipmentEvent, ShipmentComment, Notification, RiskReview, MLPredictionLog, ...)
  views.py · serializers.py · permissions.py · urls.py · dashboards.py · api_exceptions.py   REST API (JWT)
  auth.py · middleware.py · db.py        audit-actor plumbing (app.current_user for DB triggers)
  db_rules.py                  loads/verifies sql/triggers_and_constraints.sql
  signals.py · tasks.py        first-declaration hook; Celery tasks (ML screening, overdue notices)
  services/
    workflow.py                every state change (role checks, pre-conditions, events, notifications)
    access.py                  object-level visibility (the one place that scopes data)
    duty.py · documents.py · notifications.py · queues.py · config.py · reports.py (PDF)
    analysis.py                ML screening of a filed shipment · ml_monitoring.py  logging, outcomes, drift
  ml/
    risk_model.py · hs_suggester.py · clearance_predictor.py    inference (+ fallbacks)
    features.py                feature code shared with training · common.py  artifacts, versions, compatibility
    health.py · reference/country_risk.json · artifacts/ (joblib, reports/, manifest.json)
    training/                  pure scikit-learn: synthetic.py · dataset.py · hs.py · risk.py · clearance.py · pipeline.py
  management/commands/         seed_hscodes · seed_demo (seed_sample_data alias) · install_db_rules · ml_generate_data ·
                               ml_train · ml_evaluate · ml_check_artifacts · benchmark
  migrations/                  0001 schema · 0002 v1 rules · 0003 · 0004 portal schema · 0005 backfill · 0006 v2 rules · 0007
  tests/                       153 tests (see README)
portal/                        server-rendered role portals
  urls.py · mixins.py · forms.py · helpers.py · context_processors.py
  views/ auth.py trader.py staff.py admin.py common.py
  templates/portal/ base.html · shipment_detail.html · trader/ officer/ inspector/ analyst/ admin/ auth/ ...
  static/portal/ portal.css · portal.js
sql/
  triggers_and_constraints.sql canonical (v2) rules, idempotent
  versions/v1_initial.sql      frozen original rules used by migration 0002
ml_training/                   thin standalone wrappers (generate_synthetic_data.py, train.py), data/, DATASET_CARD.md
frontend/                      legacy React SPA (JWT client) + nginx.conf (proxies /portal, /accounts, /api, /admin)
deploy/                        entrypoint.sh · nginx.conf
docs/                          ARCHITECTURE.md · ER_DIAGRAM.md · ML.md
docker-compose.yml · docker-compose.prod.yml · Dockerfile · .env.example
```
