"""Landed cost, expected proceeds and the maximum bid ceiling.

All money is integer cents. The ceiling solves the inequality in the design
document, including a proportional premium, non-recoverable VAT and payment
fee, then rounds DOWN to a valid bid increment.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .config import Settings
from .models import CostBreakdown, ItemForecast, Scenario


@dataclass
class BidSolution:
    max_bid_cents: int
    raw_ceiling_cents: int
    max_landed_cents: int
    net_proceeds_cents: int
    profit_at_ceiling_cents: int
    roi_at_ceiling: float
    multiplier: float
    fixed_costs_cents: int
    binding_constraint: str


def premium_and_tax(settings: Settings, premium_pct: float | None = None, vat_pct: float | None = None) -> tuple[float, float]:
    return (
        settings["premium"]["default_pct"] if premium_pct is None else premium_pct,
        settings["premium"]["vat_pct"] if vat_pct is None else vat_pct,
    )


def cost_multiplier(settings: Settings, premium_pct: float | None = None, vat_pct: float | None = None) -> float:
    """m in landed = m*B + F, including payment fees on the landed amount."""
    a, v = premium_and_tax(settings, premium_pct, vat_pct)
    pay = settings["fees"]["payment_pct"]
    return (1.0 + a) * (1.0 + v) * (1.0 + pay)


def landed_cost(
    bid_cents: int,
    settings: Settings,
    units: int,
    weight_kg: float = 0.0,
    premium_pct: float | None = None,
    vat_pct: float | None = None,
) -> CostBreakdown:
    a, v = premium_and_tax(settings, premium_pct, vat_pct)
    log = settings["logistics"]
    premium = int(round(bid_cents * a))
    vat = int(round((bid_cents + premium) * v))
    inbound = int(log["inbound_base_cents"] + weight_kg * log["inbound_per_kg_cents"])
    handling = int(log["handling_per_unit_cents"] * max(1, units))
    payment = int(round((bid_cents + premium + vat) * settings["fees"]["payment_pct"]))
    return CostBreakdown(
        bid_cents=bid_cents,
        premium_cents=premium,
        vat_cents=vat,
        inbound_cents=inbound,
        handling_cents=handling,
        payment_fee_cents=payment,
        landed_cents=bid_cents + premium + vat + inbound + handling + payment,
    )


def net_proceeds(
    forecasts: Iterable[ItemForecast],
    settings: Settings,
    horizon_days: int = 90,
    *,
    price_factor: float = 1.0,
    sell_through_factor: float = 1.0,
    defect_factor: float = 1.0,
    risk_pct: float | None = None,
    risk_cents: int = 0,
) -> tuple[int, int, int, int]:
    """Return (net_proceeds, units_sold, residual_value, gross_sales)."""
    total_units = 0
    residual = 0
    gross = 0
    net = 0
    risk_pct = settings["logistics"]["risk_reserve_pct_of_proceeds"] if risk_pct is None else risk_pct
    for f in forecasts:
        qty = max(1, f.sellable_units)
        st = max(0.0, min(1.0, f.sell_through_90d * sell_through_factor))
        units = int(round(qty * st))
        defect_units = int(round(qty * min(0.9, f.defect_rate * defect_factor)))
        sellable = max(0, units - defect_units)
        price = int(round((f.views.normal_cents or 0) * price_factor))
        fee = int(round(price * f.fee_pct))
        ship = f.ship_per_unit_cents
        net += sellable * max(0, price - fee - ship)
        gross += sellable * price
        unsold = qty - sellable
        residual += unsold * max(0, f.residual_per_unit_cents)
        total_units += sellable
    net += residual
    net -= int(round(net * risk_pct))
    net -= risk_cents
    return net, total_units, residual, gross


def solve_max_bid(
    net: int,
    settings: Settings,
    units: int,
    weight_kg: float = 0.0,
    premium_pct: float | None = None,
    vat_pct: float | None = None,
    *,
    target_roi: float | None = None,
    min_profit_cents: int | None = None,
    capital_budget_cents: int | None = None,
    apply_buffer: bool = True,
) -> BidSolution:
    pol = settings.policy
    roi = pol["target_roi"] if target_roi is None else target_roi
    min_profit = pol["min_profit_eur"] * 100 if min_profit_cents is None else min_profit_cents
    budget = pol["max_lot_capital_eur"] * 100 if capital_budget_cents is None else capital_budget_cents
    m = cost_multiplier(settings, premium_pct, vat_pct)

    log = settings["logistics"]
    fixed = int(log["inbound_base_cents"] + weight_kg * log["inbound_per_kg_cents"]) + int(
        log["handling_per_unit_cents"] * max(1, units)
    )

    by_roi = net / (1.0 + roi) - fixed
    by_profit = net - min_profit - fixed
    by_budget = budget * m - fixed
    candidates = [("roi", by_roi), ("min_profit", by_profit), ("capital", by_budget)]
    binding, max_landed_minus_fixed = min(candidates, key=lambda c: c[1])
    max_landed = int(max(0, max_landed_minus_fixed + fixed))
    raw_bid = int(max(0, max_landed_minus_fixed / m))

    bid = raw_bid
    if apply_buffer:
        bid = int(bid * (1.0 - pol["max_bid_buffer_pct"]))
    bid = settings.round_bid_down(bid)

    costs = landed_cost(bid, settings, units, weight_kg, premium_pct, vat_pct)
    profit = net - costs.landed_cents
    return BidSolution(
        max_bid_cents=bid,
        raw_ceiling_cents=raw_bid,
        max_landed_cents=max_landed,
        net_proceeds_cents=net,
        profit_at_ceiling_cents=profit,
        roi_at_ceiling=round(profit / costs.landed_cents, 4) if costs.landed_cents else 0.0,
        multiplier=round(m, 4),
        fixed_costs_cents=fixed,
        binding_constraint=binding,
    )


def scenario_table(
    forecasts: list[ItemForecast], settings: Settings, units: int, weight_kg: float, bid_cents: int
) -> list[Scenario]:
    out: list[Scenario] = []
    costs = landed_cost(bid_cents, settings, units, weight_kg)
    for name, pf, sf, df in (
        ("pessimistic", 0.82, 0.60, 1.6),
        ("base", 1.0, 1.0, 1.0),
        ("optimistic", 1.10, 1.15, 0.5),
    ):
        net, sold, residual, _ = net_proceeds(
            forecasts, settings, price_factor=pf, sell_through_factor=sf, defect_factor=df
        )
        out.append(
            Scenario(
                name=name,
                net_proceeds_cents=net,
                profit_cents=net - costs.landed_cents,
                roi=round((net - costs.landed_cents) / costs.landed_cents, 4) if costs.landed_cents else 0.0,
                units_sold=sold,
                residual_cents=residual,
            )
        )
    return out
