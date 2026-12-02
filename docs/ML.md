# Machine-learning components

Three small, classical, inspectable models support (never replace) human decisions. **All training data is
synthetic** (see `ml_training/DATASET_CARD.md`), so every number below says how well a model recovers *simulated*
patterns. None of it is evidence of real-world fraud-detection accuracy or readiness for real customs data.

| Model | Purpose | Algorithm | Output shown to |
|---|---|---|---|
| HS-code recommendation | Suggest tariff codes from a product description | TF-IDF + Multinomial Naive Bayes (baseline, deployed); challenger TF-IDF word+char + Logistic Regression | Importer/exporter while filing; officer comparison |
| Shipment risk / anomaly | Rank filings by how unusual they look | Isolation Forest (unsupervised) | Officers, inspectors, analysts, admins only |
| Clearance-time estimate | Estimate days to clearance with a range | Random Forest regressor + split-conformal band | Everyone (as an estimate, with the range) |

## Guard rails (enforced in code and tests)

* A suggestion is always joined to a real `HSCode` row; the model cannot invent a tariff code. If the model is
  unavailable the UI falls back to keyword matching against tariff descriptions and says so (confidence `None`).
* `risk_score` is a 0-1 **anomaly rank** (percentile of the training score distribution). It is not a probability.
  A separate `calibrated_probability` (isotonic fit on *synthetic* validation labels) is stored in the prediction log only.
* `fraud_flag` means "prioritise for review". A flagged shipment cannot be cleared without a passed inspection or an
  analyst review that clears the flag (database trigger), but no code path rejects or clears a shipment because of a score.
* Importers/exporters never see scores, flags or reasons.
* If an artifact is missing, corrupt, wrong schema or built with a different scikit-learn minor version, the app
  logs it, marks outputs `is_fallback`, and keeps working on documented fallbacks (rule-based score, heuristic ETA, keyword HS search).

## Features (shared by training and inference)

`customs/ml/features.py::risk_feature_row` is the single implementation used by both the training pipeline and live
scoring (a test proves a live shipment and the equivalent training row give identical features).

| Feature | Definition | In the deployed forest? |
|---|---|---|
| `log_value_ratio` | ln(declared value / (reference unit price x quantity)); reference = median unit price per HS code from the **train split** | yes |
| `origin_country_risk` | prior from `ml/reference/country_risk.json` (tiers; **not learned from labels**) | yes |
| `importer_prior_flagged_count` | earlier shipments of the same organization that were flagged or failed inspection, before this one (capped at 10) | yes |
| `is_restricted`, `log_declared_value`, `log_quantity` | context | computed for explanations/drift; excluded from the forest (validation showed they add noise) |

Unseen HS code -> chapter median -> neutral (`ref_missing` reported). Unknown country -> neutral prior (`origin_known = 0`).
Non-finite values or an empty declaration raise instead of scoring.

### Leakage fixes versus the original code

| Original problem | Fix |
|---|---|
| Country risk = mean of `is_fraud` over the **whole** dataset (label leaked into a feature) | Fixed label-independent prior table |
| `value_deviation_ratio` was unit-price based in training but total-value based at inference | One shared function; unit-price vs reference everywhere |
| HS reference averages from the whole dataset | Median from train split only, shipped inside the artifact |
| Clearance model trained on a label-derived pseudo risk score | Trained on the real risk model's out-of-sample score |
| Min-max score normalisation fragile to outliers | Percentile rank against the train score distribution |
| Metrics computed on training data | Fixed 60/20/20 split; thresholds/calibration on validation; test scored once |

## Evaluation snapshot (synthetic data, held-out test split, seed 42)

> **Offline synthetic evaluation vs. live monitoring:** The figures below are fixed offline evaluations on the
> **synthetic** held-out test split (`customs/ml/artifacts/reports/`). Live monitoring metrics on the analyst/admin
> Model Performance page (`customs/services/ml_monitoring.py::outcome_metrics()`) are computed separately from
> `MLPredictionLog` rows that later receive observed outcomes (inspections, clearance timestamps, user HS selections,
> and officer reclassifications). Live risk precision/recall reflect a **selected, biased sample** (flagged shipments
> are inspected far more often than unflagged ones), and an inspection `FAIL` is **not** proof of fraud.

