"""Announcements + update notices for the UI: one controller per app (``ctx.announcements``).

It talks to a duck-typed *backend* (the release-channel adapter in ui/app.py; this module never imports the licensing
package), so the dev channel simply has no backend and everything here is inert:

    backend.announcements() -> list[dict]      cached, filtered, dismissed removed
    backend.refresh() -> list[dict]            one online check (client rate-limits it to once per 30 s)
    backend.dismiss(id)
    backend.update_info() -> object | None     version, download_url, notes, is_update_available, is_mandatory
    backend.live_config() -> (server_url, token_provider) | None

Everything that can touch the disk or the network runs on a worker thread (``ctx.run``).
"""
from __future__ import annotations

import json
import time

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices

READ_KEY = "announcements.read"
UPDATE_DISMISSED_KEY = "update.dismissed_version"
LEVELS = ("info", "warning", "critical")
LEVEL_ROLE = {"info": "info", "warning": "warning", "critical": "danger"}


def web_url(u) -> str | None:
    """http(s) links only: announcement and download links come from the server."""
    u = str(u or "").strip()
    return u if u[:8].lower() == "https://" or u[:7].lower() == "http://" else None


def _qt_open(url: str) -> bool:
    return QDesktopServices.openUrl(QUrl(url))


def open_url(u) -> bool:
    safe = web_url(u)
    return bool(safe) and bool(_qt_open(safe))


def countdown_text(seconds: float) -> str:
    """'3d 4h' / '2h 5m' / '4m': the slim banner's countdown to a required update (docs/ENTITLEMENTS.md section 4)."""
    s = max(0, int(seconds))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{max(1, m)}m"


