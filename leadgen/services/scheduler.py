"""Background scheduling rules (no Qt, injected clock so every rule is unit-testable).

Two jobs, both opt-in and both persisted in the settings table so they survive an app restart:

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
from datetime import datetime, tzinfo
from typing import Any, Callable

from . import outreach

log = logging.getLogger(__name__)

# runner finish reasons that mean "the limits stopped me", i.e. safe to restart later
RESUMABLE_REASONS = frozenset({"daily_cap", "quiet_hours", "scheduled", "delay"})

K_AUTO_RESUME = "sched.auto_resume"
K_WATCH_ON = "sched.watch_enabled"
K_WATCH_HOURS = "sched.watch_hours"
K_WATCH_LAST = "sched.watch_last"
K_STOP = "sched.stop."          # + channel -> JSON {"ts": epoch, "reason": str}
MIN_WATCH_HOURS = 1
MAX_WATCH_HOURS = 24 * 14
DEFAULT_WATCH_HOURS = 24
RESUME_DELAY_S = 60.0           # after a non-cap stop, wait at least this long before restarting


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
                 channels: tuple[str, ...] = outreach.CHANNELS) -> None:
        self.repo = repo
        self.clock = clock
        self.tz = tz
        self.resume_fn = resume_fn      # (channel) -> True when the runner was started
        self.watch_fn = watch_fn        # () -> True when a watch run was started
        self.channels = channels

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
        limits = outreach.Limits.load(self.repo, channel)
        if limits.in_quiet_hours(self._local(now).hour):
            return False
        if stop["reason"] == "daily_cap":
            return self._local(now).date() > self._local(stop["ts"]).date()
        return now - stop["ts"] >= RESUME_DELAY_S

    # ---- main entry ----
    def tick(self, now: float | None = None) -> dict[str, Any]:
        """Run whatever is due. Returns {'resumed': [channels], 'watch': bool}."""
        now = self.clock() if now is None else now
        out: dict[str, Any] = {"resumed": [], "watch": False}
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
