"""WhatsApp Web session + sender, embedded via QtWebEngine.

Threading design (Qt rule: QWebEngine objects may only be touched from the GUI thread)
-----------------------------------------------------------------------------------
* ``WhatsAppSession`` lives on the GUI thread and is fully asynchronous: status detection and the
  send flow are small state machines driven by QTimers + ``runJavaScript`` callbacks. Nothing in it
  blocks the event loop.
* ``WhatsAppSender`` is the bridge for ``OutreachRunner`` (which runs on a worker thread).
  Its ``send_fn(item, lead)`` is called on the worker thread; it emits a Qt signal whose connection to
  the session slot is queued (receiver lives on the GUI thread), then blocks *the worker* on a
  ``threading.Event`` until the session's ``sendFinished`` arrives (or a timeout). If ``send_fn`` is
  ever called on the GUI thread itself it uses a nested ``QEventLoop`` instead, so it can't deadlock.
* All DOM knowledge lives in ``SELECTORS`` / ``TEXTS`` below - update those when WhatsApp changes
  its markup. Both are injectable (tests point them at a local fake page).
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript

from .. import paths
from .outreach import ChannelUnavailable

log = logging.getLogger(__name__)

# =====================================================================================================
# DOM CONSTANTS - the only place that knows WhatsApp Web's markup. Verified against the live login
# page on 2026-09-24 (QR canvas aria-label + div[data-ref]); chat/compose/bubble selectors follow the
# long-standing WhatsApp Web structure and are UNVERIFIED against a logged-in session.
# Each entry is a CSS selector list: the first matching alternative wins.
# =====================================================================================================
SELECTORS: dict[str, str] = {
    # login screen: the QR <canvas> sits inside a div carrying the rotating QR token in data-ref
    "qr": 'div[data-ref] canvas, canvas[aria-label*="QR"], canvas[aria-label*="Scan this"], div[data-ref]',
    # logged-in main screen: the left chat list pane
    "chat_list": '#pane-side, div[aria-label="Chat list"], div[data-testid="chat-list"]',
    # message box of the open conversation (text from ?text= is pre-filled here)
    "compose": 'footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"], '
               'div[aria-label="Type a message"][contenteditable="true"]',
    # send button (the <span data-icon> is inside the clickable button)
    "send_button": 'button[aria-label="Send"], span[data-icon="send"], span[data-icon="wds-ic-send-filled"]',
    # outgoing message bubbles in the open conversation
    "outgoing": 'div.message-out',
    # delivery state icons inside a bubble: tick(s) = accepted by server, clock = still queued locally
    "tick": 'span[data-icon="msg-check"], span[data-icon="msg-dblcheck"], span[data-icon="msg-dblcheck-ack"], '
            'span[data-icon*="check"]',
    "clock": 'span[data-icon="msg-time"], span[data-icon="status-time"]',
    # modal popups (invalid number, "open in another window")
    "dialog": 'div[role="dialog"], div[data-animate-modal-popup="true"]',
    # containers whose text must NOT be used for text detection (chat previews / message history)
    "text_exclude": '#pane-side, #main',
    # startup / syncing indicators
    "progress": 'progress, div[role="progressbar"]',
}

# Case-insensitive substrings looked up in dialogs / page text (outside SELECTORS["text_exclude"]).
TEXTS: dict[str, list[str]] = {
    "invalid_number": ["phone number shared via url is invalid"],
    "use_here": ["use here", "open in another window"],
    "unsupported": ["whatsapp works with google chrome", "update google chrome", "browser is not supported",
                    "update your browser"],
    "qr_expired": ["click to reload qr code", "reload qr code"],
}

HOME_URL = "https://web.whatsapp.com/"
SEND_URL = "https://web.whatsapp.com/send?phone={phone}&text={text}"
MIN_CHROME_MAJOR = 120
FALLBACK_CHROME = "140.0.0.0"
STATUSES = ("starting", "qr", "connecting", "connected", "logged_out", "error")

# ----------------------------------------------------------------------------------------------------
# JavaScript (runs in the isolated ApplicationWorld: shares the DOM, not the page's JS globals)
# ----------------------------------------------------------------------------------------------------
_JS_LIB = r"""
var S = %(sel)s, T = %(txt)s;
function q(s) { try { return document.querySelector(s); } catch (e) { return null; } }
function qa(s) { try { return Array.prototype.slice.call(document.querySelectorAll(s)); } catch (e) { return []; } }
function lc(s) { return (s || '').toLowerCase(); }
function norm(s) { return lc(s).replace(/[^\p{L}\p{N}]+/gu, ''); }
function outsideText() {
  var body = lc(document.body ? document.body.innerText : '');
  qa(S.text_exclude).forEach(function (el) {
    var t = lc(el.innerText); if (t) { body = body.split(t).join(' '); }
  });
  return body;
}
function hasText(key) {
  var list = T[key] || [], dialogs = qa(S.dialog).map(function (d) { return lc(d.innerText); }).join(' \n ');
  var hay = dialogs + ' \n ' + outsideText();
  for (var i = 0; i < list.length; i++) { if (hay.indexOf(lc(list[i])) >= 0) return true; }
  return false;
}
function findButtonByText(key) {
  var list = T[key] || [], els = qa('button, div[role="button"], span[role="button"]');
  for (var i = 0; i < els.length; i++) {
    var t = lc(els[i].innerText).trim();
    for (var j = 0; j < list.length; j++) { if (t && t.indexOf(lc(list[j])) >= 0) return els[i]; }
  }
  return null;
}
"""

_JS_STATUS = r"""(function () {
%(lib)s
  var me = '';
  try { me = localStorage.getItem('last-wid-md') || localStorage.getItem('last-wid') || ''; } catch (e) {}
  return JSON.stringify({
    ready: document.readyState, url: location.href,
    qr: !!q(S.qr), chats: !!q(S.chat_list), compose: !!q(S.compose), progress: !!q(S.progress),
    invalid: hasText('invalid_number'), use_here: hasText('use_here'), unsupported: hasText('unsupported'),
    qr_expired: hasText('qr_expired'), me: me
  });
})()"""

_JS_JOB = r"""(function (text) {
%(lib)s
  var outs = qa(S.outgoing), last = outs.length ? outs[outs.length - 1] : null;
  var snip = norm(text).slice(0, 40), c = q(S.compose);
  return JSON.stringify({
    ready: document.readyState, qr: !!q(S.qr), chats: !!q(S.chat_list), compose: !!c,
    composeLen: c ? (c.innerText || '').trim().length : 0,
    invalid: hasText('invalid_number'), use_here: hasText('use_here'),
    outCount: outs.length,
    lastMatch: !!(last && snip && norm(last.innerText).indexOf(snip) >= 0),
    lastTick: !!(last && last.querySelector(S.tick)), lastClock: !!(last && last.querySelector(S.clock))
  });
})(%(text)s)"""

_JS_PREFILL = r"""(function (text) {
%(lib)s
  var c = q(S.compose); if (!c) return -1;
  c.focus();
  try { document.execCommand('selectAll', false, null); document.execCommand('insertText', false, text); } catch (e) {}
  return (c.innerText || '').trim().length;
})(%(text)s)"""

_JS_CLICK_SEND = r"""(function () {
%(lib)s
  var before = qa(S.outgoing).length;
  var b = q(S.send_button);
  if (b) {
    var btn = b.closest('button') || b.closest('[role="button"]') || b;
    btn.click();
    return JSON.stringify({how: 'click', before: before});
  }
  var c = q(S.compose);
  if (c) {
    c.focus();
    var o = {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true};
    c.dispatchEvent(new KeyboardEvent('keydown', o));
    c.dispatchEvent(new KeyboardEvent('keyup', o));
    return JSON.stringify({how: 'enter', before: before});
  }
  return JSON.stringify({how: 'none', before: before});
})()"""

_JS_CLICK_TEXT = r"""(function (key) {
%(lib)s
  var b = findButtonByText(key); if (b) { b.click(); return true; } return false;
})(%(key)s)"""

_JS_CLEAR_STORAGE = r"""(function () {
  try { localStorage.clear(); sessionStorage.clear(); } catch (e) {}
  try { if (indexedDB.databases) { indexedDB.databases().then(function (dbs) {
        dbs.forEach(function (d) { try { indexedDB.deleteDatabase(d.name); } catch (e) {} }); }); } } catch (e) {}
  try { caches.keys().then(function (ks) { ks.forEach(function (k) { caches.delete(k); }); }); } catch (e) {}
  try { navigator.serviceWorker.getRegistrations().then(function (rs) {
        rs.forEach(function (r) { r.unregister(); }); }); } catch (e) {}
  return true;
})()"""


def chrome_user_agent(engine_ua: str) -> str:
    """Turn QtWebEngine's UA into a plain desktop-Chrome UA (WhatsApp rejects unknown/old browsers).
    Keeps the real Chromium version when it is recent enough so advertised features match the engine."""
    ua = re.sub(r"\s*QtWebEngine/\S+", "", engine_ua or "").strip()
    m = re.search(r"Chrome/(\d+)", ua)
    if m and int(m.group(1)) >= MIN_CHROME_MAJOR and ua.startswith("Mozilla/5.0"):
        return ua
    return ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{FALLBACK_CHROME} Safari/537.36")


def digits_only(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")


def parse_me(raw: str) -> str:
    m = re.search(r"(\d{6,15})(?=[:@])", raw or "")
    return m.group(1) if m else ""


class _Job:
    def __init__(self, token: str, phone: str, text: str) -> None:
        self.token = token
        self.phone = phone
        self.text = text
        self.phase = "open"
        self.loaded = False
        self.started = time.monotonic()
        self.compose_seen_at: float | None = None
        self.prefill_tried = False
        self.before = 0
        self.confirm_deadline = 0.0
        self.saw_clock = False
        self.busy_js = False


class WhatsAppSession(QObject):
    """Owns the persistent WhatsApp Web profile + page. GUI thread only (see module docstring)."""

    statusChanged = Signal(str)
    qrChanged = Signal()                      # QR screen appeared/refreshed - show the view so the user can scan
    sendFinished = Signal(str, bool, str)     # token/item_id, ok, error ('' on success, or a note)
    detailChanged = Signal(str)               # human-readable detail for the current status

    def __init__(self, parent: QObject | None = None, profile_dir: str | Path | None = None,
                 home_url: str = HOME_URL, send_url: str = SEND_URL,
                 selectors: Mapping[str, str] | None = None, texts: Mapping[str, list[str]] | None = None,
                 status_poll_ms: int = 1500, job_poll_ms: int = 500, open_timeout_s: float = 60.0,
                 confirm_timeout_s: float = 25.0, human_pause_s: tuple[float, float] = (0.8, 2.2),
                 min_gap_s: float = 8.0, rng: random.Random | None = None,
                 storage_name: str = "leadgen-whatsapp") -> None:
        super().__init__(parent)
        self.home_url = home_url
        self.send_url = send_url
        self.selectors = {**SELECTORS, **(selectors or {})}
        self.texts = {**TEXTS, **(texts or {})}
        self.open_timeout_s = open_timeout_s
        self.confirm_timeout_s = confirm_timeout_s
        self.human_pause_s = human_pause_s
        self.min_gap_s = min_gap_s
        self.rng = rng or random.Random()
        self.status = "logged_out"
        self.detail = ""
        self.me = ""
        self._started = False
        self._job: _Job | None = None
        self._last_send_end = 0.0
        self._status_js_busy = False
        self._load_failed = False
        self._lib = _JS_LIB % {"sel": json.dumps(self.selectors), "txt": json.dumps(self.texts)}

        self.profile_dir = Path(profile_dir) if profile_dir else paths.wa_profile_dir()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.profile = QWebEngineProfile(storage_name, self)
        self.profile.setPersistentStoragePath(str(self.profile_dir))
        self.profile.setCachePath(str(self.profile_dir / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        self.user_agent = chrome_user_agent(self.profile.httpUserAgent())
        self.profile.setHttpUserAgent(self.user_agent)

        self.page = QWebEnginePage(self.profile, self)
        self.page.loadFinished.connect(self._on_load_finished)
        self.page.renderProcessTerminated.connect(self._on_render_terminated)
        try:  # Qt >= 6.8: deny notification/mic/etc. prompts silently
            self.page.permissionRequested.connect(lambda perm: perm.deny())
        except AttributeError:  # pragma: no cover
            pass

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(status_poll_ms)
        self._status_timer.timeout.connect(self._poll_status)
        self._job_timer = QTimer(self)
        self._job_timer.setInterval(job_poll_ms)
        self._job_timer.timeout.connect(self._poll_job)
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.setInterval(20000)
        self._retry_timer.timeout.connect(self.reload)

    # ------------------------------------------------------------------ lifecycle
    def has_saved_login(self) -> bool:
        """True if the profile folder holds browser storage from a previous session."""
        return any(p.name in ("IndexedDB", "Local Storage", "Service Worker") for p in self.profile_dir.iterdir())

    def start(self) -> None:
        if self._started:
            if self.status in ("error", "logged_out"):
                self.reload()
            return
        self._started = True
        self._set_status("starting", "Opening WhatsApp Web...")
        self.page.load(QUrl(self.home_url))
        self._status_timer.start()

    def reload(self) -> None:
        self._started = True
        self._set_status("starting", "Opening WhatsApp Web...")
        self.page.load(QUrl(self.home_url))
        if not self._status_timer.isActive():
            self._status_timer.start()

    def stop(self) -> None:
        self._status_timer.stop()
        self._job_timer.stop()
        self._retry_timer.stop()
        if self._job:
            self._finish_job(False, "stopped")
        self._started = False

    def shutdown(self) -> None:
        """Delete page before profile (QtWebEngine requirement) - call on app exit."""
        self.stop()
        if self.page is not None:
            self.page.deleteLater()
            self.page = None  # type: ignore[assignment]
        self.profile.deleteLater()

    def is_connected(self) -> bool:
        return self.status == "connected"

    def is_busy(self) -> bool:
        return self._job is not None

    def use_here(self) -> None:
        """Take over when WhatsApp says it's open in another window (explicit user action)."""
        self._js(_JS_CLICK_TEXT % {"lib": self._lib, "key": json.dumps("use_here")})

    def logout(self) -> None:
        """Forget this device's login: clear the WhatsApp origin storage + cookies + cache, then reload
        (shows a fresh QR). The phone may still list the device under 'Linked devices' - remove it there."""
        self.stop()
        self._started = True
        self._js(_JS_CLEAR_STORAGE)
        self.profile.cookieStore().deleteAllCookies()
        self.profile.clearHttpCache()
        self.me = ""
        self._set_status("logged_out", "Logged out. Also remove this device under Linked devices on your phone.")
        QTimer.singleShot(1500, self._after_logout)

    def _after_logout(self) -> None:
        if self.page is None:
            return
        self.page.load(QUrl(self.home_url))
        self._status_timer.start()

    # ------------------------------------------------------------------ status detection
    def _js(self, script: str, cb=None) -> None:
        if self.page is None:
            return
        if cb is None:
            self.page.runJavaScript(script, QWebEngineScript.ScriptWorldId.ApplicationWorld)
        else:
            self.page.runJavaScript(script, QWebEngineScript.ScriptWorldId.ApplicationWorld, cb)

    def _set_status(self, status: str, detail: str = "") -> None:
        if detail != self.detail:
            self.detail = detail
            self.detailChanged.emit(detail)
        if status != self.status:
            prev = self.status
            self.status = status
            log.info("whatsapp status %s -> %s %s", prev, status, detail)
            self.statusChanged.emit(status)
            if status == "qr":
                self.qrChanged.emit()

    def _poll_status(self) -> None:
        if self._job is not None or self._status_js_busy:
            return  # the send job probes on its own; don't flicker status during chat navigation
        self._status_js_busy = True
        self._js(_JS_STATUS % {"lib": self._lib}, self._on_status)

    def _on_status(self, raw: Any) -> None:
        self._status_js_busy = False
        if self._job is not None:
            return
        info = self._parse(raw)
        if info is None:
            return
        self._classify(info)

    @staticmethod
    def _parse(raw: Any) -> dict | None:
        if not raw or not isinstance(raw, str):
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def _classify(self, info: dict) -> None:
        if info.get("me"):
            self.me = parse_me(info["me"]) or self.me
        if info.get("unsupported") and not info.get("chats"):
            self._set_status("error", "WhatsApp Web says this browser is not supported.")
        elif info.get("use_here"):
            self._set_status("error", "WhatsApp is open in another window. Click 'Use here' to continue in LeadGen.")
        elif info.get("chats"):
            self._set_status("connected", f"Connected as +{self.me}" if self.me else "Connected")
        elif info.get("qr"):
            self._set_status("qr", "Scan the QR code with WhatsApp on your phone (Linked devices > Link a device).")
            if info.get("qr_expired"):
                self._js(_JS_CLICK_TEXT % {"lib": self._lib, "key": json.dumps("qr_expired")})
        elif self.status == "logged_out" and not self._started:
            return
        elif self._load_failed:
            return  # keep the load error visible (Chromium's error page is neither QR nor chats)
        else:
            self._set_status("connecting", "Loading your chats...")

    def _on_load_finished(self, ok: bool) -> None:
        if self._job is not None:
            self._job.loaded = True
            return
        self._load_failed = not ok
        if not ok and self._started:
            self._set_status("error", "Could not load WhatsApp Web - check the internet connection. Retrying...")
            self._retry_timer.start()
        elif ok:
            self._poll_status()

    def _on_render_terminated(self, *args: Any) -> None:
        log.warning("whatsapp render process terminated: %s", args)
        if self._job is not None:
            self._finish_job(False, "page_crashed")
        self._set_status("error", "The WhatsApp page crashed. Reloading...")
        self._retry_timer.start(3000)

    # ------------------------------------------------------------------ sending
    def build_send_url(self, phone: str, text: str) -> str:
        return self.send_url.format(phone=digits_only(phone), text=quote(text or "", safe=""))

    @Slot(str, str, str)
    def send_message(self, token: str, phone_norm: str, text: str) -> None:
        """Async: open the chat via deep link, click send, confirm the outgoing bubble.
        Result arrives via ``sendFinished(token, ok, error)``. Errors: not_connected, busy, invalid_number,
        empty_message, chat_open_timeout, send_button_missing, not_confirmed, page_crashed, timeout."""
        if self.page is None:
            self.sendFinished.emit(token, False, "not_connected")
            return
        if self._job is not None:
            self.sendFinished.emit(token, False, "busy")
            return
        if not self.is_connected():
            self.sendFinished.emit(token, False, "not_connected")
            return
        digits = digits_only(phone_norm)
        if not (7 <= len(digits) <= 15):
            self.sendFinished.emit(token, False, "invalid_number")
            return
        if not (text or "").strip():
            self.sendFinished.emit(token, False, "empty_message")
            return
        self._job = _Job(token, digits, text)
        gap = self._last_send_end + self.min_gap_s - time.monotonic()
        if gap > 0:  # hard floor even if a caller ignores the runner's limits
            QTimer.singleShot(int(gap * 1000), lambda t=token: self._open_chat(t))
        else:
            self._open_chat(token)

    @Slot(str)
    def cancel_send(self, token: str) -> None:
        if self._job is not None and self._job.token == token:
            self._finish_job(False, "timeout")

    def _open_chat(self, token: str) -> None:
        job = self._job
        if job is None or job.token != token or self.page is None:
            return
        job.started = time.monotonic()
        self.page.load(QUrl(self.build_send_url(job.phone, job.text)))
        self._job_timer.start()

    def _poll_job(self) -> None:
        job = self._job
        if job is None:
            self._job_timer.stop()
            return
        now = time.monotonic()
        if job.phase == "open" and now - job.started > self.open_timeout_s:
            self._finish_job(False, "chat_open_timeout")
            return
        if job.phase == "confirm" and now > job.confirm_deadline:
            if job.saw_clock:
                self._finish_job(True, "pending_delivery")
            else:
                self._finish_job(False, "not_confirmed")
            return
        if not job.loaded or job.busy_js or job.phase in ("clicking", "prefill"):
            return
        job.busy_js = True
        tok = job.token
        self._js(_JS_JOB % {"lib": self._lib, "text": json.dumps(job.text)}, lambda r, t=tok: self._on_job_probe(t, r))

    def _on_job_probe(self, token: str, raw: Any) -> None:
        job = self._job
        if job is None or job.token != token:
            return
        job.busy_js = False
        info = self._parse(raw)
        if info is None:
            return
        if info.get("invalid"):
            self._finish_job(False, "invalid_number")
            return
        if info.get("qr") and not info.get("chats"):
            self._finish_job(False, "not_connected")
            self._set_status("qr", "Scan the QR code with WhatsApp on your phone.")
            return
        if info.get("use_here"):
            self._finish_job(False, "not_connected")
            self._set_status("error", "WhatsApp is open in another window. Click 'Use here' to continue in LeadGen.")
            return
        if job.phase == "open":
            if not info.get("compose"):
                return
            if job.compose_seen_at is None:
                job.compose_seen_at = time.monotonic()
            if info.get("composeLen", 0) > 0:
                job.phase = "clicking"
                lo, hi = self.human_pause_s
                QTimer.singleShot(int(self.rng.uniform(lo, hi) * 1000), lambda t=token: self._click_send(t))
            elif not job.prefill_tried and time.monotonic() - job.compose_seen_at > 2.5:
                # ?text= prefill didn't land: type it in ourselves
                job.prefill_tried = True
                job.phase = "prefill"
                self._js(_JS_PREFILL % {"lib": self._lib, "text": json.dumps(job.text)},
                         lambda r, t=token: self._after_prefill(t, r))
            return
        if job.phase == "confirm":
            if info.get("outCount", 0) > job.before and info.get("lastMatch"):
                if info.get("lastTick"):
                    self._finish_job(True, "")
                else:  # our new bubble is there but not ticked yet (clock icon / unknown icon)
                    job.saw_clock = True

    def _after_prefill(self, token: str, raw: Any) -> None:
        job = self._job
        if job is None or job.token != token:
            return
        job.phase = "open"

    def _click_send(self, token: str) -> None:
        job = self._job
        if job is None or job.token != token:
            return
        self._js(_JS_CLICK_SEND % {"lib": self._lib}, lambda r, t=token: self._after_click(t, r))

    def _after_click(self, token: str, raw: Any) -> None:
        job = self._job
        if job is None or job.token != token:
            return
        info = self._parse(raw) or {}
        if info.get("how") in (None, "none"):
            self._finish_job(False, "send_button_missing")
            return
        job.before = int(info.get("before", 0))
        job.phase = "confirm"
        job.confirm_deadline = time.monotonic() + self.confirm_timeout_s

    def _finish_job(self, ok: bool, error: str) -> None:
        job = self._job
        if job is None:
            return
        self._job = None
        self._job_timer.stop()
        self._last_send_end = time.monotonic()
        log.info("whatsapp send %s -> ok=%s %s", job.token, ok, error)
        self.sendFinished.emit(job.token, ok, error)
        if self._started:
            self._poll_status()


