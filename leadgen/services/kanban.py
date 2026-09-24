"""Kanban data for the Campaigns board (no Qt): paged column queries, moves with activity log, campaign summaries."""
from __future__ import annotations

from typing import Any, Sequence

from ..db.repo import PIPELINES
from . import queue_view

PAGE = 40
_COLS = ("leads.id, leads.name, leads.city, leads.niche, leads.score, leads.pipeline, leads.tags, leads.last_contacted, "
         "leads.updated_at, leads.phone_norm, leads.email, "
         "EXISTS(SELECT 1 FROM outreach_queue q WHERE q.lead_id = leads.id AND q.channel = 'whatsapp' "
         "AND q.status = 'sent') AS wa_sent, "
         "EXISTS(SELECT 1 FROM outreach_queue q WHERE q.lead_id = leads.id AND q.channel = 'email' "
         "AND q.status = 'sent') AS em_sent")


def _where(repo: Any, pipeline: str, filters: dict[str, Any] | None) -> tuple[str, list[Any]]:
    f = dict(filters or {})
    f["pipeline"] = pipeline
    return repo._where(f)


def column_count(repo: Any, pipeline: str, filters: dict[str, Any] | None = None) -> int:
    where, p = _where(repo, pipeline, filters)
    return repo._one(f"SELECT COUNT(*) AS n FROM leads{where}", p)["n"]


def column_counts(repo: Any, filters: dict[str, Any] | None = None) -> dict[str, int]:
    f = dict(filters or {})
    f.pop("pipeline", None)
    where, p = repo._where(f)
    out = dict.fromkeys(PIPELINES, 0)
    for r in repo._q(f"SELECT leads.pipeline AS s, COUNT(*) AS n FROM leads{where} GROUP BY leads.pipeline", p):
        if r["s"] in out:
            out[r["s"]] = r["n"]
    return out


def fetch_column(repo: Any, pipeline: str, filters: dict[str, Any] | None = None, limit: int = PAGE,
                 offset: int = 0) -> list[Any]:
    """Newest-touched first. Only the rows asked for are read, so a column with 100k cards stays cheap."""
    where, p = _where(repo, pipeline, filters)
    return repo._q(f"SELECT {_COLS} FROM leads{where} ORDER BY leads.updated_at DESC, leads.id DESC LIMIT ? OFFSET ?",
                   [*p, int(limit), int(offset)])


def move_leads(repo: Any, ids: Sequence[int], pipeline: str, note: str = "board") -> dict[int, str]:
    """Set the pipeline of leads and log an activity for each. Returns {lead_id: previous pipeline} for the ones
    that actually changed (used for undo)."""
    if pipeline not in PIPELINES:
        raise ValueError(f"invalid pipeline: {pipeline}")
    prev: dict[int, str] = {}
    with repo.db.transaction():
        for lid in dict.fromkeys(int(i) for i in ids):
            lead = repo.get_lead(lid)
            if lead is None or lead["pipeline"] == pipeline:
                continue
            prev[lid] = lead["pipeline"]
            repo.update_lead(lid, {"pipeline": pipeline})
            repo.log_activity(lid, "update", f"Pipeline: {lead['pipeline']} → {pipeline} ({note})")
    return prev


def undo_move(repo: Any, prev: dict[int, str]) -> int:
    n = 0
    by: dict[str, list[int]] = {}
    for lid, p in prev.items():
        by.setdefault(p, []).append(lid)
    for p, ids in by.items():
        n += len(move_leads(repo, ids, p, "undo"))
    return n


def campaign_summary(repo: Any, campaign: Any) -> dict[str, Any]:
    c = queue_view.campaign_counts(repo, campaign["id"])
    total = sum(c.values())
    if c["sending"] or c["pending"]:
        status = "Sending" if c["sent"] or c["sending"] else "Queued"
    elif c["sent"] or c["failed"]:
        status = "Completed"
    else:
        status = "Draft"
    return {"id": campaign["id"], "name": campaign["name"], "channel": campaign["channel"], "sent": c["sent"],
            "failed": c["failed"], "pending": c["pending"] + c["sending"], "skipped": c["skipped"], "total": total,
            "status": status}


def campaign_summaries(repo: Any, project_id: int | None) -> list[dict[str, Any]]:
    return [campaign_summary(repo, c) for c in repo.list_campaigns(project_id)]
