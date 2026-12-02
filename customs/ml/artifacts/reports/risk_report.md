# Shipment risk / anomaly (Isolation Forest) - evaluation report

- Model version: `risk-v2.20261202-cdd8eb`
- Trained: 2026-12-02T15:34:09+00:00
- Dataset: `synthetic_shipments.csv` (12000 rows, seed 42, sha256 `cdd8ebedff88...`)
- **SYNTHETIC DATA** - metrics describe how well the model recovers simulated patterns; they are NOT real-world customs accuracy.

Split sizes: train 7200, validation 2400, test 2400.

## Held-out test metrics

ROC-AUC 0.889 - PR-AUC 0.641 (prevalence 0.160)

At the recommended threshold 0.835: precision 0.683, recall 0.714, F1 0.698, flag rate 0.167; confusion {'tn': 1889, 'fp': 127, 'fn': 110, 'tp': 274}

Recall if only the top 10% highest-scoring shipments were inspected: 0.477

### Comparison with baselines (same split)

| model | roc_auc | pr_auc | recall@10% |
|---|---|---|---|
| Isolation Forest (deployed) | 0.889 | 0.641 | 0.477 |
| rule_based | 0.908 | 0.759 | 0.531 |
| supervised_logistic_regression | 0.743 | 0.632 | 0.487 |

### Calibration (score -> fraud rate, synthetic labels)

Brier: calibrated 0.0744 - uncalibrated score 0.2334 - prevalence-only 0.1344

### Feature-subset selection (validation ROC-AUC; test untouched)

| subset | validation_roc_auc |
|---|---|
| all_features | 0.818 |
| no_absolute_value_or_quantity (chosen) | 0.870 |
| ratio_origin_history | 0.866 |
| ratio_only | 0.861 |

### Leakage controls

- Reference unit prices are medians from the train split only.
- Origin-country signal is a fixed prior table (reference/country_risk.json), not an average of fraud labels.
- Scaler, forest and score-percentile table are fit on the train split only.
- Training and inference share customs.ml.features.risk_feature_row (parity test).

## Limitations

- Synthetic data: results show recovery of simulated patterns, not real fraud-detection accuracy.
- Inspection outcomes in production are biased toward flagged shipments (selection bias).
- Country priors are illustrative placeholders; with a real table the origin feature would behave differently.
- The anomaly score is a ranking aid. It is not a probability of fraud and is not evidence of wrongdoing.