Reproduce: `python manage.py ml_generate_data --rows 12000 --seed 42 && python manage.py ml_train && python manage.py ml_evaluate`. Full reports (JSON + Markdown, with
confusion matrices, per-slice error analysis and limitations) are in `customs/ml/artifacts/reports/`.

**HS recommendation** (2,400 test rows, all 110 seeded HS codes): top-1 0.998, top-3 1.000, macro-F1 0.998. The
test split has 28.5% exact description overlap with training; top-1 on unseen text is 0.998. The challenger did not
beat the baseline by the required 0.5 percentage points on validation, so the simpler baseline remains deployed.
These are synthetic descriptions and should not be read as real-world classification accuracy.

**Risk** (simulated prevalence 16%): Isolation Forest ROC-AUC 0.889, PR-AUC 0.641; at the validation-chosen threshold
0.835, precision is 0.683, recall 0.714, and the flag rate is 0.167. Inspecting only the top 10% by score catches
47.7% of simulated fraud. The transparent rule baseline scores higher on this split (ROC-AUC 0.908, PR-AUC 0.759),
so there is no claim that the forest is superior; it remains the unsupervised ML component with the rule score as the
documented fallback.

**Clearance time**: MAE 1.20 days, RMSE 1.62, R^2 0.494 versus MAE 1.77 for always predicting the mean. The +/-1.80 day
band covers 81.0% of test cases (nominal 80%); +/-2.58 days covers 89.7% (nominal 90%). Unseen ports/countries are
handled by the encoder and widen the displayed range by 50%.

## Operator Runbook: Manual Model Updates and Rollback

Retraining and model promotion are **strictly manual, operator-controlled steps**. There is no scheduled retraining,
no automatic promotion, and no live-data training. Currently, all training data in this repository is **synthetic**.

> **Important overwrite behavior:** `ml_train` saves bundles to fixed filenames inside the target artifact directory
> (`hs_code_classifier.joblib`, `risk_isolation_forest.joblib`, `clearance_time_rf.joblib`), updates `manifest.json`,
> and overwrites `reports/<kind>_report.json|md`. Always **back up the existing artifact directory** or train into a
> **staging directory (`--out`)** before replacing production artifacts.

### 1. Back up the current artifacts (for rollback)
```bash
# Linux / macOS / Git Bash:
cp -a customs/ml/artifacts "customs/ml/artifacts.backup.$(date +%Y%m%d-%H%M%S)"

# Windows PowerShell:
$backupDir = "customs\ml\artifacts.backup.$(Get-Date -Format yyyyMMdd-HHmmss)"
Copy-Item -Recurse customs\ml\artifacts $backupDir
```

### 2. Generate or select training data
* Current training data is **synthetic** (`ml_training/data/synthetic_shipments.csv`), with coverage for all 110 seeded HS codes.
* To regenerate synthetic data with provenance metadata:
  ```bash
  python manage.py ml_generate_data --rows 12000 --seed 42
  # or standalone: python ml_training/generate_synthetic_data.py --rows 12000 --seed 42
  ```
* Or supply an explicit CSV dataset path via `--data path/to/dataset.csv` in the next step.

### 3. Train into a staging directory and review reports
```bash
# Linux / macOS / Git Bash:
python manage.py ml_train --out "$PWD/ml-artifacts-staging"  # optionally: --model hs|risk|clearance

# Windows PowerShell:
$stageDir = Join-Path $PWD "ml-artifacts-staging"
python manage.py ml_train --out $stageDir
```
* Review the generated JSON and Markdown reports in `<staging-directory>/reports/` (`hs_report.md`, `risk_report.md`,
  `clearance_report.md`) and compare against the previous `customs/ml/artifacts/reports/`.
