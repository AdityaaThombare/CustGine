"""
Generates a synthetic shipment/declaration dataset that mimics realistic
customs valuation-fraud patterns, WITHOUT touching Django or a live DB —
this runs standalone so the ML pipeline can be developed/iterated on
independent of the web app.

Output: ml_training/data/synthetic_shipments.csv

Columns:
    shipment_id, hs_code, hs_chapter, hs_avg_unit_price, product_description,
    origin_country, port_of_entry, declared_value_inr, quantity, unit_price,
    importer_prior_flagged_count, month, is_restricted, is_fraud (ground truth,
    used only for evaluation — the risk model itself is trained unsupervised)
"""
import numpy as np
import pandas as pd
from pathlib import Path

RNG = np.random.default_rng(42)
N_SHIPMENTS = 3000

OUTPUT_DIR = Path(__file__).resolve().parent / "data"
OUTPUT_DIR.mkdir(exist_ok=True)

# Real-ish HS code catalogue (mirrors customs/management/commands/seed_hscodes.py)
HS_CATALOG = [
    ("01012100", "Live horses, pure-bred breeding animals", "01", ["pure-bred breeding horse", "thoroughbred horse"], 450000, True),
    ("02071200", "Frozen chicken, not cut in pieces", "02", ["frozen whole chicken", "frozen poultry"], 180, True),
    ("10063000", "Semi-milled or wholly milled rice", "10", ["basmati rice", "milled rice bags"], 65, True),
    ("17019900", "Refined sugar", "17", ["refined white sugar", "sugar crystals"], 42, False),
    ("30049099", "Medicaments (other), for retail sale", "30", ["pharmaceutical tablets", "retail medicine pack"], 850, True),
    ("39201090", "Plates, sheets, film of polymers of ethylene", "39", ["polyethylene plastic sheet", "PE film roll"], 130, False),
    ("40111000", "New pneumatic tyres, of rubber, for motor cars", "40", ["car tyre", "rubber tyre set"], 4200, False),
    ("61091000", "T-shirts, singlets, of cotton, knitted", "61", ["cotton t-shirt", "knitted cotton singlet"], 260, False),
    ("72104900", "Flat-rolled iron/steel, plated/coated with zinc", "72", ["galvanized steel sheet", "zinc coated steel coil"], 68, False),
    ("84713010", "Personal computers / laptops", "84", ["laptop computer", "notebook PC"], 42000, False),
    ("85171200", "Smartphones / mobile telephones", "85", ["smartphone", "mobile telephone handset"], 18500, False),
    ("85287200", "Colour television receivers/monitors", "85", ["LED television", "colour TV monitor"], 26000, False),
    ("87032291", "Motor cars, petrol engine 1000-1500cc", "87", ["petrol motor car", "compact sedan car"], 850000, False),
    ("90183900", "Medical instruments and appliances (other)", "90", ["surgical instrument", "medical diagnostic device"], 12500, True),
    ("94036000", "Wooden furniture (other)", "94", ["wooden dining table", "wooden furniture set"], 15500, False),
]

ORIGIN_COUNTRIES = {
    # country: base risk (used to bias synthetic anomalies, not a real-world claim)
    "China": 0.35, "USA": 0.15, "Germany": 0.12, "UAE": 0.30, "Vietnam": 0.28,
    "Bangladesh": 0.25, "Japan": 0.10, "South Korea": 0.14, "Singapore": 0.18,
    "UK": 0.13, "Malaysia": 0.22, "Thailand": 0.24,
}

PORTS = ["JNPT Nhava Sheva", "ICD Tughlakabad", "Chennai Port", "Mundra Port", "Kolkata Port", "Bengaluru Air Cargo"]


def generate():
    rows = []
    importer_flag_counts = {f"IMP{n:04d}": RNG.poisson(0.3) for n in range(1, 401)}

    for i in range(1, N_SHIPMENTS + 1):
        hs_code, hs_desc, chapter, phrases, avg_unit_price, restricted = HS_CATALOG[RNG.integers(0, len(HS_CATALOG))]
        origin = list(ORIGIN_COUNTRIES.keys())[RNG.integers(0, len(ORIGIN_COUNTRIES))]
        port = PORTS[RNG.integers(0, len(PORTS))]
        importer_id = f"IMP{RNG.integers(1, 401):04d}"

        quantity = max(1, RNG.poisson(50))
        is_fraud = RNG.random() < (0.08 + 0.15 * ORIGIN_COUNTRIES[origin])  # riskier origins -> more synthetic fraud

        if is_fraud:
            # under-invoicing pattern: declared unit price far below true average
            unit_price = avg_unit_price * RNG.uniform(0.25, 0.55)
        else:
            unit_price = avg_unit_price * RNG.uniform(0.85, 1.20)

        declared_value = round(unit_price * quantity, 2)
        product_description = RNG.choice(phrases)
        month = int(RNG.integers(1, 13))

        rows.append({
            "shipment_id": i,
            "hs_code": hs_code,
            "hs_chapter": chapter,
            "hs_avg_unit_price": avg_unit_price,
            "product_description": product_description,
            "origin_country": origin,
            "port_of_entry": port,
            "declared_value_inr": declared_value,
            "quantity": quantity,
            "unit_price": round(unit_price, 2),
            "importer_id": importer_id,
            "importer_prior_flagged_count": importer_flag_counts[importer_id],
            "month": month,
            "is_restricted": restricted,
            "is_fraud": is_fraud,  # ground truth — used ONLY for evaluation, not training
        })

    df = pd.DataFrame(rows)

    # clearance days ground truth (for the regression model) — worse for
    # fraud/restricted/far-flung origins, with noise
    base_days = 3.0
    df["clearance_days"] = (
        base_days
        + df["is_fraud"].astype(int) * RNG.uniform(3, 6, size=len(df))
        + df["is_restricted"].astype(int) * RNG.uniform(1, 3, size=len(df))
        + np.clip(RNG.normal(0, 1.0, size=len(df)), -1.5, None)
    ).clip(lower=0.5).round(1)

    out_path = OUTPUT_DIR / "synthetic_shipments.csv"
    df.to_csv(out_path, index=False)
    print(f"Wrote {len(df)} synthetic shipments to {out_path}")
    print(f"Fraud rate in synthetic data: {df['is_fraud'].mean():.2%}")
    return df


if __name__ == "__main__":
    generate()
