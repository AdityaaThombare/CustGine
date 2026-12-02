# Architecture

## Components

```mermaid
flowchart LR
  subgraph Browser
    P[Server-rendered portals<br/>importer · exporter · officer · inspector · analyst · admin]
    S[Legacy React SPA<br/>JWT client of /api/]
  end
  P -- session + CSRF --> D
  S -- JWT --> D
  subgraph Django["Django 5 (gunicorn)"]
    D[portal views + REST API<br/>deny-by-default role checks]
    SV[customs.services<br/>workflow · access · duty · documents · notifications · ML monitoring]
    ML[customs.ml<br/>HS suggester · risk model · ETA model]
    D --> SV --> ML
  end
  SV -->|ORM + set_config app.current_user| PG[(PostgreSQL 16<br/>tables · PL/pgSQL triggers · views · audit log)]
  D -->|task after commit| R[(Redis)] --> W[Celery worker<br/>ML screening, overdue notices]
  B[Celery beat] --> R
  W --> PG
  ML -.reads.-> A[(versioned .joblib artifacts<br/>+ JSON/MD reports)]
  D -.private files.-> F[(private media volume<br/>no public URL)]
```

* **One backend.** The portals, the REST API and Django Admin are three front doors to the same models and the
  same `customs.services` layer. Nothing re-implements business rules in a view.
* **PostgreSQL is the final authority** for workflow legality, money integrity and auditability. The service layer
  gives friendly errors first; the triggers refuse anything that slips past (direct SQL, a buggy client, a forgotten check).
* **ML is advisory.** Models write a score, reasons and an ETA onto the shipment and log every prediction with its
  model version. They never move a shipment, reject it or clear it.
* **Legacy SPA.** `frontend/` (React/Vite) is kept as a JWT client of `/api/`. It was not rebuilt; the API stayed
  backward compatible except where a security fix required narrowing (see "API changes" in the README).

## Why deterministic rules and probabilistic ML live side by side

| Concern | Mechanism | Reason |
|---|---|---|
| Duty and IGST amounts | Tariff table + DB trigger | Money must be exactly reproducible and challengeable; a model's "best guess" is not acceptable. |
| Which status may follow which | PL/pgSQL transition table | A legal process needs guarantees that hold under any client. |
| Must a high-risk shipment be inspected | Rule: flagged => passed inspection (or analyst-cleared flag) before duty/clearance | The flag is probabilistic, the consequence is deterministic and auditable. |
| Which shipments to look at first | ML anomaly rank, rule-based reasons | Triage is where statistics help and a wrong answer costs only review time. |
| HS-code suggestion, ETA | ML, shown with confidence / range and a disclaimer | Convenience for users; a person confirms. |

## Shipment workflow

```mermaid
stateDiagram-v2
  [*] --> FILED
  FILED --> UNDER_ASSESSMENT: first declaration line filed (ML screening queued)
  UNDER_ASSESSMENT --> MORE_INFO_REQUIRED: officer requests information
  MORE_INFO_REQUIRED --> UNDER_ASSESSMENT: trader responds
  UNDER_ASSESSMENT --> INSPECTION_PENDING: officer orders inspection (required if flagged)
  UNDER_ASSESSMENT --> DUTY_PENDING: assessed + documents present (not flagged / flag cleared)
  INSPECTION_PENDING --> DUTY_PENDING: all inspections passed
  DUTY_PENDING --> DUTY_PAID: sandbox payment equals assessed total
  DUTY_PAID --> CLEARED: officer grants release
  UNDER_ASSESSMENT --> REJECTED: officer rejects (reason required)
  MORE_INFO_REQUIRED --> REJECTED
  INSPECTION_PENDING --> REJECTED: failed inspection (automatic in the database)
  DUTY_PENDING --> REJECTED
  DUTY_PAID --> REJECTED
  CLEARED --> [*]
  REJECTED --> [*]
```

Every arrow is a function in `customs/services/workflow.py` (role check, pre-conditions, timeline event,
notifications) **and** a row in the trigger's transition table.

## Roles and permissions

| Capability | Importer | Exporter | Combined (legacy) | Officer | Inspector | Analyst | Admin |
|---|---|---|---|---|---|---|---|
| File shipments | imports | exports | both | - | - | - | - |
| See shipments | own org, imports | own org, exports | own org, both | all | only with their/unclaimed inspections | all | all |
| Risk score / reasons | never | never | never | yes | yes (inspection context) | yes | yes |
| Upload docs, answer info requests, pay (sandbox) | yes | yes | yes | - | evidence only | - | - |
| Assess duty, route, request info, reject, release, review docs | - | - | - | **yes** | - | - | - |
| Record inspection result | - | - | - | - | **yes** | - | - |
| Risk review decisions | - | - | - | - | - | **yes** | - |
| Assign officers | - | - | - | own cases | - | - | yes |
| Model-performance pages | - | - | - | - | - | yes | yes |
| Users, orgs, ports, tariff, settings, audit, health, reports | - | - | - | - | - | - | **yes** |

Admins deliberately cannot assess duty or record inspections (the database also refuses it). Public registration
creates only IMPORTER or EXPORTER accounts.

## Where to find things

```
customs/models.py            schema          customs/services/    workflow, access, duty, documents, ml_monitoring ...
customs/views.py             REST API        customs/ml/          inference + training/ (pure sklearn pipeline)
portal/                      role portals    sql/                 canonical rules (v2) + versions/v1_initial.sql
customs/tests/               153 tests       deploy/, docker-compose*.yml
```