* Confirm the model meets expectations and note that synthetic metrics do not establish real-world customs accuracy.

### 4. Validate staged artifacts with `ml_check_artifacts`
```bash
# Linux / macOS / Git Bash:
ML_ARTIFACTS_DIR="$PWD/ml-artifacts-staging" python manage.py ml_check_artifacts
ML_ARTIFACTS_DIR="$PWD/ml-artifacts-staging" python manage.py ml_evaluate

# Windows PowerShell (use the same $stageDir from step 3):
$env:ML_ARTIFACTS_DIR = $stageDir
python manage.py ml_check_artifacts
python manage.py ml_evaluate
Remove-Item Env:ML_ARTIFACTS_DIR
```
* `ml_check_artifacts` exits non-zero if any `.joblib` bundle fails schema, scikit-learn minor version, or smoke-prediction checks.
* Ensure the staging directory exists before setting `ML_ARTIFACTS_DIR`; if it does not exist, the application falls back to its default artifact directory.

### 5. Deploy the reviewed artifacts and manifest
* Promote the validated `.joblib` files, `manifest.json`, and `reports/` directory together. Keep each model bundle and its manifest entry from the same training run.
  After making the backup from step 1, copy the staged files into the active artifact directory:
  ```bash
  # Linux / macOS / Git Bash:
  cp "$PWD/ml-artifacts-staging"/*.joblib customs/ml/artifacts/
  cp "$PWD/ml-artifacts-staging/manifest.json" customs/ml/artifacts/manifest.json
  mkdir -p customs/ml/artifacts/reports
  cp -a "$PWD/ml-artifacts-staging/reports/." customs/ml/artifacts/reports/
  ```
  ```powershell
  # Windows PowerShell:
  Copy-Item "$stageDir\*.joblib" customs\ml\artifacts\ -Force
  Copy-Item "$stageDir\manifest.json" customs\ml\artifacts\manifest.json -Force
  New-Item -ItemType Directory -Force customs\ml\artifacts\reports | Out-Null
  Copy-Item "$stageDir\reports\*" customs\ml\artifacts\reports\ -Recurse -Force
  ```
* This repository's Docker Compose setup bakes `customs/ml/artifacts/` into the application image; it does not mount a shared artifact volume. After copying the reviewed artifacts into that directory, rebuild and redeploy the application services so both `web` and `celery_worker` use the same set:
  ```bash
  docker compose build web celery_worker celery_beat
  docker compose up -d web celery_worker celery_beat
  ```
  For production, include `-f docker-compose.prod.yml` on both commands. Alternatively, if deploying outside this Compose setup, set `ML_ARTIFACTS_DIR` to an existing, readable directory shared by the web and worker processes.
* Run `python manage.py ml_check_artifacts` against the active artifact directory after deployment. The loader caches bundles by `(path, mtime)`; restart services if artifacts are replaced in place and a process continues using an older cached bundle.

### 6. Rollback procedure
If a newly deployed model misbehaves or fails validation:
1. Restore the backed-up `.joblib` bundles, `manifest.json`, and `reports/` into `customs/ml/artifacts/` (or point `ML_ARTIFACTS_DIR` to the previous artifact directory).
2. If using Docker Compose, rebuild and redeploy `web`, `celery_worker`, and `celery_beat` as in step 5 so all services run the restored files.
3. Verify the restored artifacts immediately:
   ```bash
   python manage.py ml_check_artifacts
   ```
4. Check `/healthz` (`ml_artifacts`) and the analyst/admin Model Performance page to confirm the prior `model_version` is active.

## Known limitations

* Synthetic data only; 110 representative HS codes (not the full tariff); a ~15% simulated fraud rate; placeholder country priors.
* Inspection outcomes in production are a biased label source (flagged shipments are inspected more) and an inspection FAIL is not proof of fraud.
* Reference prices assume comparable units per HS code; real tariffs mix kg, pieces and litres.
* The clearance model consumes the risk score, so errors there propagate.
