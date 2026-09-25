"""Background scheduling rules (no Qt, injected clock so every rule is unit-testable).

Three jobs, all opt-in and persisted so they survive an app restart:

* **Task schedules** (Milestone O) - cron-style "send X messages at HH:MM on these weekdays" jobs stored in the
  ``schedules`` table (friendly weekly / one-off, or a 5-field cron expression). A schedule only ever STARTS the same
  guarded runner a manual run uses (pre-flight, contact history, caps, auto-pause); missed runs follow the schedule's
  policy. They only run while LeadGen is open.
* **Resume automatically** - when the outreach runner stops *by itself* (daily cap reached, or it decided the next
  send is too far away) the scheduler restarts it later, only when it is allowed to send: next local day for a
  daily cap, and never inside quiet hours. A manual Stop is respected and never auto-resumed.
* **Background watch** - every N hours re-run the searches the user already ran in the active project and report
  how many new leads turned up.

The UI owns a QTimer that calls :meth:`Scheduler.tick` about once a minute.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, Callable

from .. import entitlements as ents
from . import cron, outreach
from .outreach import parse_utc, utc_str

log = logging.getLogger(__name__)

# runner finish reasons that mean "the limits stopped me", i.e. safe to restart later
RESUMABLE_REASONS = frozenset({"daily_cap", "plan_limit", "quiet_hours", "scheduled", "delay"})

K_AUTO_RESUME = "sched.auto_resume"
K_WATCH_ON = "sched.watch_enabled"
K_WATCH_HOURS = "sched.watch_hours"
K_WATCH_LAST = "sched.watch_last"
K_STOP = "sched.stop."          # + channel -> JSON {"ts": epoch, "reason": str}
MIN_WATCH_HOURS = 1
MAX_WATCH_HOURS = 24 * 14
DEFAULT_WATCH_HOURS = 24
RESUME_DELAY_S = 60.0           # after a non-cap stop, wait at least this long before restarting
ON_TIME_S = 150.0               # a tick this close to the planned time still counts as "on time"
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MISSED_POLICIES = ("run_late", "skip")

_DEFAULTS: dict[str, Any] = {
    "name": "Schedule", "enabled": 1, "kind": "weekly", "time_hhmm": "10:00", "weekdays": "0,1,2,3,4", "run_at": "",
    "cron_expr": "", "channel": "whatsapp", "accounts": "[]", "rotate": 0, "project_id": None, "campaign_id": None,
    "template_id": None, "source_mode": "queue", "source_filters": "{}", "count": 10, "max_per_run": 0,
    "delay_min": 45, "delay_max": 120, "quiet_start": 21, "quiet_end": 9, "respect_quiet": 1,
    "missed_policy": "run_late", "grace_minutes": 60, "last_slot": "", "last_run_at": None, "created_at": "",
}


class _Row(dict):
    """dict that also answers row['x'] for keys that were not given with the schedule default (validating partial
    input before it is written)."""

    def __missing__(self, key: str) -> Any:
        return _DEFAULTS[key]


# ---------------------------------------------------------------------------
# schedule model (pure helpers)
# ---------------------------------------------------------------------------
def parse_weekdays(raw: Any) -> list[int]:
    """'0,1,4' (Mon=0..Sun=6) -> [0, 1, 4]; junk is dropped."""
    return sorted({int(x) for x in str(raw or "").replace(" ", "").split(",") if x.isdigit() and 0 <= int(x) <= 6})


def parse_hhmm(text: str) -> tuple[int, int]:
    try:
        h, m = str(text).strip().split(":")
        h, m = int(h), int(m)
    except (ValueError, AttributeError):
        raise ValueError("Time must look like 09:30.") from None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError("Time must be between 00:00 and 23:59.")
    return h, m


def to_cron(row: Any) -> str:
    """The cron expression behind a weekly / cron schedule ('' for a one-off)."""
    kind = row["kind"]
    if kind == "cron":
        return (row["cron_expr"] or "").strip()
    if kind == "weekly":
        h, m = parse_hhmm(row["time_hhmm"])
        days = parse_weekdays(row["weekdays"])
        if not days:
            raise ValueError("Choose at least one weekday.")
        dow = "*" if len(days) == 7 else ",".join(str((d + 1) % 7) for d in days)     # cron: Sunday = 0
        return f"{m} {h} * * {dow}"
    return ""


def once_at(row: Any) -> datetime | None:
    raw = (row["run_at"] or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def validate_schedule(row: Any) -> str | None:
    """Friendly error text for a schedule that could never run, else None."""
    try:
        if row["channel"] not in outreach.CHANNELS:
            return "Choose WhatsApp or Email."
        if int(row["count"] or 0) < 1:
            return "How many messages? Enter 1 or more."
        if row["kind"] == "once":
            if once_at(row) is None:
                return "Pick the date and time for the one-off run."
        else:
            err = cron.validate(to_cron(row))
            if err:
                return err
        if row["source_mode"] in ("fresh", "random_fresh") and not row["template_id"]:
            return "Pick a template for the messages."
        if row["missed_policy"] not in MISSED_POLICIES:
            return "Choose what to do about missed runs."
        if int(row["delay_max"] or 0) < int(row["delay_min"] or 0):
            return "The longest delay must be at least the shortest."
    except ValueError as e:
        return str(e)
    return None


def _naive_local(ts: float, tz: tzinfo | None) -> datetime:
    return datetime.fromtimestamp(ts, tz).replace(tzinfo=None)


def _ts(dt: datetime, tz: tzinfo | None) -> float:
    return (dt.replace(tzinfo=tz) if tz else dt).timestamp()


def occurrences(row: Any, after_ts: float, n: int = 5, tz: tzinfo | None = None) -> list[float]:
    """The next ``n`` planned run times (epoch seconds) strictly after ``after_ts``."""
    after = _naive_local(after_ts, tz)
    if row["kind"] == "once":
        at = once_at(row)
        return [_ts(at, tz)] if at is not None and at > after else []
    return [_ts(d, tz) for d in cron.next_runs(to_cron(row), after, n)]


def slots_between(row: Any, start_ts: float, end_ts: float, tz: tzinfo | None = None) -> list[float]:
    """Planned run times t with start < t <= end (oldest first)."""
    start, end = _naive_local(start_ts, tz), _naive_local(end_ts, tz)
    if row["kind"] == "once":
        at = once_at(row)
        return [_ts(at, tz)] if at is not None and start < at <= end else []
    return [_ts(d, tz) for d in cron.between(cron.parse(to_cron(row)), start, end)]


def describe_schedule(row: Any) -> str:
    """'Mon, Tue at 10:00' / 'weekdays at 10:00' / 'once on 2026-10-01 09:30' / 'cron: 0 9 * * 1-5'."""
    if row["kind"] == "once":
        return f"once on {row['run_at']}"
    if row["kind"] == "cron":
        return f"cron: {row['cron_expr']}"
    days = parse_weekdays(row["weekdays"])
    if len(days) == 7:
        d = "every day"
    elif days == [0, 1, 2, 3, 4]:
        d = "weekdays"
    else:
        d = ", ".join(WEEKDAY_NAMES[i] for i in days)
    return f"{d} at {row['time_hhmm']}"


@dataclass
class DueSchedule:
    action: str                 # 'none' | 'run' | 'late' | 'missed'
    slot: float | None = None   # the planned time being handled (latest due slot)
    lateness_s: float = 0.0
    earlier_missed: int = 0     # older planned runs skipped because a newer one was also due


def evaluate(row: Any, now: float, tz: tzinfo | None = None) -> DueSchedule:
    """What should happen to this schedule at ``now``?

    Only planned times after the last handled one count (a new/edited schedule never fires retroactively). If several
    are pending (LeadGen was closed) only the newest matters. On time (within ON_TIME_S) -> run. Later than that ->
    run late if the policy allows and it is inside the grace window, else missed."""
    if not row["enabled"]:
        return DueSchedule("none")
    since = parse_utc(row["last_slot"]) if row["last_slot"] else parse_utc(row["created_at"])
    try:
        slots = slots_between(row, since, now, tz)
    except (ValueError, cron.CronError):
        return DueSchedule("none")
    if not slots:
        return DueSchedule("none")
    latest = slots[-1]
    late = now - latest
    if late <= ON_TIME_S:
        act = "run"
    elif row["missed_policy"] == "run_late" and late <= int(row["grace_minutes"] or 0) * 60:
        act = "late"
    else:
        act = "missed"
    return DueSchedule(act, latest, late, len(slots) - 1)


def saved_searches(repo: Any, project_id: int | None = None, limit: int = 500) -> list[tuple[str, str]]:
    """Distinct (niche, city) pairs of the searches already run (newest first) in the given project."""
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for r in repo.list_searches(limit, project_id):
        pair = ((r["niche"] or "").strip(), (r["city"] or "").strip())
        key = (pair[0].lower(), pair[1].lower())
        if pair[0] and pair[1] and key not in seen:
            seen.add(key)
            out.append(pair)
    return out


class Scheduler:
    def __init__(self, repo: Any, clock: Callable[[], float] = time.time, tz: tzinfo | None = None,
                 resume_fn: Callable[[str], bool] | None = None,
                 watch_fn: Callable[[], bool] | None = None,
                 channels: tuple[str, ...] = outreach.CHANNELS,
                 schedule_fn: Callable[[Any, int, bool], tuple[bool, str]] | None = None) -> None:
        self.repo = repo
        self.clock = clock
        self.tz = tz
        self.resume_fn = resume_fn      # (channel) -> True when the runner was started
        self.watch_fn = watch_fn        # () -> True when a watch run was started
        self.channels = channels
        # (schedule row, run id, late) -> (started, reason). Starts the guarded runner; must NOT block.
        self.schedule_fn = schedule_fn

    # ---- settings ----
    @property
    def auto_resume(self) -> bool:
        return self.repo.get_setting(K_AUTO_RESUME, "0") == "1"

    def set_auto_resume(self, on: bool) -> None:
        self.repo.set_setting(K_AUTO_RESUME, "1" if on else "0")

    @property
    def watch_enabled(self) -> bool:
        return self.repo.get_setting(K_WATCH_ON, "0") == "1"

    @property
    def watch_hours(self) -> int:
        try:
            h = int(float(self.repo.get_setting(K_WATCH_HOURS, str(DEFAULT_WATCH_HOURS)) or DEFAULT_WATCH_HOURS))
        except ValueError:
            h = DEFAULT_WATCH_HOURS
        return max(MIN_WATCH_HOURS, min(MAX_WATCH_HOURS, h))

    def set_watch(self, on: bool, hours: int | None = None) -> None:
        if hours is not None:
            self.repo.set_setting(K_WATCH_HOURS, str(max(MIN_WATCH_HOURS, min(MAX_WATCH_HOURS, int(hours)))))
        if on and not self.watch_enabled:
            self.repo.set_setting(K_WATCH_LAST, str(self.clock()))   # first run happens N hours from now
        self.repo.set_setting(K_WATCH_ON, "1" if on else "0")

    @property
    def watch_last(self) -> float | None:
        try:
            return float(self.repo.get_setting(K_WATCH_LAST, "") or "")
        except ValueError:
            return None

    def next_watch_at(self) -> float | None:
        if not self.watch_enabled:
            return None
        last = self.watch_last
        return (last if last is not None else self.clock()) + self.watch_hours * 3600

    # ---- runner stop bookkeeping ----
    def note_finished(self, channel: str, reason: str) -> None:
        """Record why a channel's runner ended. Only limit-driven stops are remembered for auto-resume."""
        if reason in RESUMABLE_REASONS:
            self.repo.set_setting(K_STOP + channel, json.dumps({"ts": self.clock(), "reason": reason}))
        else:
            self.repo.set_setting(K_STOP + channel, "")

    def pending_stop(self, channel: str) -> dict[str, Any] | None:
        raw = self.repo.get_setting(K_STOP + channel, "")
        if not raw:
            return None
        try:
            d = json.loads(raw)
            return {"ts": float(d["ts"]), "reason": str(d["reason"])}
        except (ValueError, KeyError, TypeError):
            return None

    def _local(self, ts: float) -> datetime:
        return datetime.fromtimestamp(ts, self.tz)

    def resume_due(self, channel: str, now: float | None = None) -> bool:
        if not self.auto_resume:
            return False
        stop = self.pending_stop(channel)
        if stop is None:
            return False
        now = self.clock() if now is None else now
        if not self.repo.queue_counts(channel).get("pending", 0):
            return False
        # a run that was paused by a FAULT (logged out, rate limit, ack timeout ...) is never auto-resumed
        if outreach.load_run_state(self.repo, channel).get("state") == "fault":
            return False
        limits = outreach.Limits.load(self.repo, channel)
        if limits.in_quiet_hours(self._local(now).hour):
            return False
        if stop["reason"] in ("daily_cap", "plan_limit"):
            return self._local(now).date() > self._local(stop["ts"]).date()
        return now - stop["ts"] >= RESUME_DELAY_S

    # ---- task schedules ----
    def add_schedule(self, **fields: Any) -> int:
        """Create a schedule. It never fires for planned times before now."""
        ents.require_feature("schedules")
        fields.setdefault("last_slot", utc_str(self.clock()))
        row = _Row({**fields, "created_at": utc_str(self.clock())})
        err = validate_schedule(row)
        if err:
            raise ValueError(err)
        return self.repo.add_schedule(**fields)

    def update_schedule(self, schedule_id: int, **fields: Any) -> None:
        """Edit a schedule. Editing resets the 'already handled' marker so the new time is not fired retroactively."""
        cur = self.repo.get_schedule(schedule_id)
        if cur is None:
            raise ValueError("No such schedule.")
        err = validate_schedule(_Row({**dict(cur), **fields}))
        if err:
            raise ValueError(err)
        if set(fields) - {"enabled", "last_slot", "last_run_at", "campaign_id"}:
            fields.setdefault("last_slot", utc_str(self.clock()))
        self.repo.update_schedule(schedule_id, **fields)

    def set_enabled(self, schedule_id: int, on: bool) -> None:
        extra = {"last_slot": utc_str(self.clock())} if on else {}
        self.repo.update_schedule(schedule_id, enabled=1 if on else 0, **extra)

    def next_run(self, row: Any, now: float | None = None) -> float | None:
        if not row["enabled"]:
            return None
        try:
            got = occurrences(row, self.clock() if now is None else now, 1, self.tz)
        except (ValueError, cron.CronError):
            return None
        return got[0] if got else None

    def preview(self, row: Any, n: int = 5, now: float | None = None) -> list[float]:
        return occurrences(row, self.clock() if now is None else now, n, self.tz)

    def run_schedules(self, now: float) -> list[tuple[int, str]]:
        """Handle every enabled schedule that is due. Returns [(schedule id, 'started'|'skipped'|'missed')]."""
        results: list[tuple[int, str]] = []
        if not ents.current().allows("schedules"):        # a plan without schedules never fires one
            return results
        for row in self.repo.list_schedules():
            try:
                due = evaluate(row, now, self.tz)
                if due.action == "none":
                    continue
                # remember the handled slot BEFORE starting: at-most-once even if starting blows up
                upd: dict[str, Any] = {"last_slot": utc_str(due.slot)}
                if row["kind"] == "once":
                    upd["enabled"] = 0
                self.repo.update_schedule(row["id"], **upd)
                planned = utc_str(due.slot)
                extra = (f" ({due.earlier_missed} earlier run{'s' if due.earlier_missed != 1 else ''} also missed)"
                         if due.earlier_missed else "")
                if due.action == "missed":
                    when = self._local(due.slot).strftime("%H:%M")
                    why = ("skip policy" if row["missed_policy"] == "skip" else
                           f"more than {row['grace_minutes']} min late")
                    self.repo.add_schedule_run(row["id"], planned, status="skipped",
                                               reason=f"Missed: LeadGen was not running at {when} ({why}){extra}")
                    results.append((row["id"], "missed"))
                    continue
                run_id = self.repo.add_schedule_run(row["id"], planned, status="running")
                self.repo.update_schedule(row["id"], last_run_at=utc_str(now))
                if self.schedule_fn is None:
                    self.finish_run(run_id, "skipped", reason="No runner is attached")
                    results.append((row["id"], "skipped"))
                    continue
                if due.action == "late":
                    self.repo.update_schedule_run(
                        run_id, reason=f"Ran {int(due.lateness_s // 60)} min late (LeadGen was closed at the "
                                       f"planned time){extra}")
                ok, reason = self.schedule_fn(row, run_id, due.action == "late")
                if ok:
                    results.append((row["id"], "started"))
                else:
                    self.finish_run(run_id, "skipped", reason=reason)
                    results.append((row["id"], "skipped"))
            except Exception:  # noqa: BLE001 - one broken schedule must not stop the others
                log.exception("schedule %s failed", row["id"])
        return results

    def run_now(self, schedule_id: int, now: float | None = None) -> tuple[bool, str, int | None]:
        """'Run now' button: same guarded start, recorded in the history as a manual trigger."""
        now = self.clock() if now is None else now
        if not ents.current().allows("schedules"):
            return False, ents.not_included_message("schedules"), None
        row = self.repo.get_schedule(schedule_id)
        if row is None:
            return False, "No such schedule.", None
        run_id = self.repo.add_schedule_run(schedule_id, utc_str(now), trigger="manual", status="running")
        self.repo.update_schedule(schedule_id, last_run_at=utc_str(now))
        if self.schedule_fn is None:
            self.finish_run(run_id, "skipped", reason="No runner is attached")
            return False, "No runner is attached", run_id
        ok, reason = self.schedule_fn(row, run_id, False)
        if not ok:
            self.finish_run(run_id, "skipped", reason=reason)
        return ok, reason, run_id

    def finish_run(self, run_id: int, status: str, sent: int = 0, failed: int = 0, skipped: int = 0,
                   reason: str = "") -> None:
        keep = self.repo._one("SELECT reason FROM schedule_runs WHERE id = ?", (run_id,))
        old = (keep["reason"] if keep else "") or ""
        fields: dict[str, Any] = {"status": status, "finished_at": utc_str(self.clock()), "sent": sent,
                                  "failed": failed, "skipped": skipped}
        if reason:
            fields["reason"] = f"{old}; {reason}" if old and reason not in old else reason
        self.repo.update_schedule_run(run_id, **fields)

    # ---- main entry ----
    def tick(self, now: float | None = None) -> dict[str, Any]:
        """Run whatever is due. Returns {'resumed': [channels], 'watch': bool, 'schedules': [(id, outcome)]}."""
        now = self.clock() if now is None else now
        out: dict[str, Any] = {"resumed": [], "watch": False, "schedules": []}
        try:
            out["schedules"] = self.run_schedules(now)
        except Exception:  # noqa: BLE001
            log.exception("schedule tick failed")
        for ch in self.channels:
            try:
                if self.resume_fn is not None and self.resume_due(ch, now):
                    if self.resume_fn(ch):
                        self.repo.set_setting(K_STOP + ch, "")
                        out["resumed"].append(ch)
            except Exception:  # noqa: BLE001 - one bad channel must not stop the rest
                log.exception("auto-resume failed for %s", ch)
        try:
            if self.watch_fn is not None and self.watch_enabled:
                last = self.watch_last
                if last is None:
                    self.repo.set_setting(K_WATCH_LAST, str(now))
                elif now - last >= self.watch_hours * 3600 and self.watch_fn():
                    self.repo.set_setting(K_WATCH_LAST, str(now))
                    out["watch"] = True
        except Exception:  # noqa: BLE001
            log.exception("background watch failed to start")
        return out
