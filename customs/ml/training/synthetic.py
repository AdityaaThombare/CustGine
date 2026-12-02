"""Synthetic shipment-dataset generator (no Django, no database).

Everything here is SIMULATED. The statistical patterns (under-invoicing,
port congestion, ...) are assumptions written by the project authors, not
observations of real customs data, so any metric computed on this dataset
describes how well a model recovers those assumptions - not real-world fraud
detection accuracy.

Design choices that keep the evaluation honest:
  * `is_fraud` and `true_hs_unit_price` are ground-truth/generator internals.
    They are never used as model INPUT features.
  * Some fraud is "stealthy" (normal-looking price) and some legitimate
    shipments carry large discounts, so detection is imperfect by construction.
  * Importer history is a latent trait of each importer; the model only ever
    sees the observable `importer_prior_flagged_count`.
"""
import numpy as np
import pandas as pd

from .catalog import GENERATOR_COUNTRY_PROPENSITY, HS_CATALOG, PORTS

GENERATOR_VERSION = "synthetic-v3"

PREFIXES = ["", "", "", "new ", "imported ", "bulk ", "assorted ", "branded "]
SUFFIXES = ["", "", "", " carton", " for retail", " - 20 units", " export grade", " (set)", " pallet"]
PORT_DELAY = {"JNPT Nhava Sheva": 1.0, "Mundra Port": 0.4, "Chennai Port": 0.6,
              "ICD Tughlakabad": 0.8, "Kolkata Port": 0.9, "Bengaluru Air Cargo": -0.8}


def _typo(rng, text):
    if rng.random() > 0.06 or len(text) < 6:
        return text
    i = int(rng.integers(1, len(text) - 1))
    return text[:i] + text[i + 1:]  # drop one character


def generate(n_shipments: int = 12000, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    countries = list(GENERATOR_COUNTRY_PROPENSITY)
    n_importers = 400
    # latent per-importer propensity; `prior_flagged` is what history would show
    importer_propensity = rng.beta(1.2, 10.0, size=n_importers + 1)
    prior_flagged = rng.binomial(5, importer_propensity)

    rows = []
    for i in range(1, n_shipments + 1):
        hs_code, _desc, chapter, phrases, ref_price, restricted = HS_CATALOG[int(rng.integers(0, len(HS_CATALOG)))]
        origin = countries[int(rng.integers(0, len(countries)))]
        port = PORTS[int(rng.integers(0, len(PORTS)))]
        direction = "EXPORT" if rng.random() < 0.2 else "IMPORT"
        imp = int(rng.integers(1, n_importers + 1))
        quantity = int(max(1, rng.poisson(50)))

        p_fraud = 0.04 + 0.12 * GENERATOR_COUNTRY_PROPENSITY[origin] + 0.9 * importer_propensity[imp]
        is_fraud = bool(rng.random() < min(p_fraud, 0.6))

        if is_fraud:
            kind = rng.random()
            if kind < 0.65:      # classic under-invoicing
                unit_price = ref_price * rng.uniform(0.25, 0.6)
            elif kind < 0.80:    # over-invoicing / misclassification
                unit_price = ref_price * rng.uniform(1.6, 2.4)
            else:                # stealthy: looks normal on price alone
                unit_price = ref_price * rng.lognormal(0, 0.10)
        else:
            if rng.random() < 0.08:   # legitimate large discount -> false-positive bait
                unit_price = ref_price * rng.uniform(0.45, 0.70)
            else:
                unit_price = ref_price * rng.lognormal(0, 0.12)

        phrase = phrases[int(rng.integers(0, len(phrases)))]
        description = _typo(rng, PREFIXES[int(rng.integers(0, len(PREFIXES)))] + phrase + SUFFIXES[int(rng.integers(0, len(SUFFIXES)))]).strip()
        month = int(rng.integers(1, 13))

        rows.append({
            "shipment_id": i, "direction": direction, "hs_code": hs_code, "hs_chapter": chapter,
            "product_description": description, "origin_country": origin, "port_of_entry": port,
            "declared_value_inr": round(unit_price * quantity, 2), "quantity": quantity,
            "unit_price": round(unit_price, 2), "importer_id": f"IMP{imp:04d}",
            "importer_prior_flagged_count": int(prior_flagged[imp]), "month": month,
            "is_restricted": bool(restricted), "is_fraud": is_fraud,
            "true_hs_unit_price": ref_price,   # generator internal; NEVER a feature
        })

    df = pd.DataFrame(rows)

    # Ground-truth clearance time: depends on observable context (port, month,
    # restriction, direction) and on the hidden fraud state (inspection delay).
    port_delay = df["port_of_entry"].map(PORT_DELAY)
    monsoon = df["month"].isin([7, 8]).astype(float) * 0.6
    days = (3.0 + port_delay + monsoon
            + df["is_restricted"].astype(float) * rng.uniform(1.0, 3.0, size=len(df))
            + df["is_fraud"].astype(float) * rng.uniform(3.0, 6.0, size=len(df))
            - (df["direction"] == "EXPORT").astype(float) * 0.7
            + np.clip(rng.normal(0, 1.0, size=len(df)), -1.5, None))
    df["clearance_days"] = days.clip(lower=0.5).round(1)
    return df
