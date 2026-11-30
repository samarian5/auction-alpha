"""SQLite persistence.

Lots, snapshots and observations are append-only JSONL in ``data/`` — that is
the durable, git-friendly source of truth. SQLite is rebuilt from them and used
for querying, the API and the dashboard export.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .models import Lot, Observation, Opportunity

SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (
  lot_id TEXT PRIMARY KEY, source TEXT, external_id TEXT, display_id TEXT,
  title TEXT, url TEXT, description TEXT, category TEXT, country TEXT, city TEXT,
  currency TEXT, current_bid_cents INTEGER, next_bid_cents INTEGER,
  closing_at TEXT, quantity INTEGER, condition_raw TEXT, images TEXT,
  auction_name TEXT, observed_at TEXT, raw_hash TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS lot_snapshots (
  lot_id TEXT, observed_at TEXT, raw_hash TEXT, current_bid_cents INTEGER,
  bids_count INTEGER, payload TEXT, PRIMARY KEY (lot_id, raw_hash)
);
CREATE TABLE IF NOT EXISTS observations (
  id TEXT PRIMARY KEY, source TEXT, kind TEXT, title TEXT, price_cents INTEGER,
  mpn TEXT, brand TEXT, condition TEXT, country TEXT, observed_at TEXT,
  sold_badge INTEGER, url TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS opportunities (
  id TEXT PRIMARY KEY, lot_id TEXT, status TEXT, strategy TEXT, score REAL,
  profit_cents INTEGER, roi REAL, max_bid_cents INTEGER, next_bid_cents INTEGER,
  valuation_confidence REAL, identity_confidence REAL, computed_at TEXT, payload TEXT
);
CREATE INDEX IF NOT EXISTS idx_opp_status ON opportunities(status, score DESC);
CREATE INDEX IF NOT EXISTS idx_obs_mpn ON observations(mpn);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT,
  lots_seen INTEGER, lots_new INTEGER, opportunities INTEGER, note TEXT
);
"""


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    # -- writes ----------------------------------------------------------
    def upsert_lot(self, lot: Lot) -> None:
        d = lot.to_dict()
        self.conn.execute(
            """INSERT INTO lots (lot_id, source, external_id, display_id, title, url, description,
                 category, country, city, currency, current_bid_cents, next_bid_cents, closing_at,
                 quantity, condition_raw, images, auction_name, observed_at, raw_hash, payload)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(lot_id) DO UPDATE SET
                 title=excluded.title, description=excluded.description, current_bid_cents=excluded.current_bid_cents,
                 next_bid_cents=excluded.next_bid_cents, closing_at=excluded.closing_at, observed_at=excluded.observed_at,
                 raw_hash=excluded.raw_hash, payload=excluded.payload""",
            (
                lot.lot_id, lot.source, lot.external_id, lot.display_id, lot.title, lot.url, lot.description,
                " / ".join(lot.category_path), lot.country, lot.city, lot.currency, lot.current_bid_cents,
                lot.next_bid_cents, lot.closing_at, lot.quantity, lot.condition_raw,
                json.dumps(lot.images), lot.auction_name, lot.observed_at, lot.raw_hash, json.dumps(d),
            ),
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO lot_snapshots (lot_id, observed_at, raw_hash, current_bid_cents, bids_count, payload) VALUES (?,?,?,?,?,?)",
            (lot.lot_id, lot.observed_at, lot.raw_hash, lot.current_bid_cents, lot.bids_count, json.dumps(d)),
        )

    def insert_observation(self, obs: Observation) -> None:
        self.conn.execute(
            """INSERT OR IGNORE INTO observations (id, source, kind, title, price_cents, mpn, brand,
                 condition, country, observed_at, sold_badge, url, payload) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                obs.id, obs.source, obs.kind, obs.title, obs.price_cents, obs.mpn, obs.brand,
                obs.condition, obs.country, obs.observed_at, obs.sold_badge, obs.url, json.dumps(obs.to_dict()),
            ),
        )

    def save_opportunities(self, opps: list[Opportunity]) -> None:
        for o in opps:
            self.conn.execute(
                """INSERT OR REPLACE INTO opportunities (id, lot_id, status, strategy, score, profit_cents, roi,
                     max_bid_cents, next_bid_cents, valuation_confidence, identity_confidence, computed_at, payload)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    o.id, o.lot.lot_id, o.status, o.strategy, o.score, o.profit_cents, o.roi,
                    o.max_bid_cents, o.next_bid_cents, o.valuation_confidence, o.identification_confidence,
                    o.computed_at, json.dumps(o.to_dict()),
                ),
            )

    def commit(self) -> None:
        self.conn.commit()

    # -- reads -----------------------------------------------------------
    def lots(self, limit: int = 200, status: str | None = None) -> list[dict]:
        q = "SELECT payload FROM lots ORDER BY closing_at ASC LIMIT ?"
        return [json.loads(r["payload"]) for r in self.conn.execute(q, (limit,))]

    def opportunities(self, limit: int = 200, status: str | None = None) -> list[dict]:
        if status:
            rows = self.conn.execute(
                "SELECT payload FROM opportunities WHERE status=? ORDER BY score DESC LIMIT ?", (status, limit)
            )
        else:
            rows = self.conn.execute("SELECT payload FROM opportunities ORDER BY score DESC LIMIT ?", (limit,))
        return [json.loads(r["payload"]) for r in rows]

    def stats(self) -> dict:
        c = self.conn
        return {
            "lots": c.execute("SELECT COUNT(*) FROM lots").fetchone()[0],
            "snapshots": c.execute("SELECT COUNT(*) FROM lot_snapshots").fetchone()[0],
            "observations": c.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
            "opportunities": c.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0],
        }
