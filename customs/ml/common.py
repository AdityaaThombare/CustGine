"""Shared ML plumbing: artifact locations, versioned bundle save/load,
compatibility checks and dataset provenance. No Django imports, so the
training pipeline can run standalone."""
import datetime as _dt
import hashlib
import json
import logging
import os
from pathlib import Path

import joblib
import sklearn

logger = logging.getLogger("customs.ml")

SCHEMA_VERSION = 2
PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_ARTIFACT_DIR = PACKAGE_DIR / "artifacts"

BUNDLE_FILES = {
    "hs": "hs_code_classifier.joblib",
    "risk": "risk_isolation_forest.joblib",
    "clearance": "clearance_time_rf.joblib",
}
MODEL_LABELS = {
    "hs": "HS-code recommendation (TF-IDF + linear classifier)",
    "risk": "Shipment risk / anomaly (Isolation Forest)",
    "clearance": "Clearance-time estimate (Random Forest)",
}


def artifact_dir() -> Path:
    env = os.environ.get("ML_ARTIFACTS_DIR")
    if env and Path(env).exists():
        return Path(env)
    return DEFAULT_ARTIFACT_DIR


def reports_dir() -> Path:
    d = artifact_dir() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dataset_provenance(csv_path, *, seed, generator_version, n_rows, columns) -> dict:
    return {
        "name": Path(csv_path).name,
        "sha256": sha256_file(csv_path),
        "rows": int(n_rows),
        "seed": int(seed),
        "generator": generator_version,
        "columns": list(columns),
        "synthetic": True,
        "note": "Entirely simulated data. Metrics describe recovery of simulated patterns, "
                "NOT real-world customs fraud detection.",
    }


def make_version(kind: str, trained_at: _dt.datetime, data_sha: str) -> str:
    return f"{kind}-v{SCHEMA_VERSION}.{trained_at:%Y%m%d}-{data_sha[:6]}"


def save_bundle(kind: str, bundle: dict, *, version: str, trained_at: _dt.datetime, dataset: dict,
                out_dir=None) -> Path:
    out_dir = Path(out_dir) if out_dir else artifact_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle["meta"] = {
        "kind": kind, "version": version, "schema_version": SCHEMA_VERSION,
        "trained_at": trained_at.isoformat(), "sklearn_version": sklearn.__version__,
        "dataset": dataset,
    }
    path = out_dir / BUNDLE_FILES[kind]
    joblib.dump(bundle, path)
    return path


def write_manifest(entries: dict, out_dir=None):
    """Merge per-model entries into artifacts/manifest.json."""
    out_dir = Path(out_dir) if out_dir else artifact_dir()
    mpath = out_dir / "manifest.json"
    manifest = json.loads(mpath.read_text()) if mpath.exists() else {"models": {}}
    manifest["models"].update(entries)
    manifest["updated_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    mpath.write_text(json.dumps(manifest, indent=2, default=str))
    return manifest


def read_manifest():
    p = artifact_dir() / "manifest.json"
    return json.loads(p.read_text()) if p.exists() else {"models": {}}


def read_report(kind: str):
    p = reports_dir() / f"{kind}_report.json"
    return json.loads(p.read_text()) if p.exists() else None


_cache = {}


def _same_minor(a: str, b: str) -> bool:
    return a.split(".")[:2] == b.split(".")[:2]


def load_bundle(kind: str):
    """Returns (bundle | None, status). `status` explains an unavailable
    artifact so callers can report their fallback honestly."""
    path = artifact_dir() / BUNDLE_FILES[kind]
    if not path.exists():
        return None, {"available": False, "reason": f"artifact not found at {path}"}
    key = (str(path), path.stat().st_mtime_ns)
    hit = _cache.get(kind)
    if hit and hit[0] == key:
        return hit[1], hit[2]
    try:
        bundle = joblib.load(path)
    except Exception as exc:  # corrupt / incompatible pickle
        logger.error("Could not load %s artifact: %s", kind, exc)
        result = (None, {"available": False, "reason": f"failed to load artifact: {type(exc).__name__}"})
    else:
        meta = bundle.get("meta") or {}
        if meta.get("schema_version") != SCHEMA_VERSION:
            result = (None, {"available": False,
                             "reason": f"artifact schema {meta.get('schema_version')} != expected {SCHEMA_VERSION}; retrain"})
        elif not _same_minor(meta.get("sklearn_version", "0.0"), sklearn.__version__):
            result = (None, {"available": False,
                             "reason": f"trained with scikit-learn {meta.get('sklearn_version')}, "
                                       f"installed {sklearn.__version__}; retrain"})
        else:
            result = (bundle, {"available": True, "reason": "", "version": meta.get("version")})
    if not result[1]["available"]:
        logger.warning("%s model unavailable (%s) - fallback in use.", kind, result[1]["reason"])
    _cache[kind] = (key, result[0], result[1])
    return result


def clear_cache():
    _cache.clear()
