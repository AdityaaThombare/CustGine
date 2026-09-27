"""
Inference wrapper for HS-code auto-classification from free-text product
descriptions (see ml_training/train_hs_classifier.py) — TF-IDF vectorizer +
Multinomial Naive Bayes, returning top-k HS code suggestions with confidence.
Deliberately a classical, explainable model rather than a black box —
easier to defend in a compliance context than an opaque deep model.
"""
import logging
import os
from pathlib import Path

import joblib

logger = logging.getLogger("customs.ml")

ARTIFACT_FILENAME = "hs_code_classifier.joblib"
_bundle_cache = None


def _artifact_path():
    env_dir = os.environ.get("ML_ARTIFACTS_DIR")
    if env_dir and Path(env_dir).exists():
        return Path(env_dir) / ARTIFACT_FILENAME
    return Path(__file__).resolve().parent / "artifacts" / ARTIFACT_FILENAME


def _load_bundle():
    global _bundle_cache
    if _bundle_cache is not None:
        return _bundle_cache
    path = _artifact_path()
    if path.exists():
        _bundle_cache = joblib.load(path)
        logger.info("Loaded HS-code classifier from %s", path)
    else:
        _bundle_cache = None
        logger.warning("HS-code classifier artifact not found at %s — suggestion endpoint will return empty results.", path)
    return _bundle_cache


def suggest_hs_codes(product_description: str, top_k: int = 3) -> list:
    bundle = _load_bundle()
    if bundle is None or not product_description.strip():
        return []

    vectorizer = bundle["vectorizer"]
    model = bundle["model"]
    hs_descriptions = bundle["hs_descriptions"]  # {hs_code: description}

    x = vectorizer.transform([product_description])
    proba = model.predict_proba(x)[0]
    classes = model.classes_

    top_idx = proba.argsort()[::-1][:top_k]
    results = []
    for i in top_idx:
        code = classes[i]
        results.append({
            "hs_code": code,
            "description": hs_descriptions.get(code, ""),
            "confidence": round(float(proba[i]), 4),
        })
    return results
