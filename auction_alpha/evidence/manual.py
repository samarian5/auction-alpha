"""Manual comparable sales and dealer quotes.

Two tiny CSVs are the highest-value evidence in the system because a human has
checked them. Sold prices are Tier 2; buyer quotes are Tier 1. Both are
append-only by convention and keyed by a stable hash so re-imports are
idempotent.
"""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Iterable

from ..identify import find_brand
from ..models import Observation
from ..util import norm_mpn, sha1

log = logging.getLogger(__name__)

COMPS_FIELDS = ["date", "mpn", "brand", "title", "price_eur", "condition", "country", "seller", "url", "verified", "note"]
QUOTE_FIELDS = ["date", "mpn", "brand", "buyer", "price_eur", "quantity", "condition", "expires", "url", "verified", "note"]


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return [row for row in csv.DictReader(fh) if any((v or "").strip() for v in row.values())]


def _price_cents(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        return int(round(float(str(raw).replace(",", ".").strip()) * 100))
    except ValueError:
        return None


def load_comps(path: Path) -> list[Observation]:
    out: list[Observation] = []
    for row in _read(path):
        cents = _price_cents(row.get("price_eur"))
        if cents is None or cents <= 0:
            continue
        title = (row.get("title") or "").strip()
        brand = (row.get("brand") or "").strip() or find_brand(title)[0]
        mpn = (row.get("mpn") or "").strip() or None
        seller = (row.get("seller") or "unknown").strip()
        date = (row.get("date") or "").strip()
        obs_id = "manual:" + sha1(mpn or title, seller, cents, date)[:20]
        out.append(
            Observation(
                id=obs_id,
                source="manual",
                kind="CONFIRMED_SALE",
                title=title,
                price_cents=cents,
                mpn=mpn,
                brand=brand,
                condition=(row.get("condition") or "unknown").strip().lower(),
                country=(row.get("country") or "").strip().lower(),
                seller_key=seller,
                url=(row.get("url") or "").strip(),
                observed_at=date,
                retrieved_at=date,
                verified=(row.get("verified") or "").strip().lower() in {"1", "true", "yes", "y"},
                note=(row.get("note") or "").strip(),
            )
        )
    return out


def load_quotes(path: Path) -> list[Observation]:
    out: list[Observation] = []
    for row in _read(path):
        cents = _price_cents(row.get("price_eur"))
        if cents is None or cents <= 0:
            continue
        mpn = (row.get("mpn") or "").strip() or None
        brand = (row.get("brand") or "").strip() or find_brand(row.get("buyer") or "")[0]
        date = (row.get("date") or "").strip()
        buyer = (row.get("buyer") or "").strip()
        qty = int(row.get("quantity") or 1)
        obs_id = "quote:" + sha1(mpn or buyer, buyer, cents, date, qty)[:20]
        note = (row.get("note") or "").strip()
        expires = (row.get("expires") or "").strip()
        if expires:
            note = f"{note} expires={expires}".strip()
        out.append(
            Observation(
                id=obs_id,
                source="dealer_quote",
                kind="BUYBACK_QUOTE",
                title=f"{buyer} quote" + (f" for {mpn}" if mpn else ""),
                price_cents=cents,
                mpn=mpn,
                brand=brand,
                condition=(row.get("condition") or "unknown").strip().lower(),
                quantity=max(1, qty),
                country="",
                seller_key=buyer,
                url=(row.get("url") or "").strip(),
                observed_at=date,
                retrieved_at=date,
                verified=(row.get("verified") or "").strip().lower() in {"1", "true", "yes", "y"},
                note=note,
            )
        )
    return out


def seed_files(root: Path) -> list[Path]:
    return [root / "data/seed/comps.csv", root / "data/seed/quotes.csv"]
