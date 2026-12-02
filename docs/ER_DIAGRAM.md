# Entity-Relationship Diagram

Schema after the multi-role portal work (migrations `0004`-`0007`). Everything below is a Django model in
`customs/models.py`; PL/pgSQL triggers and constraints on these tables are in `sql/triggers_and_constraints.sql`.

```mermaid
erDiagram
    ORGANIZATION ||--o{ USER : "employs (traders)"
    USER ||--o{ SHIPMENT : "owns (importer/exporter)"
    USER ||--o{ SHIPMENT : "assigned officer"
    USER ||--o{ DUTYASSESSMENT : "assesses (officer only)"
    USER ||--o{ INSPECTION : "inspects (inspector only)"
    USER ||--o{ RISKREVIEW : "reviews (analyst only)"
    USER ||--o{ NOTIFICATION : "receives"
    SHIPMENT ||--|{ DECLARATION : "contains"
    SHIPMENT ||--o{ INSPECTION : "undergoes"
    SHIPMENT ||--o{ PAYMENT : "settled by (sandbox)"
    SHIPMENT ||--o{ DOCUMENT : "supported by"
    SHIPMENT ||--o{ SHIPMENTEVENT : "timeline"
    SHIPMENT ||--o{ SHIPMENTCOMMENT : "discussion"
    SHIPMENT ||--o{ RISKREVIEW : "alerts reviewed"
    SHIPMENT ||--o{ MLPREDICTIONLOG : "scored by"
    SHIPMENT ||--o{ NOTIFICATION : "about"
    DECLARATION }o--|| HSCODE : "classified under"
    DECLARATION ||--o| DUTYASSESSMENT : "assessed as"
    INSPECTION ||--o{ DOCUMENT : "evidence"

    ORGANIZATION { int id PK  string name  string iec_code UK  string gstin  bool is_active }
    USER {
        int id PK
        string username
        string role "IMPORTER, EXPORTER, IMPORTER_EXPORTER (legacy), CUSTOMS_OFFICER, INSPECTOR, DRI_ANALYST, ADMIN"
        int organization_id FK
        string iec_code "legacy mirror of organization IEC"
        bool is_active "suspension"
    }
    SHIPMENT {
        int id PK
        string shipment_ref UK
        int importer_exporter_id FK
        string direction "IMPORT / EXPORT"
        string port_of_entry
        string origin_country "trade partner (destination for exports)"
        string status "8-state workflow"
        float risk_score "advisory ML anomaly rank"
        bool fraud_flag "high-risk flag (prompt for review)"
        json risk_reasons
        float predicted_clearance_days
        float predicted_clearance_low
        float predicted_clearance_high
        int assigned_officer_id FK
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
        string suggested_hs_code "model suggestion (monitoring only)"
        float suggestion_confidence
    }
    HSCODE { string hs_code PK  string description  decimal duty_rate_percent  decimal igst_rate_percent  bool is_restricted }
    DUTYASSESSMENT {
        int id PK
        int declaration_id FK
        decimal assessed_value_inr
        decimal duty_amount_inr "computed by DB trigger"
        decimal igst_amount_inr "computed by DB trigger"
        int assessed_by_id FK
        string remarks
    }
    INSPECTION {
        int id PK
        int shipment_id FK
        int inspector_id FK "null while unassigned"
        string inspection_type "DOCUMENT / PHYSICAL / XRAY"
        string result "PENDING / PASS / FAIL (final once set)"
        text notes
        json checklist
        datetime scheduled_for
    }
    PAYMENT {
        int id PK
        int shipment_id FK
        decimal amount_inr
        string status
        bool is_sandbox "always true: no gateway integrated"
        string receipt_number
        string gateway_reference
    }
    DOCUMENT {
        int id PK
        int shipment_id FK
        int inspection_id FK "staff-only evidence"
        string doc_type
        string file "private storage, no URL"
        string sha256
        int version
        bool is_current
        string review_status "PENDING / ACCEPTED / REJECTED"
        bool is_internal
    }
    SHIPMENTEVENT { int id PK  int shipment_id FK  string kind  string from_status  string to_status  string message  bool is_internal }
    SHIPMENTCOMMENT { int id PK  int shipment_id FK  int author_id FK  string kind "NOTE / INFO_REQUEST / INFO_RESPONSE"  text body  bool is_internal }
    NOTIFICATION { int id PK  int user_id FK  int shipment_id FK  string title  string level  bool is_read }
    RISKREVIEW { int id PK  int shipment_id FK  int analyst_id FK  string decision  text notes  float risk_score_at_review  string model_version }
    MLPREDICTIONLOG {
        int id PK
        string model_name "RISK_SCORER / CLEARANCE_ETA / HS_SUGGESTER"
        int shipment_id FK
        json input_features
        json predicted_value
        json actual_outcome "back-filled when known"
        string model_version
        bool is_fallback
        float latency_ms
    }
    PORT { int id PK  string name UK  string port_type  bool is_active }
    SYSTEMSETTING { int id PK  string key UK  json value  int updated_by_id FK }
    TASKRUN { int id PK  string name  string status  text error  float duration_ms }
    AUDITLOG {
        int id PK
        string table_name
        string record_id
        string action
        json old_value
        json new_value
        string changed_by
        datetime changed_at "append-only, trigger-written"
    }
```

`AUDITLOG` is written only by database triggers (shipment, declaration, duty assessment, inspection, payment,
document, risk review, system setting, HS code, port, organization, and security-relevant user changes with the
password hash stripped) and is protected by an append-only trigger.

## Database-enforced rules (PostgreSQL)

| Rule | Where |
|---|---|
| Legal status transitions only (13 pairs); terminal states are final | `enforce_shipment_workflow` |
| `DUTY_PENDING` needs every declaration assessed, no failed/open inspection; flagged shipments need a passed inspection | same |
| `DUTY_PAID` needs completed payments equal to the assessed total | same |
| `CLEARED` needs a completed payment, no failed inspection, passed inspection if flagged | same |
| Duty and IGST are computed from the tariff; supplied amounts that differ are rejected; only officers may assess; locked after payment | `compute_duty_assessment`, `guard_assessment_delete` |
| Declarations frozen once assessed / after assessment stage | `guard_declaration` |
| Inspection results are final; a FAIL requires notes and rejects the shipment; only inspectors | `guard_inspection`, `reject_shipment_on_failed_inspection`, check constraint |
| A payment completes only in `DUTY_PENDING` for the exact assessed amount; completed payments are immutable | `guard_payment` |
| Owner must be a trader whose role fits the direction; only officers can be assigned; only analysts review | `validate_shipment_parties`, `validate_risk_review` |
| Positive quantities/amounts, risk score in [0,1], non-blank notes, unique product line | check/unique constraints |
| Append-only audit trail | `write_audit_log`, `prevent_audit_log_modification` |
