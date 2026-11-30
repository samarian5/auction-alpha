"""Evidence-based price views.

Tiers follow the design document:
  1 executable buyer offer / buyback quote
  2 verified comparable transactions
  3 historical auction hammer prices
  4 active used offers (asking)
  5 replacement retail offers
  6 salvage
  7 model-only estimate (never sufficient for a bid)

Five mutually exclusive views are produced per item. They are never summed.
"""
from __future__ import annotations

import statistics
from datetime import datetime
from typing import Iterable

from .config import Settings
from .evidence.matching import ScoredObservation, kish_ess, select, weighted_quantile
from .models import IdentifiedItem, Observation, PriceViews
from .util import clamp, iso, norm_text, parse_iso

SALES = {"CONFIRMED_SALE"}
HAMMER = {"CONFIRMED_HAMMER"}
ASKS = {"ACTIVE_ASK"}
RETAIL = {"RETAIL_OFFER"}


def _unit_cents(obs: Observation) -> int:
    return obs.unit_cents


def _quantiles(scored: list[ScoredObservation]) -> tuple[int, int, int, float]:
    values = [float(_unit_cents(s.obs)) for s in scored]
    weights = [max(1e-6, s.weight) for s in scored]
    p25 = weighted_quantile(values, weights, 0.25)
    p50 = weighted_quantile(values, weights, 0.50)
    p75 = weighted_quantile(values, weights, 0.75)
    disp = (p75 - p25) / p50 if p50 else 0.0
    return int(round(p25)), int(round(p50)), int(round(p75)), disp


def _confidence(
    scored: list[ScoredObservation],
    tier: int,
    disp: float,
    settings: Settings,
    now: datetime,
) -> float:
    pol = settings.policy
    n = len(scored)
    sellers = len({s.obs.seller_key for s in scored if s.obs.seller_key})
    n_score = min(1.0, n / max(1, pol["min_comps"]))
    s_score = min(1.0, sellers / max(1, pol["min_sellers"]))
    d_score = clamp(1.0 - disp, 0.0, 1.0)
    ages = [s.age_days for s in scored if s.age_days is not None]
    freshness = statistics.fmean([2.718 ** (-a / 180.0) for a in ages]) if ages else 0.4
    tier_score = {1: 1.0, 2: 1.0, 3: 0.55, 4: 0.28, 5: 0.18, 6: 0.25, 7: 0.05}.get(tier, 0.05)
    base = 0.40 * n_score + 0.20 * s_score + 0.20 * d_score + 0.20 * tier_score
    conf = base * (0.5 + 0.5 * freshness)
    cap = {1: 0.95, 2: 0.90, 3: 0.60, 4: 0.40, 5: 0.30, 6: 0.30, 7: 0.10}.get(tier, 0.10)
    return round(clamp(min(conf, cap), 0.0, 0.99), 3)


