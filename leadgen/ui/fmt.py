"""Display formatting helpers (dates are stored as UTC 'YYYY-MM-DD HH:MM:SS')."""
from __future__ import annotations

from datetime import datetime, timezone
import re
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


_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_HOST_PORT = re.compile(r"^[^/?#:@\s]+:\d{1,5}(?:[/?#]|$)")


def safe_web_url(url: str | None) -> str | None:
    """A URL that is safe to hand to the OS to open, or None. Website / map links come from scraped or imported data,
    so only http(s) is ever opened: never file:, smb:, ms-msdt:, search-ms:, javascript: or other protocol handlers.
    A bare 'example.com/path' gets the https scheme."""
    u = (url or "").strip()
    if not u or any(ord(c) < 32 or c.isspace() or c == chr(92) for c in u) or u.startswith("//"):
        return None
    if _SCHEME.match(u) and not _HOST_PORT.match(u):
        if not re.match(r"^https?://", u, re.I):
            return None
    elif not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    try:
        parts = urlparse(u)
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            return None
        if parts.username is not None or parts.password is not None:
            return None
    except ValueError:
        return None
    return u


def safe_mailto(email: str | None) -> str | None:
    """mailto: link for a plain address only (no ?subject=/&attach= style parameter smuggling)."""
    e = (email or "").strip()
    if not e or any(c in e for c in ("?", "&", "#", "%", "<", ">", '"', "'", chr(92), ",", ";")) \
            or any(c.isspace() for c in e):
        return None
    from ..services.email_sender import is_valid_email
    return f"mailto:{e}" if is_valid_email(e) else None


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
