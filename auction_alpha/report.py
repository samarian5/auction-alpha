"""Dashboard payload and static export.

The UI is a static page that reads ``docs/data/opportunities.json``. No server,
no build step, so GitHub Pages can host it and a scheduled Action can update it.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .config import Config
from .models import Lot, Observation, Opportunity
from .util import iso, norm_mpn, parse_iso

MODEL_VERSION = "0.1.0"


def _hours_left(closing: str | None, now: datetime) -> float | None:
    dt = parse_iso(closing)
    if not dt:
        return None
    return round((dt - now).total_seconds() / 3600, 1)


def _evidence_for(opp: Opportunity, observations: list[Observation], limit: int = 6) -> list[dict]:
    items = [f.item for f in opp.items]
    out: dict[str, dict] = {}
    for obs in observations:
        for item in items:
            if item.mpn and obs.mpn and norm_mpn(item.mpn) == norm_mpn(obs.mpn):
                out[obs.id] = {
                    "id": obs.id, "source": obs.source, "kind": obs.kind, "title": obs.title[:120],
                    "price": round(obs.unit_cents / 100, 2), "currency": obs.currency,
                    "condition": obs.condition, "country": obs.country, "date": obs.observed_at,
                    "url": obs.url, "verified": obs.verified,
                }
            elif item.brand and obs.brand and item.brand.lower() == obs.brand.lower():
                out.setdefault(obs.id, {
                    "id": obs.id, "source": obs.source, "kind": obs.kind, "title": obs.title[:120],
                    "price": round(obs.unit_cents / 100, 2), "currency": obs.currency,
                    "condition": obs.condition, "country": obs.country, "date": obs.observed_at,
                    "url": obs.url, "verified": obs.verified,
                })
    kind_order = {"BUYBACK_QUOTE": 0, "CONFIRMED_SALE": 1, "CONFIRMED_HAMMER": 2, "ACTIVE_ASK": 3, "RETAIL_OFFER": 4}
    return sorted(out.values(), key=lambda r: (kind_order.get(r["kind"], 9), -r["price"]))[:limit]


def _opp_row(opp: Opportunity, observations: list[Observation], now: datetime) -> dict:
    item = opp.items[0].item if opp.items else None
    fc = opp.items[0] if opp.items else None
    views = fc.views.to_dict() if fc else {}
    return {
        "id": opp.id,
        "status": opp.status,
        "strategy": opp.strategy,
        "score": opp.score,
        "title": opp.lot.title,
        "url": opp.lot.url,
        "source": opp.lot.source,
        "country": opp.lot.country,
        "city": opp.lot.city,
        "auction": opp.lot.auction_name,
        "auction_id": opp.lot.auction_id,
        "closing_at": opp.lot.closing_at,
        "hours_left": _hours_left(opp.lot.closing_at, now),
        "current_bid": round((opp.lot.current_bid_cents or 0) / 100, 2),
        "next_bid": round(opp.lot.next_bid_cents / 100, 2) if opp.lot.next_bid_cents else None,
        "max_bid": round(opp.max_bid_cents / 100, 2),
        "max_bid_raw": round(opp.max_bid_raw_cents / 100, 2),
        "profit": round(opp.profit_cents / 100, 2),
        "roi": opp.roi,
        "headroom": opp.headroom_pct,
        "confidence": opp.valuation_confidence,
        "identification_confidence": opp.identification_confidence,
        "score_parts": {
            "valuation": opp.valuation_confidence,
            "identification": opp.identification_confidence,
            "velocity": opp.velocity_score,
            "logistics": opp.logistics_score,
        },
        "quantity": (fc.sellable_units if fc else 1),
        "condition": item.condition if item else "unknown",
        "product": item.to_dict() if item else {},
        "views": views,
        "costs": opp.costs.to_dict(),
        "net_proceeds": round(opp.net_proceeds_cents / 100, 2),
        "scenarios": [s.__dict__ | {"profit": round(s.profit_cents / 100, 2), "net_proceeds": round(s.net_proceeds_cents / 100, 2)} for s in opp.scenarios],
        "sell_through": fc.sell_through_90d if fc else None,
        "demand_ratio": fc.demand_ratio if fc else None,
        "evidence_count": opp.evidence_count,
        "evidence": _evidence_for(opp, observations),
        "gates": opp.gates,
        "warnings": opp.warnings,
        "reasons": opp.reasons,
        "images": opp.lot.images[:4],
        "auction_name": opp.lot.auction_name,
        "category": " / ".join(opp.lot.category_path) if opp.lot.category_path else "",
        "computed_at": opp.computed_at,
    }


def build_payload(cfg: Config, opportunities: list[Opportunity], observations: list[Observation], now: datetime) -> dict:
    rows = [_opp_row(o, observations, now) for o in opportunities]
    total = len(rows)
    rows = rows[:400]
    status_counts: dict[str, int] = {}
    for r in rows:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
    actionable = [r for r in rows if r["status"] == "ACTIONABLE"]
    sources: dict[str, int] = {}
    for r in rows:
        sources[r["source"]] = sources.get(r["source"], 0) + 1
    auctions = {o.lot.auction_id or o.lot.auction_name for o in opportunities if o.lot.auction_id or o.lot.auction_name}
    confidences = [r["confidence"] for r in rows if r["confidence"]]
    return {
        "meta": {
            "generated_at": iso(now),
            "model_version": MODEL_VERSION,
            "currency": "EUR",
            "horizon_days": 90,
            "target_roi": cfg.settings.policy["target_roi"],
            "min_profit_eur": cfg.settings.policy["min_profit_eur"],
            "premium_pct": cfg.settings["premium"]["default_pct"],
            "vat_pct": cfg.settings["premium"]["vat_pct"],
            "evidence_policy": "ACTIONABLE requires confirmed sale or verified buyer quote",
        },
        "stats": {
            "lots": total,
            "shown": len(rows),
            "actionable": len(actionable),
            "review": status_counts.get("NEEDS_REVIEW", 0),
            "watching": status_counts.get("WATCHING", 0),
            "valued": status_counts.get("VALUED", 0),
            "discovery": status_counts.get("DISCOVERY", 0),
            "rejected": status_counts.get("REJECTED", 0),
            "capital_at_ceilings": round(sum(r["max_bid"] for r in actionable), 2),
            "expected_profit": round(sum(r["profit"] for r in actionable), 2),
            "median_confidence": round(statistics.median(confidences), 3) if confidences else 0.0,
            "status_counts": status_counts,
            "sources": sources,
            "auctions": len(auctions),
        },
        "opportunities": rows,
    }


def write_dashboard(root: Path, payload: dict) -> None:
    data_dir = root / "docs" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "opportunities.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {k: payload[k] for k in ("meta", "stats")}
    summary["top"] = [
        {k: r[k] for k in ("id", "title", "max_bid", "profit", "roi", "score", "status", "closing_at")}
        for r in payload["opportunities"][:10]
    ]
    (data_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")


def digest_markdown(payload: dict, limit: int = 10) -> str:
    s = payload["stats"]
    lines = [
        f"# Auction Alpha — {payload['meta']['generated_at'][:16].replace('T', ' ')} UTC",
        "",
        f"{s['lots']} lots evaluated · **{s['actionable']} actionable** · {s['review']} need review · {s['watching']} watching",
        "",
    ]
    for i, r in enumerate(payload["opportunities"][:limit], 1):
        lines.append(
            f"{i}. **{r['title'][:80]}** — {r['status']} · score {r['score']:.0f} · "
            f"bid €{r['current_bid']:.0f} → ceiling €{r['max_bid']:.0f} · "
            f"profit €{r['profit']:.0f} ({r['roi']:.0%}) · conf {r['confidence']:.0%}"
        )
        if r["warnings"]:
            lines.append(f"   - {'; '.join(r['warnings'][:2])}")
        lines.append(f"   - {r['url']}")
    return "\n".join(lines) + "\n"
