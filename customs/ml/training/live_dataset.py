"""Extract live shipment/declaration/outcome data from PostgreSQL for
immediate ML retraining and live-data evaluation.

Design rules:
  * Never mutates application tables; read-only ORM queries.
  * Computes `importer_prior_flagged_count` strictly from earlier shipments
    (`created_at < shipment.created_at`) to prevent future target leakage.
  * Keeps explicit `hs_verified`, `risk_verified`, and `eta_verified` flags so
    each model only evaluates/calibrates on real observed outcomes.
  * Blends live records (up-weighted) with the baseline anchor CSV when live
    volume is small, so rare HS codes and score distributions stay stable.
"""
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from django.utils import timezone

from customs.ml.training import dataset as ds


def _shipment_prior_flags():
    """Map shipment_id -> count of earlier flagged/failed shipments for the same
    organisation (or trader if no org), ordered strictly by created_at."""
    from customs.models import Inspection, Shipment

    failed_ids = set(
        Inspection.objects.filter(result=Inspection.Result.FAIL)
        .values_list("shipment_id", flat=True)
    )
    rows = (
        Shipment.objects.select_related("importer_exporter")
        .order_by("created_at", "id")
        .values_list("id", "importer_exporter_id", "importer_exporter__organization_id", "fraud_flag")
    )
    counts = {}
    prior_map = {}
    for sid, uid, org_id, fraud_flag in rows:
        key = ("org", org_id) if org_id else ("user", uid)
        prior_map[sid] = min(counts.get(key, 0), 10)
        if fraud_flag or sid in failed_ids:
            counts[key] = counts.get(key, 0) + 1
    return prior_map


def extract_live_data(
    *,
    include_unverified_hs: bool = True,
    include_tariff_catalog: bool = False,
    days: int | None = None,
    port: str | None = None,
    direction: str | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    """Query live PostgreSQL declarations + outcomes into the canonical training schema."""
    from customs.models import (
        Declaration, HSCode, Inspection, RiskReview, Shipment, ShipmentEvent,
    )

    qs = (
        Declaration.objects
        .select_related("shipment", "hs_code", "shipment__importer_exporter", "duty_assessment")
        .order_by("shipment__created_at", "id")
    )
    if days is not None:
        qs = qs.filter(shipment__created_at__gte=timezone.now() - timedelta(days=int(days)))
    if port:
        qs = qs.filter(shipment__port_of_entry=port)
    if direction:
        qs = qs.filter(shipment__direction=direction)
    if limit:
        qs = qs[: int(limit)]

    decls = list(qs)
    prior_map = _shipment_prior_flags()

    shipment_ids = {d.shipment_id for d in decls}
    insp_by_ship = {}
    for sid, res in Inspection.objects.filter(shipment_id__in=shipment_ids).values_list("shipment_id", "result"):
        insp_by_ship.setdefault(sid, []).append(res)

    review_by_ship = {}
    for sid, dec in RiskReview.objects.filter(shipment_id__in=shipment_ids).order_by("created_at", "id").values_list("shipment_id", "decision"):
        review_by_ship[sid] = dec

    reclassified_ships = set(
        ShipmentEvent.objects.filter(shipment_id__in=shipment_ids, kind=ShipmentEvent.Kind.RECLASSIFIED)
        .values_list("shipment_id", flat=True)
    )

    rows = []
    seen_hs = set()
    for d in decls:
        s = d.shipment
        qty = float(d.quantity or 0)
        val = float(d.declared_value_inr or 0)
        if qty <= 0 or val < 0:
            continue

        hs_verified = (
            hasattr(d, "duty_assessment")
            or s.status in (Shipment.Status.CLEARED, Shipment.Status.DUTY_PAID, Shipment.Status.DUTY_PENDING)
            or s.pk in reclassified_ships
        )
        if not include_unverified_hs and not hs_verified:
            continue

        insps = insp_by_ship.get(s.pk, [])
        rev = review_by_ship.get(s.pk)
        if Inspection.Result.FAIL in insps:
            is_fraud, risk_verified = True, True
        elif rev == RiskReview.Decision.REFER_INVESTIGATION:
            is_fraud, risk_verified = True, True
        elif rev == RiskReview.Decision.FALSE_POSITIVE or (insps and all(r == Inspection.Result.PASS_ for r in insps)):
            is_fraud, risk_verified = False, True
        else:
            is_fraud, risk_verified = False, False

        if s.status == Shipment.Status.CLEARED and s.cleared_at:
            cdays = max(0.5, round((s.cleared_at - s.created_at).total_seconds() / 86400.0, 2))
            eta_verified = True
        else:
            cdays = np.nan
            eta_verified = False

        seen_hs.add(d.hs_code_id)
        trader = s.importer_exporter
        imp_key = f"ORG-{trader.organization_id}" if trader.organization_id else f"USR-{trader.pk}"
        rows.append({
            "shipment_id": s.pk,
            "declaration_id": d.pk,
            "shipment_ref": s.shipment_ref,
            "direction": s.direction,
            "hs_code": str(d.hs_code_id),
            "hs_chapter": str(d.hs_code.chapter),
            "product_description": d.product_description,
            "origin_country": s.origin_country,
            "port_of_entry": s.port_of_entry,
            "declared_value_inr": val,
            "quantity": qty,
            "unit_price": round(val / qty, 4),
            "importer_id": imp_key,
            "importer_prior_flagged_count": int(prior_map.get(s.pk, 0)),
            "month": int(s.created_at.month),
            "is_restricted": bool(d.hs_code.is_restricted),
            "is_fraud": bool(is_fraud),
            "clearance_days": cdays,
            "created_at": s.created_at,
            "source": "live",
            "hs_verified": bool(hs_verified),
            "risk_verified": bool(risk_verified),
            "eta_verified": bool(eta_verified),
            "sample_weight": 4.0 if hs_verified else 1.5,
        })

    if include_tariff_catalog:
        now = timezone.now()
        for h in HSCode.objects.all():
            if h.hs_code in seen_hs:
                continue
            rows.append({
                "shipment_id": -1,
                "declaration_id": -1,
                "shipment_ref": f"TARIFF-{h.hs_code}",
                "direction": "IMPORT",
                "hs_code": str(h.hs_code),
                "hs_chapter": str(h.chapter),
                "product_description": h.description,
                "origin_country": "Japan",
                "port_of_entry": "JNPT Nhava Sheva",
                "declared_value_inr": 10000.0,
                "quantity": 1.0,
                "unit_price": 10000.0,
                "importer_id": "TARIFF",
                "importer_prior_flagged_count": 0,
                "month": int(now.month),
                "is_restricted": bool(h.is_restricted),
                "is_fraud": False,
                "clearance_days": np.nan,
                "created_at": now,
                "source": "tariff",
                "hs_verified": True,
                "risk_verified": False,
                "eta_verified": False,
                "sample_weight": 0.75,
            })

    cols = ds.REQUIRED_COLUMNS + [
        "declaration_id", "shipment_ref", "hs_chapter", "created_at",
        "source", "hs_verified", "risk_verified", "eta_verified", "sample_weight",
    ]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows)
    df["is_restricted"] = df["is_restricted"].astype(bool)
    df["is_fraud"] = df["is_fraud"].astype(bool)
    return df


