"""Channel-agnostic outreach logic: template merge, limits, queue enqueue and the send runner.

Pure Python - no Qt. The runner is driven by an injected ``send_fn(item, lead) -> (ok, error)``
(WhatsApp: ``whatsapp.WhatsAppSender``; email: the email sender) and injectable clock / sleep / RNG /
timezone so every time-related rule is unit-testable.

Timestamps in the DB are UTC strings ``YYYY-MM-DD HH:MM:SS`` (same format as ``repo._now``). "Today",
quiet hours and warm-up days are evaluated in LOCAL time (``tz`` param, default = system local zone).
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable, Mapping, Sequence

from .. import entitlements as ents
from . import usage_meter

log = logging.getLogger(__name__)

CHANNELS = ("whatsapp", "email")
SENT_KIND = {"whatsapp": "whatsapp_sent", "email": "email_sent"}
TS_FMT = "%Y-%m-%d %H:%M:%S"

# Errors that describe the lead's data, not the health of the sending channel. They are marked
# 'failed' but do NOT count toward the consecutive-failure abort.
NON_FATAL_ERRORS = frozenset({"invalid_number", "invalid_email", "not_on_whatsapp"})

# Words that usually mean "stop contacting me" in a reply. Only used to *flag* a reply for manual
# marking (spec req. 7) - nothing is auto-opted-out.
OPT_OUT_KEYWORDS = ("stop", "unsubscribe", "opt out", "optout", "remove me", "don't message", "dont message",
                    "do not message", "do not contact", "band karo", "mat bhejo")

MERGE_TAGS = ("name", "first_name", "city", "niche", "my_name", "my_signature")
_TAG_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ChannelUnavailable(Exception):
    """Raised by a send_fn when the channel itself can't send BEFORE anything went out (e.g. WhatsApp logged out).
    The runner puts the item back to 'pending' and stops cleanly instead of burning items as failures.
    ``code`` (optional): logged_out | not_connected | ..."""

    def __init__(self, message: str = "", code: str = "") -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _get(obj: Any, key: str, default: Any = "") -> Any:
    if obj is None:
        return default
    try:
        v = obj[key]
    except (KeyError, IndexError, TypeError):
        v = getattr(obj, key, default) if not isinstance(obj, Mapping) else default
    return default if v is None else v


def utc_str(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime(TS_FMT)


def parse_utc(s: str) -> float:
    return datetime.strptime(s[:19], TS_FMT).replace(tzinfo=timezone.utc).timestamp()


def _to_utc_str(value: Any) -> str | None:
    """Accept None / epoch float / datetime (naive = local) / 'YYYY-MM-DD HH:MM:SS' UTC string."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return utc_str(float(value))
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.astimezone()
        return dt.astimezone(timezone.utc).strftime(TS_FMT)
    s = str(value).strip().replace("T", " ")
    parse_utc(s)  # validate
    return s[:19]


