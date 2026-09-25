"""Pre-flight report for a send run (no Qt, no writes): what WOULD happen if the user pressed Start now.

Used by the pre-flight dialog (manual runs) and by scheduled runs (which must pass the same checks). Shows: which
accounts will send and their status, how many messages, per-account caps remaining, an estimated duration from the
delays, the first three merged messages, how many queued items will be skipped and why, and any warnings.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from typing import Any, Callable

from . import outreach, usage_meter
from .accounts import AccountPool
from .outreach import Limits, check_eligibility, utc_str
from .reasons import reason_text

# average per-message overhead on top of the gap between messages (typing pause + network + ack), seconds
_OVERHEAD = {"whatsapp": {"off": 1.5, "fast": 2.5, "natural": 5.0}, "email": {"off": 2.0, "fast": 2.0, "natural": 2.0}}


@dataclass
class Preflight:
    channel: str
    requested: int                       # N asked for (0 = everything queued)
    planned: int                         # what will actually be attempted
    pending: int                         # due pending items in scope
    accounts: list[dict[str, Any]] = field(default_factory=list)
    caps_remaining: int = 0
    est_seconds: float = 0.0
    first: list[dict[str, Any]] = field(default_factory=list)   # first 3 merged messages
    skips: dict[str, int] = field(default_factory=dict)         # machine reason -> count (will be skipped)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    needs_review: int = 0
    quiet_now: bool = False
    starts_in_s: float = 0.0             # >0 when quiet hours delay the start
    rotate: bool = False
    campaign_id: int | None = None
    typing_mode: str = ""

    @property
    def can_start(self) -> bool:
        return not self.blockers and self.planned > 0

    @property
    def skip_lines(self) -> list[tuple[str, int, str]]:
        return [(k, n, reason_text(k)) for k, n in sorted(self.skips.items(), key=lambda kv: -kv[1])]

    def duration_text(self) -> str:
        return fmt_duration(self.est_seconds)


def fmt_duration(s: float) -> str:
    s = int(round(s))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min" + (f" {s % 60} s" if s % 60 and s < 600 else "")
    h, m = divmod(s // 60, 60)
    return f"{h} h {m} min" if m else f"{h} h"


def build_preflight(repo: Any, channel: str, n: int = 0, *, accounts: list[str] | None = None, rotate: bool = False,
                    campaign_id: int | None = None, limits: Limits | None = None,
                    status_fn: Callable[[str, str], str | None] | None = None,
                    clock: Callable[[], float] = time.time, tz: tzinfo | None = None,
                    history_days: int | None = None, recent_contact_s: float = 24 * 3600,
                    pool: AccountPool | None = None, typing_mode: str | None = None) -> Preflight:
    """``n`` = how many messages to send (0 = every eligible queued message, still capped per account)."""
    if channel not in outreach.CHANNELS:
        raise ValueError(f"invalid channel: {channel}")
    limits = (limits or Limits.load(repo, channel)).normalized()
    now = clock()
    pool = pool or AccountPool.build(repo, channel, accounts, rotate, status_fn, limits, clock, tz)
    pf = Preflight(channel=channel, requested=int(n or 0), planned=0, pending=0, rotate=pool.rotate,
                   campaign_id=campaign_id)
    usage = pool.usage(now)
    pf.accounts = usage
    pf.needs_review = repo.queue_counts(channel).get("needs_review", 0)
    if not pool.accounts:
        pf.blockers.append(f"No {'WhatsApp' if channel == 'whatsapp' else 'email'} account is set up. Add one first.")
    else:
        pf.caps_remaining = sum(u["remaining"] for u in usage if u["usable"])
        if not any(u["usable"] for u in usage):
            why = pool.describe_unavailable()
            pf.blockers.append(f"No selected account can send right now ({why}).")
        elif pf.caps_remaining <= 0:
            pf.blockers.append("Every selected account has reached today's daily limit.")
        for u in usage:
            if u["usable"] and u["status"] in ("starting", "connecting"):
                pf.warnings.append(f"{u['label']} is still connecting; the first send waits for it (up to 45 s).")
            if u["usable"] and u["capped"]:
                pf.warnings.append(f"{u['label']} already reached its daily limit and will be skipped.")
            elif not u["usable"]:
                pf.warnings.append(f"{u['label']}: {u['status_text'].lower()}, it will be skipped.")
    meter = usage_meter.UsageMeter(repo, clock)
    plan_room = meter.remaining("messages_sent")            # the license's messages-per-day allowance
    if plan_room is not None and pool.accounts:
        if plan_room <= 0:
            pf.blockers.append(meter.message("messages_per_day"))
            pf.caps_remaining = 0
        elif plan_room < pf.caps_remaining:
            pf.caps_remaining = plan_room
            pf.warnings.append(f"Your plan allows {plan_room} more message{'s' if plan_room != 1 else ''} today "
                               "(WhatsApp and email together).")
    st = outreach.load_run_state(repo, channel)
    if st.get("state") == "fault":
        pf.warnings.append("The last run was paused: " + (st.get("message") or st.get("code") or "see the banner")
                           + " Starting now resumes it.")
    if pf.needs_review:
        pf.warnings.append(f"{pf.needs_review} message{'s' if pf.needs_review != 1 else ''} need your review "
                           "(not retried automatically).")

    # quiet hours
    loc = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now).astimezone()
    if limits.in_quiet_hours(loc.hour):
        pf.quiet_now = True
        end = loc.replace(hour=limits.quiet_end, minute=0, second=0, microsecond=0)
        if end <= loc:
            end += timedelta(days=1)
        pf.starts_in_s = max(0.0, end.timestamp() - now)
        pf.warnings.append(f"Quiet hours are active: sending will wait until {limits.quiet_end:02d}:00.")

    # walk the queue exactly like the runner would (read-only)
    want = int(n) if n else 10 ** 9
    room = pf.caps_remaining if pool.accounts else 0
    scan_cap = min(want, room) if room else 0
    sim = _Simulator(pool, now)
    for item in _due_items(repo, channel, now, campaign_id):
        pf.pending += 1
        if pf.planned >= scan_cap:
            continue                                   # already have enough; the rest is not looked at
        lead = repo.get_lead(item["lead_id"])
        why = check_eligibility(repo, channel, item, lead, now, recent_contact_s, history_days)
        if why:
            pf.skips[why] = pf.skips.get(why, 0) + 1
            continue
        acct = sim.next_account()
        if acct is None:
            continue
        pf.planned += 1
        if len(pf.first) < 3:
            pf.first.append({
                "lead": lead["name"] or "(unnamed)",
                "to": lead["phone_norm"] if channel == "whatsapp" else lead["email"],
                "subject": item["subject"] or "", "body": item["body"],
                "account": acct.label, "queue_id": item["id"]})
    if pool.accounts and pf.planned == 0 and not pf.blockers:
        pf.blockers.append("Nothing eligible to send: the queue is empty or every queued message would be skipped.")
    if want < 10 ** 9 and pf.planned < want and pf.planned > 0 and not pf.blockers:
        pf.warnings.append(f"Only {pf.planned} of the {want} requested messages can be sent "
                           "(queue size, skips or daily limits).")

    mode = typing_mode or (repo.get_setting("wa.typing_mode", "natural") if channel == "whatsapp" else "natural")
    pf.typing_mode = mode if channel == "whatsapp" else ""
    per = _OVERHEAD[channel].get(mode or "natural", 5.0)
    gap = (limits.min_delay_s + limits.max_delay_s) / 2.0
    pf.est_seconds = pf.starts_in_s + max(0, pf.planned - 1) * gap + pf.planned * per
    return pf


def _due_items(repo: Any, channel: str, now: float, campaign_id: int | None):
    cl, p = ("", []) if campaign_id is None else (" AND campaign_id = ?", [int(campaign_id)])
    return repo._q("SELECT * FROM outreach_queue WHERE channel = ? AND status = 'pending' "
                   f"AND (scheduled_at IS NULL OR scheduled_at <= ?){cl} "
                   "ORDER BY (scheduled_at IS NOT NULL), scheduled_at, id", [channel, utc_str(now), *p])


class _Simulator:
    """Assigns accounts to planned messages the way the runner will (rotation + remaining caps), without writes."""

    def __init__(self, pool: AccountPool, now: float) -> None:
        self.pool = pool
        self.remaining = {u["id"]: u["remaining"] for u in pool.usage(now) if u["usable"]}
        self.last: str | None = pool._last

    def next_account(self):
        if not self.pool.rotate:
            first = self.pool.accounts[0] if self.pool.accounts else None
            if first is None or self.remaining.get(first.id, 0) <= 0:
                return None
            self.remaining[first.id] -= 1
            return first
        order = [a for a in self.pool.accounts if self.remaining.get(a.id, 0) > 0]
        if not order:
            return None
        ids = [a.id for a in order]
        if self.last in ids:
            i = ids.index(self.last) + 1
            order = order[i:] + order[:i]
        a = order[0]
        self.remaining[a.id] -= 1
        self.last = a.id
        return a
