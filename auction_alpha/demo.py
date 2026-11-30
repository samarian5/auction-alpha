"""Synthetic end-to-end demo.

Everything in this module is fabricated for testing the pipeline. It is never
mixed into live data: the payload is tagged ``mode: demo`` and the dashboard
shows a banner. Use ``auction-alpha demo`` only to verify an install.
"""
from __future__ import annotations

from datetime import timedelta

from .config import Config
from .models import Lot, Observation
from .pipeline import evaluate_lot
from .report import build_payload, write_dashboard
from .util import iso, utcnow


def _lot(idx: int, title: str, country: str, bid: int, qty: int, hours: float, **kw) -> Lot:
    now = utcnow()
    return Lot(
        source="demo",
        lot_id=f"demo:{idx}",
        external_id=str(idx),
        display_id=f"D-{idx:03d}",
        title=title,
        url="https://example.invalid/demo",
        description=kw.pop("description", ""),
        category_path=kw.pop("category_path", ["Demo"]),
        country=country,
        city="Demo City",
        current_bid_cents=bid * 100,
        next_bid_cents=bid * 100 + 500,
        quantity=qty,
        condition_raw=kw.pop("condition_raw", "NOT_CHECKED"),
        closing_at=iso(now + timedelta(hours=hours)),
        observed_at=iso(now),
        auction_name="Synthetic demo auction",
        **kw,
    )


def _obs(mpn: str, brand: str, title: str, price: float, kind: str, seller: str, days: int, condition: str = "used_tested", country: str = "de") -> Observation:
    when = iso(utcnow() - timedelta(days=days))
    return Observation(
        id=f"demo:{seller}:{mpn}:{days}",
        source="demo",
        kind=kind,
        title=title,
        price_cents=int(price * 100),
        mpn=mpn,
        brand=brand,
        condition=condition,
        country=country,
        seller_key=seller,
        observed_at=when,
        retrieved_at=when,
        verified=True,
        note="SYNTHETIC DEMO DATA",
    )


def demo_dataset() -> tuple[list[Lot], list[Observation]]:
    lots = [
        _lot(1, "Siemens SIMATIC S7-1200 CPU 1214C 6ES7214-1AG40-0XB0, 4 units", "de", 100, 4, 30,
             description="Four used CPUs, removed from service, untested. 6ES7214-1AG40-0XB0.", category_path=["Industrial", "Automation"]),
        _lot(2, "Fluke 179 True RMS Multimeter (6 pcs)", "at", 90, 6, 12,
             description="Six Fluke 179 multimeters with cases, used, untested.", category_path=["Tools", "Measuring instruments"]),
        _lot(3, "Pallet with various industrial components", "nl", 40, 1, 50,
             description="Mixed lot: contactors, relays, power supplies, some PLC parts. Various brands.", category_path=["Bulk trade", "Batches"]),
        _lot(4, "Mitutoyo 500-196-30 ABSOLUTE Digimatic caliper", "nl", 90, 10, 72,
             description="Ten calipers, unused in original packaging.", condition_raw="NEW", category_path=["Tools", "Measuring instruments"]),
        _lot(5, "Siemens S7-1200 PLC module", "de", 120, 1, 8,
             description="PLC module, exact order number not visible in photos.", category_path=["Industrial", "Automation"]),
        _lot(6, "Knipex 87 01 250 Cobra water pump pliers, 20 pcs", "cz", 60, 20, 40,
             description="Twenty Knipex Cobra 87 01 250 pliers, new.", condition_raw="NEW", category_path=["Tools", "Manual tools"]),
    ]
    obs: list[Observation] = []
    for seller, price, days in [("s1", 255, 8), ("s2", 240, 14), ("s3", 268, 21), ("s4", 232, 30), ("s5", 249, 45)]:
        obs.append(_obs("6ES7214-1AG40-0XB0", "Siemens", "Siemens CPU 1214C 6ES7214-1AG40-0XB0", price, "CONFIRMED_SALE", seller, days))
    for seller, price, days in [("f1", 205, 10), ("f2", 189, 18), ("f3", 219, 25), ("f4", 199, 33), ("f5", 210, 40)]:
        obs.append(_obs("179", "Fluke", "Fluke 179 multimeter", price, "CONFIRMED_SALE", seller, days))
    obs.append(_obs("500-196-30", "Mitutoyo", "Mitutoyo 500-196-30 caliper", 118, "CONFIRMED_SALE", "m1", 12, condition="new"))
    for seller, price, days in [("k1", 34, 9), ("k2", 38, 20), ("k3", 31, 30), ("k4", 36, 44), ("k5", 33, 60)]:
        obs.append(_obs("8701250", "Knipex", "Knipex Cobra 87 01 250", price, "CONFIRMED_SALE", seller, days, condition="new"))
    # An executable dealer quote for the Siemens lot (tier 1).
    obs.append(
        Observation(
            id="demo:quote:siemens", source="demo", kind="BUYBACK_QUOTE",
            title="Synthetic dealer quote for 4x CPU 1214C", price_cents=19000,
            mpn="6ES7214-1AG40-0XB0", brand="Siemens", condition="used_untested",
            quantity=4, seller_key="demo-dealer", observed_at=iso(utcnow() - timedelta(days=2)),
            retrieved_at=iso(utcnow() - timedelta(days=2)), verified=True, note="SYNTHETIC DEMO DATA",
        )
    )
    return lots, obs


def run_demo(cfg: Config, write: bool = True) -> dict:
    lots, obs = demo_dataset()
    now = utcnow()
    index: dict[str, list[Observation]] = {}
    from .runner import build_index

    index = build_index(obs)
    opps = []
    for lot in lots:
        opps += evaluate_lot(lot, index, cfg, now)
    opps.sort(key=lambda o: (o.score, o.profit_cents), reverse=True)
    payload = build_payload(cfg, opps, obs, now)
    payload["meta"]["mode"] = "demo"
    if write:
        write_dashboard(cfg.root, payload)
        (cfg.root / "docs/data/demo.json").write_text(
            __import__("json").dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    return payload
