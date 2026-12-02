"""Thin standalone wrapper (no Django needed): generate the SYNTHETIC dataset.

    python ml_training/generate_synthetic_data.py [--rows 12000] [--seed 42]

Equivalent to `python manage.py ml_generate_data`. The generator lives in
customs/ml/training/synthetic.py; see ml_training/DATASET_CARD.md.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from customs.ml.training import dataset as ds  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=12000)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    df, prov = ds.generate_dataset(ds.DEFAULT_DATA_PATH, a.rows, a.seed)
    print(f"Wrote {len(df)} synthetic rows (fraud rate {prov['fraud_rate']:.1%}) to {ds.DEFAULT_DATA_PATH}")
