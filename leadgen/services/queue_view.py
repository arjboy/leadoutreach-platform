"""Queue browsing, bulk queue actions, enqueue dry-run and pasted opt-out replies. Pure Python, no Qt.

Lives beside ``outreach.py`` (which owns enqueue and the runner). The Outreach and Campaigns screens
use these helpers so the SQL stays out of the widgets and is unit-testable.
"""
from __future__ import annotations

import re
import time
from typing import Any, Mapping, Sequence

from . import outreach
from .phone import normalize_phone

QUEUE_STATUSES = ("pending", "sending", "sent", "failed", "skipped", "needs_review")
_LIKE_ESC = str.maketrans({"\\": "\\\\", "%": "\\%", "_": "\\_"})

_SELECT = (
    "SELECT q.id, q.lead_id, q.channel, q.template_id, q.body, q.subject, q.scheduled_at, q.status, q.error, "
    "q.sent_at, q.campaign_id, q.account_id, q.error_code, q.attempts, q.updated_at, l.name AS lead_name, l.phone_norm, l.email AS lead_email, l.city AS lead_city, "
    "l.project_id AS project_id, c.name AS campaign_name "
    "FROM outreach_queue q LEFT JOIN leads l ON l.id = q.lead_id LEFT JOIN campaigns c ON c.id = q.campaign_id"
)
_FROM = ("FROM outreach_queue q LEFT JOIN leads l ON l.id = q.lead_id "
         "LEFT JOIN campaigns c ON c.id = q.campaign_id")


def _where(channel: str | None, statuses: Sequence[str] | None, project_id: int | None, campaign_id: int | None,
           text: str) -> tuple[str, list[Any]]:
    cl: list[str] = []
    p: list[Any] = []
    if channel:
        cl.append("q.channel = ?")
        p.append(channel)
    if statuses:
        sts = [s for s in statuses if s in QUEUE_STATUSES]
        cl.append(f"q.status IN ({', '.join('?' * len(sts))})" if sts else "0")
        p += sts
    if project_id is not None:
        # a queue item belongs to the project of its lead (campaigns follow the same project)
        cl.append("l.project_id = ?")
        p.append(int(project_id))
    if campaign_id is not None:
        cl.append("q.campaign_id = ?")
        p.append(int(campaign_id))
    text = (text or "").strip()
    if text:
        like = "%" + text.translate(_LIKE_ESC) + "%"
        cl.append("(l.name LIKE ? ESCAPE '\\' OR l.phone_norm LIKE ? ESCAPE '\\' OR l.email LIKE ? ESCAPE '\\')")
        p += [like, like, like]
    return (" WHERE " + " AND ".join(cl)) if cl else "", p


def query_queue(repo: Any, channel: str | None = None, statuses: Sequence[str] | None = None,
                project_id: int | None = None, campaign_id: int | None = None, text: str = "",
                limit: int = 200, offset: int = 0) -> list[Any]:
    where, p = _where(channel, statuses, project_id, campaign_id, text)
    # newest activity first: sending, then pending in send order, then finished newest first
    order = ("ORDER BY CASE q.status WHEN 'sending' THEN 0 WHEN 'needs_review' THEN 1 WHEN 'pending' THEN 2 "
             "WHEN 'failed' THEN 3 WHEN 'sent' THEN 4 ELSE 5 END, "
             "CASE WHEN q.status = 'pending' THEN (q.scheduled_at IS NOT NULL) END, "
             "CASE WHEN q.status = 'pending' THEN q.scheduled_at END, "
             "CASE WHEN q.status = 'pending' THEN q.id END, "
             "q.sent_at DESC, q.id DESC")
    return repo._q(f"{_SELECT}{where} {order} LIMIT ? OFFSET ?", [*p, int(limit), int(offset)])


def count_queue(repo: Any, channel: str | None = None, statuses: Sequence[str] | None = None,
                project_id: int | None = None, campaign_id: int | None = None, text: str = "") -> int:
    where, p = _where(channel, statuses, project_id, campaign_id, text)
    return repo._one(f"SELECT COUNT(*) AS n {_FROM}{where}", p)["n"]


