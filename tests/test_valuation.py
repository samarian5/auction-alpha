from datetime import timedelta

from auction_alpha.config import DEFAULTS, Settings, deep_merge
from auction_alpha.evidence.matching import kish_ess, weighted_quantile
from auction_alpha.identify import identify
from auction_alpha.models import Lot, Observation
from auction_alpha.util import iso, utcnow
from auction_alpha.valuation import value_item


def settings() -> Settings:
    return Settings(deep_merge(DEFAULTS, {}))


def item(mpn="6ES7214-1AG40-0XB0", brand="Siemens", family="S7-1200", cond="used_untested"):
    return identify(
        Lot(source="t", lot_id="t:1", external_id="1", display_id="1",
            title=f"{brand} {family} {mpn}", url="", condition_raw=cond)
    )


def obs(mpn, price, kind="CONFIRMED_SALE", seller="s1", days=10, brand="Siemens", condition="used_untested"):
    when = iso(utcnow() - timedelta(days=days))
    return Observation(id=f"{seller}:{mpn}:{days}", source="test", kind=kind,
                       title=f"Siemens {mpn}", price_cents=price * 100, mpn=mpn, brand=brand,
                       condition=condition, country="de", seller_key=seller, observed_at=when, retrieved_at=when)


def test_weighted_quantile_basic():
    assert weighted_quantile([1, 2, 3], [1, 1, 1], 0.5) == 2
    assert weighted_quantile([10, 20], [9, 1], 0.5) < 15
    assert kish_ess([1, 1, 1, 1]) == 4


def test_five_clean_sales_produce_confident_tier2():
    i = item()
    rows = [obs("6ES7214-1AG40-0XB0", p, seller=f"s{n}") for n, p in enumerate([220, 240, 260, 230, 250])]
    v = value_item(i, rows, settings(), utcnow())
    assert v.tier == 2
    assert v.sample_size == 5
    assert v.sellers == 5
    assert v.p25_cents < v.p50_cents < v.p75_cents
    assert v.normal_cents == v.p50_cents
    assert v.confidence > 0.55
    assert all("Only" not in w for w in v.warnings)


def test_brand_conflict_is_excluded():
    i = item()
    rows = [Observation(id="x", source="test", kind="ACTIVE_ASK", title="Siemens PLC", price_cents=24000,
                        brand="ABB", condition="used_untested", country="de", seller_key="s", observed_at=iso(utcnow()))]
    v = value_item(i, rows, settings(), utcnow())
    assert v.tier == 7
    assert v.sample_size == 0


def test_active_asks_are_not_sales():
    i = item()
    rows = [obs("6ES7214-1AG40-0XB0", 300, kind="ACTIVE_ASK", seller=f"a{n}") for n in range(6)]
    v = value_item(i, rows, settings(), utcnow())
    assert v.tier == 4
    assert v.normal_cents < v.p50_cents  # asking prices are discounted
    assert any("active asking" in w for w in v.warnings)
    assert v.confidence < 0.45


def test_verified_buyback_sets_tier1():
    i = item()
    rows = [obs("6ES7214-1AG40-0XB0", 190, kind="BUYBACK_QUOTE", seller="dealer")]
    rows[0].verified = True
    v = value_item(i, rows, settings(), utcnow())
    assert v.tier == 1
    assert v.buyback_cents == 19000


def test_old_comparables_decay():
    i = item()
    rows = [obs("6ES7214-1AG40-0XB0", 250, seller=f"o{n}", days=400) for n in range(5)]
    v = value_item(i, rows, settings(), utcnow())
    assert any("days old" in w for w in v.warnings)
    assert v.confidence < 0.6
