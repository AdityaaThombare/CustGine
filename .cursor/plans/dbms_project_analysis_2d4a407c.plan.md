---
name: DBMS Project Analysis
overview: "Read-only analysis of the Customs Clearance Engine: what it is, how it is built, how the stack maps to a DBMS course, where the progress report diverges from the code, and the highest-value database-centric improvements. No files will be created or changed until you ask."
todos:
  - id: optional-sql-migrate
    content: "If implementing later: bake triggers/views into Django RunSQL migrations and fix DUTY_PENDING\to CLEARED vs DUTY_PAID graph"
    status: pending
  - id: optional-db-logic
    content: "If implementing later: stored proc for duty from HS rates, sequence for shipment_ref, app.current_user middleware, customs_app GRANT role"
    status: pending
  - id: optional-schema-analytics
    content: "If implementing later: port/country lookup FKs, expose model_accuracy_log, officer/inspector UI"
    status: pending
isProject: false
---

# Customs Clearance Engine — analysis (no code changes)

This is an analysis-only report based on [project_progress_report.md](project_progress_report.md), [file_architecture_guide.md](file_architecture_guide.md), and the live codebase. Nothing in this plan is an implementation task unless you later ask to implement it.

## What the project is

A **full-stack simulation of an Indian customs / ICEGATE-style portal** (branded “Unified SWIFT / RMS Portal”) for a Semester 3 DBMS course. Operational loop:

1. An **importer/exporter** files a **shipment** and one or more **declarations** (commodity lines + HS tariff codes).
2. The app moves the shipment to **UNDER_ASSESSMENT** and kicks **risk scoring** (Isolation Forest + fallback rules) and **clearance-time prediction**.
3. High-risk shipments go to **INSPECTION_PENDING**; others to **DUTY_PENDING**.
4. Officers record **duty assessments** and **payments**; inspectors record **PASS/FAIL**.
5. Terminal **CLEARED** / **REJECTED** is supposed to be enforced in **PostgreSQL**, not only in Python.

Roles in [customs/models.py](customs/models.py): `IMPORTER_EXPORTER`, `CUSTOMS_OFFICER`, `INSPECTOR`, `DRI_ANALYST`, `ADMIN`.

```mermaid
flowchart LR
  importer[ImporterExporter] --> ship[Shipment]
  ship --> decl[Declaration]
  decl --> hs[HSCode]
  decl --> duty[DutyAssessment]
  ship --> insp[Inspection]
  ship --> pay[Payment]
  ship --> ml[MLPredictionLog]
  ship --> audit[AuditLog_via_triggers]
```



## How it has been made

**Layering (not true microservices).** Docker Compose runs Postgres, Redis, Django/Gunicorn, Celery worker, and Nginx-for-React. That is a **split stack**, not independently owned services.


| Layer    | What it actually does                                                                                                                                                                                                                      |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Schema   | Django ORM in [customs/models.py](customs/models.py); extra CHECK constraints, workflow trigger, audit trigger, reporting views in [sql/triggers_and_constraints.sql](sql/triggers_and_constraints.sql) applied **manually after migrate** |
| API      | DRF viewsets in [customs/views.py](customs/views.py) + stats in [customs/dashboards.py](customs/dashboards.py); JWT in [customs_project/urls.py](customs_project/urls.py)                                                                  |
| Workflow | Django signals in [customs/signals.py](customs/signals.py) + Celery in [customs/tasks.py](customs/tasks.py); DB trigger is the intended hard gate                                                                                          |
| ML       | Offline training in `ml_training/`; inference wrappers in `customs/ml/`; artifacts via joblib                                                                                                                                              |
| UI       | React 18 + Vite SPA: dashboard, shipments, detail, analytics, ML logs                                                                                                                                                                      |


**Typical write path:** React `NewShipmentPanel` → `POST /api/shipments/` then `POST /api/declarations/` → `post_save` sets `UNDER_ASSESSMENT` → Celery `score_shipment_risk_task` writes `risk_score` / `fraud_flag` and routes status → officer/inspector/payment APIs → (intended) `CLEARED`.