def status_counts(repo: Any, channel: str | None = None, project_id: int | None = None,
                  campaign_id: int | None = None) -> dict[str, int]:
    where, p = _where(channel, None, project_id, campaign_id, "")
    out = dict.fromkeys(QUEUE_STATUSES, 0)
    for r in repo._q(f"SELECT q.status AS s, COUNT(*) AS n {_FROM}{where} GROUP BY q.status", p):
        out[r["s"]] = r["n"]
    return out


def campaign_counts(repo: Any, campaign_id: int) -> dict[str, int]:
    return status_counts(repo, campaign_id=campaign_id)


# ---------------------------------------------------------------------------
# bulk actions (never touch an item that is mid-send)
# ---------------------------------------------------------------------------
def _chunks(ids: Sequence[int], n: int = 500):
    ids = [int(i) for i in ids]
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def retry_items(repo: Any, ids: Sequence[int]) -> int:
    """failed/skipped -> pending again. Items skipped because the lead opted out or is suppressed are re-checked
    by the runner right before sending, so retrying them is harmless (they are skipped again)."""
    n = 0
    with repo.db.transaction() as c:
        for ch in _chunks(ids):
            q = ", ".join("?" * len(ch))
            lead_ids = [r["lead_id"] for r in c.execute(
                f"SELECT DISTINCT lead_id FROM outreach_queue WHERE id IN ({q}) AND status IN ('failed','skipped')",
                ch)]
            n += c.execute(f"UPDATE outreach_queue SET status = 'pending', error = '' "
                           f"WHERE id IN ({q}) AND status IN ('failed','skipped')", ch).rowcount
            for lid in lead_ids:
                c.execute("UPDATE leads SET status = 'queued' WHERE id = ? AND status = 'new'", (lid,))
    return n


def cancel_items(repo: Any, ids: Sequence[int], reason: str = "cancelled") -> int:
    """pending -> skipped ('cancelled'); the lead goes back to 'new' when nothing else is pending for it."""
    n = 0
    with repo.db.transaction() as c:
        for ch in _chunks(ids):
            q = ", ".join("?" * len(ch))
            lead_ids = [r["lead_id"] for r in c.execute(
                f"SELECT DISTINCT lead_id FROM outreach_queue WHERE id IN ({q}) AND status = 'pending'", ch)]
            n += c.execute(f"UPDATE outreach_queue SET status = 'skipped', error = ? "
                           f"WHERE id IN ({q}) AND status = 'pending'", [reason, *ch]).rowcount
            for lid in lead_ids:
                if not c.execute("SELECT 1 FROM outreach_queue WHERE lead_id = ? AND status IN ('pending','sending')",
                                 (lid,)).fetchone():
                    c.execute("UPDATE leads SET status = 'new' WHERE id = ? AND status = 'queued'", (lid,))
    return n


def remove_items(repo: Any, ids: Sequence[int]) -> int:
    """Delete queue rows (history included) except items that are sending right now."""
    n = 0
    with repo.db.transaction() as c:
        for ch in _chunks(ids):
            q = ", ".join("?" * len(ch))
            lead_ids = [r["lead_id"] for r in c.execute(
                f"SELECT DISTINCT lead_id FROM outreach_queue WHERE id IN ({q}) AND status = 'pending'", ch)]
            n += c.execute(f"DELETE FROM outreach_queue WHERE id IN ({q}) AND status NOT IN ('sending', "
                           "'needs_review')", ch).rowcount
            for lid in lead_ids:
                if not c.execute("SELECT 1 FROM outreach_queue WHERE lead_id = ? AND status IN ('pending','sending')",
                                 (lid,)).fetchone():
                    c.execute("UPDATE leads SET status = 'new' WHERE id = ? AND status = 'queued'", (lid,))
    return n


