"""WhatsApp for LeadGen: Qt facade over the Baileys engine (see wa_baileys.py and docs/WHATSAPP_ENGINE.md).

``WhatsAppSession`` keeps the public names the rest of the app already uses (statusChanged, sendFinished, start /
stop / logout / is_connected / send_message / shutdown ...) but is now backed by the sidecar engine and supports
several accounts. Nothing here blocks the GUI thread: engine calls run on a small worker pool and a poller thread
publishes status changes as Qt signals.

``WhatsAppSender.send_fn(item, lead)`` is the contract used by OutreachRunner (worker thread): it does the whole
flow (connected? on WhatsApp? typing delay, send, ack) and returns ``(ok, error)``. The runner stays authoritative
for daily caps, delays, quiet hours and warm-up.
"""
from __future__ import annotations

import json
import logging
import random
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QObject, Signal

from .. import paths
from . import wa_baileys as wb
from .outreach import ChannelUnavailable, SendError
from .wa_baileys import CHANNEL_DOWN, EngineError, EngineMissing, WaEngine, SendResult, human

log = logging.getLogger(__name__)

STATUSES = ("starting", "qr", "connecting", "connected", "logged_out", "error")
SEND_MODE_KEY = "wa.send_mode"        # 'active' (default) | 'rotate'
VERSION_FETCH_KEY = "wa.version_fetch"  # 'auto' (default) | 'off': when WhatsApp rejects the pinned version, look up the current one by itself
SENT_COUNTS_KEY = "wa.sent_counts"    # {"date": "YYYY-MM-DD", "counts": {"<account id>": n}} for per-account caps


def digits_only(phone: str) -> str:
    return "".join(c for c in (phone or "") if c.isdigit())


def _has_creds(auth_dir: Path) -> bool:
    return (auth_dir / "creds.json").is_file()


