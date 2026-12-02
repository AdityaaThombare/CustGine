"""Deprecated shim: the HS-code trainer now lives in customs/ml/training/hs.py.
Run `python ml_training/train.py --model hs` (or `manage.py ml_train --model hs`)."""
import subprocess
import sys
from pathlib import Path

sys.exit(subprocess.call([sys.executable, str(Path(__file__).with_name("train.py")), "--model", "hs", *sys.argv[1:]]))