def looks_like_opt_out(text: str) -> bool:
    t = " " + re.sub(r"\s+", " ", (text or "").lower()) + " "
    return any(re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", t) for k in OPT_OUT_KEYWORDS)


# ---------------------------------------------------------------------------
# templates
# ---------------------------------------------------------------------------
def merge_template(body: str, lead: Any, sender: Mapping[str, Any] | None = None) -> str:
    """Replace {name} {first_name} {city} {niche} {my_name} {my_signature}.
    Unknown tags (and literal braces) are left untouched; missing values become ''."""
    if not body:
        return ""
    name = str(_get(lead, "name", "")).strip()
    values = {
        "name": name,
        "first_name": name.split()[0] if name else "",
        "city": str(_get(lead, "city", "")).strip(),
        "niche": str(_get(lead, "niche", "")).strip(),
        "my_name": str(_get(sender, "my_name", "")).strip(),
        "my_signature": str(_get(sender, "my_signature", "")).strip(),
    }
    return _TAG_RE.sub(lambda m: values[m.group(1)] if m.group(1) in values else m.group(0), body)


def sender_from_settings(repo: Any) -> dict[str, str]:
    def first(*keys: str) -> str:
        for k in keys:
            v = repo.get_setting(k)
            if v:
                return v
        return ""
    return {"my_name": first("my_name", "user_name", "sender_name", "name"),
            "my_signature": first("my_signature", "signature")}


# ---------------------------------------------------------------------------
# limits
# ---------------------------------------------------------------------------
@dataclass
class Limits:
    daily_cap: int = 30
    min_delay_s: float = 45.0
    max_delay_s: float = 120.0
    quiet_start: int = 21        # local hour quiet period starts (inclusive)
    quiet_end: int = 9           # local hour quiet period ends (exclusive); start == end => no quiet hours
    warmup: bool = False
    warmup_start: int = 5        # day 1 cap when warm-up is on
    warmup_step: int = 5         # +N per sending day (day2=10, day3=15 ... up to daily_cap)
    stop_after_consecutive_failures: int = 3
    stop_after_bounces: int = 3      # bounced / rejected recipients in a row before the run pauses

    @classmethod
    def defaults(cls, channel: str) -> "Limits":
        if channel == "email":
            return cls(daily_cap=40, min_delay_s=20.0, max_delay_s=60.0)
        return cls()

    @staticmethod
    def setting_key(channel: str) -> str:
        return f"limits.{channel}"

    @classmethod
    def load(cls, repo: Any, channel: str) -> "Limits":
        lim = cls.defaults(channel)
        raw = repo.get_setting(cls.setting_key(channel))
        if raw:
            try:
                data = json.loads(raw)
            except ValueError:
                data = {}
            known = {f.name for f in fields(cls)}
            for k, v in (data or {}).items():
                if k in known:
                    setattr(lim, k, v)
        return lim.normalized()

    def save(self, repo: Any, channel: str) -> None:
        repo.set_setting(self.setting_key(channel), json.dumps(asdict(self.normalized())))

    def normalized(self) -> "Limits":
        def i(v: Any, lo: int, hi: int, d: int) -> int:
            try:
                return max(lo, min(hi, int(v)))
            except (TypeError, ValueError):
                return d

        def f(v: Any, d: float) -> float:
            try:
                return max(0.0, float(v))
            except (TypeError, ValueError):
                return d
        self.daily_cap = i(self.daily_cap, 0, 100000, 30)
        self.min_delay_s = f(self.min_delay_s, 45.0)
        self.max_delay_s = max(self.min_delay_s, f(self.max_delay_s, 120.0))
        self.quiet_start = i(self.quiet_start, 0, 23, 21)
        self.quiet_end = i(self.quiet_end, 0, 23, 9)
        self.warmup = bool(self.warmup) if not isinstance(self.warmup, str) else self.warmup.lower() in (
            "1", "true", "yes", "on")
        self.warmup_start = i(self.warmup_start, 1, 100000, 5)
        self.warmup_step = i(self.warmup_step, 0, 100000, 5)
        self.stop_after_consecutive_failures = i(self.stop_after_consecutive_failures, 1, 1000, 3)
        self.stop_after_bounces = i(self.stop_after_bounces, 1, 1000, 3)
        return self

    def cap_for_day(self, day_index: int) -> int:
        """day_index is 1-based sending day. Without warm-up it is just daily_cap."""
        if not self.warmup:
            return self.daily_cap
        return min(self.daily_cap, self.warmup_start + self.warmup_step * (max(1, day_index) - 1))

    def in_quiet_hours(self, hour: int) -> bool:
        s, e = self.quiet_start, self.quiet_end
        if s == e:
            return False
        return s <= hour < e if s < e else (hour >= s or hour < e)


# ---------------------------------------------------------------------------
# enqueue / opt-out
# ---------------------------------------------------------------------------
def enqueue(repo: Any, lead_ids: Sequence[int], channel: str, template_id: int | None = None,
            body: str | None = None, subject: str | None = None, campaign_id: int | None = None,
            schedule_start: Any = None, sender: Mapping[str, Any] | None = None,
            allow_resend: bool = False, project_id: int | None = None,
            history_days: int | None = None, now: float | None = None) -> dict[str, int]:
    """Queue one message per lead. Body/subject are merged NOW (what you preview is what gets sent).

    Contact history: a phone/email already messaged on this channel within the history window (default 30 days, any
    project, any account) is NOT queued (counted as ``recently_contacted``) unless ``allow_resend`` (the user's
    explicit override, remembered on the queue item so the runner honours it too).

    Returns counts: queued, duplicate, recently_contacted, suppressed, no_phone, no_email, opted_out, bad, missing,
    total."""
    if channel not in CHANNELS:
        raise ValueError(f"invalid channel: {channel}")
    if template_id is not None:
        tpl = repo.get_template(template_id)
        if tpl is None:
            raise ValueError(f"template {template_id} not found")
        if tpl["channel"] != channel:
            raise ValueError(f"template {template_id} is for {tpl['channel']}, not {channel}")
        if body is None:
            body = tpl["body"]
        if subject is None:
            subject = tpl["subject"]
    if not (body or "").strip():
        raise ValueError("message body is empty")
    sender = sender if sender is not None else sender_from_settings(repo)
    scheduled = _to_utc_str(schedule_start)
    counts = dict.fromkeys(("queued", "duplicate", "recently_contacted", "suppressed", "no_phone", "no_email",
                            "opted_out", "bad", "missing"), 0)
    plan = ents.current()
    if plan.blocked("messages_per_day"):
        raise ents.PlanLimitError("Your plan doesn't include sending messages.", "plan_limit:messages_per_day")
    if campaign_id is not None:
        ents.require_feature("campaigns", plan)
    seen: set[int] = set()
    days = repo.contact_history_days() if history_days is None else int(history_days)
    since = utc_str((time.time() if now is None else now) - days * 86400) if days > 0 else None
    with repo.db.transaction():
        if campaign_id is not None and project_id is not None:
            repo.set_campaign_project(campaign_id, project_id)  # only fills a campaign that has no project yet
        for raw_id in lead_ids:
            lid = int(raw_id)
            if lid in seen:
                counts["duplicate"] += 1
                continue
            seen.add(lid)
            lead = repo.get_lead(lid)
            if lead is None:
                counts["missing"] += 1
                continue
            if lead["status"] == "optout":
                counts["opted_out"] += 1
                continue
            if lead["status"] == "bad":
                counts["bad"] += 1
                continue
            if channel == "whatsapp" and not lead["phone_norm"]:
                counts["no_phone"] += 1
                continue
            if channel == "email" and not (lead["email"] or "").strip():
                counts["no_email"] += 1
                continue
            if repo.is_suppressed(lead["phone_norm"], lead["email"]):
                counts["suppressed"] += 1
                continue
            # "already sent" is judged by the contact-history window below, not by "ever sent"
            if repo.has_queue_item(lid, channel, ("pending", "sending", "needs_review")):
                counts["duplicate"] += 1
                continue
            if since and not allow_resend and (repo.contacted_since(
                    channel, repo.contact_target(channel, lead["phone_norm"], lead["email"]), since)
                    or repo.lead_sent_since(lid, channel, since)):
                counts["recently_contacted"] += 1
                continue
            repo.add_queue_item(lid, channel, merge_template(body or "", lead, sender),
                                merge_template(subject or "", lead, sender), template_id, scheduled, campaign_id,
                                override_history=allow_resend)
            if lead["status"] == "new":
                repo.update_lead(lid, {"status": "queued"})
            counts["queued"] += 1
    counts["total"] = len(lead_ids)
    return counts


def plan_overflow_today(repo: Any, queued: int) -> int:
    """Informational: how many of ``queued`` messages exceed what today's plan allowance still covers. They are not
    refused (the runner sends them on the following days); 0 when the plan has no daily message limit."""
    room = usage_meter.meter_for(repo).remaining("messages_sent")
    return 0 if room is None else max(0, int(queued) - room)


def mark_opt_out(repo: Any, lead_id: int, reason: str = "opt-out") -> bool:
    """Add the lead's phone/email to the suppression list, set status 'optout', skip its pending items."""
    lead = repo.get_lead(lead_id)
    if lead is None:
        return False
    with repo.db.transaction():
        if lead["phone_norm"]:
            repo.add_suppression(phone=lead["phone_norm"], reason=reason)
        if (lead["email"] or "").strip():
            repo.add_suppression(email=lead["email"], reason=reason)
        repo.update_lead(lead_id, {"status": "optout"})
        n = repo.skip_pending_for_lead(lead_id, "opted_out")
        repo.log_activity(lead_id, "optout", reason + (f" ({n} queued message(s) cancelled)" if n else ""))
    return True


# ---------------------------------------------------------------------------
# send errors: machine code + "did it maybe go out?" + what to do about it
# ---------------------------------------------------------------------------
class SendError(str):
    """A failure text that also carries a machine ``code`` and whether the message MAY have been delivered.

    It is a plain ``str`` everywhere (DB, logs, tests) - the runner reads the extra attributes when present."""
    code: str
    uncertain: bool

    def __new__(cls, text: str, code: str = "", uncertain: bool = False) -> "SendError":
        o = super().__new__(cls, text)
        o.code = code
        o.uncertain = bool(uncertain)
        return o


@dataclass(frozen=True)
class Failure:
    code: str = ""
    uncertain: bool = False          # the message may have been delivered -> needs_review, never retried
    pause: str = ""                  # PAUSE_INFO key when this failure must stop the run
    non_fatal: bool = False          # about the lead's data, not the channel's health
    bounce: bool = False             # counts toward the bounce streak
    account_fault: bool = False      # the ACCOUNT is at fault (logged out / auth) - other accounts may carry on


_FAILURES: dict[str, Failure] = {
    **{c: Failure(c, non_fatal=True) for c in ("invalid_number", "invalid_email", "not_on_whatsapp", "bad_number",
                                               "no_phone", "no_email", "empty_message", "empty_body", "suppressed")},
    "timeout": Failure("timeout", uncertain=True, pause="ack_timeout"),
    "unexpected_error": Failure("unexpected_error", uncertain=True, pause="unexpected_error"),
    "rate_limited": Failure("rate_limited", pause="rate_limited"),
    "quota": Failure("quota", pause="rate_limited"),
    "logged_out": Failure("logged_out", pause="logged_out", account_fault=True),
    "not_connected": Failure("not_connected", pause="account_disconnected", account_fault=True),
    "auth": Failure("auth", pause="auth_failed", account_fault=True),
    "recipient": Failure("recipient", non_fatal=True, bounce=True),
}
_GUESS = (
    ("did not answer in time", "timeout"), ("timed out", "timeout"), ("limiting", "rate_limited"),
    ("rate limit", "rate_limited"), ("too many", "rate_limited"), ("logged out", "logged_out"),
    ("sending limit", "quota"), ("quota", "quota"), ("daily limit", "quota"), ("sign in again", "auth"),
    ("revoked", "auth"), ("authentication", "auth"), ("app password", "auth"),
    ("rejected", "recipient"), ("bounce", "recipient"),
)


def classify_failure(err: Any) -> Failure:
    """Map a send_fn error (SendError, machine code, or free text) to how the runner must react."""
    code = str(getattr(err, "code", "") or "")
    text = str(err or "").strip()
    if not code:
        code = text if text in _FAILURES else ""
    if not code:
        low = text.lower()
        code = next((c for needle, c in _GUESS if needle in low), "")
    f = _FAILURES.get(code)
    if f is None:
        f = Failure(code or "send_failed")
    if getattr(err, "uncertain", False) and not f.uncertain:
        f = Failure(f.code, uncertain=True, pause=f.pause or "ack_timeout")
    return f


# pause code -> (title, what to do). Shown in the paused banner, the desktop notification and the send log.
PAUSE_INFO: dict[str, tuple[str, str]] = {
    "consecutive_failures": ("Too many failed sends in a row", "Check the connection and the account, then resume."),
    "rate_limited": ("The provider is limiting this account",
                     "Stop for a while, lower the daily volume, then resume."),
    "ack_timeout": ("A send was not confirmed",
                    "It may or may not have been delivered. Open Needs review, check the chat / sent folder, then "
                    "resume."),
    "logged_out": ("The account was logged out", "Link the account again (Settings), then resume."),
    "account_disconnected": ("No account is connected", "Reconnect an account, then resume."),
    "auth_failed": ("Sign-in expired or was refused", "Sign in to the account again, then resume."),
    "bounce_rate": ("Too many recipients bounced", "Check the addresses and your sender reputation, then resume."),
    "unexpected_error": ("Unexpected error while sending",
                         "The message may have gone out: it is in Needs review. Check it, then resume."),
    "db_error": ("A send result could not be saved",
                 "Do not resend blindly: the message may have gone out. Check Needs review after restarting."),
}


def pause_text(code: str, detail: str = "") -> str:
    title, advice = PAUSE_INFO.get(code, ("Sending was paused", "Check the details, then resume."))
    return f"{title}. {advice}" + (f" ({detail})" if detail else "")


# ---------------------------------------------------------------------------
# persisted runner state (survives an app restart; the user must act to resume)
# ---------------------------------------------------------------------------
RUN_STATE_KEY = "runner.state."


def load_run_state(repo: Any, channel: str) -> dict[str, Any]:
    try:
        d = json.loads(repo.get_setting(RUN_STATE_KEY + channel, "") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def save_run_state(repo: Any, channel: str, state: dict[str, Any]) -> None:
    repo.set_setting(RUN_STATE_KEY + channel, json.dumps(state))


def clear_run_state(repo: Any, channel: str) -> None:
    repo.set_setting(RUN_STATE_KEY + channel, "")


INTERRUPTED_MESSAGE = ("interrupted: LeadGen closed or crashed while this message was being sent. It may or may not "
                       "have been delivered, so it was NOT retried. Check the chat / sent folder.")


def recover_interrupted(repo: Any, channel: str | None = None) -> list[int]:
    """Startup crash recovery: every 'sending' item becomes 'needs_review' (never auto-retried). Also turns a
    persisted 'running' runner state into 'interrupted'. Returns the queue ids that need review."""
    ids = repo.interrupted_to_review(channel, INTERRUPTED_MESSAGE)
    for ch in ([channel] if channel else CHANNELS):
        st = load_run_state(repo, ch)
        if st.get("state") == "running":
            st.update(state="interrupted", code="interrupted",
                      message="LeadGen closed while a send run was active.", ts=utc_str(time.time()))
            save_run_state(repo, ch, st)
    return ids


# ---------------------------------------------------------------------------
# eligibility (shared by the runner, the pre-flight report and schedules)
# ---------------------------------------------------------------------------
def check_eligibility(repo: Any, channel: str, item: Any, lead: Any, now: float, recent_contact_s: float = 24 * 3600,
                      history_days: int | None = None) -> str:
    """'' when the item may be sent, else the machine reason it must be skipped. No writes."""
    if lead is None:
        return "lead_deleted"
    if lead["status"] == "optout":
        return "opted_out"
    if lead["status"] == "bad":
        return "bad_lead"
    if lead["status"] == "replied" or lead["pipeline"] in ("Replied", "Won", "Lost"):
        return "lead_closed"
    if channel == "whatsapp" and not lead["phone_norm"]:
        return "no_phone"
    if channel == "email" and not (lead["email"] or "").strip():
        return "no_email"
    if repo.is_suppressed(lead["phone_norm"], lead["email"]):
        return "suppressed"
    if not (item["body"] or "").strip():
        return "empty_body"
    if repo.has_queue_item(lead["id"], channel, ("sending", "needs_review"), exclude_id=item["id"]):
        return "duplicate"
    if recent_contact_s > 0 and repo.lead_sent_since(lead["id"], channel, utc_str(now - recent_contact_s)):
        return "recently_contacted"
    days = repo.contact_history_days() if history_days is None else history_days
    if days > 0 and not _get(item, "override_history", 0):
        since = utc_str(now - days * 86400)
        target = repo.contact_target(channel, lead["phone_norm"], lead["email"])
        if (target and repo.contacted_since(channel, target, since)) or repo.lead_sent_since(lead["id"], channel, since):
            return "contact_history"
    return ""


# ---------------------------------------------------------------------------
# runner
# ---------------------------------------------------------------------------
@dataclass
class Step:
    kind: str                 # sent|failed|skipped|wait|idle|paused|cancelled|aborted|unavailable|batch_done|rotate
    item_id: int | None = None
    reason: str = ""
    wait_s: float = 0.0


@dataclass
class RunStats:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    needs_review: int = 0
    reasons: dict[str, int] = field(default_factory=dict)


class OutreachRunner:
    """Sends pending queue items for one channel, one at a time, obeying Limits.

    ``run_once()`` never sleeps: it either processes exactly one item (send / skip) or returns a
    ``Step('wait', reason, wait_s)`` telling the caller how long to wait. ``run()`` loops over it,
    performs waits in small interruptible slices and emits events via ``on_event(name, payload)``:
    started, sending, sent, failed, needs_review, skipped, waiting{seconds, reason}, paused, resumed,
    auto_paused{code, message}, account_paused, finished{reason,...}.
    Designed to run on a worker thread; pause()/resume()/cancel() are thread-safe.

    Safety rules (see docs/SPEC.md, Milestone O): the item is marked 'sending' (durable, with an attempt id and the
    account) BEFORE the send call; anything that may have been delivered but is not confirmed becomes
    'needs_review' and is never retried automatically; risky signals (logged out, rate limit, ack timeout, repeated
    failures / bounces, no usable account) stop the run with a reason code (``pause_code``) and persist it.

    ``pool`` (services.accounts.AccountPool) enables per-account caps, warm-up and round-robin rotation; without it
    the runner behaves as a single implicit account (used by tests and custom senders).
    ``max_messages`` = "send next N": stops after N send attempts. ``campaign_id`` limits the run to one campaign.
    """

    def __init__(self, repo: Any, channel: str, send_fn: Callable[[dict, dict], tuple[bool, str | None]],
                 limits: Limits | None = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 on_event: Callable[[str, dict], None] | None = None,
                 rng: random.Random | None = None, tz: tzinfo | None = None,
                 max_wait_s: float = 12 * 3600, wait_across_days: bool = False,
                 tick_s: float = 1.0, recent_contact_s: float = 24 * 3600, *,
                 pool: Any = None, max_messages: int | None = None, campaign_id: int | None = None,
                 history_days: int | None = None, run_params: dict[str, Any] | None = None,
                 persist_state: bool = True) -> None:
        if channel not in CHANNELS:
            raise ValueError(f"invalid channel: {channel}")
        self.repo = repo
        self.channel = channel
        self.send_fn = send_fn
        self.limits = (limits or Limits.load(repo, channel)).normalized()
        self.clock = clock
        self.sleep = sleep
        self.on_event = on_event
        self.rng = rng or random.Random()
        self.tz = tz
        self.max_wait_s = max_wait_s
        self.wait_across_days = wait_across_days
        self.tick_s = tick_s
        self.recent_contact_s = recent_contact_s
        self.pool = pool
        self.max_messages = None if max_messages is None else max(0, int(max_messages))
        self.campaign_id = campaign_id
        self.history_days = history_days
        self.run_params = dict(run_params or {})
        self.persist_state = persist_state
        self.run_id = uuid.uuid4().hex[:12]
        self.stats = RunStats()
        self.consecutive_failures = 0
        self.bounce_streak = 0
        self.attempts = 0
        self.finish_reason = ""
        self.finish_message = ""
        self.pause_code = ""
        self._next_allowed: float | None = None
        self._initialized = False
        self._aborted = ""
        self._unavailable = ""
        self._pause = threading.Event()
        self._cancel = threading.Event()

    # ---- control (thread-safe) ----
    def pause(self) -> None:
        self._pause.set()

    def resume(self) -> None:
        self._pause.clear()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    # ---- time ----
    def _local(self, ts: float) -> datetime:
        return datetime.fromtimestamp(ts, self.tz) if self.tz else datetime.fromtimestamp(ts).astimezone()

    def _day_bounds(self, ts: float) -> tuple[datetime, datetime]:
        loc = self._local(ts)
        start = loc.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=1)

    def sent_today(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        if self.pool is not None:
            return self.pool.total_sent(now)
        start, end = self._day_bounds(now)
        return self.repo.count_sent_between(self.channel, start.astimezone(timezone.utc).strftime(TS_FMT),
                                            end.astimezone(timezone.utc).strftime(TS_FMT))

    def day_index(self, now: float | None = None) -> int:
        """1-based count of local calendar days with sends on this channel, counting today."""
        start, _ = self._day_bounds(self.clock() if now is None else now)
        before = start.astimezone(timezone.utc).strftime(TS_FMT)
        days = {self._local(parse_utc(h + ":00:00")).date() for h in self.repo.sent_hours(self.channel, before)}
        return len(days) + 1

    def cap_today(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        if self.pool is not None:
            return self.pool.total_cap(now)
        return self.limits.cap_for_day(self.day_index(now))

    def _quiet_wait(self, now: float) -> float:
        loc = self._local(now)
        if not self.limits.in_quiet_hours(loc.hour):
            return 0.0
        end = loc.replace(hour=self.limits.quiet_end, minute=0, second=0, microsecond=0)
        if end <= loc:
            end += timedelta(days=1)
        return max(1.0, end.timestamp() - now)

    def _draw_gap(self) -> float:
        return self.rng.uniform(self.limits.min_delay_s, self.limits.max_delay_s)

    def _meter(self):
        """The plan-usage meter on THIS runner's clock (so a fake or shifted clock in tests behaves consistently)."""
        m = getattr(self, "_plan_meter", None)
        if m is None:
            m = self._plan_meter = usage_meter.UsageMeter(self.repo, self.clock)
        return m

    def _init(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        ids = self.repo.interrupted_to_review(self.channel, INTERRUPTED_MESSAGE)
        if ids:
            log.warning("%s: %d stale 'sending' item(s) moved to needs_review (never retried)", self.channel, len(ids))
            self._emit("needs_review_found", count=len(ids))
        last = self.repo.last_sent_at(self.channel)
        if last:
            self._next_allowed = parse_utc(last) + self._draw_gap()

    # ---- persisted state ----
    def _persist(self, state: str, **extra: Any) -> None:
        if not self.persist_state:
            return
        try:
            save_run_state(self.repo, self.channel, {
                "state": state, "run_id": self.run_id, "ts": utc_str(self.clock()), "params": self.run_params,
                "sent": self.stats.sent, "failed": self.stats.failed, "skipped": self.stats.skipped,
                "needs_review": self.stats.needs_review, **extra})
        except Exception:  # noqa: BLE001 - never let bookkeeping kill the send loop
            log.exception("could not persist runner state")

    # ---- events ----
    def _emit(self, _event: str, **payload: Any) -> None:
        payload.setdefault("channel", self.channel)
        if self.on_event:
            try:
                self.on_event(_event, payload)
            except Exception:  # never let a UI callback kill the send loop
                log.exception("on_event(%s) failed", _event)

    # ---- eligibility ----
    def _ineligible(self, item: Any, lead: Any, now: float) -> str:
        return check_eligibility(self.repo, self.channel, item, lead, now, self.recent_contact_s, self.history_days)

    def _release_lead(self, lead: Any) -> None:
        """queued -> new when the lead has nothing left pending."""
        if lead is not None and lead["status"] == "queued" and \
                not self.repo.has_queue_item(lead["id"], self.channel, ("pending", "sending", "needs_review")):
            self.repo.update_lead(lead["id"], {"status": "new"})

    # ---- one step ----
    def run_once(self) -> Step:
        self._init()
        if self._cancel.is_set():
            return Step("cancelled")
        if self._aborted:
            return Step("aborted", reason=self._aborted)
        if self._pause.is_set():
            return Step("paused")
        if self.max_messages is not None and self.attempts >= self.max_messages:
            return Step("batch_done")
        now = self.clock()
        item = self.repo.next_due_queue_item(self.channel, utc_str(now), self.campaign_id)
        if item is None:
            nxt = self.repo.next_scheduled_at(self.channel, self.campaign_id)
            if nxt:
                return Step("wait", reason="scheduled", wait_s=max(1.0, parse_utc(nxt) - now))
            return Step("idle")
        q = self._quiet_wait(now)
        if q:
            return Step("wait", reason="quiet_hours", wait_s=q)
        plan_limit = self._meter().reached("messages_sent")
        if plan_limit:                     # the plan's messages-per-day allowance (WhatsApp + email together) is used up
            self.pause_code = "plan_limit"
            _, end = self._day_bounds(now)
            return Step("wait", reason="plan_limit", wait_s=max(1.0, end.timestamp() - now))
        acct = None
        if self.pool is not None:
            acct, why = self.pool.pick(now)
            if acct is None:
                if why == "all_capped":
                    _, end = self._day_bounds(now)
                    return Step("wait", reason="daily_cap", wait_s=max(1.0, end.timestamp() - now))
                self._unavailable = self.pool.describe_unavailable()
                self.pause_code = "account_disconnected"
                return Step("unavailable", item_id=item["id"], reason=self._unavailable)
        elif self.sent_today(now) >= self.cap_today(now):
            _, end = self._day_bounds(now)
            return Step("wait", reason="daily_cap", wait_s=max(1.0, end.timestamp() - now))
        lead = self.repo.get_lead(item["lead_id"])
        reason = self._ineligible(item, lead, now)
        if reason:
            return self._skip(item, lead, reason)
        if self._next_allowed is not None and now < self._next_allowed:
            return Step("wait", item_id=item["id"], reason="delay", wait_s=self._next_allowed - now)
        return self._send(item, lead, acct)

    def _skip(self, item: Any, lead: Any, reason: str) -> Step:
        self.repo.set_queue_status(item["id"], "skipped", reason, error_code=reason, at=utc_str(self.clock()))
        if lead is not None:
            self.repo.log_activity(lead["id"], "outreach_skipped", f"{self.channel}: {reason} (queue #{item['id']})",
                                   ts=utc_str(self.clock()))
            self._release_lead(lead)
        self.stats.skipped += 1
        self.stats.reasons[reason] = self.stats.reasons.get(reason, 0) + 1
        self._emit("skipped", item_id=item["id"], lead_id=item["lead_id"], reason=reason)
        return Step("skipped", item_id=item["id"], reason=reason)

    def _auto_pause(self, code: str, detail: str = "", message: str | None = None) -> None:
        if self._aborted:
            return
        self.pause_code = code
        self._aborted = message or pause_text(code, detail)
        self._emit("auto_paused", code=code, message=self._aborted)

    def _target(self, lead: Any) -> str:
        return self.repo.contact_target(self.channel, lead["phone_norm"], lead["email"])

    def _send(self, item: Any, lead: Any, acct: Any = None) -> Step:
        acct_id = acct.id if acct is not None else ""
        attempt = uuid.uuid4().hex
        # durable marker BEFORE the send call: a crash from here on leaves 'sending' -> needs_review on restart
        if not self.repo.claim_queue_item(item["id"], attempt, acct_id, at=utc_str(self.clock())):
            return Step("skipped", item_id=item["id"], reason="claimed_elsewhere")
        self.attempts += 1
        if self.pool is not None and acct is not None:
            self.pool.mark_used(acct_id)
        self._emit("sending", item_id=item["id"], lead_id=lead["id"], name=lead["name"], account_id=acct_id,
                   account=acct.label if acct is not None else "")
        payload = {**dict(item), "status": "sending", "account_id": acct_id, "attempt_id": attempt}
        try:
            ok, err = self.send_fn(payload, dict(lead))
        except ChannelUnavailable as e:
            return self._channel_unavailable(item, acct, str(e) or "channel unavailable", getattr(e, "code", ""))
        except Exception as e:  # noqa: BLE001 - a raising sender may have sent before it raised: never retry blindly
            log.exception("send_fn raised")
            ok, err = False, SendError(f"{type(e).__name__}: {e}", "unexpected_error", uncertain=True)
        t = self.clock()
        ts = utc_str(t)
        self._next_allowed = t + self._draw_gap()
        try:
            return self._finalize(item, lead, acct, ok, err, t, ts)
        except Exception as e:  # noqa: BLE001 - the message may be out but we could not record it
            log.exception("could not record the result of queue #%s (send ok=%s)", item["id"], ok)
            self._auto_pause("db_error", f"queue #{item['id']}: {type(e).__name__}")
            return Step("failed", item_id=item["id"], reason="db_error")

    def _channel_unavailable(self, item: Any, acct: Any, message: str, code: str = "") -> Step:
        """The sender refused BEFORE sending anything: the item goes back to pending."""
        self.repo.set_queue_status(item["id"], "pending", "")
        f = classify_failure(SendError(message, code))
        code = "logged_out" if f.code == "logged_out" else "account_disconnected"
        if self.pool is not None and acct is not None:
            self.pool.pause(acct.id, code, message)
            self._emit("account_paused", account_id=acct.id, code=code, message=message)
            other, _ = self.pool.pick(self.clock())
            if other is not None:
                return Step("rotate", item_id=item["id"], reason=code)
        self._unavailable = message
        self.pause_code = code
        return Step("unavailable", item_id=item["id"], reason=message)

    def _finalize(self, item: Any, lead: Any, acct: Any, ok: bool, err: Any, t: float, ts: str) -> Step:
        repo, ch = self.repo, self.channel
        acct_id = acct.id if acct is not None else ""
        via = f" via {acct.label}" if acct is not None else ""
        target = self._target(lead)
        if ok:
            note = str(err or "")
            with repo.db.transaction():
                repo.set_queue_status(item["id"], "sent", note, sent_at=ts, error_code="", at=ts)
                repo.add_contact(lead["id"], ch, target, acct_id, ts, "sent", item["id"], item["campaign_id"],
                                 lead["project_id"])
                upd: dict[str, Any] = {"last_contacted": ts, "status": "sent"}
                if lead["pipeline"] == "New":
                    upd["pipeline"] = "Contacted"
                repo.update_lead(lead["id"], upd)
                repo.log_activity(lead["id"], SENT_KIND[ch],
                                  f"queue #{item['id']}{via}: {(item['subject'] + ' | ') if item['subject'] else ''}"
                                  f"{item['body'][:200]}", ts=ts)
            self.consecutive_failures = 0
            self.bounce_streak = 0
            self.stats.sent += 1
            try:                            # the ONE place a send is counted against the plan (never double-counted)
                self._meter().add("messages_sent")
            except Exception:  # noqa: BLE001 - bookkeeping must not break the send loop
                log.exception("could not count the sent message against the plan")
            self._emit("sent", item_id=item["id"], lead_id=lead["id"], name=lead["name"], note=note,
                       account_id=acct_id, sent_today=self.sent_today(t), cap=self.cap_today(t))
            return Step("sent", item_id=item["id"])
        err = err or "unknown_error"
        f = classify_failure(err)
        code = f.code or "send_failed"
        text = str(err)
        if f.uncertain:
            with repo.db.transaction():
                repo.set_queue_status(item["id"], "needs_review", text, error_code=code, at=ts)
                repo.add_contact(lead["id"], ch, target, acct_id, ts, "needs_review", item["id"], item["campaign_id"],
                                 lead["project_id"], text)
                repo.log_activity(lead["id"], "needs_review",
                                  f"{ch} send not confirmed{via}: {text} (queue #{item['id']}) - check before "
                                  "retrying", ts=ts)
            self.stats.needs_review += 1
            self.stats.reasons[code] = self.stats.reasons.get(code, 0) + 1
            self._emit("needs_review", item_id=item["id"], lead_id=lead["id"], name=lead["name"], error=text,
                       code=code)
            self._auto_pause(f.pause or "ack_timeout", text)
            return Step("failed", item_id=item["id"], reason=code)
        with repo.db.transaction():
            repo.set_queue_status(item["id"], "failed", text, error_code=code, at=ts)
            repo.add_contact(lead["id"], ch, target, acct_id, ts, "failed", item["id"], item["campaign_id"],
                             lead["project_id"], text)
            repo.log_activity(lead["id"], "failed", f"{ch} send failed{via}: {text} (queue #{item['id']})", ts=ts)
            if code in ("invalid_number", "invalid_email", "recipient"):
                repo.update_lead(lead["id"], {"status": "bad"})
            else:
                self._release_lead(repo.get_lead(lead["id"]))
        self.stats.failed += 1
        self.stats.reasons[text if code == "send_failed" else code] = \
            self.stats.reasons.get(text if code == "send_failed" else code, 0) + 1
        if not f.non_fatal:
            self.consecutive_failures += 1
        self.bounce_streak = self.bounce_streak + 1 if f.bounce else (0 if not f.non_fatal else self.bounce_streak)
        self._emit("failed", item_id=item["id"], lead_id=lead["id"], name=lead["name"], error=text, code=code,
                   consecutive=self.consecutive_failures)
        if f.pause:
            if f.account_fault and self.pool is not None and acct is not None:
                self.pool.pause(acct.id, f.pause, text)
                self._emit("account_paused", account_id=acct.id, code=f.pause, message=text)
                other, _ = self.pool.pick(self.clock())
                if other is None:
                    self._auto_pause(f.pause, text)
            else:
                self._auto_pause(f.pause, text)
        n = self.limits.stop_after_consecutive_failures
        if self.consecutive_failures >= n:
            self._auto_pause("consecutive_failures", message=(
                f"Stopped after {self.consecutive_failures} consecutive failed sends (last error: {text}). "
                f"Check the {ch} connection, then resume."))
        elif self.bounce_streak >= self.limits.stop_after_bounces:
            self._auto_pause("bounce_rate", f"{self.bounce_streak} in a row")
        return Step("failed", item_id=item["id"], reason=code)

    # ---- loop ----
    def _wait(self, seconds: float) -> None:
        """Sleep in slices; returns early on pause/cancel."""
        deadline = self.clock() + seconds
        while not self._cancel.is_set() and not self._pause.is_set():
            rem = deadline - self.clock()
            if rem <= 0:
                return
            self.sleep(min(self.tick_s, rem))

    def _finish(self, reason: str, message: str = "") -> RunStats:
        self.finish_reason, self.finish_message = reason, message
        if reason in ("aborted", "channel_unavailable"):
            self._persist("fault", code=self.pause_code or reason, message=message)
        elif reason == "cancelled":
            self._persist("finished", code="cancelled", message=message)
        else:
            self._persist("finished", code=reason, message=message)
        self._emit("finished", reason=reason, message=message, sent=self.stats.sent, failed=self.stats.failed,
                   skipped=self.stats.skipped, needs_review=self.stats.needs_review, code=self.pause_code)
        return self.stats

    def run(self) -> RunStats:
        self._init()
        now = self.clock()
        self._persist("running")
        self._emit("started", cap=self.cap_today(now), sent_today=self.sent_today(now),
                   pending=self.repo.queue_counts(self.channel).get("pending", 0), max_messages=self.max_messages,
                   run_id=self.run_id)
        while True:
            st = self.run_once()
            if st.kind in ("sent", "failed", "skipped", "rotate"):
                continue
            if st.kind == "cancelled":
                return self._finish("cancelled", "Cancelled.")
            if st.kind == "aborted":
                return self._finish("aborted", st.reason)
            if st.kind == "unavailable":
                return self._finish("channel_unavailable", pause_text(self.pause_code or "account_disconnected",
                                                                     st.reason))
            if st.kind == "batch_done":
                return self._finish("batch_done", f"Batch finished: {self.attempts} message"
                                                  f"{'s' if self.attempts != 1 else ''} processed "
                                                  f"({self.stats.sent} sent, {self.stats.failed} failed).")
            if st.kind == "idle":
                return self._finish("queue_empty", "All queued messages processed.")
            if st.kind == "paused":
                self._emit("paused")
                while self._pause.is_set() and not self._cancel.is_set():
                    self.sleep(min(self.tick_s, 0.5))
                if not self._cancel.is_set():
                    self._emit("resumed")
                continue
            # wait
            if st.reason == "plan_limit" and not self.wait_across_days:
                return self._finish("plan_limit", self._meter().message("messages_per_day") + " Resume tomorrow.")
            if st.reason == "daily_cap" and not self.wait_across_days:
                return self._finish("daily_cap", f"Daily limit reached ({self.cap_today()} today). "
                                                 "Resume tomorrow.")
            if st.wait_s > self.max_wait_s:
                return self._finish(st.reason, f"Next send possible in {st.wait_s / 3600:.1f} h ({st.reason}).")
            self._emit("waiting", seconds=round(st.wait_s, 1), reason=st.reason, item_id=st.item_id)
            self._wait(st.wait_s)