class WhatsAppSession(QObject):
    """Accounts + connection state + sending, on top of the engine. Create on the GUI thread."""

    statusChanged = Signal(str)            # aggregate status of the ACTIVE account (STATUSES)
    qrChanged = Signal()                   # a QR code appeared/refreshed on some account
    sendFinished = Signal(str, bool, str)  # token, ok, error machine code ('' on success)
    detailChanged = Signal(str)            # human text for the aggregate status
    accountsChanged = Signal()             # accounts added / removed / renamed / active changed / cap changed
    accountStatusChanged = Signal(int, str)  # account id, state (adds 'pairing')
    sendProgress = Signal(str, str)        # token, step: check | typing | sending | sent | delivered
    sendTimings = Signal(str, dict)        # token, {check_ms, typing_ms, send_ms, total_ms} (before sendFinished)
    pairCodeReady = Signal(int, str)       # account id, code
    actionFailed = Signal(str)             # plain-language error from a background action

    def __init__(self, parent: QObject | None = None, repo: Any = None, engine: WaEngine | None = None,
                 poll_s: float = 1.0, rng: random.Random | None = None, **_legacy: Any) -> None:
        super().__init__(parent)
        if repo is None:
            repo = getattr(parent, "repo", None)
        if repo is None:
            from ..db.repo import Repo
            repo = Repo()
            self._own_repo = True
        else:
            self._own_repo = False
        self.repo = repo
        self.engine = engine or WaEngine()
        self._own_engine = engine is None
        self.rng = rng or random.Random()
        self.poll_s = poll_s
        self.status = "logged_out"
        self.detail = ""
        self.me = ""
        self._started = False
        self._started_boot = False
        self._cache: dict[int, dict] = {}        # account id -> last engine status dict
        self._qr_seen: dict[int, str] = {}
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wa")
        self._stop = threading.Event()
        self._poller: threading.Thread | None = None
        self._engine_pid = 0
        self._cancels: dict[str, threading.Event] = {}
        self._busy = 0
        self._rr = 0
        self._counts_lock = threading.Lock()
        self._shut = False

    # ================================================================== accounts (registry, main-thread safe)
    def accounts(self) -> list[dict]:
        """Registry rows merged with live engine state: id, label, phone, state, qr, detail, daily_cap, active."""
        active = self.repo.get_active_wa_account_id()
        out = []
        for r in self.repo.list_wa_accounts():
            live = self._cache.get(int(r["id"]), {})
            state = live.get("state") or "logged_out"
            out.append({
                "id": int(r["id"]), "label": r["label"], "phone": live.get("phone") or r["phone"] or "",
                "name": live.get("name") or "", "state": state, "qr": live.get("qr"),
                "version_outdated": bool(live.get("versionOutdated")),
                "pair_code": live.get("pairCode"), "detail": live.get("detail") or "",
                "daily_cap": r["daily_cap"], "active": int(r["id"]) == active,
                "sent_today": self.queue_sent_today(int(r["id"])),
            })
        return out

    def account(self, account_id: int) -> dict | None:
        return next((a for a in self.accounts() if a["id"] == account_id), None)

    def active_account_id(self) -> int | None:
        return self.repo.get_active_wa_account_id()

    def add_account(self, label: str = "") -> int:
        """Create an account and start linking it (a QR code appears on it shortly)."""
        aid = self.repo.add_wa_account(label)
        if self.repo.get_active_wa_account_id() is None or len(self.repo.list_wa_accounts()) == 1:
            self.repo.set_active_wa_account(aid)
        paths.wa_account_dir(aid)
        self._ensure_polling()
        self.accountsChanged.emit()
        self.connect_account(aid)
        return aid

    def connect_account(self, account_id: int, fetch_version: bool = False) -> None:
        """(Re)connect an account. ``fetch_version=True`` is the user's explicit permission for ONE lookup of the
        current WhatsApp Web version number from WhatsApp's own site (only needed when WhatsApp rejects the built-in one)."""
        self._ensure_polling()
        self._cache[account_id] = {**self._cache.get(account_id, {}), "state": "starting", "qr": None,
                                   "detail": "Starting...", "versionOutdated": False}
        self._refresh_aggregate()
        self._submit(self._do_connect, account_id, fetch_version)

    def version_fetch_mode(self) -> str:
        return "off" if (self.repo.get_setting(VERSION_FETCH_KEY, "auto") == "off") else "auto"

    def set_version_fetch_mode(self, mode: str) -> None:
        self.repo.set_setting(VERSION_FETCH_KEY, "auto" if mode == "auto" else "off")

    def _do_connect(self, account_id: int, fetch_version: bool = False) -> None:
        d = paths.wa_account_dir(account_id)
        self.engine.ensure_running()
        self.engine.connect(account_id, d, fetch_version=fetch_version,
                            version_fallback=self.version_fetch_mode() == "auto")

    def disconnect_account(self, account_id: int) -> None:
        self._submit(lambda: self.engine.disconnect(account_id) if self.engine.is_running() else None)

    def rename_account(self, account_id: int, label: str) -> None:
        self.repo.rename_wa_account(account_id, label)
        self.accountsChanged.emit()

    def set_active(self, account_id: int) -> None:
        self.repo.set_active_wa_account(account_id)
        self.accountsChanged.emit()
        self._refresh_aggregate()

    def set_daily_cap(self, account_id: int, cap: int | None) -> None:
        self.repo.update_wa_account(account_id, daily_cap=cap)
        self.accountsChanged.emit()

    def logout_account(self, account_id: int, remove: bool = False) -> None:
        """Log the account out of WhatsApp and delete ONLY its auth folder; ``remove`` also drops the registry row."""
        self._submit(self._do_logout, account_id, remove)

    def remove_account(self, account_id: int) -> None:
        self.logout_account(account_id, remove=True)

    def _do_logout(self, account_id: int, remove: bool) -> None:
        d = paths.wa_accounts_dir() / str(int(account_id))
        try:
            if self.engine.is_running():
                self.engine.logout(account_id, d)
        except EngineError as e:
            log.warning("logout request failed (%s); deleting local login anyway", e.code)
        shutil.rmtree(d, ignore_errors=True)       # ONLY this account's folder
        self._cache.pop(account_id, None)
        self._qr_seen.pop(account_id, None)
        if remove:
            self.repo.remove_wa_account(account_id)
        else:
            self.repo.set_wa_status(account_id, "logged_out")
            self._cache[account_id] = {"state": "logged_out", "detail": "Logged out."}
        self.accountsChanged.emit()
        self.accountStatusChanged.emit(account_id, "logged_out")
        self._refresh_aggregate()

    def request_pair_code(self, account_id: int, phone: str) -> None:
        """Phone-number linking instead of a QR code. Emits pairCodeReady / actionFailed."""
        def job() -> None:
            self.engine.ensure_running()
            if (self._cache.get(account_id) or {}).get("state") in (None, "logged_out", "error"):
                self.engine.connect(account_id, paths.wa_account_dir(account_id),
                                    version_fallback=self.version_fetch_mode() == "auto")
                time.sleep(0.5)
            code = self.engine.pair_code(account_id, digits_only(phone))
            self.pairCodeReady.emit(account_id, code)
        self._ensure_polling()
        self._submit(job)

    # ================================================================== lifecycle (legacy names)
    def has_saved_login(self) -> bool:
        return any(_has_creds(paths.wa_accounts_dir() / str(r["id"])) for r in self.repo.list_wa_accounts())

    def start(self) -> None:
        """Start the engine and reconnect every account that has a saved login. Idempotent."""
        self._ensure_polling()
        if self._started_boot:
            return
        self._started_boot = True
        if self.status in ("logged_out", "error"):
            self._set_aggregate("starting", "Starting WhatsApp...")
        self._submit(self._boot)

    def _boot(self) -> None:
        self.engine.ensure_running()
        for r in self.repo.list_wa_accounts():
            aid = int(r["id"])
            d = paths.wa_accounts_dir() / str(aid)
            if _has_creds(d) and (self._cache.get(aid) or {}).get("state") in (None, "logged_out", "error"):
                self.engine.connect(aid, d, version_fallback=self.version_fetch_mode() == "auto")

    def reload(self) -> None:
        self._started_boot = False
        self.start()

    def stop(self) -> None:
        """Disconnect all sockets (logins stay saved) and stop the engine."""
        self._started_boot = False
        self._started = False
        self._stop_poller()
        try:
            self.engine.stop()
        except Exception:  # noqa: BLE001
            log.exception("engine stop failed")
        self._cache.clear()
        self._set_aggregate("logged_out", "")

    def shutdown(self) -> None:
        """App exit: stop threads and kill the sidecar process tree. Idempotent."""
        if self._shut:
            return
        self._shut = True
        for ev in list(self._cancels.values()):
            ev.set()
        self._stop_poller()
        self._pool.shutdown(wait=False, cancel_futures=True)
        if self._own_engine:
            try:
                self.engine.stop()
            except Exception:  # noqa: BLE001
                log.exception("engine stop failed")
        self._started = False

    def logout(self) -> None:
        """Legacy: log out the active account (keeps it in the list, ready for a new QR)."""
        aid = self.active_account_id()
        if aid is not None:
            self.logout_account(aid)

    def use_here(self) -> None:
        """Legacy 'take over' button: reconnect the active account."""
        aid = self.active_account_id()
        if aid is not None:
            self.connect_account(aid)

    def is_connected(self) -> bool:
        return self.status == "connected"

    def is_busy(self) -> bool:
        return self._busy > 0

    # ================================================================== polling
    def _ensure_polling(self) -> None:
        self._started = True
        if self._poller is None or not self._poller.is_alive():
            self._stop.clear()
            self._poller = threading.Thread(target=self._poll_loop, name="wa-poll", daemon=True)
            self._poller.start()

    def _stop_poller(self) -> None:
        self._stop.set()
        p = self._poller
        if p is not None and p is not threading.current_thread():
            p.join(2.0)
        self._poller = None

    def _poll_loop(self) -> None:
        backoff = 0.0
        while not self._stop.is_set():
            wait = self.poll_s
            try:
                if self.engine.is_running():
                    accs = self.engine.list_accounts()
                    if self.engine.pid and self.engine.pid != self._engine_pid:
                        self._engine_pid = self.engine.pid
                    self._apply(accs)
                    backoff = 0.0
                    if all(a.get("state") in ("connected", "logged_out") for a in accs):
                        wait = max(wait, 3.0)
                elif self._started_boot or self._cache:
                    self._recover()
            except EngineMissing as e:
                self._set_aggregate("error", str(e))
                wait = 30.0
            except EngineError as e:
                backoff = min(30.0, backoff * 2 or 2.0)
                self._set_aggregate("error", human("engine_error") if e.code != "engine_missing" else str(e))
                wait = backoff
            except Exception:  # noqa: BLE001
                log.exception("whatsapp poll failed")
                wait = 5.0
            self._stop.wait(wait)

    def _recover(self) -> None:
        """The sidecar died: restart it and reconnect the accounts that have a saved login."""
        log.warning("WhatsApp engine is not running - restarting")
        self.engine.ensure_running()
        for r in self.repo.list_wa_accounts():
            d = paths.wa_accounts_dir() / str(r["id"])
            if _has_creds(d):
                self.engine.connect(int(r["id"]), d, version_fallback=self.version_fetch_mode() == "auto")

    def _apply(self, accs: list[dict]) -> None:
        known = {int(r["id"]) for r in self.repo.list_wa_accounts()}
        seen = set()
        for a in accs:
            try:
                aid = int(a["id"])
            except (ValueError, TypeError, KeyError):
                continue
            if aid not in known:
                continue
            seen.add(aid)
            old = self._cache.get(aid, {})
            self._cache[aid] = a
            state = a.get("state") or "logged_out"
            if state != old.get("state"):
                jid = None
                self.repo.set_wa_status(aid, state, phone=a.get("phone") or None, jid=jid)
                self.accountStatusChanged.emit(aid, state)
                self.accountsChanged.emit()
            elif a.get("phone") and a.get("phone") != old.get("phone"):
                self.repo.update_wa_account(aid, phone=a["phone"])
                self.accountsChanged.emit()
            qr = a.get("qr") or ""
            if qr and qr != self._qr_seen.get(aid):
                self._qr_seen[aid] = qr
                self.qrChanged.emit()
            elif not qr:
                self._qr_seen.pop(aid, None)
            if a.get("pairCode") and a.get("pairCode") != old.get("pairCode"):
                self.pairCodeReady.emit(aid, a["pairCode"])
        self._refresh_aggregate()

    def _refresh_aggregate(self) -> None:
        aid = self.active_account_id()
        a = self._cache.get(aid) if aid is not None else None
        state = (a or {}).get("state") or "logged_out"
        if state == "pairing":
            state = "qr"
        if state == "connected" and a:
            self.me = a.get("phone") or self.me
        # rotate mode: any connected account keeps the channel usable
        if state != "connected" and self._mode() == "rotate" and any(
                c.get("state") == "connected" for c in self._cache.values()):
            state = "connected"
        self._set_aggregate(state, (a or {}).get("detail") or "")

    def _set_aggregate(self, status: str, detail: str = "") -> None:
        if detail != self.detail:
            self.detail = detail
            self.detailChanged.emit(detail)
        if status != self.status:
            self.status = status
            self.statusChanged.emit(status)

    # ================================================================== sending
    def _mode(self) -> str:
        return "rotate" if (self.repo.get_setting(SEND_MODE_KEY, "active") == "rotate") else "active"

    def set_send_mode(self, mode: str) -> None:
        self.repo.set_setting(SEND_MODE_KEY, "rotate" if mode == "rotate" else "active")
        self._refresh_aggregate()

    def send_mode(self) -> str:
        return self._mode()

    # ---- typing pause (wa.typing_mode: off | fast | natural)
    def typing_mode(self) -> str:
        return wb.normalize_typing_mode(self.repo.get_setting(wb.TYPING_MODE_KEY, wb.DEFAULT_TYPING_MODE))

    def set_typing_mode(self, mode: str) -> None:
        self.repo.set_setting(wb.TYPING_MODE_KEY, wb.normalize_typing_mode(mode))

    def queue_sent_today(self, account_id: int) -> int:
        """Messages sent today (local day) by this account through the outreach queue - what its cap is counted on."""
        from datetime import datetime, timedelta, timezone
        start = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        fmt = "%Y-%m-%d %H:%M:%S"
        try:
            return self.repo.count_sent_between(
                "whatsapp", start.astimezone(timezone.utc).strftime(fmt),
                (start + timedelta(days=1)).astimezone(timezone.utc).strftime(fmt), account_id=account_id)
        except Exception:  # noqa: BLE001
            return 0

    def sent_today(self, account_id: int) -> int:
        try:
            d = json.loads(self.repo.get_setting(SENT_COUNTS_KEY, "") or "{}")
        except ValueError:
            return 0
        if d.get("date") != date.today().isoformat():
            return 0
        return int((d.get("counts") or {}).get(str(account_id), 0))

    def _count_sent(self, account_id: int) -> None:
        with self._counts_lock:
            today = date.today().isoformat()
            try:
                d = json.loads(self.repo.get_setting(SENT_COUNTS_KEY, "") or "{}")
            except ValueError:
                d = {}
            if d.get("date") != today:
                d = {"date": today, "counts": {}}
            c = d.setdefault("counts", {})
            c[str(account_id)] = int(c.get(str(account_id), 0)) + 1
            self.repo.set_setting(SENT_COUNTS_KEY, json.dumps(d))

    def pick_account(self, account_id: int | None = None, enforce_cap: bool = True) -> tuple[int | None, str | None]:
        """Choose the account for a send. Returns (account id, None) or (None, error code).

        ``enforce_cap=False``: the caller (the outreach runner) already applies per-account caps from the queue."""
        rows = {int(r["id"]): r for r in self.repo.list_wa_accounts()}
        if not rows:
            return None, "no_account"

        def capped(i: int) -> bool:
            cap = rows[i]["daily_cap"]
            return cap is not None and self.sent_today(i) >= int(cap)

        if account_id is not None and account_id in rows:
            return (None, "account_cap") if enforce_cap and capped(account_id) else (account_id, None)
        live = lambda i: (self._cache.get(i) or {}).get("state")  # noqa: E731
        if self._mode() == "rotate":
            ids = sorted(i for i in rows if live(i) == "connected")
            ok = [i for i in ids if not capped(i)]
            if ok:
                self._rr = (self._rr + 1) % len(ok)
                return ok[self._rr], None
            if ids:
                return None, "account_cap"
        active = self.repo.get_active_wa_account_id()
        if active is not None:
            if capped(active) and live(active) == "connected":
                return None, "account_cap"
            return active, None
        return None, "no_account"

    def send_blocking(self, phone: str, text: str, account_id: int | None = None, tag: str = "",
                      connect_grace_s: float = 45.0, cancel: threading.Event | None = None,
                      on_step: Any = None, check_first: bool = True, typing_mode: str | None = None,
                      enforce_cap: bool = True, **flow_kw: Any) -> SendResult:
        """Whole send flow on the CALLING thread (never call on the GUI thread).

        ``typing_mode`` None = the campaign setting (``wa.typing_mode``, default natural)."""
        aid, err = self.pick_account(account_id, enforce_cap)
        if aid is None:
            return SendResult(False, err or "not_connected")
        self._busy += 1
        try:
            try:
                self.engine.ensure_running()
            except EngineMissing:
                return SendResult(False, "engine_missing")
            except EngineError:
                return SendResult(False, "engine_error")
            mode = wb.normalize_typing_mode(typing_mode) if typing_mode else self.typing_mode()
            res = wb.send_flow(self.engine, aid, phone, text, rng=self.rng, connect_grace_s=connect_grace_s,
                               cancel=cancel, on_step=on_step, check_first=check_first, typing_mode=mode, **flow_kw)
            res.account_id = aid
            if res.ok:
                self._count_sent(aid)
            return res
        finally:
            self._busy -= 1

    def send_message(self, token: str, phone_norm: str, text: str, account_id: int | None = None,
                     typing_mode: str = "off") -> None:
        """Async send for UI buttons (test messages: typing pause OFF by default so the test is fast).
        Emits sendProgress steps, sendTimings, then sendFinished(token, ok, error code)."""
        ev = threading.Event()
        self._cancels[token] = ev

        def job() -> None:
            try:
                res = self.send_blocking(phone_norm, text, account_id, tag=token, connect_grace_s=8.0, cancel=ev,
                                         on_step=lambda s: self.sendProgress.emit(token, s), send_timeout=30.0,
                                         typing_mode=typing_mode)
                if res.ok and res.message_id and not ev.is_set():
                    st = wb.wait_delivery(self.engine, res.account_id, res.message_id, timeout=8.0, cancel=ev)
                    if st in ("delivered", "read"):
                        self.sendProgress.emit(token, "delivered")
                self.sendTimings.emit(token, dict(res.timings))
                self.sendFinished.emit(token, res.ok, "" if res.ok else (res.error or "send_failed"))
            except Exception:  # noqa: BLE001
                log.exception("send failed")
                self.sendFinished.emit(token, False, "send_failed")
            finally:
                self._cancels.pop(token, None)

        self._submit(job)

    def cancel_send(self, token: str) -> None:
        ev = self._cancels.get(token)
        if ev is not None:
            ev.set()

    # ---- number verification (for the leads UI)
    def verify_numbers(self, phones: list[str], account_id: int | None = None,
                       progress: Any = None) -> dict[str, bool | None]:
        """Blocking (worker thread): which of ``phones`` are on WhatsApp? Uses the active/connected account."""
        aid, err = self.pick_account(account_id)
        if aid is None:
            raise EngineError(err or "not_connected")
        self.engine.ensure_running()
        return wb.verify_numbers(self.engine, aid, phones, progress=progress)

    # ---- misc
    def _submit(self, fn: Any, *args: Any) -> None:
        if self._shut:
            return

        def run() -> None:
            try:
                fn(*args)
            except EngineMissing as e:
                self._set_aggregate("error", str(e))
                self.actionFailed.emit(str(e))
            except EngineError as e:
                self.actionFailed.emit(str(e) if e.code not in wb.ERROR_TEXT else human(e.code))
            except Exception as e:  # noqa: BLE001
                log.exception("whatsapp action failed")
                self.actionFailed.emit(f"Something went wrong: {e}")

        try:
            self._pool.submit(run)
        except RuntimeError:
            pass


