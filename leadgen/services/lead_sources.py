"""Lead source modes for a manual queue add and for schedules (no Qt).

    selected       the leads the user picked (still minus suppressed / opted-out)
    fresh          never contacted on ANY channel: no sent / possibly-sent record for its phone or email (any project,
                   any account), not queued, not opted out / bad / suppressed, has a phone (WhatsApp) or email
                   (Email). Ordered by score (High first), then newest. WhatsApp numbers already verified as NOT on
                   WhatsApp are excluded and verified ones come first.
    random_fresh   a random sample of N from that fresh set (seedable for tests)
    from_campaign  the leads of a campaign's queue that were not sent yet

``verify_leads`` runs the optional "is this number on WhatsApp?" pass and stores ``leads.wa_verified``.
"""
from __future__ import annotations

import random
from typing import Any, Callable, Sequence

MODES = ("selected", "fresh", "random_fresh", "from_campaign")
MODE_LABELS = {
    "selected": "Selected leads",
    "fresh": "Only fresh leads (never contacted)",
    "random_fresh": "Random fresh leads",
    "from_campaign": "From campaign / queue",
}
SCHEDULE_MODES = ("queue", "fresh", "random_fresh")   # a schedule has no hand-picked leads
_SCORE_RANK = "CASE leads.score WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END"

_NOT_CONTACTED = (
    "leads.status = 'new' AND leads.pipeline = 'New' AND leads.last_contacted IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM outreach_queue q WHERE q.lead_id = leads.id "
    "AND q.status IN ('pending','sending','sent','needs_review')) "
    "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.result IN ('sent','needs_review') AND "
    "((leads.phone_norm != '' AND h.target = leads.phone_norm) OR "
    "(TRIM(leads.email) != '' AND h.target = LOWER(TRIM(leads.email))))) "
    "AND NOT EXISTS (SELECT 1 FROM suppression s WHERE "
    "(leads.phone_norm != '' AND s.phone_norm = leads.phone_norm) OR "
    "(TRIM(leads.email) != '' AND s.email = LOWER(TRIM(leads.email))))"
)
_HAS_CHANNEL = {
    "whatsapp": "leads.phone_norm != '' AND COALESCE(leads.wa_verified, 1) != 0",
    "email": "TRIM(leads.email) != '' AND INSTR(leads.email, '@') > 1",
}


def _fresh_where(repo: Any, project_id: int | None, filters: dict | None, channel: str,
                 verified_only: bool = False) -> tuple[str, list[Any]]:
    f = dict(filters or {})
    if project_id is not None:
        f["project_id"] = project_id
    where, params = repo._where(f)
    conds = [_NOT_CONTACTED, _HAS_CHANNEL[channel]]
    if verified_only and channel == "whatsapp":
        conds.append("leads.wa_verified = 1")
    joiner = " AND " if where else " WHERE "
    return where + joiner + " AND ".join(f"({c})" for c in conds), params


def fresh_ids(repo: Any, project_id: int | None = None, filters: dict | None = None, channel: str = "whatsapp",
              prefer_verified: bool = True, verified_only: bool = False, limit: int | None = None) -> list[int]:
    if channel not in _HAS_CHANNEL:
        raise ValueError(f"invalid channel: {channel}")
    where, params = _fresh_where(repo, project_id, filters, channel, verified_only)
    order = []
    if prefer_verified and channel == "whatsapp":
        order.append("COALESCE(leads.wa_verified, 0) DESC")
    order += [_SCORE_RANK, "leads.created_at DESC", "leads.id DESC"]
    sql = f"SELECT leads.id AS id FROM leads{where} ORDER BY {', '.join(order)}"
    if limit is not None:
        sql += " LIMIT ?"
        params = [*params, int(limit)]
    return [r["id"] for r in repo._q(sql, params)]


def count_fresh(repo: Any, project_id: int | None = None, filters: dict | None = None,
                channel: str = "whatsapp") -> int:
    where, params = _fresh_where(repo, project_id, filters, channel)
    return repo._one(f"SELECT COUNT(*) AS n FROM leads{where}", params)["n"]


def _usable_selected(repo: Any, ids: Sequence[int]) -> list[int]:
    out: list[int] = []
    for i in dict.fromkeys(int(x) for x in ids):
        lead = repo.get_lead(i)
        if lead is None or lead["status"] in ("optout", "bad") or repo.is_suppressed(lead["phone_norm"],
                                                                                    lead["email"]):
            continue
        out.append(i)
    return out


def select_leads(repo: Any, project_id: int | None, mode: str, n: int | None = None, filters: dict | None = None,
                 seed: int | None = None, *, channel: str = "whatsapp", campaign_id: int | None = None,
                 selected_ids: Sequence[int] | None = None, prefer_verified: bool = True,
                 verified_only: bool = False) -> list[int]:
    """Lead ids for ``mode`` (see module doc). ``n`` = how many (None/0 = all for the non-random modes)."""
    if mode not in MODES:
        raise ValueError(f"invalid lead source mode: {mode}")
    n = int(n) if n else 0
    if mode == "selected":
        ids = _usable_selected(repo, selected_ids or [])
        return ids[:n] if n else ids
    if mode == "fresh":
        return fresh_ids(repo, project_id, filters, channel, prefer_verified, verified_only, n or None)
    if mode == "random_fresh":
        pool = fresh_ids(repo, project_id, filters, channel, False, verified_only)
        if not n or n >= len(pool):
            random.Random(seed).shuffle(pool)
            return pool
        return random.Random(seed).sample(pool, n)
    # from_campaign
    cl, p = ("", []) if campaign_id is None else (" AND q.campaign_id = ?", [int(campaign_id)])
    rows = repo._q("SELECT q.lead_id AS id FROM outreach_queue q JOIN leads l ON l.id = q.lead_id "
                   "WHERE q.status IN ('pending','failed','skipped') AND q.channel = ?" + cl +
                   " GROUP BY q.lead_id ORDER BY MIN(q.id)", [channel, *p])
    ids = _usable_selected(repo, [r["id"] for r in rows])
    return ids[:n] if n else ids


# ---------------------------------------------------------------------------
# optional WhatsApp number verification pass
# ---------------------------------------------------------------------------
def verify_leads(repo: Any, lead_ids: Sequence[int], verify_fn: Callable[[list[str]], dict[str, bool | None]],
                 chunk: int = 50, progress: Callable[[int, int], None] | None = None,
                 cancel: Callable[[], bool] | None = None) -> dict[str, int]:
    """Mark leads ``wa_verified`` true/false. ``verify_fn(phones) -> {phone: True/False/None}`` (None = the check
    failed; the lead is left unverified). Results are saved chunk by chunk so a cancelled pass keeps its progress."""
    phones: list[str] = []
    for i in dict.fromkeys(int(x) for x in lead_ids):
        lead = repo.get_lead(i)
        if lead is not None and lead["phone_norm"] and lead["phone_norm"] not in phones:
            phones.append(lead["phone_norm"])
    res = {"checked": 0, "on_whatsapp": 0, "not_on_whatsapp": 0, "unknown": 0, "total": len(phones)}
    for start in range(0, len(phones), max(1, chunk)):
        if cancel is not None and cancel():
            break
        part = phones[start:start + chunk]
        verdicts = verify_fn(part)
        repo.set_wa_verified({p: verdicts.get(p) for p in part})
        for p in part:
            v = verdicts.get(p)
            res["checked"] += 1
            if v is True:
                res["on_whatsapp"] += 1
            elif v is False:
                res["not_on_whatsapp"] += 1
            else:
                res["unknown"] += 1
        if progress:
            progress(res["checked"], len(phones))
    return res
