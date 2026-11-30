"""Opportunity scoring and hard gates.

A score is a ranking device, never a probability. Gates are evaluated before a
lot can be called ACTIONABLE and no score can override a failed gate.
"""
from __future__ import annotations

from .config import Settings
from .models import Opportunity
from .util import clamp


def component_scores(opp: Opportunity, settings: Settings, weight_kg: float) -> dict[str, float]:
    sc = settings["scoring"]
    roi = clamp(opp.roi / sc["roi_full_marks"], 0.0, 1.0) * 100
    profit = clamp((opp.profit_cents / 100) / sc["profit_full_marks_eur"], 0.0, 1.0) * 100
    velocity = clamp((opp.velocity_score - 0.05) / 0.9, 0.0, 1.0) * 100
    val = clamp(opp.valuation_confidence, 0.0, 1.0) * 100
    ident = clamp(opp.identification_confidence, 0.0, 1.0) * 100
    logi = clamp(1.0 - (weight_kg / max(0.1, sc["logistics_full_marks_kg"])) * 0.5, 0.0, 1.0) * 100
    return {
        "roi": round(roi, 1),
        "profit": round(profit, 1),
        "velocity": round(velocity, 1),
        "valuation_confidence": round(val, 1),
        "identification_confidence": round(ident, 1),
        "logistics": round(logi, 1),
    }


def score_opportunity(opp: Opportunity, settings: Settings, weight_kg: float) -> float:
    parts = component_scores(opp, settings, weight_kg)
    weights = settings["scoring"]["weights"]
    total = sum(parts[k] * weights[k] for k in weights)
    return round(total, 1)


def evaluate_gates(
    opp: Opportunity,
    settings: Settings,
    weight_kg: float,
    *,
    has_confirmed_evidence: bool,
    mixed_lot: bool,
    next_bid_cents: int | None,
    sample_size: int = 0,
) -> tuple[list[str], list[str], str]:
    """Return (gates, warnings, status). Gates list contains only FAILURES."""
    pol = settings.policy
    failures: list[str] = []
    warnings = list(opp.warnings)
    lot = opp.lot

    if lot.country and lot.country not in settings.allowed_regions:
        failures.append(f"collection country '{lot.country}' outside target region")
    if weight_kg > settings["logistics"]["max_unit_weight_kg"]:
        failures.append(f"unit weight {weight_kg:.1f} kg exceeds parcel limit")
    if opp.identification_confidence < 0.35:
        failures.append("product identity too uncertain")
    if mixed_lot:
        failures.append("mixed lot needs manual decomposition")
    if opp.valuation_confidence < pol["min_valuation_confidence"] and not has_confirmed_evidence:
        failures.append("valuation confidence below policy minimum")
    if pol["require_confirmed_evidence_for_actionable"] and not has_confirmed_evidence:
        failures.append("no confirmed sale or buyer quote")
    if has_confirmed_evidence and sample_size < pol["min_comps"] and opp.valuation_confidence < 0.75:
        failures.append(f"only {sample_size} comparable(s); minimum is {pol['min_comps']}")
    if opp.profit_cents < pol["min_profit_eur"] * 100:
        failures.append(f"profit below €{pol['min_profit_eur']}")
    if opp.roi < pol["target_roi"]:
        failures.append(f"ROI {opp.roi:.0%} below target {pol['target_roi']:.0%}")
    if opp.costs.landed_cents > pol["max_lot_capital_eur"] * 100:
        failures.append("capital requirement above per-lot limit")
    if opp.max_bid_cents <= 0:
        failures.append("no positive bid ceiling")
    if next_bid_cents is not None and opp.max_bid_cents and next_bid_cents > opp.max_bid_cents:
        failures.append(f"next bid €{next_bid_cents/100:.0f} exceeds ceiling €{opp.max_bid_cents/100:.0f}")
    if opp.evidence_count == 0:
        failures.append("no linked market evidence")

    if not failures:
        return failures, warnings, "ACTIONABLE"
    # Nothing to value yet: a candidate for research, not a rejection.
    if opp.evidence_count == 0 and opp.identification_confidence >= 0.35:
        return failures, warnings, "DISCOVERY"
    # Distinguish "worth watching" from "cannot value" and "blocked".
    if opp.next_bid_cents is not None and opp.max_bid_cents and opp.next_bid_cents > opp.max_bid_cents:
        return failures, warnings, "WATCHING"
    if opp.valuation_confidence < 0.3 or opp.identification_confidence < 0.35:
        return failures, warnings, "NEEDS_REVIEW"
    if mixed_lot:
        return failures, warnings, "NEEDS_REVIEW"
    if opp.profit_cents > 0 and opp.roi > 0:
        return failures, warnings, "VALUED"
    return failures, warnings, "REJECTED"
