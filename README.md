# Unified Single-Window Customs & Trade Logistics Clearing Engine

An AI-integrated, database-driven prototype of a unified customs clearance
system modeled on India's **SWIFT** (Single Window Interface for Facilitating
Trade) and **RMS** (Risk Management System, CBIC) initiatives.

Built with **Django + Django REST Framework + PostgreSQL**, with a
**scikit-learn** risk-scoring / anomaly-detection layer for shipment
selectivity (green channel vs inspection), an HS-code auto-classifier, and a
clearance-time predictor.

---

## 1. What this project demonstrates

| Layer | What it shows |
|---|---|
| **Schema design** | Normalized (BCNF) relational schema for shipments, declarations, HS tariff codes, duty assessments, inspections, payments |
| **DB-enforced workflow** | PL/pgSQL triggers that block illegal status transitions (e.g. can't reach `CLEARED` without payment + passed inspection) even if the application layer has a bug |
| **Audit trail** | Append-only, trigger-populated `audit_log` table for every INSERT/UPDATE on core tables |
| **AI/ML** | Isolation-Forest risk scoring, TF-IDF+Naive Bayes HS-code suggestion, Random Forest clearance-time ETA — all trained offline, served via Django signals + Celery |
| **Analytics** | SQL views / materialized views for clearance-time-by-port, duty revenue, flagged-shipment trends |
| **Deployment shape** | Dockerized (Django + Postgres + Redis + Celery + Nginx), env-driven config, RBAC, JWT auth — structured the way a real government deployment would require |

---

## 2. Repository layout

```
customs_clearance_engine/
├── customs_project/        # Django project (settings, urls, celery app)
├── customs/                 # Main app: models, admin, API, signals, ML wrappers
│   ├── ml/                   # Inference-time wrappers that load trained models
│   └── management/commands/  # seed_hscodes, train_and_load, etc.
├── ml_training/              # Offline training pipeline (run outside Django)
│   ├── generate_synthetic_data.py
│   ├── train_risk_model.py
│   ├── train_clearance_model.py
│   ├── train_hs_classifier.py
│   ├── data/                  # generated CSVs
│   └── models/                 # exported .pkl artifacts
├── sql/
│   └── triggers_and_constraints.sql   # workflow + audit-log triggers
├── docs/
│   └── ER_DIAGRAM.md
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
└── .env.example
```

---

## 3. Local setup (development)

```bash
# 1. clone / unzip, then:
cp .env.example .env          # fill in DB creds, SECRET_KEY

# 2. build & start everything (Postgres, Redis, Django, Celery)
docker-compose up --build

# 3. in a second terminal, run migrations + apply DB triggers
docker-compose exec web python manage.py migrate
docker-compose exec web python manage.py seed_hscodes
docker-compose exec web python manage.py dbshell < sql/triggers_and_constraints.sql
docker-compose exec web python manage.py createsuperuser

# 4. generate synthetic data + train ML models (one-time, offline)
cd ml_training
python generate_synthetic_data.py
python train_risk_model.py
python train_clearance_model.py
python train_hs_classifier.py
# copy resulting .pkl files into customs/ml/artifacts/ (docker volume mounts this)
```

App: `http://localhost:8000/admin` (Django Admin, role-based)
API root: `http://localhost:8000/api/`

---

## 4. Workflow (state machine)

```
FILED
  │  (Django signal → Celery task → ML risk scoring)
  ▼
UNDER_ASSESSMENT
  │  (customs officer confirms HS code + duty)
  ├── risk_score ≥ threshold  ─────► INSPECTION_PENDING
  └── risk_score < threshold  ─────► DUTY_PENDING
INSPECTION_PENDING
  │  inspector logs result
  ├── PASS ─────► DUTY_PENDING
  └── FAIL ─────► REJECTED
DUTY_PENDING
  │  payment recorded
  ▼
DUTY_PAID
  │  (DB trigger validates all conditions)
  ▼
CLEARED
```

The **critical transitions are enforced inside PostgreSQL** (see
`sql/triggers_and_constraints.sql`), not only in Django — so the database
itself refuses an illegal state change (e.g. `CLEARED` without `DUTY_PAID`),
independent of the application code.

---

## 5. Where AI/ML is used — and where it deliberately is NOT

**Used for (probabilistic / pattern-based decisions):**
- Risk-based selectivity — should this shipment go green-channel or inspection (Isolation Forest anomaly score on declared value vs HS-code historical norms, origin-country risk, importer history)
- HS code suggestion from free-text product description (TF-IDF + Naive Bayes)
- Clearance-time ETA (Random Forest Regressor)

**Deliberately NOT used for (deterministic / rule-based logic, kept in DB/app):**
- Duty amount calculation — pure tariff-schedule lookup
- Workflow state transitions — enforced via triggers/constraints
- Payment processing, document storage, RBAC

This separation is intentional and is called out explicitly in `docs/ER_DIAGRAM.md`
and the project report — ML augments decisioning, it does not replace
deterministic business/legal rules.

---

## 6. India-deployment-readiness notes

- **IEC (Import Export Code)** field on importer/exporter profile — the real
  identifier used by DGFT/CBIC, instead of a generic company ID.
- HS codes seeded from the real **Indian Customs Tariff** chapter structure
  (`customs/management/commands/seed_hscodes.py`).
- Auth designed with a pluggable interface so Aadhaar e-KYC / DSC
  (Digital Signature Certificate) verification can be swapped in for
  importer/exporter onboarding without touching the rest of the app.
- Data handling designed with the **DPDP Act 2023** and **IT Act 2000** in
  mind — PII fields isolated, audit log is append-only and immutable at the
  DB level (no UPDATE/DELETE grants on `audit_log` for the app role).
- Dockerized for deployment on **NIC MeghRaj cloud** or any standard cloud —
  stateless app containers behind Nginx, Postgres as the single source of
  truth, Redis/Celery for async ML inference so declaration submission never
  blocks on model inference.
- `django.utils.translation` (i18n) scaffolding included for Hindi/English
  bilingual UI, per GIGW (Government of India Guidelines for Websites).

---

## 7. Honest scope statement

This is an academic prototype, not an integration with real government
systems. It does **not** call live ICEGATE/SWIFT/FSSAI/DGFT APIs — those are
represented as stub integration points. The ML models are trained on
synthetic data generated to resemble realistic fraud/valuation patterns, not
real customs data. This scoping is intentional and should be stated up front
in any report or viva.
