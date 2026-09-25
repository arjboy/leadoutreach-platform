"""The single source of truth for the "share anonymous usage counts" choice.

It lives outside the licensing package on purpose: the Settings screen must be able to show and change it in every
channel, while only the release-channel startup gate may import that package (tests/test_privacy_audit.py).

Default is ON (owner decision), disclosed in the privacy panel, docs/PRIVACY.md and Settings > General. What is sent is
counts only (see leadgen/licensing/usage.py); never lead, message, contact or account content.
"""
from __future__ import annotations

SETTING_KEY = "share_usage_stats"
DEFAULT = True
_TRUE = {"1", "true", "yes", "on"}


def parse(value: str | None, default: bool = DEFAULT) -> bool:
    """A stored setting value -> bool (missing/None -> the default)."""
    return default if value is None else str(value).strip().lower() in _TRUE


def is_enabled(repo) -> bool:
    return parse(repo.get_setting(SETTING_KEY))


def set_enabled(repo, on: bool) -> None:
    repo.set_setting(SETTING_KEY, "1" if on else "0")
