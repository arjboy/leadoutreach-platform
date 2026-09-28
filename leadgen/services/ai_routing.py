"""Which AI provider (see ai_keystore.py) handles which task, and the overall default.

Stored as one JSON blob in the existing ``settings`` key/value table (key ``ai.task_routes``) so no new
migration is needed. Pure Python: no Qt, no network. Callers pass a ``Repo`` (leadgen/db/repo.py).

    {"default": "<provider_id>" | None, "tasks": {"<task_key>": "<provider_id>", ...}}

A provider_id that no longer exists in the keystore is simply ignored by the caller (falls back to
"no provider configured" the same as an empty routing table) -- this module does not validate against
the keystore, callers of provider_for_task() do.
"""
from __future__ import annotations

import json

SETTING_KEY = "ai.task_routes"

# Known task keys (grows as more AI-consuming features land). Each has a short display title for the
# Settings UI's task-routing table.
TASK_TITLES: dict[str, str] = {
    "lead_insight": "Lead scoring insight",
}


def _load(repo) -> dict:
    raw = repo.get_setting(SETTING_KEY)
    if not raw:
        return {"default": None, "tasks": {}}
    try:
        d = json.loads(raw)
    except ValueError:
        return {"default": None, "tasks": {}}
    if not isinstance(d, dict):
        return {"default": None, "tasks": {}}
    default = d.get("default")
    tasks = d.get("tasks")
    return {
        "default": default if isinstance(default, str) and default else None,
        "tasks": {k: v for k, v in tasks.items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(tasks, dict) else {},
    }


def _save(repo, routes: dict) -> None:
    repo.set_setting(SETTING_KEY, json.dumps(routes))


def get_default_provider_id(repo) -> str | None:
    return _load(repo)["default"]


def set_default_provider_id(repo, provider_id: str | None) -> None:
    routes = _load(repo)
    routes["default"] = provider_id or None
    _save(repo, routes)


def get_task_route(repo, task_key: str) -> str | None:
    return _load(repo)["tasks"].get(task_key)


def set_task_route(repo, task_key: str, provider_id: str | None) -> None:
    routes = _load(repo)
    if provider_id:
        routes["tasks"][task_key] = provider_id
    else:
        routes["tasks"].pop(task_key, None)
    _save(repo, routes)


def provider_id_for_task(repo, task_key: str) -> str | None:
    """The task-specific override if set, else the overall default, else None (no provider configured)."""
    return get_task_route(repo, task_key) or get_default_provider_id(repo)


def clear_provider_everywhere(repo, provider_id: str) -> None:
    """Called when a provider is removed from the keystore, so routing never points at a dead id."""
    routes = _load(repo)
    if routes["default"] == provider_id:
        routes["default"] = None
    routes["tasks"] = {k: v for k, v in routes["tasks"].items() if v != provider_id}
    _save(repo, routes)
