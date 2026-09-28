"""Real-time announcements: a WebSocket to the license server that pushes new announcements while the app is open.

Data flow (see docs/PRIVACY.md and docs/LICENSING.md): once the license is valid and the setting `live_announcements`
is on (default), the app opens ONE connection to `<license server>/v1/live`. The only thing it ever sends is the
signed license token in the `Authorization` header of the opening handshake (the same token /v1/validate takes) and a
bare keep-alive text "ping" every ~45 s. The server pushes small JSON messages:

    {"type": "hello"}                       connection accepted
    {"type": "announcement", "id", "level", "title", "body", "url"?, "min_version"?, "max_version"?, "plan"?}
    {"type": "refresh"}                     something changed: run client.refresh_announcements(force=True)

The server sees the IP address and that this license is online, nothing else. If the connection fails the app falls
back silently to the periodic check (the refresher): announcements are always also returned by /v1/validate, so a
missed push is recovered. This module deliberately does not import the licensing package; the caller passes plain
callables (token provider, enabled provider), so the licensing package keeps its single importer.
"""
from __future__ import annotations

import json
import random
from collections import OrderedDict
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtWebSockets import QWebSocket

SETTING_KEY = "live_announcements"
DEFAULT_ENABLED = True
PING_MS = 45_000
MAX_MESSAGE = 16 * 1024
BACKOFF_BASE = 2.0
BACKOFF_MAX = 300.0
DENIED_DELAY = 600.0            # after a 401/403 handshake refusal: wait long, the refresher will sort the license out
SEEN_LIMIT = 200
LEVELS = ("info", "warning", "critical")


def is_enabled(repo) -> bool:
    v = repo.get_setting(SETTING_KEY)
    return DEFAULT_ENABLED if v is None else str(v).strip().lower() in ("1", "true", "yes", "on")


def set_enabled(repo, on: bool) -> None:
    repo.set_setting(SETTING_KEY, "1" if on else "0")


def live_url(server_url: str) -> str:
    """An https server URL -> its wss live endpoint (plain ws only for a server on this computer). Raises ValueError otherwise."""
    p = urlsplit(server_url)
    host = (p.hostname or "").lower()
    if p.scheme == "https" and host:
        scheme = "wss"
    elif p.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        scheme = "ws"
    else:
        raise ValueError("live announcements need an https license server")
    netloc = p.netloc
    return f"{scheme}://{netloc}/v1/live"


def backoff_delay(attempt: int, rng=random.random, base: float = BACKOFF_BASE, cap: float = BACKOFF_MAX) -> float:
    """Exponential backoff with full-ish jitter: 0.5x..1.0x of min(cap, base * 2**attempt)."""
    return min(cap, base * (2 ** max(0, attempt))) * (0.5 + 0.5 * rng())


def _web_url(u) -> str | None:
    u = str(u or "").strip()
    return u if u[:8].lower() == "https://" or u[:7].lower() == "http://" else None


def sanitize(msg: dict) -> dict | None:
    """A pushed announcement -> the same shape license_meta stores, or None if it is malformed."""
    aid = msg.get("id")
    if not isinstance(aid, str) or not aid or len(aid) > 64 or not msg.get("title") or not msg.get("body"):
        return None
    level = msg.get("level") if msg.get("level") in LEVELS else "info"
    out = {"id": aid, "title": str(msg["title"])[:200], "body": str(msg["body"])[:4000], "level": level,
           "url": _web_url(msg.get("url")), "starts_at": None, "expires_at": None,
           "min_version": None, "max_version": None, "plan": None}
    for k in ("min_version", "max_version", "plan"):
        v = msg.get(k)
        out[k] = str(v)[:32] if isinstance(v, str) and v else None
    return out


