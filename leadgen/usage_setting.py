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

LABEL = "Share anonymous usage data to help improve the app"
WHATS_SHARED = ("Sent with the license check (about every 6 hours): how often you open the app, how many leads, "
                "projects and accounts you have, and how many messages were sent or failed. Never lead names, phone "
                "numbers, emails or message text. Turn it off and only the license check itself is sent. You can "
                "change this any time in Settings > Privacy.")