def assign_chronological_splits(df: pd.DataFrame, *, val_frac: float = 0.2, test_frac: float = 0.2) -> pd.Series:
    """Chronological 60/20/20 split by `created_at` so newest live records act as test."""
    n = len(df)
    split = pd.Series("train", index=df.index, dtype=object)
    if n < 5:
        return split
    ordered = df.sort_values(["created_at", "shipment_id"], kind="mergesort").index
    n_test = max(1, int(round(n * test_frac)))
    n_val = max(1, int(round(n * val_frac))) if n >= 10 else 0
    if n_test + n_val >= n:
        n_val = 0
        n_test = max(1, n // 5)
    split.loc[ordered[n - n_test:]] = "test"
    if n_val:
        split.loc[ordered[n - n_test - n_val : n - n_test]] = "val"
    return split


def build_hybrid_dataset(
    *,
    anchor_path: Path | str = ds.DEFAULT_DATA_PATH,
    live_weight: float = 3.0,
    include_unverified_hs: bool = True,
    seed: int = ds.SPLIT_SEED,
) -> tuple[pd.DataFrame, pd.Series, dict]:
    """Blend live PostgreSQL records with the anchor dataset so rare HS classes
    and background distributions stay intact while live inputs/outcomes steer the model."""
    live_df = extract_live_data(
        include_unverified_hs=include_unverified_hs,
        include_tariff_catalog=True,
    )
    if not live_df.empty:
        live_df["sample_weight"] = np.where(
            live_df["source"] == "live",
            np.where(live_df["hs_verified"], float(live_weight) * 1.5, float(live_weight)),
            live_df["sample_weight"],
        )

    anchor_path = Path(anchor_path) if anchor_path else None
    if anchor_path and anchor_path.exists():
        syn_df = ds.load_dataset(anchor_path).copy()
        syn_split = ds.assign_splits(syn_df, seed=seed)
        syn_df["declaration_id"] = -1
        syn_df["shipment_ref"] = "SYN-" + syn_df["shipment_id"].astype(str)
        syn_df["created_at"] = pd.Timestamp("2025-01-01", tz="UTC")
        syn_df["source"] = "synthetic"
        syn_df["hs_verified"] = True
        syn_df["risk_verified"] = True
        syn_df["eta_verified"] = True
        syn_df["sample_weight"] = 1.0
        n_syn = len(syn_df)
    else:
        syn_df = pd.DataFrame(columns=live_df.columns)
        syn_split = pd.Series(dtype=object)
        n_syn = 0

    real_live = live_df[live_df["source"] == "live"] if not live_df.empty else live_df
    tariff_rows = live_df[live_df["source"] == "tariff"] if not live_df.empty else live_df

    live_split = assign_chronological_splits(real_live) if not real_live.empty else pd.Series(dtype=object)
    tariff_split = pd.Series("train", index=tariff_rows.index, dtype=object) if not tariff_rows.empty else pd.Series(dtype=object)

    combined = pd.concat([syn_df, tariff_rows, real_live], ignore_index=True)
    combined_split = pd.concat([syn_split, tariff_split, live_split], ignore_index=True)
    combined_split.index = combined.index

    meta = {
        "live_rows": int(len(real_live)),
        "tariff_catalog_rows": int(len(tariff_rows)),
        "synthetic_rows": int(n_syn),
        "verified_hs_rows": int(real_live["hs_verified"].sum()) if not real_live.empty else 0,
        "verified_risk_rows": int(real_live["risk_verified"].sum()) if not real_live.empty else 0,
        "verified_eta_rows": int(real_live["eta_verified"].sum()) if not real_live.empty else 0,
    }
    return combined, combined_split, meta
