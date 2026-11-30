"""Liquidity: how much of a lot can actually sell, and how fast.

Two honest signals are used:
  * observed sales rate from eBay "N sold" badges across snapshots (a floor),
  * active comparable count (competition / stock).
Without either, the category default is used and flagged as an assumption.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from .config import Settings
from .models import IdentifiedItem, Observation
from .util import clamp, parse_iso


@dataclass
class LiquidityForecast:
    sell_through_90d: float
    units_per_day: float | None
    active_units: int | None
    demand_ratio: float | None
    days_to_clear: float | None
    basis: str
    confidence: float


def forecast(
    item: IdentifiedItem,
    quantity: int,
    observations: Iterable[Observation],
    settings: Settings,
    now: datetime,
    horizon_days: int = 90,
) -> LiquidityForecast:
    obs = [o for o in observations if o.sold_badge is not None]
    per_item: dict[str, list[Observation]] = {}
    for o in obs:
        per_item.setdefault(o.mpn or o.title[:40], []).append(o)

    rates: list[float] = []
    for _, group in per_item.items():
        group = sorted(group, key=lambda o: parse_iso(o.observed_at) or now)
        first, last = group[0], group[-1]
        t0 = parse_iso(first.observed_at) or now
        t1 = parse_iso(last.observed_at) or now
        days = (t1 - t0).total_seconds() / 86400
        if days >= 0.5 and (last.sold_badge or 0) > (first.sold_badge or 0):
            rates.append(((last.sold_badge or 0) - (first.sold_badge or 0)) / days)

    active = len({o.id for o in observations if o.kind == "ACTIVE_ASK"})
    cfg = settings["liquidity"]

    if rates:
        rate = sum(rates) / len(rates)
        market_90 = rate * horizon_days
        demand_ratio = market_90 / active if active else None
        expected_market = min(market_90, (item.quantity_max or quantity) * 50)
        units = expected_market * cfg["seller_share"]
        sell_through = clamp(units / max(1, quantity), cfg["min_sell_through"], cfg["max_sell_through"])
        days = quantity / rate if rate > 0 else None
        return LiquidityForecast(
            sell_through_90d=round(sell_through, 3),
            units_per_day=round(rate, 4),
            active_units=active or None,
            demand_ratio=round(demand_ratio, 2) if demand_ratio is not None else None,
            days_to_clear=round(days, 1) if days else None,
            basis="observed_sold_badge_delta",
            confidence=0.6 if len(rates) >= 2 else 0.45,
        )

    default = cfg["default_sell_through_90d"]
    return LiquidityForecast(
        sell_through_90d=default,
        units_per_day=None,
        active_units=active or None,
        demand_ratio=None,
        days_to_clear=None,
        basis="category_default",
        confidence=0.2,
    )
