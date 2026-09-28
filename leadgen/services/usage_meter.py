"""Local plan-usage counters (no Qt, no network): what the license's limits are measured against.

Storage: table ``usage_counters(scope, day, metric, count, mac)`` (migration 5). ``scope`` is 'day' (period
``YYYY-MM-DD``, local calendar day) or 'month' (``YYYY-MM``); a row is created lazily, so a new day or month simply
starts at zero (midnight / the 1st, local time). Every row carries an HMAC under a per-install key (keystore.py, DPAPI),
so:

* a row that was edited or damaged fails verification and counts as "limit reached", never as zero;
* the clock cannot be turned back to reuse a day: "now" is the later of the wall clock and the latest time this
  install has seen (stored, authenticated, in the same table as scope 'seen').

Honest limit: someone who deletes rows AND the key file (or the whole database) starts from zero; the server does not
see these counters. The counters make casual circumvention (clock changes, editing a row) fail, nothing more.

Metrics: ``leads_added`` (NEW leads saved by searches: duplicates do not count; imports are not counted),
``searches`` (searches started), ``messages_sent`` (successful WhatsApp + email sends), ``ai_generations``
(successful BYOK AI calls -- a failed call is never counted, see services/lead_insight.py).
"""
from __future__ import annotations

import hmac
import hashlib
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from .. import entitlements as ents
from ..keystore import install_key

METRICS = ("leads_added", "searches", "messages_sent", "ai_generations")
# metric -> [(entitlement limit name, scope)]
LIMITS = {
    "leads_added": (("leads_per_day", "day"), ("leads_per_month", "month")),
    "searches": (("searches_per_day", "day"),),
    "messages_sent": (("messages_per_day", "day"),),
    "ai_generations": (("ai_generations_per_day", "day"),),
}
TAMPERED = 10 ** 9                 # what a damaged row reads as: far above any limit
SEEN_STEP = 60.0                   # the last-seen row is rewritten at most once a minute
_locks: dict[int, threading.RLock] = {}


def _period(scope: str, ts: float) -> str:
    d = datetime.fromtimestamp(ts)
    return d.strftime("%Y-%m-%d") if scope == "day" else d.strftime("%Y-%m")


def reset_text(scope: str) -> str:
    return "It resets at midnight." if scope == "day" else "It resets on the 1st of next month."


def limit_message(limit_name: str, limit: int) -> str:
    """Plain-language 'you used it all' text for a limit name (docs/ENTITLEMENTS.md)."""
    what = {"leads_per_day": ("new leads", "day"), "leads_per_month": ("new leads", "month"),
            "searches_per_day": ("searches", "day"), "messages_per_day": ("messages", "day"),
            "ai_generations_per_day": ("AI insights", "day")}.get(limit_name)
    if what is None:
        return "Your plan's limit has been reached."
    noun, per = what
    if limit == 0:
        return f"Your plan doesn't include {noun}."
    if limit == 1:
        noun = {"new leads": "new lead", "searches": "search", "messages": "message",
                "AI insights": "AI insight"}[noun]
    return f"Your plan allows {limit} {noun} per {per} — you've used all of {'it' if limit == 1 else 'them'}. " + \
        reset_text("day" if per == "day" else "month")