def resolve_review(repo: Any, ids: Sequence[int], resolution: str, now: str | None = None) -> int:
    """The user's decision on 'needs_review' items (interrupted / unconfirmed sends). Nothing is retried by itself.

    delivered  I checked: it WAS sent  -> 'sent' (counts as contacted; never messaged again inside the window)
    retry      I checked: it was NOT sent -> back to 'pending' with the history override (so the runner may send it)
    skip       drop it, do not send -> 'skipped'; it is recorded as not sent"""
    if resolution not in ("delivered", "retry", "skip"):
        raise ValueError(f"invalid resolution: {resolution}")
    stamp = now or outreach.utc_str(time.time())
    n = 0
    with repo.db.transaction() as c:
        for ch in _chunks(ids):
            for r in c.execute(f"SELECT id, lead_id, channel, updated_at FROM outreach_queue WHERE status = "
                               f"'needs_review' AND id IN ({', '.join('?' * len(ch))})", ch).fetchall():
                qid, lid = r["id"], r["lead_id"]
                if resolution == "delivered":
                    c.execute("UPDATE outreach_queue SET status = 'sent', error = 'confirmed by you', "
                              "error_code = '', sent_at = COALESCE(sent_at, ?), updated_at = ? WHERE id = ?",
                              (r["updated_at"] or stamp, stamp, qid))
                    repo.resolve_contact(qid, "sent")
                    c.execute("UPDATE leads SET status = 'sent', last_contacted = ?, pipeline = CASE WHEN pipeline = "
                              "'New' THEN 'Contacted' ELSE pipeline END WHERE id = ? AND status IN ('new','queued')",
                              (r["updated_at"] or stamp, lid))
                    detail = "review: confirmed it was sent"
                elif resolution == "retry":
                    c.execute("UPDATE outreach_queue SET status = 'pending', error = '', error_code = '', "
                              "override_history = 1, updated_at = ? WHERE id = ?", (stamp, qid))
                    repo.resolve_contact(qid, "failed")
                    c.execute("UPDATE leads SET status = 'queued' WHERE id = ? AND status = 'new'", (lid,))
                    detail = "review: not sent, back in the queue"
                else:
                    c.execute("UPDATE outreach_queue SET status = 'skipped', error = 'reviewed: not sent', "
                              "error_code = 'cancelled', updated_at = ? WHERE id = ?", (stamp, qid))
                    repo.resolve_contact(qid, "failed")
                    detail = "review: not sent, dropped"
                if lid is not None:
                    c.execute("INSERT INTO activity(lead_id, ts, kind, detail) VALUES (?, ?, 'review', ?)",
                              (lid, stamp, f"{r['channel']}: {detail} (queue #{qid})"))
                n += 1
    return n


def lead_ids_for_items(repo: Any, ids: Sequence[int]) -> list[int]:
    out: list[int] = []
    for ch in _chunks(ids):
        q = ", ".join("?" * len(ch))
        out += [r["lead_id"] for r in repo._q(f"SELECT DISTINCT lead_id FROM outreach_queue WHERE id IN ({q})", ch)]
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------
# enqueue dry-run (must mirror outreach.enqueue's skip rules, tested for parity)
# ---------------------------------------------------------------------------
def plan_enqueue(repo: Any, lead_ids: Sequence[int], channel: str, allow_resend: bool = False,
                 preview: int = 3, body: str = "", subject: str = "",
                 sender: Mapping[str, Any] | None = None, history_days: int | None = None,
                 now: float | None = None) -> dict[str, Any]:
    """Count what ``outreach.enqueue`` would do without writing anything.

    Returns {'counts': {queued, duplicate, suppressed, no_phone, no_email, opted_out, bad, missing, total},
             'eligible': [lead ids], 'preview': [{'lead_id', 'name', 'to', 'subject', 'body'}...]}"""
    if channel not in outreach.CHANNELS:
        raise ValueError(f"invalid channel: {channel}")
    sender = sender if sender is not None else outreach.sender_from_settings(repo)
    counts = dict.fromkeys(("queued", "duplicate", "recently_contacted", "suppressed", "no_phone", "no_email",
                            "opted_out", "bad", "missing"), 0)
    eligible: list[int] = []
    previews: list[dict[str, Any]] = []
    seen: set[int] = set()
    dup_statuses = ("pending", "sending", "needs_review")      # "already sent" is judged by the history window
    days = repo.contact_history_days() if history_days is None else int(history_days)
    since = outreach.utc_str((time.time() if now is None else now) - days * 86400) if days > 0 else None
    for raw in lead_ids:
        lid = int(raw)
        if lid in seen:
            counts["duplicate"] += 1
            continue
        seen.add(lid)
        lead = repo.get_lead(lid)
        if lead is None:
            counts["missing"] += 1
        elif lead["status"] == "optout":
            counts["opted_out"] += 1
        elif lead["status"] == "bad":
            counts["bad"] += 1
        elif channel == "whatsapp" and not lead["phone_norm"]:
            counts["no_phone"] += 1
        elif channel == "email" and not (lead["email"] or "").strip():
            counts["no_email"] += 1
        elif repo.is_suppressed(lead["phone_norm"], lead["email"]):
            counts["suppressed"] += 1
        elif repo.has_queue_item(lid, channel, dup_statuses):
            counts["duplicate"] += 1
        elif since and not allow_resend and (repo.contacted_since(
                channel, repo.contact_target(channel, lead["phone_norm"], lead["email"]), since)
                or repo.lead_sent_since(lid, channel, since)):
            counts["recently_contacted"] += 1
        else:
            counts["queued"] += 1
            eligible.append(lid)
            if len(previews) < preview:
                previews.append({
                    "lead_id": lid, "name": lead["name"] or "",
                    "to": lead["phone_norm"] if channel == "whatsapp" else lead["email"],
                    "subject": outreach.merge_template(subject, lead, sender),
                    "body": outreach.merge_template(body, lead, sender)})
    counts["total"] = len(lead_ids)
    return {"counts": counts, "eligible": eligible, "preview": previews}


