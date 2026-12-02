"""Dataset generation/loading and the deterministic train/validation/test split."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from customs.ml.common import dataset_provenance

from . import synthetic

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_PATH = PROJECT_ROOT / "ml_training" / "data" / "synthetic_shipments.csv"
SPLIT_SEED = 42
SPLIT_FRACTIONS = (0.6, 0.2, 0.2)   # train / validation / test

REQUIRED_COLUMNS = [
    "shipment_id", "direction", "hs_code", "product_description", "origin_country",
    "port_of_entry", "declared_value_inr", "quantity", "unit_price", "importer_id",
    "importer_prior_flagged_count", "month", "is_restricted", "is_fraud", "clearance_days",
]


def generate_dataset(path=DEFAULT_DATA_PATH, n_shipments=12000, seed=42):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df = synthetic.generate(n_shipments=n_shipments, seed=seed)
    df.to_csv(path, index=False)
    prov = dataset_provenance(path, seed=seed, generator_version=synthetic.GENERATOR_VERSION,
                              n_rows=len(df), columns=df.columns)
    prov["fraud_rate"] = float(df["is_fraud"].mean())
    path.with_suffix(".meta.json").write_text(json.dumps(prov, indent=2))
    return df, prov


def load_dataset(path=DEFAULT_DATA_PATH):
    df = pd.read_csv(path, dtype={"hs_code": str})
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Dataset {path} is missing columns {missing}; regenerate it with `manage.py ml_generate_data`.")
    df["is_restricted"] = df["is_restricted"].astype(bool)
    df["is_fraud"] = df["is_fraud"].astype(bool)
    return df


def read_provenance(path=DEFAULT_DATA_PATH):
    meta = Path(path).with_suffix(".meta.json")
    if meta.exists():
        prov = json.loads(meta.read_text())
        from customs.ml.common import sha256_file
        prov["sha256_verified"] = prov.get("sha256") == sha256_file(path)
        return prov
    df = load_dataset(path)
    return dataset_provenance(path, seed=-1, generator_version="unknown", n_rows=len(df), columns=df.columns)


def assign_splits(df, seed=SPLIT_SEED):
    """Deterministic 60/20/20 split, stratified on the fraud label so every
    split has a similar positive rate. Depends only on (data, seed)."""
    rng = np.random.RandomState(seed)
    split = pd.Series("train", index=df.index, dtype=object)
    for _, idx in df.groupby("is_fraud").groups.items():
        idx = np.array(sorted(idx))
        rng.shuffle(idx)
        n = len(idx)
        n_train = int(round(n * SPLIT_FRACTIONS[0]))
        n_val = int(round(n * SPLIT_FRACTIONS[1]))
        split.loc[idx[n_train:n_train + n_val]] = "val"
        split.loc[idx[n_train + n_val:]] = "test"
    return split