class WhatsAppSender(QObject):
    """``send_fn`` adapter for OutreachRunner. Create it on the GUI thread; call ``send_fn`` from any thread."""

    _request = Signal(str, str, str)
    _cancel = Signal(str)

    def __init__(self, session: WhatsAppSession, timeout_s: float = 180.0, connect_grace_s: float = 45.0,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.timeout_s = timeout_s
        self.connect_grace_s = connect_grace_s
        self._lock = threading.Lock()
        self._waiting: dict[str, list] = {}   # token -> [Event, result]
        self._request.connect(session.send_message)
        self._cancel.connect(session.cancel_send)
        session.sendFinished.connect(self._on_finished, Qt.ConnectionType.DirectConnection)

    def _on_finished(self, token: str, ok: bool, error: str) -> None:
        with self._lock:
            slot = self._waiting.get(token)
            if slot is not None:
                slot[1] = (ok, error)
                slot[0].set()

    def __call__(self, item: Mapping[str, Any], lead: Mapping[str, Any]) -> tuple[bool, str | None]:
        return self.send_fn(item, lead)

    def send_fn(self, item: Mapping[str, Any], lead: Mapping[str, Any]) -> tuple[bool, str | None]:
        phone = str(lead.get("phone_norm") or "")
        text = str(item.get("body") or "")
        return self.send(phone, text, tag=str(item.get("id", "")))

    def send(self, phone_norm: str, text: str, tag: str = "") -> tuple[bool, str | None]:
        if not phone_norm:
            return False, "no_phone"
        on_gui = QThread.currentThread() == self.session.thread()
        if not on_gui:  # ride out a brief 'connecting' blip (page reload/resync) before giving up
            deadline = time.monotonic() + self.connect_grace_s
            while self.session.status in ("starting", "connecting") and time.monotonic() < deadline:
                time.sleep(0.25)
        if not self.session.is_connected():
            raise ChannelUnavailable("WhatsApp is not connected - open the WhatsApp panel and scan the QR code.")
        token = f"{tag or 'msg'}-{uuid.uuid4().hex[:10]}"
        ev = threading.Event()
        slot: list = [ev, (False, "timeout")]
        with self._lock:
            self._waiting[token] = slot
        try:
            if on_gui:
                # called on the GUI thread (e.g. a test button): spin a local loop instead of blocking it
                loop = QEventLoop()

                def done(t: str, *_: Any) -> None:
                    if t == token:
                        loop.quit()
                self.session.sendFinished.connect(done)
                QTimer.singleShot(int(self.timeout_s * 1000), loop.quit)
                try:
                    self.session.send_message(token, phone_norm, text)
                    if not ev.is_set():
                        loop.exec()
                finally:
                    self.session.sendFinished.disconnect(done)
            else:
                self._request.emit(token, phone_norm, text)   # queued to the GUI thread
                ev.wait(self.timeout_s)
            if not ev.is_set():
                self._cancel.emit(token)
                return False, "timeout"
            ok, err = slot[1]
        finally:
            with self._lock:
                self._waiting.pop(token, None)
        if not ok and err == "not_connected":
            raise ChannelUnavailable("WhatsApp got disconnected - reconnect in the WhatsApp panel, then resume.")
        return bool(ok), (err or None)
