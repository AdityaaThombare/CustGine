# Dataset card: `synthetic_shipments.csv`

**Everything in this dataset is simulated.** It was produced by `customs/ml/training/synthetic.py`
(`GENERATOR_VERSION = synthetic-v3`) with a fixed seed (default 42). No real shipment, importer,
declaration or customs record was used. Provenance (row count, seed, SHA-256) is written to
`synthetic_shipments.meta.json` and copied into every model report and `manifest.json`.

| Column | Meaning | Used as model input? |
|---|---|---|
| `shipment_id` | row id | no |
| `direction` | IMPORT / EXPORT (about 20% exports) | clearance model |
| `hs_code`, `hs_chapter` | one of 110 representative tariff codes (must exist in `seed_hscodes`) | HS label; reference price lookup |
| `product_description` | free text: 6 phrases per HS code + random prefixes/suffixes + occasional typo | HS model |
| `origin_country`, `port_of_entry` | trade partner country; one of 6 ports | risk (country prior), clearance |
| `declared_value_inr`, `quantity`, `unit_price` | declaration figures | risk |
| `importer_id`, `importer_prior_flagged_count` | trader id; earlier flagged shipments (latent per-importer propensity) | history count only |
| `month`, `is_restricted` | seasonality; restricted commodity | clearance |
| `is_fraud` | **ground truth**: simulated fraud | **never** (evaluation only) |
| `true_hs_unit_price` | generator's hidden reference price | **never** |
| `clearance_days` | simulated days to clearance | clearance target |

## Simulated patterns (the "world" the models can learn)
* Fraud probability rises with a per-country propensity and a latent importer propensity.
* Fraud kinds: under-invoicing (65%), over-invoicing/misclassification (15%), "stealthy" fraud with a normal-looking price (20%).
* 8% of legitimate shipments carry a large legitimate discount (bait for false positives).
* Clearance time depends on port congestion, monsoon months, restricted goods, direction, and (hidden) fraud-driven inspection delay.

## Known limitations
* Real declarations are far more varied than these 660 simulated base phrases; HS accuracy here is optimistic (reports include accuracy on unseen text).
* Fraud base rate (~15%) is far higher than reality.
* Country priors in `customs/ml/reference/country_risk.json` are illustrative placeholders, not intelligence.
* Metrics computed here say how well each model recovers the simulated patterns. They are not evidence of real-world fraud detection accuracy or deployment readiness.

## Splits
60/20/20 train/validation/test, stratified on `is_fraud`, deterministic from the data and seed 42
(`dataset.assign_splits`). Reference unit prices, scalers, forests and score tables are fit on
**train only**; validation is used for model/threshold/calibration choices; test is scored once.
