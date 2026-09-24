"""'Already outreached' check for a set of leads + the pure model behind the warning dialog (no Qt).

A lead counts as already contacted when its phone number OR email appears in the contact history (any channel, any
project, any account). The dialog lists ALL prior contacts regardless of the history window, with how long ago;
``within_window`` says whether the runner would also refuse to send again without an override.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Sequence

from .outreach import parse_utc


@dataclass
class PriorContact:
    lead_id: int
    name: str
    target: str                # phone / email shown to the user
    channel: str               # channel of the most recent contact
    last_ts: str               # UTC 'YYYY-MM-DD HH:MM:SS'
    days_ago: float
    account: str               # label of the account that sent it ('' if unknown)
    campaign: str
    times: int                 # how many times this person was contacted
    within_window: bool
    result: str = "sent"       # 'sent' | 'needs_review'


def _account_label(repo: Any, channel: str, account_id: str) -> str:
    if not account_id:
        return ""
    try:
        if channel == "whatsapp" and account_id.isdigit():
            r = repo.get_wa_account(int(account_id))
            return (r["label"] or r["phone"]) if r is not None else f"Account {account_id}"
        if channel == "email":
            from . import email_auth
            a = email_auth.get_account(account_id, repo)
            return (a.email if a is not None else account_id.split(":", 1)[-1])
    except Exception:  # noqa: BLE001
        pass
    return account_id


def find_prior_contacts(repo: Any, lead_ids: Sequence[int], now: float | None = None,
                        history_days: int | None = None) -> list[PriorContact]:
    """One entry per already-contacted lead, most recently contacted first."""
    now = time.time() if now is None else now
    days = repo.contact_history_days() if history_days is None else int(history_days)
    out: list[PriorContact] = []
    seen: set[int] = set()
    for raw in lead_ids:
        lid = int(raw)
        if lid in seen:
            continue
        seen.add(lid)
        lead = repo.get_lead(lid)
        if lead is None:
            continue
        rows = repo.contact_rows(lead["phone_norm"], lead["email"], results=("sent", "needs_review"))
        if not rows:
            continue
        last = rows[0]
        camp = ""
        if last["campaign_id"] is not None:
            c = repo.get_campaign(last["campaign_id"])
            camp = c["name"] if c is not None else ""
        d = max(0.0, (now - parse_utc(last["ts"])) / 86400.0)
        target = lead["phone_norm"] if last["channel"] == "whatsapp" else (lead["email"] or "")
        out.append(PriorContact(lid, lead["name"] or "(unnamed)", target or last["target"], last["channel"],
                                last["ts"], d, _account_label(repo, last["channel"], last["account_id"]), camp,
                                len(rows), days > 0 and d <= days, last["result"]))
    out.sort(key=lambda c: c.days_ago)
    return out


def ago_text(days: float) -> str:
    """'today', 'yesterday', '5 days ago', '3 weeks ago', '2 months ago', '1 year ago'."""
    d = int(days)
    if d < 1:
        return "today"
    if d == 1:
        return "yesterday"
    if d < 14:
        return f"{d} days ago"
    if d < 60:
        return f"{d // 7} weeks ago"
    if d < 365:
        return f"{d // 30} months ago"
    y = d // 365
    return f"{y} year{'s' if y != 1 else ''} ago"


@dataclass
class RemovalPlan:
    """State of the warning dialog: which already-contacted leads to REMOVE from this queue.

    Every row starts checked (safe default = do not message them again). Pure logic so it is unit-tested."""
    total: int                                   # leads chosen for the queue
    contacted: list[PriorContact]
    remove: dict[int, bool] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.remove:
            self.remove = {c.lead_id: True for c in self.contacted}

    # ---- selection
    def select_all(self) -> None:
        self.remove = {c.lead_id: True for c in self.contacted}

    def clear_all(self) -> None:
        self.remove = {c.lead_id: False for c in self.contacted}

    def toggle(self, lead_id: int, on: bool | None = None) -> None:
        if lead_id in self.remove:
            self.remove[lead_id] = (not self.remove[lead_id]) if on is None else bool(on)

    # ---- numbers
    @property
    def n_contacted(self) -> int:
        return len(self.contacted)

    @property
    def n_removed(self) -> int:
        return sum(1 for v in self.remove.values() if v)

    @property
    def n_kept(self) -> int:
        return self.total - self.n_removed

    def removed_ids(self) -> set[int]:
        return {i for i, v in self.remove.items() if v}

    def kept_contacted_ids(self) -> set[int]:
        """Already-contacted leads the user chose to message again (need the resend override)."""
        return {i for i, v in self.remove.items() if not v}

    def headline(self) -> str:
        return (f"We've already reached out to {self.n_contacted:,} of these {self.total:,} lead"
                f"{'s' if self.total != 1 else ''}. Are you sure you want to proceed again?")

    def live_count(self) -> str:
        n = self.n_kept
        return f"{n:,} lead{'s' if n != 1 else ''} will be added to the queue" + (
            f"  ·  {self.n_removed:,} removed" if self.n_removed else "")

    # ---- outcomes
    def remove_selected_and_continue(self, lead_ids: Sequence[int]) -> tuple[list[int], bool]:
        """(lead ids to queue, allow_resend). Removed leads are dropped; any already-contacted lead that is kept
        needs the explicit resend override so the runner does not block it again."""
        gone = self.removed_ids()
        keep = [i for i in lead_ids if i not in gone]
        return keep, bool(self.kept_contacted_ids() & set(keep))

    @staticmethod
    def keep_all_and_send_again(lead_ids: Sequence[int]) -> tuple[list[int], bool]:
        return list(lead_ids), True


def build_plan(repo: Any, lead_ids: Sequence[int], now: float | None = None,
               history_days: int | None = None) -> RemovalPlan | None:
    """None when none of the leads was contacted before (no dialog needed)."""
    ids = list(dict.fromkeys(int(i) for i in lead_ids))
    prior = find_prior_contacts(repo, ids, now, history_days)
    if not prior:
        return None
    return RemovalPlan(len(ids), prior)
