from datetime import datetime, timezone

from auction_alpha.config import load_config
from auction_alpha.demo import demo_dataset
from auction_alpha.pipeline import evaluate_lot
from auction_alpha.runner import build_index


def run():
    cfg = load_config()
    lots, obs = demo_dataset()
    index = build_index(obs)
    opps = []
    for lot in lots:
        opps += evaluate_lot(lot, index, cfg, datetime.now(timezone.utc))
    return {o.lot.lot_id: o for o in opps}


def test_demo_produces_actionable_and_review():
    by_lot = run()
    actionable = [o for o in by_lot.values() if o.status == "ACTIONABLE"]
    review = [o for o in by_lot.values() if o.status == "NEEDS_REVIEW"]
    assert len(actionable) >= 2
    assert review, "the mixed/unknown lots must land in review"
    for o in actionable:
        assert o.gates == [], o.gates
        assert o.max_bid_cents > 0
        assert o.max_bid_cents <= o.max_bid_raw_cents
        assert o.profit_cents > 0


def test_mixed_lot_is_never_actionable():
    by_lot = run()
    mixed = by_lot["demo:3"]
    assert mixed.status == "NEEDS_REVIEW"
    assert any("mixed" in g for g in mixed.gates)


def test_no_evidence_is_discovery_not_invented_value():
    by_lot = run()
    unknown = by_lot["demo:5"]
    assert unknown.status == "DISCOVERY"
    assert unknown.max_bid_cents == 0
    assert unknown.profit_cents == 0
    assert unknown.net_proceeds_cents == 0


def test_unidentified_mixed_lot_stays_in_review():
    by_lot = run()
    mixed = by_lot["demo:3"]
    assert mixed.status == "NEEDS_REVIEW"


def test_ceiling_respects_min_profit():
    for o in run().values():
        if o.status == "ACTIONABLE":
            assert o.profit_cents >= 7500
