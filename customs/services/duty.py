"""Deterministic duty / IGST arithmetic.

The authoritative calculation is performed by the PostgreSQL trigger
`compute_duty_assessment` from the tariff table. This module mirrors the same
formula so the UI can preview figures; a test asserts the two always agree.

    duty = ROUND(assessed_value * duty_rate / 100, 2)
    igst = ROUND((assessed_value + duty) * igst_rate / 100, 2)
"""
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def _q(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def compute_duty(assessed_value, duty_rate_percent, igst_rate_percent):
    assessed_value = Decimal(assessed_value)
    duty = _q(assessed_value * Decimal(duty_rate_percent) / Decimal(100))
    igst = _q((assessed_value + duty) * Decimal(igst_rate_percent) / Decimal(100))
    return {"assessed_value": assessed_value, "duty": duty, "igst": igst, "total": duty + igst}


def preview_declaration(declaration, assessed_value=None):
    value = assessed_value if assessed_value is not None else declaration.declared_value_inr
    h = declaration.hs_code
    return compute_duty(value, h.duty_rate_percent, h.igst_rate_percent)


def shipment_duty_lines(shipment):
    """Per-declaration duty rows. Uses the official (trigger-computed)
    assessment when it exists, otherwise a clearly-flagged preview."""
    lines = []
    total = Decimal("0")
    for d in shipment.declarations.select_related("hs_code", "duty_assessment"):
        a = getattr(d, "duty_assessment", None)
        if a is not None and a.duty_amount_inr is not None:
            row = {"assessed_value": a.assessed_value_inr, "duty": a.duty_amount_inr,
                   "igst": a.igst_amount_inr, "total": a.duty_amount_inr + a.igst_amount_inr,
                   "official": True, "assessment": a}
        else:
            row = {**preview_declaration(d), "official": False, "assessment": None}
        row["declaration"] = d
        lines.append(row)
        total += row["total"]
    return lines, total
