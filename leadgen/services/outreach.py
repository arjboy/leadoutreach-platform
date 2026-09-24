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
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable, Mapping, Sequence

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
    """Raised by a send_fn when the channel itself can't send (e.g. WhatsApp logged out).
    The runner puts the item back to 'pending' and stops cleanly instead of burning items as failures."""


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
            allow_resend: bool = False, project_id: int | None = None) -> dict[str, int]:
    """Queue one message per lead. Body/subject are merged NOW (what you preview is what gets sent).

    Returns counts: queued, duplicate, suppressed, no_phone, no_email, opted_out, bad, missing, total."""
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
    counts = dict.fromkeys(("queued", "duplicate", "suppressed", "no_phone", "no_email", "opted_out", "bad",
                            "missing"), 0)
    seen: set[int] = set()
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
            dup_statuses = ("pending", "sending") if allow_resend else ("pending", "sending", "sent")
            if repo.has_queue_item(lid, channel, dup_statuses):
                counts["duplicate"] += 1
                continue
            repo.add_queue_item(lid, channel, merge_template(body or "", lead, sender),
                                merge_template(subject or "", lead, sender), template_id, scheduled, campaign_id)
            if lead["status"] == "new":
                repo.update_lead(lid, {"status": "queued"})
            counts["queued"] += 1
    counts["total"] = len(lead_ids)
    return counts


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
# runner
# ---------------------------------------------------------------------------
@dataclass
class Step:
    kind: str                 # sent|failed|skipped|wait|idle|paused|cancelled|aborted|unavailable
    item_id: int | None = None
    reason: str = ""
    wait_s: float = 0.0


@dataclass
class RunStats:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    reasons: dict[str, int] = field(default_factory=dict)


