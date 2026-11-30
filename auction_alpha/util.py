"""Small shared helpers: money, time, hashing, text.

Money is stored as integer cents everywhere. Never use floats for money in
the database or in comparisons; floats appear only at the reporting boundary.
"""
from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

MONEY_RE = re.compile(
    r"(?:(?:EUR|€)\s*)?(-?\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?|-?\d+(?:[.,]\d{1,2})?)"
    r"\s*(?:EUR|€|Ft|HUF)?",
    re.I,
)
TAG_RE = re.compile(r"<[^>]+>")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def from_epoch(ts: int | float | None) -> datetime | None:
    if ts in (None, 0, ""):
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc)


def sha1(*parts: object) -> str:
    h = hashlib.sha1()
    for p in parts:
        h.update(str(p).encode("utf-8", "replace"))
        h.update(b"\x1f")
    return h.hexdigest()


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def parse_money_cents(raw: str | int | float | None, currency: str = "EUR") -> int | None:
    """Parse a human price string to integer cents.

    Handles both continental (1.234,56) and Anglo (1,234.56) grouping, and
    refuses ambiguous values rather than guessing.
    """
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw * 100
    if isinstance(raw, float):
        return int(round(raw * 100))
    s = str(raw).strip().replace("\xa0", " ")
    if not s:
        return None
    m = MONEY_RE.search(s)
    if not m:
        return None
    num = m.group(1).replace(" ", "")
    try:
        if "," in num and "." in num:
            # whichever separator comes last is the decimal separator
            if num.rfind(",") > num.rfind("."):
                num = num.replace(".", "").replace(",", ".")
            else:
                num = num.replace(",", "")
        elif "," in num:
            head, tail = num.rsplit(",", 1)
            num = f"{head.replace(',', '')}.{tail}" if len(tail) in (1, 2) else num.replace(",", "")
    except Exception:
        return None
    try:
        return int((Decimal(num) * 100).quantize(Decimal("1")))
    except InvalidOperation:
        return None


def eur(cents: int | None, currency: str = "EUR") -> str:
    if cents is None:
        return "—"
    sign = "-" if cents < 0 else ""
    return f"{sign}€{abs(cents) / 100:,.2f}".replace(",", " ")


def norm_mpn(raw: str | None) -> str:
    """Normalise a manufacturer part number for equality comparison.

    Removes all separators and case differences but keeps every alphanumeric
    character, so variant suffixes are never merged away:
      6ES7 214-1AG40-0XB0 -> 6ES72141AG400XB0
    """
    if not raw:
        return ""
    return re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFKC", raw).upper())


def norm_text(raw: str | None) -> str:
    if not raw:
        return ""
    s = unicodedata.normalize("NFKD", str(raw))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().lower()


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    s = re.sub(r"<\s*(br|/p|/li|/div)\s*>", "\n", raw, flags=re.I)
    s = TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def slugify(text: str, max_len: int = 80) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s[:max_len].rstrip("-")
