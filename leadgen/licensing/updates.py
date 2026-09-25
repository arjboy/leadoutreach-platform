"""Announcements + release info delivered with activate/validate responses."""
from __future__ import annotations

import time
from dataclasses import dataclass

from .store import LicenseStore


CHECK_MIN, CHECK_MAX, CHECK_DEFAULT = 300, 86400, 3600   # seconds between license/announcement checks


def clamp_interval(v) -> int:
    try:
        return int(min(CHECK_MAX, max(CHECK_MIN, round(float(v)))))
    except (TypeError, ValueError, OverflowError):
        return CHECK_DEFAULT


def ver_tuple(v) -> tuple:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except (ValueError, TypeError):
        return (0,)


@dataclass(frozen=True)
class UpdateInfo:
    latest_version: str
    min_supported: str
    download_url: str
    notes: str
    mandatory: bool
    app_version: str

    @property
    def is_update_available(self) -> bool:
        return ver_tuple(self.latest_version) > ver_tuple(self.app_version)

    @property
    def is_mandatory(self) -> bool:
        return bool(self.mandatory and self.is_update_available) or \
            ver_tuple(self.app_version) < ver_tuple(self.min_supported or "0")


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
    rel = {k: rel.get(k) for k in ("latest_version", "min_supported", "download_url", "notes", "mandatory")} \
        if isinstance(rel, dict) else None
    if rel is not None:
        rel["download_url"] = _web_url(rel["download_url"])
        rel["notes"] = _text(rel["notes"], 8000)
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


def update_info(store: LicenseStore, app_version: str) -> UpdateInfo | None:
    r = store.meta().get("release")
    if not r or not r.get("latest_version"):
        return None
    return UpdateInfo(latest_version=str(r["latest_version"]), min_supported=str(r.get("min_supported") or "0"),
                      download_url=str(r.get("download_url") or ""), notes=str(r.get("notes") or ""),
                      mandatory=bool(r.get("mandatory")), app_version=app_version)