SKIP_LABELS = (
    ("suppressed", "on the do-not-contact list"),
    ("opted_out", "already opted out"),
    ("bad", "marked as a bad number or address"),
    ("no_phone", "have no phone number"),
    ("no_email", "have no email address"),
    ("recently_contacted", "contacted within the contact-history window"),
    ("duplicate", "already queued or sent"),
    ("missing", "no longer exist"),
)


def skip_lines(counts: Mapping[str, int]) -> list[tuple[str, int, str]]:
    """[(key, n, human text)] for each non-zero skip reason, in a stable order."""
    return [(k, int(counts.get(k, 0)), text) for k, text in SKIP_LABELS if counts.get(k, 0)]


# ---------------------------------------------------------------------------
# pasted "STOP" replies -> suppression
# ---------------------------------------------------------------------------
_PHONE_RE = re.compile(r"(?<![\w.])\+?\d[\d\s().-]{6,}\d")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def apply_stop_replies(repo: Any, text: str, default_cc: str = "91") -> dict[str, Any]:
    """Suppress every phone number / email found on a line that contains an opt-out word (STOP, unsubscribe...).

    Lines are what you get from copying a WhatsApp chat or mail list ("+91 98765 43210: STOP"). Matching leads are
    marked opted-out (pending messages cancelled); unknown numbers/emails are still added to the suppression list.
    Returns {'leads': n, 'added': n_new_suppressions, 'ignored': lines_without_opt_out, 'numbers': [...]}"""
    leads = added = ignored = 0
    seen: set[str] = set()
    found: list[str] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        if not outreach.looks_like_opt_out(line):
            ignored += 1
            continue
        targets: list[tuple[str, str]] = []
        for m in _EMAIL_RE.findall(line):
            targets.append(("email", m.lower()))
        for m in _PHONE_RE.findall(line):
            pn = normalize_phone(m, default_cc)
            if pn:
                targets.append(("phone", pn))
        for kind, value in targets:
            if value in seen:
                continue
            seen.add(value)
            found.append(value)
            rows = repo._q("SELECT id FROM leads WHERE phone_norm = ?", (value,)) if kind == "phone" else \
                repo._q("SELECT id FROM leads WHERE LOWER(TRIM(email)) = ?", (value,))
            if rows:
                for r in rows:
                    outreach.mark_opt_out(repo, r["id"], "opt-out reply (pasted)")
                    leads += 1
            else:
                if kind == "phone":
                    ok = repo.add_suppression(phone=value, reason="opt-out reply (pasted)")
                else:
                    ok = repo.add_suppression(email=value, reason="opt-out reply (pasted)")
                if ok is not None:
                    added += 1
    return {"leads": leads, "added": added, "ignored": ignored, "numbers": found}
