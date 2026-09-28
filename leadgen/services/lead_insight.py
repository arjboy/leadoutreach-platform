"""Read-only BYOK AI insight for a lead, alongside the existing rule-based score (services/scoring.py).

This is the first real consumer of the AI infrastructure (ai_keystore.py, services/ai_providers.py,
services/ai_routing.py). It NEVER touches the outreach/send path, and it never sends phone/email/notes/tags
to a third party -- only fields already shown in the lead detail panel (name, niche, city, website, rating,
reviews, the rule-based score).

Usage costs the user's daily ``ai_generations`` quota only on a SUCCESSFUL call: a failed provider call
(bad key, timeout, ...) does not spend it, and a blocked call (no provider routed, feature not entitled, quota
already used up) makes no network call and does not touch usage at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .. import entitlements as ents
from ..ai_keystore import AIKeystore
from . import ai_routing, usage_meter
from .ai_providers import make_provider

if TYPE_CHECKING:
    from ..db.repo import Repo

TASK_KEY = "lead_insight"

_SYSTEM = ("You help a small-business sales rep quickly size up a lead before reaching out. Be concise, concrete "
           "and plain-language -- no fluff, no generic platitudes.")

_FIELDS = (("Name", "name"), ("Niche", "niche"), ("City", "city"), ("Website", "website"),
           ("Rating", "rating"), ("Reviews", "reviews"))


@dataclass
class InsightResult:
    ok: bool
    text: str = ""
    error: str = ""
    blocked_reason: str | None = None  # None | "no_provider" | "not_entitled" | "limit_reached"


def _prompt(lead: dict) -> str:
    lines = []
    for title, key in _FIELDS:
        v = lead.get(key)
        if v not in (None, ""):
            lines.append(f"{title}: {v}")
    score = lead.get("score") or "Medium"
    lines.append(f"Rule-based score: {score}")
    facts = "\n".join(lines)
    return (f"Here is a sales-outreach lead:\n{facts}\n\n"
            f"Explain briefly why this lead scored {score} and note one thing that would help an outreach "
            f"message land. 2-3 short, plain-language sentences.")


def generate_insight(repo: "Repo", lead: dict) -> InsightResult:
    """Returns an InsightResult(ok, text, error, blocked_reason).

    blocked_reason: None | "no_provider" | "not_entitled" | "limit_reached".
    Does nothing (no network call, no usage increment) if blocked_reason is not None.
    On success: increments the ai_generations usage metric by 1 and returns the AI's text.
    On failure: no usage is spent (a failed call shouldn't cost the user their daily quota).
    """
    if not ents.current().allows("ai_byok"):
        return InsightResult(ok=False, blocked_reason="not_entitled")

    meter = usage_meter.meter_for(repo)
    if meter.reached("ai_generations"):
        return InsightResult(ok=False, blocked_reason="limit_reached")

    provider_id = ai_routing.provider_id_for_task(repo, TASK_KEY)
    cfg = AIKeystore().get(provider_id) if provider_id else None
    if cfg is None:
        return InsightResult(ok=False, blocked_reason="no_provider")

    provider = make_provider(cfg)
    result = provider.complete(_prompt(lead), system=_SYSTEM, max_tokens=150)
    if not result.ok:
        return InsightResult(ok=False, error=result.error or "The AI provider did not return a result.")

    meter.add("ai_generations", 1)
    return InsightResult(ok=True, text=result.text)
