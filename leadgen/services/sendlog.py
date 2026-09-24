"""Exportable send log (CSV): one row per queue item that was attempted or decided, with account, result and the
plain-language reason. Built from ``outreach_queue`` (source of truth for results) joined with leads / campaigns /
projects; every row also has its activity trail in the lead's contact log."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .reasons import reason_text

COLUMNS = ("time_utc", "channel", "account", "lead", "to", "status", "result", "reason_code", "reason", "attempts",
           "campaign", "project", "queue_id", "lead_id")
STATUS_WORDS = {"sent": "Sent", "failed": "Failed", "skipped": "Skipped", "needs_review": "Needs review",
                "pending": "Queued", "sending": "Sending"}


def _account_names(repo: Any) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    try:
        for r in repo.list_wa_accounts():
            out[("whatsapp", str(r["id"]))] = r["label"] or r["phone"] or f"Account {r['id']}"
        from . import email_auth
        for a in email_auth.list_accounts(repo):
            out[("email", a.id)] = a.email
    except Exception:  # noqa: BLE001
        pass
    return out


def rows(repo: Any, channel: str | None = None, since: str | None = None, until: str | None = None,
         include_pending: bool = False) -> list[dict[str, Any]]:
    cl, p = [], []
    if channel:
        cl.append("q.channel = ?")
        p.append(channel)
    if not include_pending:
        cl.append("q.status NOT IN ('pending','sending')")
    ts = "COALESCE(q.sent_at, q.updated_at)"
    if since:
        cl.append(f"{ts} >= ?")
        p.append(since)
    if until:
        cl.append(f"{ts} < ?")
        p.append(until)
    where = (" WHERE " + " AND ".join(cl)) if cl else ""
    names = _account_names(repo)
    out = []
    for r in repo._q(
            f"SELECT q.*, {ts} AS at, l.name AS lead_name, l.phone_norm, l.email AS lead_email, c.name AS campaign, "
            "pr.name AS project FROM outreach_queue q LEFT JOIN leads l ON l.id = q.lead_id "
            "LEFT JOIN campaigns c ON c.id = q.campaign_id LEFT JOIN projects pr ON pr.id = l.project_id"
            f"{where} ORDER BY at, q.id", p):
        to = r["phone_norm"] if r["channel"] == "whatsapp" else r["lead_email"]
        out.append({
            "time_utc": r["at"] or "", "channel": r["channel"],
            "account": names.get((r["channel"], r["account_id"]), r["account_id"] or ""),
            "lead": r["lead_name"] or "", "to": to or "", "status": r["status"],
            "result": STATUS_WORDS.get(r["status"], r["status"]),
            "reason_code": r["error_code"] or (r["error"] if r["status"] == "skipped" else ""),
            "reason": reason_text(r["error_code"] or (r["error"] if r["status"] == "skipped" else ""), r["error"])
            if r["status"] in ("failed", "skipped", "needs_review") else "",
            "attempts": r["attempts"], "campaign": r["campaign"] or "", "project": r["project"] or "",
            "queue_id": r["id"], "lead_id": r["lead_id"]})
    return out


def export_send_log(repo: Any, path: str | Path, channel: str | None = None, since: str | None = None,
                    until: str | None = None, include_pending: bool = False) -> int:
    """Write the CSV (UTF-8 with BOM so Excel opens it correctly). Returns the number of rows."""
    data = rows(repo, channel, since, until, include_pending)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(data)
    return len(data)
