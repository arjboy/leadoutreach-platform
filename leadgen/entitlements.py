"""What the current license allows (docs/ENTITLEMENTS.md). Pure Python: no Qt, no network, no licensing import.

The app never reads the license itself. The release-channel startup code (ui/app.py) installs a *provider* here that
returns the entitlements taken from the SIGNED license token; everything else (services, UI) just asks
``current()``. Without a provider (the dev channel, tests) everything is unlimited, unless the environment variable
``LEADGEN_TEST_ENTITLEMENTS=<json>`` is set on a source run (never honoured by a shipped build).

    limit(name)             -> int | None      (None = unlimited, 0 = blocked)
    allows(feature)         -> bool
    remaining(name, used)   -> int | None      (None = unlimited)
"""
from __future__ import annotations

import json
import os
import sys
import threading
from typing import Any, Callable

LIMIT_KEYS = ("leads_per_day", "leads_per_month", "searches_per_day", "messages_per_day", "whatsapp_accounts",
              "email_accounts", "projects", "ai_generations_per_day")
FEATURE_KEYS = ("schedules", "rotation", "enrichment", "import", "export", "google_signin", "live_announcements",
                "campaigns", "ai_byok")
MAX_LIMIT = 1_000_000_000
ENV_VAR = "LEADGEN_TEST_ENTITLEMENTS"

FEATURE_TITLES = {
    "schedules": "Schedules", "rotation": "Account rotation", "enrichment": "Contact enrichment",
    "import": "Import", "export": "Export", "google_signin": "Sign in with Google",
    "live_announcements": "Live announcements", "campaigns": "Campaigns",
    "ai_byok": "AI BYOK (bring your own AI key)",
}
LIMIT_TITLES = {
    "leads_per_day": "New leads per day", "leads_per_month": "New leads per month",
    "searches_per_day": "Searches per day", "messages_per_day": "Messages per day",
    "whatsapp_accounts": "WhatsApp accounts", "email_accounts": "Email accounts", "projects": "Projects",
    "ai_generations_per_day": "AI generations per day",
}
LOCKED_TIP = "Not included in your plan"
LOCKED_HINT = "See plans"


def _int_or_none(v: Any, default: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return default
    return min(MAX_LIMIT, max(0, int(v)))


class Entitlements:
    """Immutable view of ``license.entitlements`` (limits / features / policy) plus the plan name."""

    def __init__(self, limits: dict | None = None, features: dict | None = None, policy: dict | None = None,
                 plan_name: str | None = None, source: str = "default") -> None:
        lim = {k: None for k in LIMIT_KEYS}
        lim.update({k: v for k, v in (limits or {}).items() if k in lim})
        feat = {k: True for k in FEATURE_KEYS}
        feat.update({k: bool(v) for k, v in (features or {}).items() if k in feat})
        pol = {"min_app_version": None, "offline_grace_days": None, "expiry_grace_days": 0}
        pol.update({k: v for k, v in (policy or {}).items() if k in pol})
        self._limits, self._features, self._policy = lim, feat, pol
        self.plan_name = plan_name
        self.source = source          # default | license | env | locked

    # ---- construction
    @classmethod
    def unlimited(cls, source: str = "default") -> "Entitlements":
        return cls(source=source)

    @classmethod
    def locked(cls) -> "Entitlements":
        """No usable license: everything blocked (the lock screen is up anyway; this only stops stray code paths)."""
        return cls({k: 0 for k in LIMIT_KEYS}, {k: False for k in FEATURE_KEYS}, source="locked")

    @classmethod
    def from_dict(cls, raw: Any, plan_name: str | None = None, source: str = "license") -> "Entitlements":
        """Tolerant reader (docs/ENTITLEMENTS.md section 3): missing / malformed parts use the unlimited defaults,
        unknown keys are ignored."""
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = None
        if not isinstance(raw, dict):
            return cls(plan_name=plan_name, source=source)
        lim, feat, pol = raw.get("limits"), raw.get("features"), raw.get("policy")
        limits = {k: _int_or_none(lim[k], None) for k in LIMIT_KEYS if isinstance(lim, dict) and k in lim}
        features = {k: feat[k] for k in FEATURE_KEYS if isinstance(feat, dict) and isinstance(feat.get(k), bool)}
        policy: dict[str, Any] = {}
        if isinstance(pol, dict):
            v = pol.get("min_app_version")
            policy["min_app_version"] = v.strip()[:32] if isinstance(v, str) and v.strip() else None
            g = _int_or_none(pol.get("offline_grace_days"), None)
            policy["offline_grace_days"] = g
            e = _int_or_none(pol.get("expiry_grace_days"), 0)
            policy["expiry_grace_days"] = 0 if e is None else e
        name = plan_name if isinstance(plan_name, str) and plan_name.strip() else None
        return cls(limits, features, policy, name, source)

    # ---- queries
    def limit(self, name: str) -> int | None:
        return self._limits.get(name)

    def allows(self, feature: str) -> bool:
        return self._features.get(feature, True)

    def remaining(self, name: str, used: int) -> int | None:
        lim = self.limit(name)
        return None if lim is None else max(0, lim - max(0, int(used)))

    def blocked(self, name: str) -> bool:
        return self.limit(name) == 0

    @property
    def min_app_version(self) -> str | None:
        return self._policy["min_app_version"]

    @property
    def expiry_grace_days(self) -> int:
        return int(self._policy["expiry_grace_days"] or 0)

    @property
    def offline_grace_days(self) -> int | None:
        return self._policy["offline_grace_days"]

    @property
    def is_unlimited(self) -> bool:
        return all(v is None for v in self._limits.values()) and all(self._features.values())

    def to_dict(self) -> dict:
        return {"v": 1, "limits": dict(self._limits), "features": dict(self._features), "policy": dict(self._policy)}

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Entitlements) and self.to_dict() == other.to_dict() \
            and self.plan_name == other.plan_name

    def __hash__(self) -> int:
        return hash(json.dumps(self.to_dict(), sort_keys=True))

    def __repr__(self) -> str:
        return f"Entitlements({self.plan_name!r}, {self.to_dict()!r})"


