"""Run orchestration: scan → persist → evaluate → report.

Durable state is append-only JSONL under ``data/`` so every dashboard number can
be rebuilt from source evidence and a git checkout.
"""
from __future__ import annotations

import csv
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .evidence.ebay import EbayAdapter
from .evidence.manual import load_comps, load_quotes
from .ingest import HttpClient, TbaAdapter
from .models import IdentifiedItem, Lot, Observation, Opportunity
from .pipeline import evaluate_lot
from .report import build_payload, write_dashboard
from .store import Store
from .util import iso, norm_mpn, parse_iso, sha1, utcnow

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# persistence helpers
# ---------------------------------------------------------------------------
def _append_jsonl(path: Path, rows: list[dict], key_fields: tuple[str, ...]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    if path.exists():
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                seen.add(sha1(*(row.get(k) for k in key_fields)))
    added = 0
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            key = sha1(*(row.get(k) for k in key_fields))
            if key in seen:
                continue
            seen.add(key)
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            added += 1
    return added


def snapshot_path(root: Path, now: datetime) -> Path:
    return root / "data/snapshots" / f"lots-{now:%Y-%m}.jsonl"


def observation_path(root: Path, now: datetime) -> Path:
    return root / "data/observations" / f"obs-{now:%Y-%m}.jsonl"


def load_latest_lots(root: Path) -> list[Lot]:
    latest: dict[str, Lot] = {}
    for path in sorted((root / "data/snapshots").glob("lots-*.jsonl")):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                lot = Lot(**{k: v for k, v in row.items() if k in Lot.__dataclass_fields__})
                prev = latest.get(lot.lot_id)
                if prev is None or (lot.observed_at or "") >= (prev.observed_at or ""):
                    latest[lot.lot_id] = lot

    # Troostwijk, Surplex and Vavato mirror one inventory. Keep a single
    # canonical row per platform lot id so the dashboard does not triple-count.
    rank = {"troostwijk": 0, "surplex": 1, "vavato": 2}
    canonical: dict[str, Lot] = {}
    for lot in latest.values():
        key = lot.external_id or lot.lot_id
        cur = canonical.get(key)
        if cur is None or rank.get(lot.source, 9) < rank.get(cur.source, 9):
            canonical[key] = lot
    return list(canonical.values())


def load_observations(root: Path) -> list[Observation]:
    out: dict[str, Observation] = {}
    for path in sorted((root / "data/observations").glob("obs-*.jsonl")):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                obs = Observation(**{k: v for k, v in row.items() if k in Observation.__dataclass_fields__})
                out[obs.id] = obs
    for path in (root / "data/seed/comps.csv", root / "data/seed/quotes.csv"):
        loader = load_comps if path.name == "comps.csv" else load_quotes
        for obs in loader(path):
            out[obs.id] = obs
    return list(out.values())


def load_overrides(root: Path) -> dict[str, IdentifiedItem]:
    path = root / "data/seed/lot_items.csv"
    if not path.exists():
        return {}
    out: dict[str, IdentifiedItem] = {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            lot_id = (row.get("lot_id") or "").strip()
            if not lot_id:
                continue
            qty = int(row.get("quantity") or 1)
            out[lot_id] = IdentifiedItem(
                brand=(row.get("brand") or "").strip(),
                family=(row.get("family") or "").strip(),
                mpn=(row.get("mpn") or "").strip() or None,
                quantity_min=qty,
                quantity_max=qty,
                condition=(row.get("condition") or "unknown").strip(),
                identity_confidence=0.97,
                evidence=["manual lot review"],
                category=(row.get("category") or "").strip(),
            )
    return out


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------
def _relevant(lot: Lot, terms: list[dict]) -> bool:
    text = (lot.title + " " + lot.description).lower()
    for row in terms:
        term = (row.get("term") or "").lower()
        if term and term in text:
            return True
        for token in term.replace("-", " ").split():
            if len(token) >= 4 and token in text:
                return True
    return False


def scan(
    cfg: Config,
    sources: list[str] | None = None,
    max_pages: int = 2,
    max_details: int = 120,
    max_lots: int = 400,
    days_ahead: int = 21,
    with_details: bool = True,
    full: bool = False,
    max_auctions: int = 200,
    pages_per_auction: int = 1,
    include_categories: bool = True,
    all_regions: bool = False,
    max_bid_eur: int | None = None,
    budget_min: float | None = None,
) -> dict:
    now = utcnow()
    client = HttpClient(cache_dir=cfg.root / "data/cache", min_interval=1.0, ttl_seconds=900)
    configured = cfg.sources.get("sources", {})
    chosen = [s for s in configured if configured[s].get("enabled") and (not sources or s in sources)]
    all_lots: list[Lot] = []
    stats: dict[str, dict] = {}
    seen_ids: set[str] = set()
    seen_external: set[str] = set()

    for name in chosen:
        conf = configured[name]
        adapter = TbaAdapter(
            source=name,
            base_url=conf["base_url"],
            locale=conf.get("locale", "en"),
            client=client,
            allow_search=bool(conf.get("allow_search", False)),
        )
        try:
            if full:
                rows = adapter.discover_all(
                    max_auctions=max_auctions,
                    max_pages_per_auction=pages_per_auction,
                    max_lots_per_auction=max_lots,
                    max_lots=max_lots,
                    category_targets=cfg.targets.get("category_targets", []),
                    max_pages_per_category=max_pages,
                    include_categories=include_categories,
                    budget_s=None if not budget_min else budget_min * 60,
                )
            else:
                rows = adapter.discover(cfg.targets.get("category_targets", []), max_pages=max_pages, max_lots=max_lots)
        except Exception as exc:  # noqa: BLE001
            log.error("%s discovery failed: %s", name, exc)
            stats[name] = {"error": str(exc), "lots": 0}
            continue

        kept = 0
        details = 0
        for row in rows:
            try:
                lot = adapter.to_lot(row)
            except Exception:
                continue
            if lot.lot_id in seen_ids:
                continue
            if lot.external_id and lot.external_id in seen_external:
                continue
            closing = parse_iso(lot.closing_at)
            if days_ahead and closing and (closing - now).total_seconds() > days_ahead * 86400:
                continue
            if closing and closing < now:
                continue
            if (not all_regions) and lot.country and lot.country not in cfg.settings.allowed_regions:
                continue
            bid_cap = (max_bid_eur if max_bid_eur is not None else cfg.targets.get("defaults", {}).get("max_bid_eur", 3000)) * 100
            if bid_cap and (lot.current_bid_cents or 0) > bid_cap:
                continue
            seen_ids.add(lot.lot_id)
            if lot.external_id:
                seen_external.add(lot.external_id)
            kept += 1
            if with_details and details < max_details and _relevant(lot, cfg.search_terms):
                try:
                    detail = adapter.fetch_detail(lot.url.rsplit("/l/", 1)[-1])
                    lot = adapter.to_lot(row, detail)
                    details += 1
                except Exception as exc:  # noqa: BLE001
                    log.debug("detail failed %s: %s", lot.lot_id, exc)
            all_lots.append(lot)
        stats[name] = {"lots": kept, "details": details, "requests": client.stats["requests"]}

    added = _append_jsonl(snapshot_path(cfg.root, now), [l.to_dict() for l in all_lots], ("lot_id", "raw_hash"))
    stats["_total"] = {"lots": len(all_lots), "new_snapshots": added, "http": client.stats}
    log.info("scan complete: %s", json.dumps(stats["_total"]))
    return {"lots": all_lots, "stats": stats, "generated_at": iso(now)}

# ---------------------------------------------------------------------------
# market evidence
# ---------------------------------------------------------------------------
def refresh_ebay(cfg: Config, queries: list[str], pages: int = 1, limit_per_query: int = 30) -> list[Observation]:
    """Prefer the official Browse API; fall back to the polite HTML adapter."""
    from .evidence.ebay_api import EbayBrowseAdapter

    api = EbayBrowseAdapter.from_env()
    if api:
        out: list[Observation] = []
        for q in queries:
            out += api.observations(q, limit=limit_per_query)
        log.info("eBay Browse API: %s observations across %s queries", len(out), len(queries))
        return out

    client = HttpClient(cache_dir=cfg.root / "data/cache", min_interval=2.0, ttl_seconds=1800)
    adapter = EbayAdapter(client)
    out = []
    for q in queries:
        try:
            out += adapter.observations(q, pages=pages, limit=limit_per_query)
        except Exception as exc:  # noqa: BLE001
            log.warning("eBay query failed %s: %s", q, exc)
    return out


def refresh_retail(
    cfg: Config,
    queries: list[tuple[str, str, str | None, str]],
    limit_per_query: int = 4,
) -> list[Observation]:
    """Fetch distributor replacement prices for (query, brand, mpn, family) tuples."""
    from .evidence.retail import ReicheltAdapter

    client = HttpClient(cache_dir=cfg.root / "data/cache", min_interval=1.5, ttl_seconds=21600)
    adapter = ReicheltAdapter(client)
    out: list[Observation] = []
    for query, brand, mpn, family in queries:
        if not brand:
            continue
        try:
            out += adapter.observations(query, brand=brand, mpn=mpn, family=family, limit=limit_per_query)
        except Exception as exc:  # noqa: BLE001
            log.warning("retail query failed %s: %s", query, exc)
    return out


def retail_queries(lots: list[Lot], limit: int = 15) -> list[tuple[str, str, str | None, str]]:
    """Build deduplicated replacement-price queries, best retail coverage first."""
    from .identify import identify, search_query

    # Brands Reichelt actually stocks. Everything else is still tried, later.
    priority = {
        "fluke": 0, "knipex": 1, "wera": 2, "makita": 3, "bosch professional": 3,
        "bosch": 4, "metabo": 4, "hilti": 5, "gedore": 5, "dewalt": 6,
        "siemens": 6, "schneider electric": 7, "abb": 7, "omron": 7, "sick": 7,
        "festo": 7, "phoenix contact": 7, "wago": 7, "mitutoyo": 8,
    }
    candidates = []
    seen: set[str] = set()
    for lot in lots:
        item = identify(lot)
        if not item.brand or not (item.mpn or item.family):
            continue
        q = search_query(item)
        if not q or q.lower() in seen:
            continue
        seen.add(q.lower())
        rank = priority.get(item.brand.lower(), 9)
        candidates.append((rank, 0 if item.mpn else 1, q, item.brand, item.mpn, item.family))
    candidates.sort(key=lambda c: (c[0], c[1]))
    return [(q, brand, mpn, family) for _, _, q, brand, mpn, family in candidates[:limit]]


# ---------------------------------------------------------------------------
# evaluate + report
# ---------------------------------------------------------------------------
def build_index(observations: list[Observation]) -> dict[str, list[Observation]]:
    index: dict[str, list[Observation]] = defaultdict(list)
    for o in observations:
        if o.mpn:
            index["mpn:" + norm_mpn(o.mpn)].append(o)
        if o.brand:
            index["brand:" + o.brand.lower()].append(o)
    return dict(index)


def evaluate(cfg: Config, lots: list[Lot] | None = None, write: bool = True) -> dict:
    now = utcnow()
    lots = lots if lots is not None else load_latest_lots(cfg.root)
    observations = load_observations(cfg.root)
    overrides = load_overrides(cfg.root)
    index = build_index(observations)

    opps: list[Opportunity] = []
    for lot in lots:
        try:
            opps += evaluate_lot(lot, index, cfg, now, overrides)
        except Exception as exc:  # noqa: BLE001
            log.exception("evaluation failed for %s: %s", lot.lot_id, exc)
    # hide lots whose auction already closed
    live: list[Opportunity] = []
    for o in opps:
        closing = parse_iso(o.lot.closing_at)
        if closing and closing < now:
            o.status = "EXPIRED"
            continue
        live.append(o)
    live.sort(key=lambda o: (o.score, o.profit_cents), reverse=True)

    payload = build_payload(cfg, live, observations, now)
    if write:
        write_dashboard(cfg.root, payload)
        store = Store(cfg.root / "data/auction_alpha.sqlite")
        for lot in lots:
            store.upsert_lot(lot)
        for obs in observations:
            store.insert_observation(obs)
        store.save_opportunities(live)
        store.commit()
        store.close()
    return payload