def value_item(
    item: IdentifiedItem,
    observations: Iterable[Observation],
    settings: Settings,
    now: datetime,
    *,
    as_of: datetime | None = None,
) -> PriceViews:
    as_of = as_of or now
    scored = select(item, list(observations), as_of, settings.home_regions)
    sales = [s for s in scored if s.obs.kind in SALES and s.match in ("exact_mpn", "mpn_in_title", "mpn_prefix", "family")]
    hammers = [s for s in scored if s.obs.kind in HAMMER and s.match in ("exact_mpn", "mpn_in_title", "family")]
    asks = [s for s in scored if s.obs.kind in ASKS and s.match in ("exact_mpn", "mpn_in_title", "family")]
    retail = [
        s
        for s in scored
        if s.obs.kind in RETAIL
        and s.match in ("exact_mpn", "mpn_in_title", ("family" if not item.mpn else "never"))
    ]
    quotes = [s for s in scored if s.obs.kind == "BUYBACK_QUOTE" and s.match in ("exact_mpn", "mpn_in_title", "mpn_prefix", "family")]
    salvage = [s for s in scored if s.obs.kind == "SALVAGE_QUOTE" and s.match != "none"]

    views = PriceViews(as_of=iso(as_of))
    warnings: list[str] = []
    evidence_ids: list[str] = []

    base = sales or hammers or asks
    if base:
        p25, p50, p75, disp = _quantiles(base)
        views.p25_cents, views.p50_cents, views.p75_cents = p25, p50, p75
        views.dispersion = round(disp, 3)
        views.sample_size = len(base)
        views.sellers = len({s.obs.seller_key for s in base if s.obs.seller_key})
        views.effective_sample_size = round(kish_ess([s.weight for s in base]), 2)
        evidence_ids += [s.obs.id for s in base]

    if sales:
        tier = 2
        views.normal_cents = views.p50_cents
        views.quick_cents = views.p25_cents
    elif hammers:
        tier = 3
        # Hammer prices are wholesale; retail is higher. Use them as a floor,
        # never as a retail estimate.
        views.normal_cents = int(round((views.p50_cents or 0) * 1.35))
        views.quick_cents = int(round((views.p25_cents or 0) * 1.2))
        warnings.append("Priced from auction hammer prices (wholesale signal), uplifted 35% for retail")
    elif asks:
        tier = 4
        # Asking prices are ceilings. Apply a negotiation/holding discount.
        views.normal_cents = int(round((views.p50_cents or 0) * 0.88))
        views.quick_cents = int(round((views.p25_cents or 0) * 0.85))
        warnings.append("No confirmed sales: priced from active asking prices, discounted 12%")
    elif retail:
        tier = 5
        # Only a new retail offer exists: infer a used resale value with a
        # condition-specific new-to-used ratio. Explicitly low confidence.
        rep = min(int(_unit_cents(s.obs)) for s in retail)
        ratios = settings.get("valuation", {}).get("retail_to_resale", {})
        ratio = float(ratios.get(item.condition, ratios.get("unknown", 0.5)))
        normal = int(round(rep * ratio))
        views.normal_cents = normal
        views.quick_cents = int(round(normal * 0.85))
        views.p50_cents = normal
        views.p25_cents = int(round(normal * 0.75))
        views.p75_cents = int(round(normal * 1.25))
        views.dispersion = 0.5
        views.sample_size = len(retail)
        views.sellers = len({s.obs.seller_key for s in retail if s.obs.seller_key})
        views.effective_sample_size = round(kish_ess([s.weight for s in retail]), 2)
        evidence_ids += [s.obs.id for s in retail]
        warnings.append(
            f"Inferred from cheapest retail offer (EUR {rep/100:,.0f}) at {ratio:.0%} "
            f"of new price for condition '{item.condition}'; no transaction evidence"
        )
    else:
        tier = 7
        warnings.append("No comparable market evidence")

    if views.p50_cents and views.normal_cents is None:
        views.normal_cents = views.p50_cents
    if views.normal_cents and views.quick_cents is None:
        views.quick_cents = int(round(views.normal_cents * 0.85))

    # Replacement cost: cheapest credible retail/distributor offer.
    if retail:
        rep = min(int(_unit_cents(s.obs)) for s in retail)
        views.replacement_cents = rep
        evidence_ids += [s.obs.id for s in retail]
        if views.normal_cents and rep < views.normal_cents:
            warnings.append("Replacement offer is cheaper than the estimated resale price")
    elif asks:
        views.replacement_cents = int(round(max(_unit_cents(s.obs) for s in asks) * 1.1))

    # Buyback: best verified quote wins; unverified kept but marked.
    if quotes:
        q = max(quotes, key=lambda s: _unit_cents(s.obs))
        views.buyback_cents = int(_unit_cents(q.obs))
        evidence_ids += [s.obs.id for s in quotes]
        if not q.obs.verified:
            warnings.append("Buyback quote is unverified")
        if tier > 1:
            tier = 1

    # Salvage fallback is an estimate, clearly labelled.
    if salvage:
        views.salvage_cents = max(int(_unit_cents(s.obs)) for s in salvage)
        evidence_ids += [s.obs.id for s in salvage]
    elif views.normal_cents:
        views.salvage_cents = int(round(views.normal_cents * 0.12))
        warnings.append("Salvage value estimated at 12% of normal resale")

    # Tier 1 only counts as tier 1 for confidence when the quote is verified.
    if quotes and not any(s.obs.verified for s in quotes) and sales:
        tier = 2

    views.tier = tier
    views.confidence = _confidence(base or quotes or retail, tier, views.dispersion, settings, as_of)
    if views.sample_size < settings.policy["min_comps"]:
        warnings.append(f"Only {views.sample_size} comparable(s); minimum is {settings.policy['min_comps']}")
    if views.sample_size and views.sellers < settings.policy["min_sellers"]:
        warnings.append(f"Only {views.sellers} independent seller(s)")
    if views.dispersion > 0.6:
        warnings.append("High price dispersion between comparables")
    oldest = max(((s.age_days or 0) for s in (base or [])), default=0)
    if oldest > 180:
        warnings.append(f"Oldest comparable is {int(oldest)} days old")

    views.evidence_ids = list(dict.fromkeys(evidence_ids))
    views.warnings = warnings
    return views