class UsageMeter:
    def __init__(self, repo: Any, clock: Callable[[], float] = time.time, key: bytes | None = None,
                 ent: Callable[[], ents.Entitlements] | None = None) -> None:
        self.repo = repo
        self.clock = clock
        self._key = key
        self._ent = ent or ents.current
        self._lock = _locks.setdefault(id(repo.db), threading.RLock())

    # ---- plumbing
    @property
    def key(self) -> bytes:
        if self._key is None:
            from pathlib import Path
            self._key = install_key(Path(self.repo.db.path).resolve().parent)
        return self._key

    def _mac(self, scope: str, day: str, metric: str, count: int) -> str:
        return hmac.new(self.key, f"{scope}|{day}|{metric}|{int(count)}".encode(), hashlib.sha256).hexdigest()

    def _read(self, c, scope: str, day: str, metric: str) -> int | None:
        """The stored count, TAMPERED for a damaged row, None when there is no row."""
        row = c.execute("SELECT count, mac FROM usage_counters WHERE scope=? AND day=? AND metric=?",
                        (scope, day, metric)).fetchone()
        if row is None:
            return None
        try:
            n = int(row["count"])
        except (TypeError, ValueError):
            return TAMPERED
        if n < 0 or not hmac.compare_digest(str(row["mac"] or ""), self._mac(scope, day, metric, n)):
            return TAMPERED
        return n

    def _write(self, c, scope: str, day: str, metric: str, n: int) -> None:
        c.execute("INSERT INTO usage_counters(scope, day, metric, count, mac) VALUES (?,?,?,?,?) "
                  "ON CONFLICT(scope, day, metric) DO UPDATE SET count=excluded.count, mac=excluded.mac",
                  (scope, day, metric, int(n), self._mac(scope, day, metric, n)))

    def now(self) -> float:
        """The later of the wall clock and the latest time seen here (a clock turned back never reopens a day)."""
        wall = float(self.clock())
        with self._lock:
            seen = self._read(self.repo.db.conn(), "seen", "", "ts")
            last = seen if seen is not None and seen != TAMPERED else 0
            eff = max(wall, float(last))
            if eff > last + SEEN_STEP or seen == TAMPERED:
                with self.repo.db.transaction() as c:
                    self._write(c, "seen", "", "ts", int(eff))
        return eff

    # ---- counting
    def used(self, metric: str, scope: str = "day") -> int:
        with self._lock:
            c = self.repo.db.conn()
            n = self._read(c, scope, _period(scope, self.now()), metric)
        return 0 if n is None else n

    def add(self, metric: str, n: int = 1) -> None:
        """Count ``n`` more. A damaged row stays damaged for its period (it is never 'repaired' by counting)."""
        if metric not in METRICS or n <= 0:
            return
        eff = self.now()
        with self._lock, self.repo.db.transaction() as c:
            for scope in ("day", "month"):
                day = _period(scope, eff)
                cur = self._read(c, scope, day, metric)
                if cur == TAMPERED:
                    continue
                self._write(c, scope, day, metric, (cur or 0) + int(n))

    # ---- limits
    def reached(self, metric: str, ent: ents.Entitlements | None = None) -> str | None:
        """The name of the first exhausted limit for this metric (e.g. 'leads_per_day'), else None."""
        ent = ent or self._ent()
        for name, scope in LIMITS.get(metric, ()):
            lim = ent.limit(name)
            if lim is not None and self.used(metric, scope) >= lim:
                return name
        return None

    def remaining(self, metric: str, ent: ents.Entitlements | None = None) -> int | None:
        """Smallest headroom over the metric's limits; None = unlimited."""
        ent = ent or self._ent()
        best: int | None = None
        for name, scope in LIMITS.get(metric, ()):
            r = ent.remaining(name, self.used(metric, scope))
            if r is not None and (best is None or r < best):
                best = r
        return best

    def message(self, limit_name: str, ent: ents.Entitlements | None = None) -> str:
        ent = ent or self._ent()
        return limit_message(limit_name, ent.limit(limit_name) or 0)

    def seconds_to_reset(self, limit_name: str) -> float:
        eff = datetime.fromtimestamp(self.now())
        month = dict(LIMITS["leads_added"]).get(limit_name) == "month" or limit_name == "leads_per_month"
        if month:
            nxt = (eff.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=32)).replace(day=1)
        else:
            nxt = eff.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return max(1.0, nxt.timestamp() - eff.timestamp())

    def snapshot(self, ent: ents.Entitlements | None = None) -> list[dict]:
        """One row per limit that is measured here, for the meters: name, title, limit, used, remaining, ratio."""
        ent = ent or self._ent()
        out = []
        for metric in METRICS:
            for name, scope in LIMITS[metric]:
                lim = ent.limit(name)
                used = self.used(metric, scope)
                out.append({"name": name, "metric": metric, "scope": scope, "title": ents.LIMIT_TITLES[name],
                            "limit": lim, "used": used if used < TAMPERED else (lim or 0),
                            "remaining": None if lim is None else max(0, lim - used),
                            "ratio": None if lim is None else (1.0 if lim == 0 else min(1.0, used / lim))})
        return out


def level(ratio: float | None) -> str:
    """'ok' | 'warn' (>= 80 %) | 'full' (>= 100 %) | 'unlimited'."""
    if ratio is None:
        return "unlimited"
    return "full" if ratio >= 1.0 else ("warn" if ratio >= 0.8 else "ok")


def meter_for(repo: Any) -> UsageMeter:
    """The shared meter of a repository (created on first use)."""
    m = getattr(repo, "_usage_meter", None)
    if m is None:
        m = UsageMeter(repo)
        try:
            repo._usage_meter = m
        except AttributeError:
            pass
    return m
