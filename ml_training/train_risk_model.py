"""Deprecated shim: the risk-model trainer now lives in customs/ml/training/risk.py
(label-leakage fixed, shared feature code, validation-based selection).
Run `python ml_training/train.py --model risk` (or `manage.py ml_train --model risk`)."""
import subprocess
import sys
from pathlib import Path

sys.exit(subprocess.call([sys.executable, str(Path(__file__).with_name("train.py")), "--model", "risk", *sys.argv[1:]]))