**Read path:** list/detail serializers with `select_related` / `prefetch_related`; analytics mix ORM aggregates (`/api/statistics/`*) and SQL views (`/api/analytics/*`).

## Technology analysis vs the progress report

The report is largely accurate on **versions and intent**. These claims need to be qualified for a viva:

- **“TF-IDF and Cosine Similarity” for HS codes:** [customs/ml/hs_suggester.py](customs/ml/hs_suggester.py) uses **TF-IDF + Multinomial Naive Bayes `predict_proba`**, not cosine similarity. Training lives in `ml_training/train_hs_classifier.py`.
- **Isolation Forest:** true for risk scoring, with a **rule-based fallback** if the `.joblib` artifact is missing.
- **Celery + Redis:** wired in settings and Compose; [customs/signals.py](customs/signals.py) **falls back to synchronous** inference if the broker is down (fine for demos, weaker as “async RMS”).
- **Append-only audit + REVOKE/GRANT:** SQL exists (`REVOKE UPDATE, DELETE ON customs_auditlog FROM customs_user`). Gaps: default DB user in settings is `**customs_admin`**, not `customs_user`; **no Django middleware** actually runs `SET LOCAL app.current_user` (commented in SQL only). Audit rows will often show the **Postgres session user**, not the JWT username.
- **Query optimization:** real on shipments/declarations; dashboard stats often hit **separate Count queries** without heavy `select_related`.
- **Docker “microservices”:** overstated; Compose is environment parity, not a service mesh.
- **i18n Hindi:** `LANGUAGES` / `LocaleMiddleware` in settings; the React UI is English-only.

Frontend stack matches the report: React 18.3, Vite 5.4, TanStack Query 5.56, Recharts 2.12, Axios, Lucide, Catppuccin CSS. [customs/dashboards.py](customs/dashboards.py) still comments about **Chart.js** and unused Django template views — leftover from an earlier UI.

## DBMS course alignment (this is the marking core)

**Already strong (use these in the report/viva):**

- Relational design around a **shipment aggregate**: 1:N declarations, inspections, payments; 1:1 duty per declaration; HS as reference data with PK `hs_code`.
- **FKs with PROTECT vs CASCADE** chosen deliberately (users/HS protected; child lines cascade).
- **CHECK constraints** on value/quantity/risk range in SQL (beyond ORM validators).
- **BEFORE UPDATE trigger** `enforce_shipment_workflow` — legal status graph + extra rules for `CLEARED` (completed payment, no FAIL inspection, fraud-flag needs PASS).
- **AFTER INSERT/UPDATE/DELETE audit triggers** + JSON `old_value`/`new_value`.
- **SQL views** for port clearance time, flagged shipments, duty by month, model accuracy.
- **Indexes** on status, port, fraud_flag, HS chapter, audit `(table_name, record_id)`.
- **Decimal money fields** (good DBMS hygiene).
- **Transactions** around ML write-back in Celery (`transaction.atomic`).

**Weak or missing for a DBMS “engine” (this is where marks are left on the table):**

