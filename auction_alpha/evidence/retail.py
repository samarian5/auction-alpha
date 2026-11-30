"""Distributor retail offers (tier 5 replacement anchor).

Reichelt publishes a plain server-rendered search page and its robots.txt allows
everything except ``/api``. We use it only as a *replacement cost* anchor: a new
retail price is not evidence of what a used unit sells for, so valuation applies
a condition-specific new-to-used ratio and caps confidence.

Other distributors can be added by subclassing :class:`RetailAdapter`; keep each
one behind its own robots.txt check (HttpClient enforces it).
"""
from __future__ import annotations

import logging
import re
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from ..ingest.base import HttpClient
from ..models import Observation
from ..util import iso, norm_mpn, norm_text, sha1, utcnow

log = logging.getLogger(__name__)

PRODUCT_HREF = re.compile(r"/shop/produkt/[^\"'#?]+")


def _cents(text: str | None) -> int | None:
    if not text:
        return None
    try:
        return int(round(float(text.replace(",", ".")) * 100))
    except ValueError:
        return None


class RetailAdapter:
    """Base class: turn a product search into RETAIL_OFFER observations."""

    name = "retail"
    country = "de"

    def __init__(self, client: HttpClient | None = None) -> None:
        self.client = client or HttpClient()

    def search_url(self, query: str) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    def parse(self, html: str, base_url: str) -> list[dict]:
        raise NotImplementedError

    def observations(
        self,
        query: str,
        *,
        brand: str = "",
        mpn: str | None = None,
        family: str = "",
        limit: int = 6,
    ) -> list[Observation]:
        url = self.search_url(query)
        try:
            html = self.client.get(url, ttl=21600)
        except Exception as exc:  # noqa: BLE001
            log.warning("%s search failed for %r: %s", self.name, query, exc)
            return []
        rows = self.parse(html, url)
        key = norm_mpn(mpn) if mpn else ""
        out: list[Observation] = []
        now = iso(utcnow())
        day = now[:10]
        for row in rows:
            text_key = norm_mpn(row["title"] + " " + row.get("subtitle", ""))
            if key and key not in text_key:
                # A fuzzy search hit is not the product we asked for.
                if not (len(key) <= 4 and brand and brand.lower() in row["title"].lower()):
                    continue
            if not key and brand and brand.lower() not in row["title"].lower():
                continue
            if not key and family and norm_text(family) not in norm_text(row["title"]):
                continue
            out.append(
                Observation(
                    id=f"{self.name}:{sha1(row['url'], str(row['price_cents']))[:14]}:{day}",
                    source=self.name,
                    kind="RETAIL_OFFER",
                    title=row["title"][:180],
                    price_cents=row["price_cents"],
                    mpn=mpn,
                    brand=brand,
                    family=family,
                    condition="new",
                    country=self.country,
                    seller_key=self.name,
                    url=row["url"],
                    observed_at=now,
                    retrieved_at=now,
                    verified=False,
                    note=row.get("note", "distributor retail offer, gross price"),
                    raw=row,
                )
            )
            if len(out) >= limit:
                break
        return out


class ReicheltAdapter(RetailAdapter):
    name = "reichelt_de"

    SEARCH = "https://www.reichelt.de/de/de/shop/suche?ACTION=446&LA=446&nbc=1&q={q}"

    def search_url(self, query: str) -> str:
        return self.SEARCH.format(q=quote_plus(query))

    def parse(self, html: str, base_url: str) -> list[dict]:
        soup = BeautifulSoup(html, "lxml")
        rows: list[dict] = []

        cards = soup.select("div.al_gallery_article")
        for card in cards:
            meta = card.select_one('meta[itemprop="price"]')
            price = _cents(meta.get("content") if meta else None)
            if not price:
                continue
            link = card.select_one("a.al_artinfo_link[href]") or card.select_one('a[href*="/shop/produkt/"]')
            if not link:
                continue
            title = " ".join(link.get_text(" ", strip=True).split())
            title = re.sub(r"^Artikel-Nr\.?:\s*", "", title)
            rows.append(
                {
                    "title": title[:180] or link["href"].rsplit("/", 1)[-1],
                    "price_cents": price,
                    "url": link["href"] if link["href"].startswith("http") else "https://www.reichelt.de" + link["href"],
                    "note": "distributor retail offer (incl. VAT)",
                }
            )

        # Exact-match searches redirect to a single product page.
        if not rows:
            meta = soup.select_one('meta[itemprop="price"]')
            price = _cents(meta.get("content") if meta else None)
            h1 = soup.select_one("h1")
            if price and h1:
                href = base_url
                canon = soup.select_one('link[rel="canonical"]')
                if canon and canon.get("href"):
                    href = canon["href"]
                rows.append(
                    {
                        "title": " ".join(h1.get_text(" ", strip=True).split())[:180],
                        "price_cents": price,
                        "url": href,
                        "note": "distributor product page (incl. VAT)",
                    }
                )

        rows.sort(key=lambda r: r["price_cents"])
        return rows[:12]
