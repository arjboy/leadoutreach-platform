"""Optional aggregate usage counters sent with the heartbeat.

PRIVACY: counts only. Never any lead/message content, names, phone numbers, e-mail addresses
or free text. Sent ONLY when the user's `share_usage_stats` setting is on. The DB is opened
READ-ONLY. `SHARE_USAGE_DEFAULT` is the default when the user has not chosen; it is disclosed in
the UI/privacy panel (docs/LICENSING.md, "Privacy wording").
"""
from __future__ import annotations

import platform
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from leadgen import usage_setting

from .store import LicenseStore

SHARE_USAGE_DEFAULT = usage_setting.DEFAULT     # True: on unless the user turns it off (Settings > General > Privacy)
SETTING_KEY = usage_setting.SETTING_KEY
_TRUE = usage_setting._TRUE


def _open_ro(db_path: Path | str | None):
    if db_path is None:
        from leadgen import paths
        db_path = paths.db_path()
    p = Path(db_path)
    if not p.exists():
        return None
    c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def _count(c, sql: str, args=()) -> int:
    try:
        r = c.execute(sql, args).fetchone()
        return int(r[0] or 0)
    except sqlite3.Error:
        return 0


def is_sharing_enabled(db_path=None, default: bool | None = None) -> bool:
    default = SHARE_USAGE_DEFAULT if default is None else default
    try:
        c = _open_ro(db_path)
        if c is None:
            return default
        try:
            row = c.execute("SELECT value FROM settings WHERE key=?", (SETTING_KEY,)).fetchone()
        finally:
            c.close()
        return default if row is None else str(row[0]).strip().lower() in _TRUE
    except sqlite3.Error:
        return default


def note_launch(store: LicenseStore, now: float | None = None) -> None:
    """Record an app launch (date + counter) for the usage snapshot. Local only."""
    now = time.time() if now is None else now
    m = store.meta()
    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    days = [d for d in m.get("launch_days", []) if d >= (datetime.fromtimestamp(now, timezone.utc)
                                                         - timedelta(days=30)).strftime("%Y-%m-%d")]
    if day not in days:
        days.append(day)
    store.update_meta(launch_days=sorted(days), launches_since_last=int(m.get("launches_since_last", 0)) + 1)


def collect(store: LicenseStore, app_version: str, db_path=None, now: float | None = None) -> dict | None:
    """Aggregate counters since the last successful heartbeat, or None if the DB is unavailable."""
    now = time.time() if now is None else now
    m = store.meta()
    since = float(m.get("last_heartbeat", 0) or 0)
    c = _open_ro(db_path)
    if c is None:
        return None
    try:
        since_s = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        out = {
            "launches_since_last": int(m.get("launches_since_last", 0)),
            "active_days_30": len(m.get("launch_days", [])),
            "leads_total": _count(c, "SELECT COUNT(*) FROM leads"),
            "leads_added_since_last": _count(c, "SELECT COUNT(*) FROM leads WHERE replace(created_at,'T',' ') >= ?", (since_s,)),
            "messages_sent_since_last": _count(c, "SELECT COUNT(*) FROM contact_history WHERE result='sent' AND replace(ts,'T',' ') >= ?", (since_s,)),
            "messages_failed_since_last": _count(c, "SELECT COUNT(*) FROM contact_history WHERE result='failed' AND replace(ts,'T',' ') >= ?", (since_s,)),
            "projects_count": _count(c, "SELECT COUNT(*) FROM projects"),
            "whatsapp_accounts": _count(c, "SELECT COUNT(*) FROM whatsapp_accounts"),
            "email_accounts": _count(c, "SELECT COUNT(*) FROM email_accounts"),
            "os": platform.system() + " " + platform.release(),
            "app_version": app_version,
        }
        return out
    finally:
        c.close()


def after_heartbeat(store: LicenseStore, now: float) -> None:
    store.update_meta(last_heartbeat=now, launches_since_last=0)