class WhatsAppSender(QObject):
    """``send_fn`` adapter for OutreachRunner. Call ``send_fn`` from the runner's worker thread."""

    def __init__(self, session: WhatsAppSession, timeout_s: float = 180.0, connect_grace_s: float = 45.0,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.timeout_s = timeout_s
        self.connect_grace_s = connect_grace_s

    def __call__(self, item: Mapping[str, Any], lead: Mapping[str, Any]) -> tuple[bool, str | None]:
        return self.send_fn(item, lead)

    def send_fn(self, item: Mapping[str, Any], lead: Mapping[str, Any]) -> tuple[bool, str | None]:
        phone = str(lead["phone_norm"] if "phone_norm" in lead.keys() else "" or "")
        text = str(item["body"] if "body" in item.keys() else "" or "")
        raw = item["account_id"] if "account_id" in item.keys() else ""
        aid = int(raw) if str(raw or "").isdigit() else None
        return self.send(phone, text, tag=str(item["id"] if "id" in item.keys() else ""), account_id=aid)

    def send(self, phone_norm: str, text: str, tag: str = "", account_id: int | None = None
             ) -> tuple[bool, str | None]:
        """One send. ``account_id`` = the account the runner chose (its cap is the runner's business, not ours)."""
        if not phone_norm:
            return False, SendError("no_phone", "no_phone")
        res = self.session.send_blocking(phone_norm, text, account_id=account_id, tag=tag,
                                         connect_grace_s=self.connect_grace_s, enforce_cap=account_id is None)
        if res.ok:
            return True, None
        code = res.error or "send_failed"
        if code in CHANNEL_DOWN or code == "account_cap":
            raise ChannelUnavailable(human(code), code)
        if code in ("not_on_whatsapp", "bad_number"):   # instant skip; keep the machine code so reports can group it
            c = "not_on_whatsapp" if code == "not_on_whatsapp" else "invalid_number"
            return False, SendError(c, c)
        if code in ("timeout", "rate_limited"):
            # a timeout means the server never confirmed: the message MAY have gone out -> needs_review
            return False, SendError(code, code, uncertain=code == "timeout")
        return False, SendError(human(code), code)