class OutreachRunner:
    """Sends pending queue items for one channel, one at a time, obeying Limits.

    ``run_once()`` never sleeps: it either processes exactly one item (send / skip) or returns a
    ``Step('wait', reason, wait_s)`` telling the caller how long to wait. ``run()`` loops over it,
    performs waits in small interruptible slices and emits events via ``on_event(name, payload)``:
    started, sending, sent, failed, skipped, waiting{seconds, reason}, paused, resumed, finished{reason,...}.
    Designed to run on a worker thread; pause()/resume()/cancel() are thread-safe.
    """

    def __init__(self, repo: Any, channel: str, send_fn: Callable[[dict, dict], tuple[bool, str | None]],
                 limits: Limits | None = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 on_event: Callable[[str, dict], None] | None = None,
                 rng: random.Random | None = None, tz: tzinfo | None = None,
                 max_wait_s: float = 12 * 3600, wait_across_days: bool = False,
                 tick_s: float = 1.0, recent_contact_s: float = 24 * 3600) -> None:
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
        self.stats = RunStats()
        self.consecutive_failures = 0
        self.finish_reason = ""
        self.finish_message = ""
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
        start, end = self._day_bounds(self.clock() if now is None else now)
        return self.repo.count_sent_between(self.channel, start.astimezone(timezone.utc).strftime(TS_FMT),
                                            end.astimezone(timezone.utc).strftime(TS_FMT))

    def day_index(self, now: float | None = None) -> int:
        """1-based count of local calendar days with sends on this channel, counting today."""
        start, _ = self._day_bounds(self.clock() if now is None else now)
        before = start.astimezone(timezone.utc).strftime(TS_FMT)
        days = {self._local(parse_utc(h + ":00:00")).date() for h in self.repo.sent_hours(self.channel, before)}
        return len(days) + 1

    def cap_today(self, now: float | None = None) -> int:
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

    def _init(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        n = self.repo.fail_stale_sending(self.channel, "interrupted: app closed while sending "
                                                       "(not retried automatically to avoid a double message)")
        if n:
            log.warning("%s: %d stale 'sending' item(s) marked failed", self.channel, n)
        last = self.repo.last_sent_at(self.channel)
        if last:
            self._next_allowed = parse_utc(last) + self._draw_gap()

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
        if lead is None:
            return "lead_deleted"
        if lead["status"] == "optout":
            return "opted_out"
        if lead["status"] == "bad":
            return "bad_lead"
        if lead["status"] == "replied" or lead["pipeline"] in ("Replied", "Won", "Lost"):
            return "lead_closed"
        if self.channel == "whatsapp" and not lead["phone_norm"]:
            return "no_phone"
        if self.channel == "email" and not (lead["email"] or "").strip():
            return "no_email"
        if self.repo.is_suppressed(lead["phone_norm"], lead["email"]):
            return "suppressed"
        if not (item["body"] or "").strip():
            return "empty_body"
        if self.repo.has_queue_item(lead["id"], self.channel, ("sending",), exclude_id=item["id"]):
            return "duplicate"
        if self.recent_contact_s > 0 and self.repo.lead_sent_since(
                lead["id"], self.channel, utc_str(now - self.recent_contact_s)):
            return "recently_contacted"
        return ""

    def _release_lead(self, lead: Any) -> None:
        """queued -> new when the lead has nothing left pending."""
        if lead is not None and lead["status"] == "queued" and \
                not self.repo.has_queue_item(lead["id"], self.channel, ("pending", "sending")):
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
        now = self.clock()
        item = self.repo.next_due_queue_item(self.channel, utc_str(now))
        if item is None:
            nxt = self.repo.next_scheduled_at(self.channel)
            if nxt:
                return Step("wait", reason="scheduled", wait_s=max(1.0, parse_utc(nxt) - now))
            return Step("idle")
        q = self._quiet_wait(now)
        if q:
            return Step("wait", reason="quiet_hours", wait_s=q)
        if self.sent_today(now) >= self.cap_today(now):
            _, end = self._day_bounds(now)
            return Step("wait", reason="daily_cap", wait_s=max(1.0, end.timestamp() - now))
        lead = self.repo.get_lead(item["lead_id"])
        reason = self._ineligible(item, lead, now)
        if reason:
            return self._skip(item, lead, reason)
        if self._next_allowed is not None and now < self._next_allowed:
            return Step("wait", item_id=item["id"], reason="delay", wait_s=self._next_allowed - now)
        return self._send(item, lead)

    def _skip(self, item: Any, lead: Any, reason: str) -> Step:
        self.repo.set_queue_status(item["id"], "skipped", reason)
        if lead is not None:
            self.repo.log_activity(lead["id"], "outreach_skipped", f"{self.channel}: {reason} (queue #{item['id']})",
                                   ts=utc_str(self.clock()))
            self._release_lead(lead)
        self.stats.skipped += 1
        self.stats.reasons[reason] = self.stats.reasons.get(reason, 0) + 1
        self._emit("skipped", item_id=item["id"], lead_id=item["lead_id"], reason=reason)
        return Step("skipped", item_id=item["id"], reason=reason)

    def _send(self, item: Any, lead: Any) -> Step:
        if not self.repo.claim_queue_item(item["id"]):
            return Step("skipped", item_id=item["id"], reason="claimed_elsewhere")
        self._emit("sending", item_id=item["id"], lead_id=lead["id"], name=lead["name"])
        try:
            ok, err = self.send_fn(dict(item), dict(lead))
        except ChannelUnavailable as e:
            self.repo.set_queue_status(item["id"], "pending", "")
            self._unavailable = str(e) or "channel unavailable"
            return Step("unavailable", item_id=item["id"], reason=self._unavailable)
        except Exception as e:  # a buggy/unstable sender is a failure, not a crash
            log.exception("send_fn raised")
            ok, err = False, f"{type(e).__name__}: {e}"
        t = self.clock()
        ts = utc_str(t)
        self._next_allowed = t + self._draw_gap()
        if ok:
            note = err or ""
            self.repo.set_queue_status(item["id"], "sent", note, sent_at=ts)
            upd: dict[str, Any] = {"last_contacted": ts, "status": "sent"}
            if lead["pipeline"] == "New":
                upd["pipeline"] = "Contacted"
            self.repo.update_lead(lead["id"], upd)
            self.repo.log_activity(lead["id"], SENT_KIND[self.channel],
                                   f"queue #{item['id']}: {(item['subject'] + ' | ') if item['subject'] else ''}"
                                   f"{item['body'][:200]}", ts=ts)
            self.consecutive_failures = 0
            self.stats.sent += 1
            self._emit("sent", item_id=item["id"], lead_id=lead["id"], name=lead["name"], note=note,
                       sent_today=self.sent_today(t), cap=self.cap_today(t))
            return Step("sent", item_id=item["id"])
        err = err or "unknown_error"
        self.repo.set_queue_status(item["id"], "failed", err)
        self.repo.log_activity(lead["id"], "failed", f"{self.channel} send failed: {err} (queue #{item['id']})",
                               ts=ts)
        if err == "invalid_number" or err == "invalid_email":
            self.repo.update_lead(lead["id"], {"status": "bad"})
        else:
            self._release_lead(self.repo.get_lead(lead["id"]))
        self.stats.failed += 1
        self.stats.reasons[err] = self.stats.reasons.get(err, 0) + 1
        if err not in NON_FATAL_ERRORS:
            self.consecutive_failures += 1
        self._emit("failed", item_id=item["id"], lead_id=lead["id"], name=lead["name"], error=err,
                   consecutive=self.consecutive_failures)
        n = self.limits.stop_after_consecutive_failures
        if self.consecutive_failures >= n:
            self._aborted = (f"Stopped after {self.consecutive_failures} consecutive failed sends "
                             f"(last error: {err}). Check the {self.channel} connection, then resume.")
        return Step("failed", item_id=item["id"], reason=err)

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
        self._emit("finished", reason=reason, message=message, sent=self.stats.sent, failed=self.stats.failed,
                   skipped=self.stats.skipped)
        return self.stats

    def run(self) -> RunStats:
        self._init()
        now = self.clock()
        self._emit("started", cap=self.cap_today(now), sent_today=self.sent_today(now),
                   pending=self.repo.queue_counts(self.channel).get("pending", 0))
        while True:
            st = self.run_once()
            if st.kind in ("sent", "failed", "skipped"):
                continue
            if st.kind == "cancelled":
                return self._finish("cancelled", "Cancelled.")
            if st.kind == "aborted":
                return self._finish("aborted", st.reason)
            if st.kind == "unavailable":
                return self._finish("channel_unavailable", st.reason)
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
            if st.reason == "daily_cap" and not self.wait_across_days:
                return self._finish("daily_cap", f"Daily limit reached ({self.cap_today()} today). "
                                                 "Resume tomorrow.")
            if st.wait_s > self.max_wait_s:
                return self._finish(st.reason, f"Next send possible in {st.wait_s / 3600:.1f} h ({st.reason}).")
            self._emit("waiting", seconds=round(st.wait_s, 1), reason=st.reason, item_id=st.item_id)
            self._wait(st.wait_s)