1. **Workflow vs application bug:** [PaymentViewSet.mark_completed](customs/views.py) can set `DUTY_PENDING → CLEARED`. The trigger **only allows** `DUTY_PENDING → DUTY_PAID` then `DUTY_PAID → CLEARED`. Clearing via the UI payment button can **fail at the DB** or skip the documented state machine depending on whether SQL was applied.
2. **SQL script is not part of migrate.** If a demo DB never ran `psql -f sql/triggers_and_constraints.sql`, the project is **ORM-only** and the progress report’s “database-level integrity” claim is false for that instance.
3. **No stored procedures** for duty (`duty = value * rate/100`, IGST). Officers POST amounts; the DB does not compute or verify against `HSCode.duty_rate_percent`.
4. **No sequence/function for `shipment_ref`.** Generated in Python after first save (`SHP-{year}-{id}`) — racey and not a DB object you can show in an ER/SQL viva.
5. **Lookup tables not normalized:** `port_of_entry`, `origin_country`, `carrier_name` are free text (seed lists exist in Python only). Same for inspection/payment enums as `CharField` rather than reference tables (acceptable, but weaker than a 3NF port master).
6. **DutyAssessment has no FK to Payment**; payment is per shipment, so multi-line duty vs one payment is loosely coupled.
7. **No `CREATE ROLE` / RLS / GRANT on operational tables** — only a REVOKE on audit for a role that may not exist.
8. **Analytics views unused for some charts:** Analytics page also uses ORM `/api/statistics/`*; `model_accuracy_log` has **no API** even though it is the best DBMS+ML talking point.
9. **RBAC is application-only.** Postgres does not know importer vs officer. JWT + DRF permissions; importers are scoped in querysets, officers/inspectors/DRI less consistently on list endpoints.
10. **Frontend does not exercise officer/inspector workflows** (no assess/inspect forms). Detail page mainly **pay**. Demo of RMS + clearance is incomplete in the SPA; Django admin (Unfold) is the likely staff UI.

**Normalization snapshot:** Users + IEC; HS master; shipment header; declaration lines — roughly **3NF**. Denormalized ML columns on `Shipment` (`risk_score`, `fraud_flag`) are intentional (computed attributes), not a 3NF violation if treated as derived cache. Mixing Django `AbstractUser` with domain `role` is fine for the course.

## Potential changes (prioritized for a DBMS customs engine)

High impact, DBMS-first (best for the course):

- Apply SQL via a **Django migration `RunSQL`** so triggers/views always exist.
- Fix **status graph** in Python to match the trigger: `DUTY_PENDING → DUTY_PAID → CLEARED`; never skip `DUTY_PAID`.
- `**CREATE FUNCTION assess_duty(...)**` (or trigger on `DutyAssessment`) that computes duty/IGST from `declared_value` × HS rates; reject mismatches.
- `**CREATE SEQUENCE` / function** for `shipment_ref`; remove double-save in `Shipment.save`.
- Implement `**SET LOCAL app.current_user**` middleware so audit `changed_by` is the real officer.
- Create `**customs_app` role** with least privilege; keep superuser for migrate only. Align Compose `POSTGRES_USER` with the SQL `GRANT`s.
- **Port / country / carrier** reference tables + FKs (easy ER diagram win).
- Expose `**model_accuracy_log**` and other views in `/api/analytics/` and on AnalyticsPage.
- Document a **printed ER diagram + 3NF justification + trigger state diagram** (viva artifacts, not more React).

Medium (system completeness, still DBMS-relevant):

- Officer UI: create assessment, set status; inspector UI: PASS/FAIL (today mostly API/admin).
- Auto-create `Payment` when assessment exists; amount = sum of payable duty.
- Index `created_at`, `cleared_at` for the clearance-time view.
- Partition or BRIN on `customs_auditlog(changed_at)` if you talk scale.
- Remove `makemigrations` from [docker-compose.yml](docker-compose.yml) `web` command (unsafe; migrations should be committed).

Lower priority for this course (polish, can distract from DBMS):

- Fix HS copy (cosine vs Naive Bayes) in the progress report.
- Role-gated React routes; Hindi UI; real ICEGATE/payment gateway (stubs are enough).
- Deeper ML (not the marking center unless RMS is a stated objective).

## Honest verdict

The project is **already above a typical CRUD DBMS mini-project**: Postgres triggers, views, CHECK constraints, JWT RBAC, RMS, and a real SPA. The gap is **integrity living in two places that disagree**, SQL that is **optional at deploy time**, and **not enough database-owned business logic** (duty, reference numbers, roles). Tightening those would make it a cleaner “customs clearance **engine**” rather than a well-designed Django app with optional PL/pgSQL.

No files should be created or edited until you choose which improvements to implement.