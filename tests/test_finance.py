"""Worked example from the design document must reproduce to the cent."""
from __future__ import annotations

from copy import deepcopy

from auction_alpha.config import DEFAULTS, Settings, deep_merge
from auction_alpha.finance import landed_cost, net_proceeds, solve_max_bid
from auction_alpha.models import IdentifiedItem, ItemForecast, PriceViews


def base_settings(**over) -> Settings:
    cfg = deep_merge(
        DEFAULTS,
        {
            "premium": {"default_pct": 0.18, "vat_pct": 0.0},
            "fees": {"payment_pct": 0.0, "packaging_per_unit_cents": 0},
            "logistics": {"inbound_base_cents": 8000, "inbound_per_kg_cents": 0,
                          "handling_per_unit_cents": 0, "risk_reserve_pct_of_proceeds": 0.0},
        },
    )
    return Settings(deep_merge(cfg, over))


def ten_unit_forecast() -> ItemForecast:
    return ItemForecast(
        item=IdentifiedItem(brand="Demo", mpn="X", quantity_min=10, quantity_max=10, identity_confidence=1.0),
        views=PriceViews(normal_cents=12000),
        sell_through_90d=0.8,
        sellable_units=10,
        fee_pct=0.15,
        ship_per_unit_cents=1000,
        residual_per_unit_cents=2000,
        defect_rate=0.0,
    )


def test_net_proceeds_worked_example():
    s = base_settings()
    net, sold, residual, gross = net_proceeds([ten_unit_forecast()], s, risk_pct=0.0, risk_cents=6000)
    assert sold == 8
    assert gross == 96000
    assert residual == 4000
    assert net == 71600  # €716.00


def test_landed_cost_at_150():
    s = base_settings()
    costs = landed_cost(15000, s, units=10)
    assert costs.premium_cents == 2700
    assert costs.vat_cents == 0
    assert costs.inbound_cents == 8000
    assert costs.landed_cents == 25700  # €257.00


def test_max_bid_at_50pct_roi_matches_document():
    s = base_settings()
    sol = solve_max_bid(
        71600, s, units=10, target_roi=0.50, min_profit_cents=0,
        capital_budget_cents=10**9, apply_buffer=False,
    )
    assert sol.raw_ceiling_cents == 33672  # €336.72
    assert sol.max_bid_cents == 33500      # rounded down to a 5 EUR increment
    assert sol.binding_constraint == "roi"


def test_min_profit_can_bind():
    s = base_settings()
    sol = solve_max_bid(20000, s, units=1, target_roi=0.1, min_profit_cents=15000,
                        capital_budget_cents=10**9, apply_buffer=False)
    assert sol.binding_constraint == "min_profit"
    assert sol.max_bid_cents == 0  # negative ceiling is clamped, never suggested


def test_vat_and_premium_are_on_hammer_plus_premium():
    s = base_settings(premium={"default_pct": 0.19, "vat_pct": 0.21})
    costs = landed_cost(10000, s, units=1)
    assert costs.premium_cents == 1900
    assert costs.vat_cents == int(round(11900 * 0.21))
    assert costs.landed_cents == 10000 + 1900 + costs.vat_cents + costs.inbound_cents + costs.handling_cents
