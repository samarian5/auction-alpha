"""Domain objects. Plain dataclasses so every stage is serialisable to JSON.

Money fields are integer cents unless the name says otherwise.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Lot:
    source: str
    lot_id: str                 # stable "{source}:{display_id}"
    external_id: str
    display_id: str
    title: str
    url: str
    description: str = ""
    category_path: list[str] = field(default_factory=list)
    country: str = ""
    city: str = ""
    currency: str = "EUR"
    current_bid_cents: int | None = None
    next_bid_cents: int | None = None
    initial_amount_cents: int | None = None
    bids_count: int | None = None
    closing_at: str | None = None
    start_at: str | None = None
    quantity: int | None = None
    condition_raw: str = ""
    sale_term: str = ""
    premium_pct: float | None = None
    vat_pct: float | None = None
    images: list[str] = field(default_factory=list)
    auction_name: str = ""
    auction_id: str = ""
    pickup_by_appointment: bool = False
    observed_at: str | None = None
    raw_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IdentifiedItem:
    brand: str = ""
    family: str = ""
    mpn: str | None = None
    candidate_mpns: list[str] = field(default_factory=list)
    quantity_min: int = 1
    quantity_max: int | None = None
    condition: str = "unknown"       # new | used_tested | used_untested | defective | unknown
    identity_confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    category: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Observation:
    """One piece of market evidence. Immutable; identified by id."""
    id: str
    source: str                     # ebay_de, manual, keepa, dealer_quote ...
    kind: str                       # CONFIRMED_SALE | ACTIVE_ASK | RETAIL_OFFER | BUYBACK_QUOTE | CONFIRMED_HAMMER | SALVAGE_QUOTE
    title: str
    price_cents: int
    currency: str = "EUR"
    mpn: str | None = None
    brand: str = ""
    family: str = ""
    condition: str = "unknown"
    quantity: int = 1
    unit_price_cents: int | None = None
    country: str = ""
    seller_key: str = ""
    url: str = ""
    observed_at: str = ""
    retrieved_at: str = ""
    verified: bool = False
    note: str = ""
    sold_badge: int | None = None     # eBay "63+ sold" lifetime floor
    watchers: int | None = None
    available: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def unit_cents(self) -> int:
        return self.unit_price_cents if self.unit_price_cents is not None else self.price_cents

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PriceViews:
    salvage_cents: int | None = None
    buyback_cents: int | None = None
    quick_cents: int | None = None
    normal_cents: int | None = None
    replacement_cents: int | None = None
    p25_cents: int | None = None
    p50_cents: int | None = None
    p75_cents: int | None = None
    sample_size: int = 0
    sellers: int = 0
    effective_sample_size: float = 0.0
    dispersion: float = 0.0
    confidence: float = 0.0
    tier: int = 7
    evidence_ids: list[str] = field(default_factory=list)
    as_of: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ItemForecast:
    item: IdentifiedItem
    views: PriceViews
    sell_through_90d: float = 0.5
    sellable_units: int = 1
    fee_pct: float = 0.13
    ship_per_unit_cents: int = 800
    residual_per_unit_cents: int = 0
    defect_rate: float = 0.05
    demand_ratio: float | None = None
    days_to_clear: float | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


@dataclass
class CostBreakdown:
    bid_cents: int = 0
    premium_cents: int = 0
    vat_cents: int = 0
    inbound_cents: int = 0
    handling_cents: int = 0
    payment_fee_cents: int = 0
    other_cents: int = 0
    landed_cents: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Scenario:
    name: str
    net_proceeds_cents: int
    profit_cents: int
    roi: float
    units_sold: int
    residual_cents: int


@dataclass
class Opportunity:
    id: str
    lot: Lot
    strategy: str
    status: str
    score: float
    items: list[ItemForecast] = field(default_factory=list)
    costs: CostBreakdown = field(default_factory=CostBreakdown)
    net_proceeds_cents: int = 0
    profit_cents: int = 0
    roi: float = 0.0
    max_bid_cents: int = 0
    max_bid_raw_cents: int = 0
    next_bid_cents: int | None = None
    headroom_pct: float = 0.0
    scenarios: list[Scenario] = field(default_factory=list)
    valuation_confidence: float = 0.0
    identification_confidence: float = 0.0
    logistics_score: float = 0.0
    velocity_score: float = 0.0
    gates: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    evidence_count: int = 0
    computed_at: str | None = None
    model_version: str = "0.1.0"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
