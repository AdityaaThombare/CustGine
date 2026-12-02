"""Deprecated shim: the clearance-time trainer now lives in customs/ml/training/clearance.py.
Run `python ml_training/train.py --model clearance` (or `manage.py ml_train --model clearance`)."""
import subprocess
import sys
from pathlib import Path

sys.exit(subprocess.call([sys.executable, str(Path(__file__).with_name("train.py")), "--model", "clearance", *sys.argv[1:]]))
