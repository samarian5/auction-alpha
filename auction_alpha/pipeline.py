"""Lot → opportunity orchestration.

Deterministic given (lot snapshot, evidence set, config, model version). Every
number that reaches the dashboard is produced here or in finance/valuation.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Iterable

from .config import Config
from .finance import landed_cost, net_proceeds, scenario_table, solve_max_bid
from .identify import identify, norm_mpn
from .liquidity import forecast as forecast_liquidity
from .models import IdentifiedItem, ItemForecast, Lot, Observation, Opportunity, PriceViews
from .scoring import evaluate_gates, score_opportunity
from .util import clamp, iso, norm_text
from .valuation import value_item

log = logging.getLogger(__name__)

MIXED_MARKERS = (
    "various", "mixed", "konvolut", "assortment", "diverses", "verschiedene",
    "batch of", "pallet of", "lot of", "collection of", "party of", "restposten",
    "surplus stock", "warehouse stock", "contents of",
)
WEIGHT_RE = re.compile(r"(\d{1,3}(?:[.,]\d{1,2})?)\s?(kg|kgs|kilogram)", re.I)

DEFAULT_WEIGHT_KG = {
    "industrial_automation": 2.5,
    "sensors": 1.0,
    "measurement": 1.2,
    "cnc_tooling": 2.0,
    "hand_tools": 2.0,
    "power_tools": 3.5,
    "enterprise_it": 12.0,
    "photography": 1.5,
    "audio": 2.0,
    "cycling": 1.0,
    "plumbing": 3.0,
}
DEFECT_RATE = {"new": 0.02, "used_tested": 0.08, "used_untested": 0.16, "defective": 0.55, "unknown": 0.18}


def estimate_weight_kg(lot: Lot, item: IdentifiedItem) -> float:
    text = f"{lot.title} {lot.description}"
    m = WEIGHT_RE.search(text)
    if m:
        try:
            return clamp(float(m.group(1).replace(",", ".")) * (item.quantity_min or 1), 0.2, 500.0)
        except ValueError:
            pass
    cat = norm_text(item.category)
    for key, kg in DEFAULT_WEIGHT_KG.items():
        if key.replace("_", " ") in cat:
            return kg * max(1, item.quantity_min)
    return 1.5 * max(1, item.quantity_min)


def is_mixed(lot: Lot) -> bool:
    low = norm_text(lot.title + " " + lot.description)
    return any(m in low for m in MIXED_MARKERS)


def _ship_cents(lot: Lot, settings, item: IdentifiedItem, weight: float) -> int:
    base = settings["shipping"]["domestic_cents"] if lot.country in settings.home_regions else settings["shipping"]["eu_cents"]
    per_kg = settings["shipping"]["per_kg_cents"]
    return int(base + max(0.0, weight - 1.0) * per_kg)


def _obs_pool(item: IdentifiedItem, index: dict[str, list[Observation]]) -> list[Observation]:
    pool: list[Observation] = []
    if item.mpn:
        pool += index.get("mpn:" + norm_mpn(item.mpn), [])
    if item.brand:
        pool += index.get("brand:" + norm_text(item.brand), [])
    seen: set[str] = set()
    out = []
    for o in pool:
        if o.id not in seen:
            seen.add(o.id)
            out.append(o)
    return out


def evaluate_lot(
    lot: Lot,
    index: dict[str, list[Observation]],
    cfg: Config,
    now: datetime,
    overrides: dict[str, IdentifiedItem] | None = None,
) -> list[Opportunity]:
    settings = cfg.settings
    item = (overrides or {}).get(lot.lot_id) or identify(lot)
    mixed = is_mixed(lot)
    weight = estimate_weight_kg(lot, item)
    qty = max(1, item.quantity_min or 1)
    unit_weight = weight / qty
    pool = _obs_pool(item, index)
    views = value_item(item, pool, settings, now)

    liq = forecast_liquidity(item, qty, pool, settings, now)
    fee = settings.fee_pct("ebay_de")
    ship = _ship_cents(lot, settings, item, weight)
    residual = views.salvage_cents or 0
    fc = ItemForecast(
        item=item,
        views=views,
        sell_through_90d=liq.sell_through_90d,
        sellable_units=qty,
        fee_pct=fee,
        ship_per_unit_cents=ship,
        residual_per_unit_cents=residual,
        defect_rate=DEFECT_RATE.get(item.condition, 0.18),
        demand_ratio=liq.demand_ratio,
        days_to_clear=liq.days_to_clear,
    )

    net, units_sold, resid, _ = net_proceeds([fc], settings)
    haul = views.normal_cents or 0
    current = lot.current_bid_cents or lot.initial_amount_cents or 0
    costs_current = landed_cost(current, settings, qty, weight, lot.premium_pct, lot.vat_pct)
    profit = net - costs_current.landed_cents
    roi = profit / costs_current.landed_cents if costs_current.landed_cents else 0.0

    solution = solve_max_bid(net, settings, qty, weight, lot.premium_pct, lot.vat_pct)
    unvalued = views.tier >= 7 and not views.normal_cents
    if unvalued:
        # Without a price there is no loss to report, only a cost to inspect.
        net, profit, roi = 0, 0, 0.0
        solution.max_bid_cents = 0
    scenario_rows = scenario_table([fc], settings, qty, weight, current)

    opp = Opportunity(
        id=f"{lot.lot_id}:resale",
        lot=lot,
        strategy="resale",
        status="VALUED",
        score=0.0,
        items=[fc],
        costs=costs_current,
        net_proceeds_cents=net,
        profit_cents=profit,
        roi=round(roi, 4),
        max_bid_cents=solution.max_bid_cents,
        max_bid_raw_cents=solution.raw_ceiling_cents,
        next_bid_cents=lot.next_bid_cents,
        headroom_pct=round((solution.max_bid_cents - current) / solution.max_bid_cents, 3)
        if solution.max_bid_cents
        else 0.0,
        scenarios=scenario_rows,
        valuation_confidence=views.confidence,
        identification_confidence=item.identity_confidence,
        logistics_score=round(clamp(1 - unit_weight / 25.0, 0, 1), 3),
        velocity_score=liq.sell_through_90d,
        evidence_count=len(views.evidence_ids),
        computed_at=iso(now),
        warnings=list(views.warnings),
    )
    has_confirmed = views.tier <= 2 and (views.sample_size > 0 or views.buyback_cents is not None)
    gates, warnings, status = evaluate_gates(
        opp,
        settings,
        unit_weight,
        has_confirmed_evidence=has_confirmed,
        mixed_lot=mixed,
        next_bid_cents=lot.next_bid_cents,
        sample_size=views.sample_size,
    )
    opp.gates = gates
    opp.warnings = warnings
    opp.status = status
    if unvalued:
        opp.warnings.append("Not valued yet: no market evidence for this exact product")
    opp.score = score_opportunity(opp, settings, weight)
    if status == "ACTIONABLE":
        opp.reasons = [
            f"Conservative net proceeds {net/100:.0f} EUR vs landed {costs_current.landed_cents/100:.0f} EUR at the current bid",
            f"{int(units_sold)} expected sale(s) in 90 days at {liq.sell_through_90d:.0%} sell-through",
            f"Ceiling {solution.max_bid_cents/100:.0f} EUR (limited by {solution.binding_constraint})",
        ]
    return [opp]
