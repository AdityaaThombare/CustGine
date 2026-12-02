"""Thin standalone wrapper (no Django needed): train + evaluate models.

    python ml_training/train.py [--model all|hs|risk|clearance] [--out DIR]

Equivalent to `python manage.py ml_train`. Writes versioned artifacts plus JSON
and Markdown evaluation reports (default: customs/ml/artifacts/). All metrics
are on SYNTHETIC data. Nothing is deployed automatically: review the reports,
run `manage.py ml_check_artifacts`, then ship the artifact directory.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from customs.ml.training import dataset as ds, pipeline  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["all", *pipeline.MODELS], default="all")
    ap.add_argument("--data", default=str(ds.DEFAULT_DATA_PATH))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    pipeline.run(pipeline.MODELS if a.model == "all" else (a.model,), data_path=a.data, out_dir=a.out)
