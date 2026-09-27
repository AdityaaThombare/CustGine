# Entity-Relationship Diagram

```mermaid
erDiagram
    USER ||--o{ SHIPMENT : "files"
    USER ||--o{ DUTYASSESSMENT : "assesses (officer)"
    USER ||--o{ INSPECTION : "inspects"
    SHIPMENT ||--o{ DECLARATION : "contains"
    SHIPMENT ||--o{ INSPECTION : "undergoes"
    SHIPMENT ||--o{ PAYMENT : "settled by"
    SHIPMENT ||--o{ MLPREDICTIONLOG : "scored by"
    DECLARATION }o--|| HSCODE : "classified under"
    DECLARATION ||--o| DUTYASSESSMENT : "assessed as"

    USER {
        int id PK
        string username
        string role
        string iec_code
        string organization_name
        bool identity_verified
    }
    SHIPMENT {
        int id PK
        string shipment_ref
        int importer_exporter_id FK
        string direction
        string port_of_entry
        string origin_country
        string status
        float risk_score
        bool fraud_flag
        float predicted_clearance_days
        datetime created_at
        datetime cleared_at
    }
    DECLARATION {
        int id PK
        int shipment_id FK
        string hs_code FK
        string product_description
        decimal declared_value_inr
        decimal quantity
    }
    HSCODE {
        string hs_code PK
        string description
        string chapter
        decimal duty_rate_percent
        decimal igst_rate_percent
        bool is_restricted
    }
    DUTYASSESSMENT {
        int id PK
        int declaration_id FK
        decimal assessed_value_inr
        decimal duty_amount_inr
        int assessed_by_id FK
    }
    INSPECTION {
        int id PK
        int shipment_id FK
        int inspector_id FK
        string inspection_type
        string result
    }
    PAYMENT {
        int id PK
        int shipment_id FK
        decimal amount_inr
        string status
    }
    AUDITLOG {
        int id PK
        string table_name
        string record_id
        string action
        json old_value
        json new_value
    }
    MLPREDICTIONLOG {
        int id PK
        int shipment_id FK
        string model_name
        json input_features
        json predicted_value
        json actual_outcome
    }
```

## Normalization notes

- **1NF**: every column atomic — e.g. a shipment with multiple commodity
  lines is modeled as multiple `Declaration` rows rather than a
  comma-separated field.
- **2NF/3NF**: `HSCode` (tariff rate, chapter, restriction flag) is factored
  out of `Declaration` so duty-rate updates happen in one place, not
  duplicated across every declaration row that uses that code. Similarly,
  `User` role/org data is not duplicated onto `Shipment`.
- **BCNF**: `DutyAssessment` is 1:1 with `Declaration` (one assessment per
  commodity line) rather than folded into `Declaration` itself, because
  `assessed_by` / `assessed_at` depend on the assessment event, not on the
  declaration's own key.
- **Deliberate denormalization**: `Shipment.risk_score`, `fraud_flag`, and
  `predicted_clearance_days` are cached ML outputs stored directly on
  `Shipment` rather than always joined from `MLPredictionLog`. This is
  intentional — these fields are read on every workflow-routing decision and
  every list-view render, so caching the latest value avoids a hot-path join
  against a rapidly growing prediction-log table. `MLPredictionLog` remains
  the source of truth for prediction *history* and accuracy tracking.

## Where AI/ML plugs into the schema

- `Shipment.risk_score` / `fraud_flag` / `predicted_clearance_days` — written
  by `customs/tasks.py::score_shipment_risk_task`, an async Celery job
  triggered by a `post_save` signal on `Declaration` (see
  `customs/signals.py`). Never written directly by a client.
- `MLPredictionLog` — append-style log of every inference call (inputs,
  outputs, model version), later backfilled with `actual_outcome` once an
  inspection result is known, enabling the `model_accuracy_log` SQL view
  (see `sql/triggers_and_constraints.sql`) to report precision/recall.
- HS-code suggestion (`customs/ml/hs_suggester.py`) is stateless and does
  **not** write to the schema — it's a request/response utility endpoint
  (`POST /api/ml-tools/suggest_hs_code/`) used while filling a declaration
  form, before any row exists to attach a prediction log to.
