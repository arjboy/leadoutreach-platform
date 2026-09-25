"""Announcements + release info delivered with activate/validate responses."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .store import LicenseStore


CHECK_MIN, CHECK_MAX, CHECK_DEFAULT = 300, 86400, 3600   # seconds between license/announcement checks


def clamp_interval(v) -> int:
    try:
        return int(min(CHECK_MAX, max(CHECK_MIN, round(float(v)))))
    except (TypeError, ValueError, OverflowError):
        return CHECK_DEFAULT


def ver_tuple(v) -> tuple:
    """'1.10.0' -> (1, 10); a leading 'v' and pre-release/build suffixes ('1.2.3-beta', '1.2.3+5') are ignored and
    trailing zeros dropped, so '1.2' == '1.2.0' and '1.10' > '1.9'. Unparseable -> (0,)."""
    import re
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", str(v if v is not None else ""), re.I)
    if not m:
        return (0,)
    t = [int(x) for x in m.group(1).split(".")]
    while len(t) > 1 and t[-1] == 0:
        t.pop()
    return tuple(t)


def parse_epoch(v) -> float | None:
    """`enforce_after`: Unix seconds, or an ISO-8601 string (docs/ENTITLEMENTS.md section 4). None if unusable."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v and v > 0 else None
    if isinstance(v, str) and v.strip():
        from datetime import datetime, timezone
        t = v.strip()
        try:
            if t.replace(".", "", 1).isdigit():
                return float(t) or None
            d = datetime.fromisoformat(t.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    return None


@dataclass(frozen=True)
class UpdateInfo:
    """Release info + the entitlement floor, judged against ``now`` (docs/ENTITLEMENTS.md section 4).

    ``clock`` supplies "now" in the server's time frame (server_time as reference, never earlier than the last time
    this app saw), so turning the PC clock back does not postpone an enforced update."""
    latest_version: str
    min_supported: str
    download_url: str
    notes: str
    mandatory: bool
    app_version: str
    enforce_after: float | None = None
    policy_min: str | None = None            # entitlements.policy.min_app_version
    clock: object = field(default=None, compare=False, repr=False)

    def now(self) -> float:
        return float(self.clock()) if callable(self.clock) else time.time()

    @property
    def is_update_available(self) -> bool:
        return bool(self.latest_version) and ver_tuple(self.latest_version) > ver_tuple(self.app_version)

    @property
    def below_floor(self) -> bool:
        """Version below min_supported or policy.min_app_version: blocked now, never softened by enforce_after."""
        app = ver_tuple(self.app_version)
        return any(app < ver_tuple(m) for m in (self.min_supported, self.policy_min) if m and str(m) != "0")

    @property
    def state(self) -> str:
        """'ok' | 'available' | 'countdown' | 'blocked'."""
        if self.below_floor:
            return "blocked"
        if not self.is_update_available:
            return "ok"
        if not self.mandatory:
            return "available"
        if self.enforce_after is None or self.now() >= self.enforce_after:
            return "blocked"
        return "countdown"

    @property
    def is_mandatory(self) -> bool:
        return self.state == "blocked"

    @property
    def seconds_left(self) -> float | None:
        """Seconds until enforcement while counting down, else None."""
        if self.state != "countdown":
            return None
        return max(0.0, self.enforce_after - self.now())


def _web_url(u) -> str | None:
    """Announcement / download links come from the server: keep http(s) only (never file:, smb:, protocol handlers)."""
    u = str(u or "").strip()
    return u if u[:8].lower() == "https://" or u[:7].lower() == "http://" else None


def _text(v, limit: int):
    return None if v is None else str(v)[:limit]


def store_response_extras(store: LicenseStore, data: dict, now: float) -> None:
    """Persist announcements/release from a successful response (sanitised to known fields)."""
    anns = []
    for a in (data.get("announcements") or [])[:50]:
        if not isinstance(a, dict) or not a.get("id"):
            continue
        d = {k: a.get(k) for k in ("id", "title", "body", "level", "url", "starts_at", "expires_at",
                                   "min_version", "max_version", "plan")}
        d["url"] = _web_url(d["url"])
        d["title"], d["body"] = _text(d["title"], 200), _text(d["body"], 4000)
        anns.append(d)
    rel = data.get("release")
    rel = {k: rel.get(k) for k in ("latest_version", "min_supported", "download_url", "notes", "mandatory",
                                   "enforce_after")} if isinstance(rel, dict) else None
    if rel is not None:
        rel["download_url"] = _web_url(rel["download_url"])
        rel["notes"] = _text(rel["notes"], 8000)
        rel["enforce_after"] = parse_epoch(rel["enforce_after"])
    extra = {}
    lic = data.get("license")
    if isinstance(lic, dict):                       # shown in Settings > License; ints only, nothing else is kept
        for src, dst in (("activated_at", "activated_at"), ("transfers_remaining", "transfers_remaining")):
            v = lic.get(src)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                extra[dst] = v
    if isinstance(data.get("transfers_remaining"), int) and not isinstance(data.get("transfers_remaining"), bool):
        extra["transfers_remaining"] = max(0, data["transfers_remaining"])
    ci = data.get("check_interval_seconds")
    if isinstance(ci, (int, float)) and not isinstance(ci, bool):
        extra["check_interval_seconds"] = clamp_interval(ci)
    store.update_meta(announcements=anns, release=rel, server_time=data.get("server_time"), fetched_at=now, **extra)


def get_announcements(store: LicenseStore, app_version: str, plan: str | None = None,
                      now: float | None = None, include_dismissed: bool = False) -> list[dict]:
    """Announcements that apply to this version/plan/time, minus dismissed ones, critical first."""
    now = time.time() if now is None else now
    m = store.meta()
    dismissed = set(m.get("dismissed", []))
    v = ver_tuple(app_version)
    out = []
    for a in m.get("announcements", []):
        if not include_dismissed and str(a["id"]) in dismissed:
            continue
        if a.get("starts_at") is not None and a["starts_at"] > now:
            continue
        if a.get("expires_at") is not None and a["expires_at"] <= now:
            continue
        if a.get("plan") and plan and a["plan"] != plan:
            continue
        if a.get("min_version") and v < ver_tuple(a["min_version"]):
            continue
        if a.get("max_version") and v > ver_tuple(a["max_version"]):
            continue
        out.append(a)
    order = {"critical": 0, "warning": 1, "info": 2}
    out.sort(key=lambda a: (order.get(a.get("level"), 3), -(a.get("starts_at") or 0)))
    return out


def update_info(store: LicenseStore, app_version: str, policy_min: str | None = None, clock=None) -> UpdateInfo | None:
    """None when there is nothing to say (no release info and no version floor from the plan)."""
    r = store.meta().get("release") or {}
    if not r.get("latest_version") and not policy_min:
        return None
    return UpdateInfo(latest_version=str(r.get("latest_version") or ""), min_supported=str(r.get("min_supported") or "0"),
                      download_url=str(r.get("download_url") or ""), notes=str(r.get("notes") or ""),
                      mandatory=bool(r.get("mandatory")), app_version=app_version,
                      enforce_after=parse_epoch(r.get("enforce_after")), policy_min=policy_min or None, clock=clock)
