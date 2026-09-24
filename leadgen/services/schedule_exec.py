"""Turns a due schedule into a guarded run (no Qt): picks the leads, queues them, builds the account pool and runs the
SAME pre-flight a manual run gets. Returns a plan the UI controller starts on a runner thread - or the reason the run
must NOT start (which is written to the schedule's history and, if it is a fault, notified loudly)."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import tzinfo
from typing import Any, Callable

from . import lead_sources, outreach
from .accounts import AccountPool, from_json_ids
from .outreach import Limits
from .preflight import Preflight, build_preflight


@dataclass
class RunPlan:
    ok: bool
    reason: str = ""
    channel: str = ""
    campaign_id: int | None = None
    accounts: list[str] = field(default_factory=list)
    rotate: bool = False
    max_messages: int = 0
    limits: Limits | None = None
    queued: int = 0                     # messages newly queued for this run (fresh / random modes)
    preflight: Preflight | None = None
    lead_ids: list[int] = field(default_factory=list)


def schedule_limits(repo: Any, row: Any) -> Limits:
    lim = Limits.load(repo, row["channel"])
    lim.min_delay_s = float(row["delay_min"])
    lim.max_delay_s = float(max(row["delay_min"], row["delay_max"]))
    if row["respect_quiet"]:
        lim.quiet_start, lim.quiet_end = int(row["quiet_start"]), int(row["quiet_end"])
    else:
        lim.quiet_start = lim.quiet_end = 0
    return lim.normalized()


def max_messages(row: Any) -> int:
    n = int(row["count"] or 0)
    cap = int(row["max_per_run"] or 0)
    return min(n, cap) if cap > 0 else n


def _ensure_campaign(repo: Any, row: Any) -> int | None:
    if row["campaign_id"]:
        return int(row["campaign_id"])
    if row["source_mode"] == "queue":
        return None
    cid = repo.create_campaign(f"Schedule: {row['name']}", row["channel"], row["template_id"], row["project_id"],
                               "active")
    repo.update_schedule(row["id"], campaign_id=cid)
    return cid


def prepare_run(repo: Any, row: Any, *, now: float | None = None, tz: tzinfo | None = None,
                status_fn: Callable[[str, str], str | None] | None = None, seed: int | None = None,
                dry_run: bool = False) -> RunPlan:
    """Everything a scheduled run needs, or ``RunPlan(ok=False, reason=...)``.

    ``dry_run`` builds the pre-flight without queueing any lead (used for previews)."""
    now = time.time() if now is None else now
    channel = row["channel"]
    n = max_messages(row)
    if not dry_run and outreach.load_run_state(repo, channel).get("state") == "fault":
        st = outreach.load_run_state(repo, channel)
        return RunPlan(False, "The last run was paused by a problem and needs you to resume it first: "
                       + (st.get("message") or st.get("code") or ""), channel)
    limits = schedule_limits(repo, row)
    accounts = from_json_ids(row["accounts"])
    rotate = bool(row["rotate"])
    campaign_id = int(row["campaign_id"]) if row["campaign_id"] else None
    queued = 0
    lead_ids: list[int] = []
    mode = row["source_mode"]
    pool = AccountPool.build(repo, channel, accounts, rotate, status_fn, limits, lambda: now, tz)
    # cheap readiness checks BEFORE anything is queued: a blocked run must not leave a pile of queued leads behind
    early = _early_block(pool, limits, now, tz)
    if early:
        return RunPlan(False, early, channel, campaign_id, [a.id for a in pool.accounts], pool.rotate, n, limits)
    if mode in ("fresh", "random_fresh"):
        try:
            filters = json.loads(row["source_filters"] or "{}")
        except ValueError:
            filters = {}
        lead_ids = lead_sources.select_leads(repo, row["project_id"], mode, n, filters, seed, channel=channel)
        if not lead_ids:
            return RunPlan(False, "No fresh leads are left for this schedule (everyone in the chosen project and "
                                  "filters has been contacted, queued, or opted out).", channel)
        if not dry_run:
            campaign_id = _ensure_campaign(repo, row)
            res = outreach.enqueue(repo, lead_ids, channel, template_id=row["template_id"],
                                   campaign_id=campaign_id, project_id=row["project_id"], now=now)
            queued = res["queued"]
            if queued == 0:
                return RunPlan(False, "None of the selected fresh leads could be queued "
                                      f"({', '.join(f'{v} {k}' for k, v in res.items() if v and k != 'total')}).",
                               channel)
    pf = build_preflight(repo, channel, n, campaign_id=campaign_id, limits=limits, clock=lambda: now, tz=tz,
                         pool=pool)
    plan = RunPlan(True, "", channel, campaign_id, [a.id for a in pool.accounts], pool.rotate, n, limits, queued, pf,
                   lead_ids)
    if pf.blockers:
        plan.ok, plan.reason = False, pf.blockers[0]
    elif pf.quiet_now:
        plan.ok, plan.reason = False, ("Quiet hours are active, so this run was skipped "
                                       f"(sending resumes at {limits.quiet_end:02d}:00).")
    return plan


def _early_block(pool: AccountPool, limits: Limits, now: float, tz: tzinfo | None) -> str:
    from datetime import datetime
    if not pool.accounts:
        return "No account is set up for this schedule's channel."
    usage = pool.usage(now)
    if not any(u["usable"] for u in usage):
        return f"No selected account can send right now ({pool.describe_unavailable()})."
    if sum(u["remaining"] for u in usage if u["usable"]) <= 0:
        return "Every selected account has reached today's daily limit."
    loc = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now).astimezone()
    if limits.in_quiet_hours(loc.hour):
        return f"Quiet hours are active, so this run was skipped (sending resumes at {limits.quiet_end:02d}:00)."
    return ""