# ---- provider ---------------------------------------------------------------------------------
_lock = threading.Lock()
_provider: Callable[[], Entitlements] | None = None
_listeners: list[Callable[[], None]] = []


def set_provider(fn: Callable[[], Entitlements] | None) -> None:
    global _provider
    with _lock:
        _provider = fn


def _env_allowed() -> bool:
    """A shipped (frozen) release build never trusts the environment."""
    if getattr(sys, "frozen", False):
        return os.path.basename(sys.executable).lower().startswith("leadgen-dev")
    return True


def _from_env() -> Entitlements | None:
    raw = os.environ.get(ENV_VAR)
    if not raw or not _env_allowed():
        return None
    try:
        return Entitlements.from_dict(json.loads(raw), plan_name="Test plan", source="env")
    except (ValueError, TypeError):
        return None


def current() -> Entitlements:
    """The entitlements in force right now. Never raises."""
    env = _from_env()
    if env is not None:
        return env
    fn = _provider
    if fn is None:
        return Entitlements.unlimited()
    try:
        ent = fn()
        return ent if isinstance(ent, Entitlements) else Entitlements.locked()
    except Exception:  # noqa: BLE001 - a license-file hiccup must not crash a save/send path; fail closed
        return Entitlements.locked()


def add_listener(cb: Callable[[], None]) -> None:
    with _lock:
        if cb not in _listeners:
            _listeners.append(cb)


def remove_listener(cb: Callable[[], None]) -> None:
    with _lock:
        if cb in _listeners:
            _listeners.remove(cb)


def notify_changed() -> None:
    """Call after a license check changed the entitlements (any thread). Listeners marshal to their own thread."""
    with _lock:
        cbs = list(_listeners)
    for cb in cbs:
        try:
            cb()
        except Exception:  # noqa: BLE001
            pass


class PlanLimitError(ValueError):
    """A plan limit or locked feature stopped an action. ``str(e)`` is the plain-language text for the user."""

    def __init__(self, message: str, code: str = "plan_limit") -> None:
        super().__init__(message)
        self.code = code


def not_included_message(feature: str) -> str:
    return f"{FEATURE_TITLES.get(feature, feature.replace('_', ' ').capitalize())} is not included in your plan."


def require_feature(feature: str, ent: Entitlements | None = None) -> None:
    if not (ent or current()).allows(feature):
        raise PlanLimitError(not_included_message(feature), "feature_locked:" + feature)


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def account_limit_message(kind: str, limit: int) -> str:
    """kind: 'WhatsApp' | 'email'."""
    if limit == 0:
        return f"Your plan doesn't include {kind} accounts."
    return f"Your plan allows {limit} {kind} {_plural(limit, 'account', 'accounts')}. Remove one to add another."


def project_limit_message(limit: int) -> str:
    if limit == 0:
        return "Your plan doesn't include projects."
    return f"Your plan allows {limit} {_plural(limit, 'project', 'projects')}. Delete one to create another."
