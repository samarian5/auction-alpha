"""Polite HTTP client: robots-aware, rate-limited, retrying, disk-cached.

The crawler this backs is a personal research tool. It identifies itself, keeps
one request per second per host by default, obeys robots.txt, and never logs in.
"""
from __future__ import annotations

import hashlib
import logging
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urlparse

from ..util import sha1

log = logging.getLogger(__name__)

USER_AGENT = (
    "AuctionAlphaBot/0.1 (+personal auction research; contact: repo owner) "
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)


class RobotsDenied(RuntimeError):
    pass


class HttpClient:
    def __init__(
        self,
        cache_dir: Path | None = None,
        min_interval: float = 1.0,
        timeout: int = 30,
        ttl_seconds: int = 3600,
        respect_robots: bool = True,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = min_interval
        self.timeout = timeout
        self.ttl_seconds = ttl_seconds
        self.respect_robots = respect_robots
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.stats = {"requests": 0, "cache_hits": 0, "errors": 0, "denied": 0}

    # -- cache -----------------------------------------------------------
    def _cache_path(self, url: str) -> Path | None:
        if not self.cache_dir:
            return None
        return self.cache_dir / f"{sha1(url)[:24]}.txt"

    def _read_cache(self, url: str, ttl: int | None) -> str | None:
        p = self._cache_path(url)
        if not p or not p.exists():
            return None
        age = time.time() - p.stat().st_mtime
        if age > (ttl if ttl is not None else self.ttl_seconds):
            return None
        self.stats["cache_hits"] += 1
        return p.read_text(encoding="utf-8", errors="replace")

    # -- robots ----------------------------------------------------------
    def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        host = urlparse(url).netloc
        if host in self._robots:
            return self._robots[host]
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(f"https://{host}/robots.txt")
        try:
            text = self._raw_get(f"https://{host}/robots.txt", ttl=86400)
            rp.parse(text.splitlines())
        except Exception as exc:  # unreachable robots -> be conservative
            log.warning("robots.txt unavailable for %s: %s", host, exc)
            rp = None
        self._robots[host] = rp
        return rp

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        rp = self._robots_for(url)
        if rp is None:
            return False
        return rp.can_fetch(USER_AGENT, url)

    # -- transport -------------------------------------------------------
    def _raw_get(self, url: str, ttl: int | None = None) -> str:
        cached = self._read_cache(url, ttl)
        if cached is not None:
            return cached
        host = urlparse(url).netloc
        wait = self.min_interval - (time.monotonic() - self._last.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                text = self._fetch_once(url)
                self._last[host] = time.monotonic()
                self.stats["requests"] += 1
                p = self._cache_path(url)
                if p:
                    p.write_text(text, encoding="utf-8")
                return text
            except Exception as exc:  # noqa: BLE001 - retry transport errors
                last_exc = exc
                self.stats["errors"] += 1
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"GET failed {url}: {last_exc}")

    def _fetch_once(self, url: str) -> str:
        try:
            from curl_cffi import requests as crequests

            r = crequests.get(
                url,
                impersonate="chrome124",
                timeout=self.timeout,
                headers={"Accept-Language": "en-US,en;q=0.9,de;q=0.8", "User-Agent": USER_AGENT},
            )
        except ImportError:
            import requests as rq

            r = rq.get(url, timeout=self.timeout, headers={"User-Agent": USER_AGENT})
        if r.status_code == 403:
            raise PermissionError(f"403 from {url}")
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} from {url}")
        return r.text

    def get(self, url: str, ttl: int | None = None) -> str:
        if not self.allowed(url):
            self.stats["denied"] += 1
            raise RobotsDenied(f"robots.txt disallows {url}")
        return self._raw_get(url, ttl=ttl)

    def get_json(self, url: str, ttl: int | None = None) -> dict:
        import json

        return json.loads(self.get(url, ttl=ttl))
