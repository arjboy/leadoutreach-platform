"""Display formatting helpers (dates are stored as UTC 'YYYY-MM-DD HH:MM:SS')."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse


def parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    s = str(ts).strip().replace("T", " ").rstrip("Z")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:26], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def ago(ts: str | None, now: datetime | None = None) -> str:
    d = parse_ts(ts)
    if d is None:
        return ""
    now = now or datetime.now(timezone.utc)
    s = int((now - d).total_seconds())
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    days = s // 86400
    if days == 1:
        return "yesterday"
    if days < 7:
        return f"{days}d ago"
    local = d.astimezone()
    if local.year == now.astimezone().year:
        return local.strftime("%d %b").lstrip("0")
    return local.strftime("%d %b %Y").lstrip("0")


def short_date(ts: str | None) -> str:
    d = parse_ts(ts)
    if d is None:
        return ""
    return d.astimezone().strftime("%d %b %Y").lstrip("0")


def domain(url: str | None) -> str:
    if not url:
        return ""
    u = url.strip()
    if "://" not in u:
        u = "http://" + u
    host = urlparse(u).netloc or url
    return host[4:] if host.startswith("www.") else host


def rating(r: float | None, reviews: int | None = None) -> str:
    if r is None:
        return ""
    s = f"{r:.1f}"
    if reviews:
        s += f"  ({reviews:,})"
    return s


def pct_delta(cur: float, prev: float) -> float | None:
    if prev <= 0:
        return None if cur <= 0 else 100.0
    return (cur - prev) * 100.0 / prev
