"""Sending accounts for the outreach runner (no Qt): who can send right now, per-account daily caps + warm-up, and
round-robin rotation.

WhatsApp accounts come from the ``whatsapp_accounts`` registry (each has its own Baileys auth folder); email
accounts come from ``email_auth`` (Google / SMTP). Both are presented to the runner as :class:`AccountInfo`.

Every account has its OWN daily cap and warm-up ramp: caps are counted from ``outreach_queue.account_id`` (sent +
needs_review count, because a needs_review message may have been delivered). An account that is capped, disconnected,
needs re-login or was paused by a fault is skipped; the run only stops when no selected account can send.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable

from .. import entitlements as ents
from . import outreach
from .outreach import TS_FMT, Limits, parse_utc

# states a status_fn may return; only these two can send
USABLE = frozenset({"connected", "ok", "starting", "connecting"})   # "connecting": the sender waits for it
EMAIL_CAP_KEY = "email.cap."          # + account id -> per-account daily cap (int)
WA_MODE_ACTIVE, WA_MODE_ROTATE = "active", "rotate"

STATE_TEXT = {
    "connected": "Connected", "ok": "Connected", "starting": "Connecting", "connecting": "Connecting",
    "qr": "Scan QR", "pairing": "Scan QR", "logged_out": "Logged out", "error": "Error",
    "disconnected": "Disconnected", "needs_reauth": "Sign in again", "paused": "Paused",
}


@dataclass
class AccountInfo:
    id: str
    label: str
    channel: str
    status: str = "connected"
    cap: int | None = None           # per-account override; None = the channel's Limits.daily_cap
    address: str = ""                # phone number / email address, for display
    active: bool = False             # WhatsApp: "active" account / email: default account

    @property
    def usable(self) -> bool:
        return self.status in USABLE

    @property
    def status_text(self) -> str:
        return STATE_TEXT.get(self.status, self.status.replace("_", " ").capitalize())


def _wa_status(state: str) -> str:
    return state if state else "logged_out"


def load_accounts(repo: Any, channel: str,
                  status_fn: Callable[[str, str], str | None] | None = None) -> list[AccountInfo]:
    """All accounts of a channel. ``status_fn(channel, id)`` (live state) overrides the persisted status."""
    out: list[AccountInfo] = []
    if channel == "whatsapp":
        active = repo.get_active_wa_account_id()
        for r in repo.list_wa_accounts():
            aid = str(int(r["id"]))
            live = status_fn("whatsapp", aid) if status_fn else None
            out.append(AccountInfo(aid, r["label"] or f"Account {aid}", "whatsapp", _wa_status(live or r["status"]),
                                   r["daily_cap"], r["phone"] or "", int(r["id"]) == active))
        return out
    from . import email_auth
    for a in email_auth.list_accounts(repo):
        live = status_fn("email", a.id) if status_fn else None
        status = live or ("needs_reauth" if a.needs_reauth else "ok")
        out.append(AccountInfo(a.id, a.display_name or a.email, "email", status, email_cap(repo, a.id), a.email,
                               a.is_default))
    return out


def email_cap(repo: Any, account_id: str) -> int | None:
    raw = repo.get_setting(EMAIL_CAP_KEY + account_id, "")
    try:
        return max(1, int(raw)) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None


def set_email_cap(repo: Any, account_id: str, cap: int | None) -> None:
    repo.set_setting(EMAIL_CAP_KEY + account_id, "" if cap is None else max(1, int(cap)))


class AccountPool:
    """Selection + caps for one channel. Not thread-safe by itself: owned by one runner thread."""

    def __init__(self, repo: Any, channel: str, accounts: list[AccountInfo], limits: Limits | None = None,
                 rotate: bool = False, clock: Callable[[], float] = time.time, tz: tzinfo | None = None) -> None:
        self.repo = repo
        self.channel = channel
        self.accounts = list(accounts)
        self.limits = (limits or Limits.load(repo, channel)).normalized()
        self.rotate = bool(rotate) and len(self.accounts) > 1
        self.clock = clock
        self.tz = tz
        self._last: str | None = None
        self._paused: dict[str, tuple[str, str]] = {}      # account id -> (code, message)

    # ---- construction
    @classmethod
    def build(cls, repo: Any, channel: str, selected: list[str] | None = None, rotate: bool = False,
              status_fn: Callable[[str, str], str | None] | None = None, limits: Limits | None = None,
              clock: Callable[[], float] = time.time, tz: tzinfo | None = None) -> "AccountPool":
        """``selected`` = account ids to use (None/empty = every account when rotating, else the active/default one)."""
        rotate = bool(rotate) and ents.current().allows("rotation")      # a locked feature is refused in the engine
        allacc = load_accounts(repo, channel, status_fn)
        if selected:
            want = [str(s) for s in selected]
            accs = [a for s in want for a in allacc if a.id == s]
        elif rotate:
            accs = allacc
        else:
            accs = [next((a for a in allacc if a.active), allacc[0])] if allacc else []
        return cls(repo, channel, accs, limits, rotate, clock, tz)

    # ---- time helpers (local calendar day)
    def _local(self, ts: float) -> datetime:
        return datetime.fromtimestamp(ts, self.tz) if self.tz else datetime.fromtimestamp(ts).astimezone()

    def _day_bounds(self, ts: float) -> tuple[datetime, datetime]:
        loc = self._local(ts)
        start = loc.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=1)

    @staticmethod
    def _u(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime(TS_FMT)

    def sent_today(self, account_id: str, now: float | None = None) -> int:
        start, end = self._day_bounds(self.clock() if now is None else now)
        return self.repo.count_sent_between(self.channel, self._u(start), self._u(end), account_id=account_id)

    def day_index(self, account_id: str, now: float | None = None) -> int:
        """1-based count of local days this ACCOUNT has sent on, counting today (drives its own warm-up ramp)."""
        start, _ = self._day_bounds(self.clock() if now is None else now)
        days = {self._local(parse_utc(h + ":00:00")).date()
                for h in self.repo.sent_hours(self.channel, self._u(start), account_id=account_id)}
        return len(days) + 1

    def cap(self, acct: AccountInfo, now: float | None = None) -> int:
        """Today's cap for one account: its override (or the channel default), reduced by ITS warm-up ramp."""
        lim = Limits(**{**self.limits.__dict__, "daily_cap": acct.cap if acct.cap is not None
                        else self.limits.daily_cap})
        return lim.cap_for_day(self.day_index(acct.id, now)) if lim.warmup else lim.daily_cap

    # ---- state
    def get(self, account_id: str) -> AccountInfo | None:
        return next((a for a in self.accounts if a.id == str(account_id)), None)

    def pause(self, account_id: str, code: str, message: str) -> None:
        self._paused[str(account_id)] = (code, message)

    def paused_reason(self, account_id: str) -> tuple[str, str] | None:
        return self._paused.get(str(account_id))

    def unavailable_reason(self, acct: AccountInfo) -> str:
        """'' when usable, else a short machine reason."""
        if acct.id in self._paused:
            return "paused:" + self._paused[acct.id][0]
        if not acct.usable:
            return acct.status
        return ""

    def usage(self, now: float | None = None) -> list[dict[str, Any]]:
        now = self.clock() if now is None else now
        out = []
        for a in self.accounts:
            cap, sent = self.cap(a, now), self.sent_today(a.id, now)
            why = self.unavailable_reason(a)
            out.append({"id": a.id, "label": a.label, "status": a.status, "status_text": a.status_text,
                        "address": a.address, "cap": cap, "sent_today": sent, "remaining": max(0, cap - sent),
                        "usable": not why, "reason": why, "capped": sent >= cap})
        return out

    def total_cap(self, now: float | None = None) -> int:
        return sum(u["cap"] for u in self.usage(now))

    def total_sent(self, now: float | None = None) -> int:
        return sum(u["sent_today"] for u in self.usage(now))

    def remaining(self, now: float | None = None) -> int:
        """Messages the usable accounts can still send today."""
        return sum(u["remaining"] for u in self.usage(now) if u["usable"])

    # ---- selection
    def pick(self, now: float | None = None, exclude: tuple[str, ...] = ()) -> tuple[AccountInfo | None, str]:
        """(account, '') or (None, reason) with reason in 'none' | 'all_capped' | 'unavailable'."""
        now = self.clock() if now is None else now
        cands = [a for a in self.accounts if a.id not in exclude]
        if not cands:
            return None, "none" if not self.accounts else "unavailable"
        if not self.rotate:
            cands = cands[:1]
        order = list(cands)
        if self.rotate and self._last is not None:
            ids = [a.id for a in order]
            if self._last in ids:
                i = ids.index(self._last) + 1
                order = order[i:] + order[:i]
        saw_usable_capped = False
        for a in order:
            if self.unavailable_reason(a):
                continue
            if self.sent_today(a.id, now) >= self.cap(a, now):
                saw_usable_capped = True
                continue
            return a, ""
        return None, "all_capped" if saw_usable_capped else "unavailable"

    def mark_used(self, account_id: str) -> None:
        self._last = str(account_id)

    def describe_unavailable(self) -> str:
        bits = []
        for a in self.accounts:
            why = self.unavailable_reason(a)
            if why.startswith("paused:"):
                bits.append(f"{a.label}: paused ({self._paused[a.id][1]})")
            elif why:
                bits.append(f"{a.label}: {a.status_text.lower()}")
        return "; ".join(bits) or "no account is available"


def to_json_ids(ids: list[str] | None) -> str:
    return json.dumps([str(i) for i in (ids or [])])


def from_json_ids(raw: str | None) -> list[str]:
    try:
        v = json.loads(raw or "[]")
        return [str(i) for i in v] if isinstance(v, list) else []
    except ValueError:
        return []


__all__ = ["AccountInfo", "AccountPool", "load_accounts", "email_cap", "set_email_cap", "outreach"]
