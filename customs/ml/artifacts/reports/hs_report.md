# HS-code recommendation (TF-IDF + linear classifier) - evaluation report

- Model version: `hs-v2.20261202-cdd8eb`
- Trained: 2026-12-02T15:34:09+00:00
- Dataset: `synthetic_shipments.csv` (12000 rows, seed 42, sha256 `cdd8ebedff88...`)
- **SYNTHETIC DATA** - metrics describe how well the model recovers simulated patterns; they are NOT real-world customs accuracy.

Split sizes: train 7200, validation 2400, test 2400.

## Held-out test metrics (chosen model: tfidf_nb_baseline)

top-1 0.998 - top-3 1.000 - top-5 1.000 - macro precision 0.998 - macro recall 0.998 - macro F1 0.998

Exact-duplicate rate between test and train descriptions: 28.5% (inflates accuracy; see `top1_on_novel_text`).

### Candidates

| model | val top1 | test top1 | test top3 | novel-text top1 |
|---|---|---|---|---|
| tfidf_nb_baseline | 0.999 | 0.998 | 1.000 | 0.998 |
| tfidf_char_logreg | 0.999 | 1.000 | 1.000 | 0.999 |

Selection rule: challenger deployed only if validation top-1 beats baseline by >= 0.5 points

## Limitations

- Trained on simulated product phrases (6 per HS code plus random modifiers/typos); real declarations are far more varied.
- Only 110 HS codes are modelled; the real tariff has thousands.
- A suggestion is decision support only - it is not an official classification ruling.
