"""Adapter for the shared TBA/Titan auction platform.

Troostwijk, Surplex and Vavato are the same Next.js application. Pages are
server-rendered with a ``__NEXT_DATA__`` JSON blob, so no browser is needed.

Discovery uses category pages (``/en/c/...``) and auction pages (``/en/a/...``).
``robots.txt`` disallows ``*/search*`` on all three hosts, so the search endpoint
is deliberately NOT used by default. Set ``allow_search=true`` only if you have
permission from the operator.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import timezone
from typing import Any, Iterable
from urllib.parse import urlencode, urljoin

from ..models import Lot
from ..util import from_epoch, html_to_text, iso, norm_text, parse_money_cents, sha1, utcnow
from .base import HttpClient

log = logging.getLogger(__name__)

NEXT_RE = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)


class TbaAdapter:
    """One adapter, three storefronts."""

    def __init__(
        self,
        source: str,
        base_url: str,
        locale: str = "en",
        client: HttpClient | None = None,
        allow_search: bool = False,
    ) -> None:
        self.source = source
        self.base_url = base_url.rstrip("/")
        self.locale = locale
        self.client = client or HttpClient()
        self.allow_search = allow_search
        self._menu: list[dict[str, Any]] | None = None

    # -- parsing ---------------------------------------------------------
    def _next_data(self, url: str, ttl: int | None = 1800) -> dict[str, Any]:
        html = self.client.get(url, ttl=ttl)
        m = NEXT_RE.search(html)
        if not m:
            raise ValueError(f"no __NEXT_DATA__ at {url}")
        return json.loads(m.group(1))

    def menu(self) -> list[dict[str, Any]]:
        if self._menu is None:
            data = self._next_data(f"{self.base_url}/{self.locale}/auctions", ttl=6 * 3600)
            self._menu = data["props"]["pageProps"].get("menuCategories", [])
        return self._menu

    def flatten_categories(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []

        def walk(nodes: Iterable[dict], parents: list[str]) -> None:
            for node in nodes:
                path = parents + [node.get("title", "")]
                slug = (node.get("slug") or "").split("?")[0]
                out.append({"title": node.get("title", ""), "slug": slug, "path": path})
                walk(node.get("children") or [], path)

        walk(self.menu(), [])
        return out

    def find_categories(self, wanted: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Match configured category targets by title, optionally within a parent."""
        cats = self.flatten_categories()
        matched: list[dict[str, Any]] = []
        seen: set[str] = set()
        for want in wanted:
            title = norm_text(want.get("title", ""))
            within = norm_text(want.get("within", ""))
            for cat in cats:
                if norm_text(cat["title"]) != title:
                    continue
                if within and within not in norm_text(" / ".join(cat["path"][:-1])):
                    continue
                if cat["slug"] in seen:
                    continue
                seen.add(cat["slug"])
                matched.append(cat)
        return matched

    # -- listing ---------------------------------------------------------
    def category_page(self, slug: str, page: int = 1) -> tuple[list[dict], int | None]:
        # robots.txt allows /c/ paths with sorting/page; it blocks filter params.
        url = f"{self.base_url}/{self.locale}/c/{slug}?{urlencode({'sorting': 'END_DATE_ASC', 'page': page})}"
        data = self._next_data(url, ttl=900)
        props = data["props"]["pageProps"]
        listing = props.get("lotsData") or {}
        results = listing.get("results") or listing.get("lots") or []
        total = listing.get("totalSize") or listing.get("total") or props.get("totalSize")
        return results, total

    def auction_page(self, slug: str, page: int = 1) -> tuple[list[dict], int | None]:
        url = f"{self.base_url}/{self.locale}/a/{slug}?{urlencode({'page': page})}"
        data = self._next_data(url, ttl=900)
        props = data["props"]["pageProps"]
        listing = props.get("auctionListing") or {}
        ip = listing.get("initialPage") or {}
        results = ip.get("items") or []
        total = ip.get("totalCount")
        return results, total

    def list_auctions(self, max_pages: int = 20, max_auctions: int = 1000) -> list[dict[str, Any]]:
        """Every live auction on the host (paginated, robots-allowed)."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            url = f"{self.base_url}/{self.locale}/auctions?{urlencode({'page': page})}"
            data = self._next_data(url, ttl=1800)
            ip = (data["props"]["pageProps"].get("allAuctionsListing") or {}).get("initialPage") or {}
            items = ip.get("items") or []
            if not items:
                break
            for it in items:
                key = it.get("urlSlug") or it.get("displayId") or it.get("id")
                if not key or key in seen:
                    continue
                seen.add(key)
                out.append(it)
                if len(out) >= max_auctions:
                    return out
            total = ip.get("totalCount")
            if total and len(out) >= int(total):
                break
        return out

    def iter_auction_lots(
        self, slug: str, max_pages: int = 3, max_lots: int = 500
    ) -> Iterable[dict[str, Any]]:
        seen = 0
        for page in range(1, max_pages + 1):
            results, total = self.auction_page(slug, page)
            if not results:
                return
            for row in results:
                yield row
                seen += 1
                if seen >= max_lots:
                    return
            if total and seen >= int(total):
                return

    def discover_all(
        self,
        max_auctions: int = 900,
        max_pages_per_auction: int = 6,
        max_lots_per_auction: int = 1000,
        max_lots: int = 200000,
        category_targets: list[dict[str, Any]] | None = None,
        max_pages_per_category: int = 1,
        include_categories: bool = True,
        budget_s: float | None = None,
    ) -> list[dict[str, Any]]:
        """Full-catalog discovery.

        Breadth first: page 1 of every live auction is fetched before any auction
        is deepened, so one run always touches the whole index. Deeper lot pages
        are then taken round-robin, so large auctions get their remaining lots
        too. Stops at max_lots or after budget_s seconds (Actions safety valve).
        """
        t0 = time.monotonic()

        def expired() -> bool:
            return budget_s is not None and (time.monotonic() - t0) >= budget_s

        rows: list[dict] = []
        seen: set[str] = set()

        def add(row: dict, tag: str, auction: dict | None = None) -> None:
            key = row.get("displayId") or row.get("id")
            if not key or key in seen:
                return
            seen.add(key)
            row["_discovery"] = tag
            if auction:
                row["_auction_name"] = auction.get("name") or ""
                row["_auction_slug"] = auction.get("urlSlug") or ""
            rows.append(row)

        auctions = [a for a in self.list_auctions(max_auctions=max_auctions) if a.get("urlSlug")]
        by_slug = {a["urlSlug"]: a for a in auctions}
        state = {slug: {"depth": 1, "done": False, "page_size": 48} for slug in by_slug}
        log.info("%s: walking %d auctions", self.source, len(state))

        for depth in range(1, max_pages_per_auction + 1):
            if expired() or len(rows) >= max_lots:
                break
            for slug, st in state.items():
                if st["done"] or st["depth"] != depth:
                    continue
                if expired() or len(rows) >= max_lots:
                    break
                try:
                    items, total = self.auction_page(slug, depth)
                except Exception as exc:  # noqa: BLE001
                    log.warning("%s: auction %s page %s failed: %s", self.source, slug, depth, exc)
                    st["done"] = True
                    continue
                if not items:
                    st["done"] = True
                    continue
                if depth == 1:
                    st["page_size"] = len(items)
                for row in items:
                    add(row, "auction", by_slug[slug])
                    if len(rows) >= max_lots:
                        break
                cap = int(total) if total else None
                fetched = depth * st["page_size"]
                if cap and fetched < cap and depth < max_pages_per_auction and st["page_size"]:
                    st["depth"] = depth + 1
                else:
                    st["done"] = True

        log.info("%s: %d auction lots from %d auctions", self.source, len(rows), len(state))

        if include_categories and category_targets and not expired():
            for cat in self.find_categories(category_targets):
                try:
                    for row in self.iter_category_lots(
                        cat["slug"], max_pages=max_pages_per_category, max_lots=max_lots_per_auction
                    ):
                        add(row, "category")
                        if len(rows) >= max_lots:
                            return rows
                except Exception as exc:
                    log.warning("%s: category %s failed: %s", self.source, cat["title"], exc)
        return rows

    def iter_category_lots(
        self, slug: str, max_pages: int = 3, max_lots: int = 500
    ) -> Iterable[dict[str, Any]]:
        seen = 0
        for page in range(1, max_pages + 1):
            try:
                results, total = self.category_page(slug, page)
            except Exception as exc:  # noqa: BLE001 - past the last page is a 404
                log.debug("%s: category %s page %s stopped: %s", self.source, slug, page, exc)
                return
            if not results:
                return
            for row in results:
                yield row
                seen += 1
                if seen >= max_lots:
                    return

    # -- detail ----------------------------------------------------------
    def fetch_detail(self, url_slug: str) -> dict[str, Any]:
        url = f"{self.base_url}/{self.locale}/l/{url_slug}"
        data = self._next_data(url, ttl=900)
        return data["props"]["pageProps"]

    # -- normalisation ---------------------------------------------------
    def to_lot(self, row: dict[str, Any], detail: dict[str, Any] | None = None) -> Lot:
        detail = detail or {}
        lot = detail.get("lot") or {}
        auction = detail.get("auction") or {}
        merged = {**row, **{k: v for k, v in lot.items() if v not in (None, "", [])}}

        def cents(obj: Any) -> int | None:
            if isinstance(obj, dict):
                if obj.get("cents") is not None:
                    return int(obj["cents"])
                if obj.get("amount") is not None:
                    return parse_money_cents(obj["amount"])
            if isinstance(obj, (int, float)):
                return int(obj) if obj > 1000 else int(obj * 100)
            return parse_money_cents(obj) if isinstance(obj, str) else None

        images = []
        for img in merged.get("images") or []:
            if isinstance(img, dict) and img.get("url"):
                images.append(img["url"])
        if not images and isinstance(merged.get("image"), dict) and merged["image"].get("url"):
            images.append(merged["image"]["url"])

        desc = merged.get("description")
        if isinstance(desc, dict):
            text = "\n".join(filter(None, [desc.get("description"), html_to_text(desc.get("additionalInformation"))]))
        else:
            text = html_to_text(desc) if isinstance(desc, str) else ""

        attrs = merged.get("attributes") or []
        attr_text = " ".join(
            f"{a.get('name')}: {a.get('value')}" for a in attrs if isinstance(a, dict) and a.get("name")
        )
        if attr_text:
            text = (text + "\n" + attr_text).strip()

        location = merged.get("location") or {}
        breadcrumbs = detail.get("categoryBreadcrumbs") or []
        category_path = [b.get("label", "") for b in breadcrumbs if b.get("label")]

        closing = from_epoch(merged.get("endDate") or merged.get("minEndDate"))
        starting = from_epoch(merged.get("startDate"))
        display_id = merged.get("displayId") or row.get("displayId") or ""
        url_slug = merged.get("urlSlug") or row.get("urlSlug") or ""
        url = f"{self.base_url}/{self.locale}/l/{url_slug}" if url_slug else ""

        return Lot(
            source=self.source,
            lot_id=f"{self.source}:{display_id}",
            external_id=str(merged.get("id") or ""),
            display_id=display_id,
            title=(merged.get("title") or "").strip(),
            url=url,
            description=text,
            category_path=category_path,
            country=(location.get("countryCode") or "").lower(),
            city=location.get("city") or "",
            currency=(merged.get("currentBidAmount") or {}).get("currency", "EUR")
            if isinstance(merged.get("currentBidAmount"), dict)
            else "EUR",
            current_bid_cents=cents(merged.get("currentBidAmount")),
            next_bid_cents=cents(merged.get("nextBidAmount") or merged.get("minimumBidAmount")),
            initial_amount_cents=cents(merged.get("initialAmount")),
            bids_count=merged.get("bidsCount"),
            closing_at=iso(closing),
            start_at=iso(starting),
            quantity=merged.get("quantity") if isinstance(merged.get("quantity"), int) else None,
            condition_raw=str(merged.get("condition") or ""),
            sale_term=str(merged.get("saleTerm") or ""),
            images=images,
            auction_name=(auction.get("name") or merged.get("auctionName") or row.get("_auction_name") or ""),
            auction_id=str(
                merged.get("auctionId") or auction.get("id") or row.get("_auction_slug") or ""
            ),
            pickup_by_appointment=any(
                d.get("isByAppointment") for d in (detail.get("collectionDays") or {}).get("days", [])
            ),
            observed_at=iso(utcnow()),
            raw_hash=sha1(json.dumps(merged, sort_keys=True, default=str))[:16],
        )

    # -- discovery -------------------------------------------------------
    def discover(
        self,
        category_targets: list[dict[str, Any]],
        max_pages: int = 2,
        max_lots: int = 400,
    ) -> list[dict[str, Any]]:
        """Return raw listing rows (cheap: no detail fetch) for target categories."""
        rows: list[dict] = []
        seen: set[str] = set()
        for cat in self.find_categories(category_targets):
            try:
                for row in self.iter_category_lots(cat["slug"], max_pages=max_pages, max_lots=max_lots):
                    key = row.get("displayId") or row.get("id")
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    row["_category_path"] = cat["path"]
                    rows.append(row)
            except Exception as exc:  # one broken category must not stop a scan
                log.warning("%s: category %s failed: %s", self.source, cat["title"], exc)
        return rows