def ago(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return ""
    d = max(0.0, (time.time() if now is None else now) - float(ts))
    if d < 60:
        return "Just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 7 * 86400:
        return f"{int(d // 86400)} d ago"
    return time.strftime("%d %b %Y", time.localtime(ts))


class AnnouncementCenter(QObject):
    changed = Signal()                  # list, read state or loading changed
    loadingChanged = Signal(bool)
    updateChanged = Signal()            # update notice (banner) state changed
    mandatoryUpdate = Signal(object)    # the update info: this version must not keep running
    liveReceived = Signal(dict)

    def __init__(self, ctx, backend=None, live_factory=None, tray_notify=None) -> None:
        super().__init__(ctx)
        self.ctx = ctx
        self.backend = backend
        self._live_factory = live_factory
        self._tray_notify = tray_notify
        self.items: list[dict] = []
        self._extra: dict[str, dict] = {}       # live pushes not (yet) in the cached list
        self._seen_at: dict[str, float] = {}
        self._update = None
        self._busy = False
        self._again = False
        self._mandatory_sent = False
        self._live = None
        self._closed = False
        ctx.settingsChanged.connect(self._on_setting)

    # ---- state --------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.backend is not None

    @property
    def busy(self) -> bool:
        return self._busy

    def _read_ids(self) -> set[str]:
        v = self.ctx.json_setting(READ_KEY, [])
        return {str(x) for x in v} if isinstance(v, list) else set()

    def is_read(self, ann_id: str) -> bool:
        return str(ann_id) in self._read_ids()

    @property
    def unread_count(self) -> int:
        r = self._read_ids()
        return sum(1 for a in self.items if str(a["id"]) not in r)

    def when(self, a: dict) -> float | None:
        return a.get("starts_at") or self._seen_at.get(str(a["id"]))

    def mark_read(self, ann_id: str) -> None:
        r = self._read_ids()
        if str(ann_id) not in r:
            r.add(str(ann_id))
            self._save_read(r)

    def mark_all_read(self) -> None:
        r = self._read_ids() | {str(a["id"]) for a in self.items}
        self._save_read(r)

    def _save_read(self, r: set[str]) -> None:
        keep = [str(a["id"]) for a in self.items]      # forget ids of announcements that are gone
        self.ctx.set_json_setting(READ_KEY, sorted(r & set(keep)) if keep else [])
        self.changed.emit()

    def dismiss(self, ann_id: str) -> None:
        ann_id = str(ann_id)
        self._extra.pop(ann_id, None)
        self.items = [a for a in self.items if str(a["id"]) != ann_id]
        if self.backend is not None:
            try:
                self.backend.dismiss(ann_id)
            except Exception:  # noqa: BLE001 - a failed write must not break the UI
                pass
        self.changed.emit()

    # ---- update notice ---------------------------------------------------------------
    @property
    def update(self):
        return self._update

    def update_banner_info(self):
        """The update to advertise in the slim banner (newer, not yet blocked), else None. An optional update can be
        dismissed per version; a countdown toward a required update (`state == 'countdown'`) cannot be dismissed -
        it keeps showing until it either updates or the lockout takes over."""
        u = self._update
        if u is None or not u.is_update_available or u.is_mandatory:
            return None
        if getattr(u, "state", "available") != "countdown" \
                and (self.ctx.setting(UPDATE_DISMISSED_KEY, "") or "") == str(u.version):
            return None
        return u

    def dismiss_update(self) -> None:
        if self._update is not None and getattr(self._update, "state", "available") != "countdown":
            self.ctx.set_setting(UPDATE_DISMISSED_KEY, str(self._update.version))
            self.updateChanged.emit()

    # ---- loading (worker thread) -------------------------------------------------------
    def start(self) -> None:
        """App is up and licensed: show what is cached, then keep the live connection."""
        if self.backend is None:
            return
        self.reload_async()
        self.start_live()

    def reload_async(self) -> None:
        self._load(False)

    def refresh_async(self) -> None:
        """Bell opened / server said 'refresh': one online check (rate limited by the client)."""
        self._load(True)

    def _load(self, online: bool) -> None:
        if self.backend is None or self._closed:
            return
        if self._busy:
            self._again = self._again or online
            return
        self._set_busy(True)
        b = self.backend

        def work():
            items = b.refresh() if online else b.announcements()
            return list(items or []), b.update_info()

        self.ctx.run(work, on_result=self._loaded, on_error=lambda _m: self._loaded(None))

    def _set_busy(self, on: bool) -> None:
        if self._busy != on:
            self._busy = on
            self.loadingChanged.emit(on)

    def _loaded(self, res) -> None:
        self._set_busy(False)
        if res is not None:
            items, upd = res
            self._apply(items, upd)
        if self._again:
            again, self._again = self._again, False
            self._load(again)

    def _apply(self, items: list[dict], upd) -> None:
        now = time.time()
        ids = {str(a["id"]) for a in items}
        for a in items:
            self._seen_at.setdefault(str(a["id"]), now)
        extra = [a for i, a in self._extra.items() if i not in ids]
        order = {"critical": 0, "warning": 1, "info": 2}
        merged = sorted(items + extra, key=lambda a: (order.get(a.get("level"), 3), -(self.when(a) or 0)))
        self.items = merged
        self._update = upd
        self.changed.emit()
        self.updateChanged.emit()
        if upd is not None and upd.is_mandatory and not self._mandatory_sent:
            self._mandatory_sent = True
            self.mandatoryUpdate.emit(upd)

    # ---- live push ----------------------------------------------------------------------
    def live_wanted(self) -> bool:
        from ..services import live_announcements as la
        return la.is_enabled(self.ctx.repo)

    @property
    def live(self):
        return self._live

    def start_live(self) -> None:
        """Release channel only, and only while the setting is on. Safe to call repeatedly."""
        if self.backend is None or self._closed or self._live is not None or not self.live_wanted():
            return
        try:
            cfg = self.backend.live_config()
        except Exception:  # noqa: BLE001
            cfg = None
        if not cfg:
            return
        server_url, token_provider = cfg
        try:
            if self._live_factory is not None:
                live = self._live_factory(server_url, token_provider, self.live_wanted, self)
            else:
                from ..services.live_announcements import LiveAnnouncements
                live = LiveAnnouncements(server_url, token_provider, self.live_wanted, parent=self)
        except Exception:  # noqa: BLE001 - e.g. a non-https server URL: fall back to the periodic check
            return
        self._live = live
        live.announcementReceived.connect(self._on_live)
        live.refreshRequested.connect(self.refresh_async)
        live.start()

    def stop_live(self) -> None:
        live, self._live = self._live, None
        if live is not None:
            try:
                live.stop()
            finally:
                live.deleteLater()

    def _on_setting(self, key: str) -> None:
        from ..services import live_announcements as la
        if key != la.SETTING_KEY:
            return
        if la.is_enabled(self.ctx.repo):
            self.start_live()
        else:
            self.stop_live()

    def _on_live(self, a: dict) -> None:
        aid = str(a.get("id"))
        if not aid or any(str(x["id"]) == aid for x in self.items):
            return
        self._seen_at[aid] = time.time()
        self._extra[aid] = a
        order = {"critical": 0, "warning": 1, "info": 2}
        self.items = sorted(self.items + [a], key=lambda x: (order.get(x.get("level"), 3), -(self.when(x) or 0)))
        self.changed.emit()
        self.liveReceived.emit(a)
        level = a.get("level") if a.get("level") in LEVELS else "info"
        title, body = str(a.get("title") or ""), str(a.get("body") or "")
        msg = title if not body else f"{title}: {body}"
        if len(msg) > 140:
            msg = msg[:137] + "…"
        win = self.ctx.window
        action = ("View", win.open_notifications) if win is not None and hasattr(win, "open_notifications") else None
        self.ctx.toast(msg, {"info": "info", "warning": "warning", "critical": "danger"}[level], action=action,
                       timeout=12000 if level == "critical" else 6000)
        if level == "critical":
            self._notify_tray(title, body)

    def _notify_tray(self, title: str, body: str) -> None:
        try:
            if self._tray_notify is not None:
                self._tray_notify(title, body)
                return
            tray = getattr(self.ctx, "tray", None)
            if tray is not None:
                tray.notify(title, body)
        except Exception:  # noqa: BLE001
            pass

    # ---- lifecycle -------------------------------------------------------------------------
    def relock(self) -> None:
        """Licence lost (sign-out, deregister, revocation): drop the connection and everything cached on screen."""
        self.stop_live()
        self._extra.clear()
        self.items = []
        self._update = None
        self._mandatory_sent = False
        self.changed.emit()
        self.updateChanged.emit()

    def unlocked(self) -> None:
        self.start()

    def shutdown(self) -> None:
        self._closed = True
        self.stop_live()
