"""Configuration loading with explicit, documented defaults.

Every threshold that affects money lives in config/*.yaml so a valuation can
be reproduced from (snapshot, config, model version) alone.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"

DEFAULTS: dict[str, Any] = {
    "currency": "EUR",
    "fx": {"EUR_HUF": 395.0},
    "policy": {
        "target_roi": 0.50,
        "min_profit_eur": 75,
        "min_score": 55,
        "max_bid_buffer_pct": 0.05,
        "require_confirmed_evidence_for_actionable": True,
        "min_comps": 5,
        "min_sellers": 3,
        "max_lot_capital_eur": 2500,
        "min_valuation_confidence": 0.45,
        "unknown_value_policy": "zero",   # zero | review
    },
    "fees": {
        "ebay_de": {"final_value_pct": 0.11, "fixed_cents": 0},
        "payment_pct": 0.019,
        "packaging_per_unit_cents": 120,
    },
    "shipping": {
        "domestic_cents": 690,
        "eu_cents": 1450,
        "per_kg_cents": 110,
        "default_unit_weight_kg": 1.5,
    },
    "logistics": {
        "inbound_base_cents": 2500,
        "inbound_per_kg_cents": 85,
        "handling_per_unit_cents": 200,
        "risk_reserve_pct_of_proceeds": 0.05,
        "max_unit_weight_kg": 25.0,
    },
    "premium": {"default_pct": 0.18, "vat_pct": 0.0},
    "scoring": {
        "weights": {
            "roi": 0.25, "profit": 0.20, "velocity": 0.20,
            "valuation_confidence": 0.15, "identification_confidence": 0.10,
            "logistics": 0.10,
        },
        "roi_full_marks": 1.5,
        "profit_full_marks_eur": 1000,
        "logistics_full_marks_kg": 2.0,
    },
    "liquidity": {
        "default_sell_through_90d": 0.45,
        "max_sell_through": 0.95,
        "min_sell_through": 0.05,
        "seller_share": 0.35,
    },
    "valuation": {
        # New-to-used discount applied when the only evidence is a retail offer.
        # Calibrate per category once realised sales exist; keep conservative.
        "retail_to_resale": {
            "new": 0.85,
            "used_tested": 0.62,
            "used_untested": 0.48,
            "for_parts": 0.25,
            "unknown": 0.50,
        },
    },
    "regions": {
        "home": ["hu", "sk", "at", "cz", "de"],
        "extended": ["nl", "be", "pl", "it", "fr", "ro", "si", "hr"],
    },
    "increments": [
        [0, 1000, 500], [1000, 5000, 1000], [5000, 20000, 2500],
        [20000, 100000, 5000], [100000, 500000, 10000], [500000, None, 25000],
    ],
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass
class Settings:
    data: dict[str, Any]

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    @property
    def policy(self) -> dict[str, Any]:
        return self.data["policy"]

    def fee_pct(self, channel: str = "ebay_de") -> float:
        fees = self.data["fees"]
        channel_fee = fees.get(channel, fees["ebay_de"]).get("final_value_pct", 0.11)
        return float(channel_fee) + float(fees.get("payment_pct", 0.0))

    @property
    def home_regions(self) -> set[str]:
        return {c.lower() for c in self.data["regions"]["home"]}

    @property
    def allowed_regions(self) -> set[str]:
        return {c.lower() for c in self.data["regions"]["home"] + self.data["regions"]["extended"]}

    def bid_increment(self, euros: float) -> int:
        """Return the bid increment in cents for a price in euros."""
        for lo, hi, inc in self.data["increments"]:
            if euros >= lo and (hi is None or euros < hi):
                return int(inc)
        return 2500

    def round_bid_down(self, cents: int) -> int:
        if cents <= 0:
            return 0
        inc = max(1, self.bid_increment(cents / 100))
        return (cents // inc) * inc


@dataclass
class Config:
    settings: Settings
    targets: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, Any] = field(default_factory=dict)
    root: Path = ROOT

    @property
    def search_terms(self) -> list[dict[str, Any]]:
        return list(self.targets.get("search_terms", []))


def load_config(root: Path | None = None) -> Config:
    root = root or ROOT
    settings = deep_merge(DEFAULTS, load_yaml(root / "config" / "settings.yaml"))
    return Config(
        settings=Settings(settings),
        targets=load_yaml(root / "config" / "targets.yaml"),
        sources=load_yaml(root / "config" / "sources.yaml"),
        root=root,
    )
