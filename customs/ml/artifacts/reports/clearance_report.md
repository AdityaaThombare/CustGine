# Clearance-time estimate (Random Forest) - evaluation report

- Model version: `clearance-v2.20261202-cdd8eb`
- Trained: 2026-12-02T15:34:09+00:00
- Dataset: `synthetic_shipments.csv` (12000 rows, seed 42, sha256 `cdd8ebedff88...`)
- **SYNTHETIC DATA** - metrics describe how well the model recovers simulated patterns; they are NOT real-world customs accuracy.

Split sizes: train 7200, validation 2400, test 2400.

## Held-out test metrics

MAE 1.20 days - RMSE 1.62 days - R2 0.494

Baselines (test): dummy_mean MAE 1.77; dummy_median MAE 1.75

### Interval calibration

- q80: +/-1.80 days -> empirical test coverage 81.0% (nominal 80%)
- q90: +/-2.58 days -> empirical test coverage 89.7% (nominal 90%)

### Error by port

| port_of_entry | n | mae |
|---|---|---|
| Bengaluru Air Cargo | 376 | 1.309 |
| Chennai Port | 397 | 1.213 |
| ICD Tughlakabad | 412 | 1.055 |
| JNPT Nhava Sheva | 421 | 1.242 |
| Kolkata Port | 427 | 1.109 |
| Mundra Port | 367 | 1.262 |

## Limitations

- Synthetic clearance times; real durations depend on queues, holidays, agency responses and strikes not modelled here.
- risk_score input is itself a model output; errors in it propagate into the estimate.
- The output is an ESTIMATE with an empirical band, not a guaranteed delivery date.
