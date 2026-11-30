"""Comparable matching and weighting.

A comparable is only usable when the product identity matches. Semantic
similarity can *retrieve* candidates, never approve them. Every weight below is
an explicit assumption and is recorded with the valuation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from ..models import IdentifiedItem, Observation
from ..util import norm_mpn, norm_text, parse_iso

CONDITION_ADJACENCY = {
    "new": {"new": 1.0, "used_tested": 0.55, "used_untested": 0.35, "refurbished": 0.8, "defective": 0.08, "unknown": 0.5},
    "used_tested": {"new": 0.92, "used_tested": 1.0, "used_untested": 0.82, "refurbished": 0.9, "defective": 0.2, "unknown": 0.75},
    "used_untested": {"new": 0.85, "used_tested": 0.92, "used_untested": 1.0, "refurbished": 0.85, "defective": 0.25, "unknown": 0.8},
    "refurbished": {"new": 0.95, "used_tested": 0.9, "used_untested": 0.8, "refurbished": 1.0, "defective": 0.15, "unknown": 0.8},
    "defective": {"new": 0.1, "used_tested": 0.2, "used_untested": 0.25, "refurbished": 0.15, "defective": 1.0, "unknown": 0.4},
    "unknown": {"new": 0.8, "used_tested": 0.85, "used_untested": 0.85, "refurbished": 0.8, "defective": 0.15, "unknown": 0.7},
}

SOURCE_RELIABILITY = {
    "CONFIRMED_SALE": 1.0,
    "CONFIRMED_HAMMER": 0.55,
    "ACTIVE_ASK": 0.5,
    "RETAIL_OFFER": 0.3,
    "BUYBACK_QUOTE": 0.95,
    "SALVAGE_QUOTE": 0.9,
    "LISTING_DISAPPEARANCE": 0.2,
    "INFERRED_ESTIMATE": 0.15,
}

DECAY_DAYS = {
    "CONFIRMED_SALE": 120.0,
    "CONFIRMED_HAMMER": 120.0,
    "ACTIVE_ASK": 45.0,
    "RETAIL_OFFER": 30.0,
    "BUYBACK_QUOTE": 30.0,
    "SALVAGE_QUOTE": 60.0,
}


@dataclass
class ScoredObservation:
    obs: Observation
    weight: float
    match: str
    age_days: float | None


def _days_old(obs: Observation, now: datetime) -> float | None:
    dt = parse_iso(obs.observed_at) or parse_iso(obs.retrieved_at)
    if not dt:
        return None
    return max(0.0, (now - dt).total_seconds() / 86400.0)


def identity_match(item: IdentifiedItem, obs: Observation) -> tuple[float, str]:
    if item.mpn and obs.mpn:
        a, b = norm_mpn(item.mpn), norm_mpn(obs.mpn)
        if a and a == b:
            return 1.0, "exact_mpn"
        if a and b and (a in b or b in a) and len(a) >= 8:
            # A prefix match can still hide a suffix difference: treat as weak.
            return 0.45, "mpn_prefix"
    if item.mpn and norm_mpn(item.mpn) and norm_mpn(item.mpn) in norm_mpn(obs.title):
        return 0.9, "mpn_in_title"
    if item.brand and obs.brand and norm_text(item.brand) != norm_text(obs.brand):
        return 0.0, "brand_conflict"
    if item.brand and item.family and obs.brand and obs.family:
        if norm_text(item.brand) == norm_text(obs.brand) and norm_text(item.family).split()[0] in norm_text(obs.family):
            return 0.5, "family"
    if item.brand and obs.brand and norm_text(item.brand) == norm_text(obs.brand):
        return 0.2, "brand_only"
    return 0.0, "none"


def score(item: IdentifiedItem, obs: Observation, now: datetime, home_regions: set[str]) -> ScoredObservation | None:
    match_w, match_kind = identity_match(item, obs)
    if match_w <= 0:
        return None
    if obs.kind in ("CONFIRMED_SALE", "CONFIRMED_HAMMER", "ACTIVE_ASK", "RETAIL_OFFER") and match_kind == "brand_only":
        return None  # a shared brand does not price a specific model
    cond_w = CONDITION_ADJACENCY.get(item.condition, CONDITION_ADJACENCY["unknown"]).get(obs.condition, 0.5)
    geo_w = 0.95
    if obs.country:
        geo_w = 1.0 if obs.country.lower() in (home_regions | {"de", "at"}) else 0.85
        if obs.country.lower() not in {"hu", "sk", "at", "cz", "de", "nl", "be", "pl", "it", "fr", "ro", "si", "hr", "gb", "uk"}:
            geo_w = 0.55
    src_w = SOURCE_RELIABILITY.get(obs.kind, 0.2)
    age = _days_old(obs, now)
    decay = math.exp(-(age or 0) / DECAY_DAYS.get(obs.kind, 90.0))
    qty_w = 1.0
    if obs.quantity > 1:
        qty_w = 1.0 if obs.unit_price_cents is not None else 0.35
    weight = match_w * cond_w * geo_w * src_w * decay * qty_w
    return ScoredObservation(obs=obs, weight=max(0.0, weight), match=match_kind, age_days=age)


def select(item: IdentifiedItem, observations: list[Observation], now: datetime, home_regions: set[str]) -> list[ScoredObservation]:
    out: list[ScoredObservation] = []
    seen: set[str] = set()
    for obs in observations:
        if obs.id in seen:
            continue
        scored = score(item, obs, now, home_regions)
        if scored and scored.weight > 0.01:
            seen.add(obs.id)
            out.append(scored)
    return sorted(out, key=lambda s: s.weight, reverse=True)


def weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    """Weighted quantile with midpoint positions (no scipy dependency)."""
    if not values:
        raise ValueError("no values")
    pairs = sorted(zip(values, weights), key=lambda p: p[0])
    total = sum(w for _, w in pairs)
    if total <= 0:
        raise ValueError("no weight")
    target = q * total
    cum = 0.0
    prev_v, prev_p = pairs[0][0], 0.0
    for v, w in pairs:
        mid = cum + w / 2.0
        if mid >= target:
            if mid == prev_p:
                return v
            frac = (target - prev_p) / (mid - prev_p) if mid > prev_p else 0.0
            return prev_v + (v - prev_v) * max(0.0, min(1.0, frac))
        cum += w
        prev_v, prev_p = v, mid
    return pairs[-1][0]


def kish_ess(weights: list[float]) -> float:
    if not weights:
        return 0.0
    s = sum(weights)
    sq = sum(w * w for w in weights)
    return (s * s / sq) if sq else 0.0
