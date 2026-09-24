"""Messaging status numbers for the status panel (no Qt, no new tracking): everything is read from ``outreach_queue``
(+ leads for the project filter, campaigns for names). Timestamps are UTC in the DB; "today" / "this week" are LOCAL
calendar days.

    Sent / Failed / Skipped / Needs review   counted in the period by when they happened
    Queued                                   waiting to be sent right now (same number for every period)
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

from .outreach import TS_FMT, parse_utc
from .reasons import advice_for, reason_text

PERIODS = ("today", "week", "all")
KEYS = ("sent", "failed", "queued", "skipped", "needs_review")
_STATUS_KEY = {"sent": "sent", "failed": "failed", "pending": "queued", "sending": "queued", "skipped": "skipped",
               "needs_review": "needs_review"}


@dataclass
class Filters:
    channel: str | None = None
    account_id: str | None = None
    campaign_id: int | None = None
    project_id: int | None = None


@dataclass
class Failure:
    queue_id: int
    lead_id: int
    name: str
    target: str
    channel: str
    status: str                 # failed | needs_review
    code: str
    reason: str                 # plain language
    advice: str
    when: str                   # UTC ts
    account: str = ""


@dataclass
class MsgStats:
    periods: dict[str, dict[str, int]] = field(default_factory=dict)
    success_rate: float | None = None           # all-time sent / (sent + failed) within the filter
    success_rate_7d: float | None = None
    per_day: list[tuple[str, int]] = field(default_factory=list)      # local date, sent
    failures: list[Failure] = field(default_factory=list)
    filters: Filters = field(default_factory=Filters)


def _where(f: Filters) -> tuple[str, list[Any]]:
    cl: list[str] = []
    p: list[Any] = []
    if f.channel:
        cl.append("q.channel = ?")
        p.append(f.channel)
    if f.account_id not in (None, ""):
        cl.append("q.account_id = ?")
        p.append(str(f.account_id))
    if f.campaign_id is not None:
        cl.append("q.campaign_id = ?")
        p.append(int(f.campaign_id))
    if f.project_id is not None:
        cl.append("l.project_id = ?")
        p.append(int(f.project_id))
    return (" AND " + " AND ".join(cl)) if cl else "", p


_FROM = "FROM outreach_queue q LEFT JOIN leads l ON l.id = q.lead_id"
# when a row 'happened': the send time for sent items, else its last update
_TS = "CASE q.status WHEN 'sent' THEN COALESCE(q.sent_at, q.updated_at) ELSE q.updated_at END"


def _local_midnight(now: float, tz: tzinfo | None) -> datetime:
    loc = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now).astimezone()
    return loc.replace(hour=0, minute=0, second=0, microsecond=0)


def _u(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(TS_FMT)


def compute(repo: Any, filters: Filters | None = None, now: float | None = None, tz: tzinfo | None = None,
            days: int = 14, failures: int = 10) -> MsgStats:
    f = filters or Filters()
    now = time.time() if now is None else now
    where, params = _where(f)
    today0 = _local_midnight(now, tz)
    bounds = {"today": _u(today0), "week": _u(today0 - timedelta(days=6)), "all": None}
    out = MsgStats(filters=f)
    for name in PERIODS:
        counts = dict.fromkeys(KEYS, 0)
        start = bounds[name]
        rows = repo._q(f"SELECT q.status AS s, COUNT(*) AS n {_FROM} WHERE 1=1{where} "
                       + (f"AND ({_TS}) >= ? " if start else "") + "GROUP BY q.status",
                       [*params, *([start] if start else [])])
        for r in rows:
            k = _STATUS_KEY.get(r["s"])
            if k and k != "queued":
                counts[k] += r["n"]
        out.periods[name] = counts
    queued = sum(r["n"] for r in repo._q(
        f"SELECT COUNT(*) AS n {_FROM} WHERE q.status IN ('pending','sending'){where}", params))
    for name in PERIODS:
        out.periods[name]["queued"] = queued
    a = out.periods["all"]
    out.success_rate = a["sent"] / (a["sent"] + a["failed"]) if a["sent"] + a["failed"] else None
    w = out.periods["week"]
    out.success_rate_7d = w["sent"] / (w["sent"] + w["failed"]) if w["sent"] + w["failed"] else None

    # sent per local day, oldest first, zero-filled
    start_day = today0 - timedelta(days=days - 1)
    buckets = {(start_day + timedelta(days=i)).date().isoformat(): 0 for i in range(days)}
    for r in repo._q(f"SELECT q.sent_at AS t {_FROM} WHERE q.status = 'sent' AND q.sent_at >= ?{where}",
                     [_u(start_day), *params]):
        d = datetime.fromtimestamp(parse_utc(r["t"]), tz) if tz else datetime.fromtimestamp(parse_utc(r["t"])).astimezone()
        key = d.date().isoformat()
        if key in buckets:
            buckets[key] += 1
    out.per_day = list(buckets.items())
    out.failures = recent_failures(repo, f, failures)
    return out


def recent_failures(repo: Any, f: Filters | None = None, limit: int = 10) -> list[Failure]:
    f = f or Filters()
    where, params = _where(f)
    rows = repo._q(
        "SELECT q.id, q.lead_id, q.channel, q.status, q.error, q.error_code, q.account_id, "
        f"({_TS}) AS at, l.name AS lead_name, l.phone_norm, l.email {_FROM} "
        f"WHERE q.status IN ('failed','needs_review'){where} ORDER BY at DESC, q.id DESC LIMIT ?",
        [*params, int(limit)])
    out = []
    for r in rows:
        target = r["phone_norm"] if r["channel"] == "whatsapp" else (r["email"] or "")
        out.append(Failure(r["id"], r["lead_id"], r["lead_name"] or "(deleted lead)", target or "", r["channel"],
                           r["status"], r["error_code"] or "", reason_text(r["error_code"], r["error"]),
                           advice_for(r["error_code"], r["error"]), r["at"] or "", r["account_id"] or ""))
    return out


def rate_text(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate * 100:.0f}%"
