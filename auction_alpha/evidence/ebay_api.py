"""eBay Browse API — official active-listing connector.

The HTML search surface is disallowed by eBay's robots.txt, so this adapter uses
the documented Browse API instead (OAuth client-credentials, free developer
tier). It yields ACTIVE_ASK observations only: Browse never exposes sold prices.
Set ``EBAY_CLIENT_ID`` and ``EBAY_CLIENT_SECRET`` (repo secrets in Actions) to
enable it; without them the pipeline simply records no eBay evidence.
"""
from __future__ import annotations

import base64
import logging
import os
import re
import time
from typing import Any

import requests

from ..identify import extract_family, extract_mpns, find_brand
from ..models import Observation
from ..util import iso, utcnow

log = logging.getLogger(__name__)

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"


def _money(value: str | None) -> int | None:
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        return None


def parse_summaries(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for it in payload.get("itemSummaries") or []:
        price = _money((it.get("price") or {}).get("value"))
        if not price:
            continue
        rows.append(
            {
                "item_id": it.get("itemId") or "",
                "title": (it.get("title") or "")[:200],
                "price_cents": price,
                "condition": (it.get("condition") or "").lower(),
                "url": it.get("itemWebUrl") or "",
                "seller": ((it.get("seller") or {}).get("username") or ""),
                "location": (it.get("itemLocation") or {}).get("country") or "",
                "buying_options": it.get("buyingOptions") or [],
            }
        )
    return rows


class EbayBrowseAdapter:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        marketplace: str = "EBAY_DE",
        timeout: int = 20,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.marketplace = marketplace
        self.timeout = timeout
        self._token: str | None = None
        self._token_expiry = 0.0

    @classmethod
    def from_env(cls) -> "EbayBrowseAdapter | None":
        cid = os.environ.get("EBAY_CLIENT_ID", "").strip()
        secret = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
        if not cid or not secret:
            return None
        return cls(cid, secret, os.environ.get("EBAY_MARKETPLACE_ID", "EBAY_DE"))

    def token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        resp = requests.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        self._token = data["access_token"]
        self._token_expiry = time.time() + int(data.get("expires_in", 7200))
        return self._token

    def search(self, query: str, limit: int = 50) -> dict[str, Any]:
        resp = requests.get(
            SEARCH_URL,
            headers={
                "Authorization": f"Bearer {self.token()}",
                "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
                "Accept": "application/json",
            },
            params={"q": query, "limit": min(200, max(1, limit)), "sort": "price"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def observations(self, query: str, limit: int = 40) -> list[Observation]:
        try:
            payload = self.search(query, limit=limit)
        except Exception as exc:  # noqa: BLE001
            log.warning("eBay Browse failed for %r: %s", query, exc)
            return []
        now = iso(utcnow())
        day = now[:10]
        brand = find_brand(query)[0]
        out: list[Observation] = []
        for row in parse_summaries(payload):
            if "AUCTION" in row["buying_options"] and "FIXED_PRICE" not in row["buying_options"]:
                continue  # an open auction is not a retail ask
            title = row["title"]
            if brand and brand.lower() not in title.lower():
                # Browse is fuzzy; keep only titles that actually name the brand.
                if not re.search(r"\b" + re.escape(brand.split()[0]) + r"\b", title, re.I):
                    continue
            mpns = extract_mpns(title, brand) if brand else []
            out.append(
                Observation(
                    id=f"ebay_browse:{row['item_id'] or re.sub(r'[^a-z0-9]+', '', title.lower())[:24]}:{day}",
                    source="ebay_browse",
                    kind="ACTIVE_ASK",
                    title=title,
                    price_cents=row["price_cents"],
                    currency="EUR",
                    mpn=mpns[0] if mpns else None,
                    brand=brand,
                    family=extract_family(title, brand) if brand else "",
                    condition=row["condition"] or "used_untested",
                    country=(row["location"] or "de").lower()[:2],
                    seller_key=row["seller"],
                    url=row["url"],
                    observed_at=now,
                    retrieved_at=now,
                    verified=False,
                    note="eBay Browse API active listing (asking price)",
                    raw=row,
                )
            )
        return out
