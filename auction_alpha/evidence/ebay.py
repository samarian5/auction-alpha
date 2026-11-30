"""eBay Germany (and other eBay sites) — active listings.

Verified behaviour (2026-11): a signed-out request from a residential IP gets
403, while a GitHub Actions runner gets 200 on the search surface. Sold/completed
searches redirect to sign-in (`LH_Sold=1&LH_Complete=1` -> 302 signin), so sold
prices are NOT available without a session. This adapter therefore tags what it
collects as ACTIVE_ASK, and only emits CONFIRMED_SALE if a real sold page with
sold markers is returned.

No login, no captcha solving, no proxy rotation. If blocked, the run records a
source failure and downstream confidence drops.
"""
from __future__ import annotations

import logging
import os
import re
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from ..identify import extract_family, extract_mpns, find_brand
from ..models import Observation
from ..util import norm_text, parse_money_cents, sha1, utcnow, iso
from ..ingest.base import HttpClient

log = logging.getLogger(__name__)

DECORATION_RE = re.compile(r"\s*Opens in a new window or tab\s*$", re.I)
SOLD_RE = re.compile(r"([\d.,]+)\s*\+?\s*(?:sold|verkauft)\b", re.I)
WATCH_RE = re.compile(r"([\d.,]+)\s*\+?\s*(?:watch|beobachter)", re.I)
AVAIL_RE = re.compile(r"(?:more than\s+)?([\d,]+)\s*(?:available|verfügbar)", re.I)
LOC_RE = re.compile(r"(?:Located in|Artikelstandort)\s*:?\s*(.+)$", re.I)
CONDITION_WORDS = (
    "brand new", "new other", "new (other)", "open box", "refurbished", "used",
    "for parts", "neu", "gebraucht", "defekt", "ovp", "sealed",
)


class LoginRequired(RuntimeError):
    pass


def _num(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        return int(float(raw.replace(".", "").replace(",", "")))
    except ValueError:
        return None


def parse_cards(html: str, market: str = "ebay_de") -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select("li.s-card, li.s-item")
    out: list[dict] = []
    for card in cards:
        title_el = card.select_one(".s-card__title, .s-item__title")
        title = DECORATION_RE.sub("", title_el.get_text(" ", strip=True)) if title_el else ""
        if not title or title.lower() in {"shop on ebay", "sponsored"}:
            continue
        price_el = card.select_one(".s-card__price, .s-item__price")
        price_raw = price_el.get_text(" ", strip=True) if price_el else ""
        # "EUR 1.234,56" or "1.234,56 EUR"; ranges are rejected (not one price)
        if re.search(r"\bto\b|\bbis\b", price_raw, re.I):
            continue
        cents = parse_money_cents(price_raw)
        if not cents or cents <= 0:
            continue
        text = card.get_text(" ", strip=True)
        link_el = card.select_one('a.s-card__link[href], a.s-item__link[href], a[href*="/itm/"]')
        href = link_el.get("href", "") if link_el else ""
        m = re.search(r"/itm/(\d{6,16})", href)
        item_id = (card.get("data-listingid") or (m.group(1) if m else "")).strip()
        if not item_id:
            item_id = sha1(title, price_raw, href)[:16]
        cond = next((c for c in CONDITION_WORDS if c in text.lower()), "unknown")
        loc = ""
        loc_match = LOC_RE.search(text)
        if loc_match:
            loc = loc_match.group(1).strip()[:60]
        sold = _num(SOLD_RE.search(text).group(1)) if SOLD_RE.search(text) else None
        watchers = _num(WATCH_RE.search(text).group(1)) if WATCH_RE.search(text) else None
        avail = _num(AVAIL_RE.search(text).group(1)) if AVAIL_RE.search(text) else None
        img = card.select_one("img")
        out.append(
            {
                "item_id": item_id,
                "title": title,
                "price_cents": cents,
                "condition": cond,
                "location": loc,
                "url": href.split("?")[0] if href else "",
                "sold_badge": sold,
                "watchers": watchers,
                "available": avail,
                "image": img.get("src") if img else "",
                "market": market,
            }
        )
    return out


class EbayAdapter:
    def __init__(self, client: HttpClient | None = None, base_url: str = "https://www.ebay.de", market: str = "ebay_de") -> None:
        self.client = client or HttpClient()
        self.base_url = base_url.rstrip("/")
        self.market = market

    def search_url(self, query: str, page: int = 1, sold: bool = False) -> str:
        params = [f"_nkw={quote_plus(query)}", "_sacat=0", f"_pgn={page}"]
        if sold:
            params += ["LH_Sold=1", "LH_Complete=1"]
        return f"{self.base_url}/sch/i.html?" + "&".join(params)

    def fetch(self, query: str, page: int = 1, sold: bool = False) -> str:
        url = self.search_url(query, page, sold)
        headers = {}
        cookie = os.environ.get("EBAY_COOKIE")
        html = self.client.get(url, ttl=1800)
        if "signin.ebay" in html[:2000] or "splashui" in html[:2000].lower():
            raise LoginRequired(f"eBay requires a session for {query!r}")
        return html

    def observations(self, query: str, pages: int = 1, sold: bool = False, limit: int = 60) -> list[Observation]:
        rows: list[dict] = []
        for page in range(1, pages + 1):
            try:
                html = self.fetch(query, page, sold)
            except LoginRequired:
                log.warning("eBay login required for query=%s sold=%s; skipping", query, sold)
                break
            except Exception as exc:  # noqa: BLE001
                log.warning("eBay fetch failed for %s: %s", query, exc)
                break
            page_rows = parse_cards(html, self.market)
            if not page_rows:
                break
            rows.extend(page_rows)
            if len(rows) >= limit:
                break
        now = iso(utcnow())
        brand = find_brand(query)[0]
        out: list[Observation] = []
        day = now[:10]
        for r in rows:
            kind = "CONFIRMED_SALE" if (sold and r.get("sold_badge") is not None) else "ACTIVE_ASK"
            mpns = extract_mpns(r["title"], brand) if brand else []
            family = extract_family(r["title"], brand) if brand else ""
            out.append(
                Observation(
                    id=f"{self.market}:{r['item_id']}:{day}",
                    source=self.market,
                    kind=kind,
                    title=r["title"],
                    price_cents=r["price_cents"],
                    mpn=mpns[0] if mpns else None,
                    brand=brand,
                    family=family,
                    condition=r["condition"] if r["condition"] != "unknown" else "used_untested",
                    country="de",
                    seller_key=r["item_id"][:8],
                    url=r["url"],
                    observed_at=now,
                    retrieved_at=now,
                    verified=False,
                    sold_badge=r.get("sold_badge"),
                    watchers=r.get("watchers"),
                    available=r.get("available"),
                    raw=r,
                )
            )
        return out