class LiveAnnouncements(QObject):
    announcementReceived = Signal(dict)
    refreshRequested = Signal()          # the server says "something changed": call client.refresh_announcements(True)
    stateChanged = Signal(str)           # off | connecting | connected | waiting (backoff) | denied

    def __init__(self, server_url: str, token_provider, enabled_provider=lambda: True, parent=None, rng=random.random,
                 ping_ms: int = PING_MS, backoff_base: float = BACKOFF_BASE, backoff_max: float = BACKOFF_MAX,
                 denied_delay: float = DENIED_DELAY, connect_timeout: float = 20.0):
        super().__init__(parent)
        self._url = live_url(server_url)
        self._token, self._enabled = token_provider, enabled_provider
        self._rng, self._base, self._cap, self._denied_delay = rng, backoff_base, backoff_max, denied_delay
        self._attempt = 0
        self._running = False
        self._state = "off"
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._ws: QWebSocket | None = None
        self._got_http_denial = False
        self.last_delay: float | None = None
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.timeout.connect(self._connect)
        self._conn_timer = QTimer(self)      # a handshake that never completes counts as a failure
        self._conn_timer.setSingleShot(True)
        self._conn_timer.setInterval(int(connect_timeout * 1000))
        self._conn_timer.timeout.connect(self._on_connect_timeout)
        self._ping = QTimer(self)
        self._ping.setInterval(ping_ms)
        self._ping.timeout.connect(self._send_ping)

    # ---- public
    @property
    def state(self) -> str:
        return self._state

    def start(self) -> None:
        if self._running or not self._enabled():
            return
        self._running = True
        self._attempt = 0
        self._connect()

    def stop(self) -> None:
        """Sign-out, revocation, deregistration, setting turned off, app closing."""
        self._running = False
        self._retry.stop()
        self._ping.stop()
        self._conn_timer.stop()
        self._drop_socket()
        self._set_state("off")

    def forget_seen(self) -> None:
        self._seen.clear()

    # ---- internals
    def _set_state(self, s: str) -> None:
        if s != self._state:
            self._state = s
            self.stateChanged.emit(s)

    def _drop_socket(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            ws.blockSignals(True)           # a dropped socket must not fire its old handlers
            try:
                ws.abort()
            except RuntimeError:
                pass
            ws.deleteLater()

    def _connect(self) -> None:
        if not self._running:
            return
        if not self._enabled():
            self.stop()
            return
        token = self._token()
        if not token:                       # signed out / revoked / not licensed: nothing to connect with
            self.stop()
            return
        self._drop_socket()
        self._got_http_denial = False
        self._set_state("connecting")
        ws = QWebSocket()
        self._ws = ws
        ws.textMessageReceived.connect(self._on_text)
        ws.disconnected.connect(self._on_disconnected)
        ws.errorOccurred.connect(self._on_error)
        req = QNetworkRequest(QUrl(self._url))
        req.setRawHeader(b"Authorization", ("Bearer " + token).encode("ascii", "ignore"))
        ws.open(req)
        self._conn_timer.start()

    def _on_connect_timeout(self) -> None:
        if self._running and self._state == "connecting":
            self._drop_socket()
            self._schedule_retry()

    def _send_ping(self) -> None:
        if self._ws is not None and self._state == "connected":
            self._ws.sendTextMessage("ping")

    def _on_error(self, *_a) -> None:
        text = self._ws.errorString() if self._ws is not None else ""
        if ("401" in text or "403" in text) and not self._got_http_denial:
            self._got_http_denial = True
            # an explicit auth denial (the server refused the handshake): check the license NOW instead of just
            # backing off and waiting - a revoked/expired license must not wait for the long "denied" retry delay.
            self.refreshRequested.emit()
        if self._ws is not None and self._state == "connecting":   # never got connected: no 'disconnected' may follow
            QTimer.singleShot(0, self._schedule_retry)

    def _on_text(self, text: str) -> None:
        if len(text) > MAX_MESSAGE or text == "pong":
            return
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        kind = msg.get("type")
        if kind == "hello":
            self._conn_timer.stop()
            self._attempt = 0
            self._set_state("connected")
            self._ping.start()
        elif kind == "refresh":
            self.refreshRequested.emit()
        elif kind == "announcement":
            a = sanitize(msg)
            if a is None or a["id"] in self._seen:
                return
            self._seen[a["id"]] = None
            while len(self._seen) > SEEN_LIMIT:
                self._seen.popitem(last=False)
            self.announcementReceived.emit(a)

    def _on_disconnected(self) -> None:
        self._ping.stop()
        ws = self._ws
        raw = ws.closeCode() if ws is not None else 0
        code = int(getattr(raw, "value", raw))
        if not self._running:
            return
        if code == 4003:                    # revoked / device reset: have the license re-checked, then reconnect (or stop)
            self.refreshRequested.emit()
        self._schedule_retry()

    def _schedule_retry(self) -> None:
        if not self._running or self._retry.isActive():
            return
        if self._got_http_denial:
            delay = self._denied_delay * (0.5 + 0.5 * self._rng())
            self._set_state("denied")
        else:
            delay = backoff_delay(self._attempt, self._rng, self._base, self._cap)
            self._set_state("waiting")
        self._attempt += 1
        self.last_delay = delay
        self._retry.start(int(delay * 1000))
