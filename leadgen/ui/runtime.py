"""Process-wide outreach runtime: ONE lazily-created WhatsApp session, the runner controller and the scheduler.

``attach(ctx)`` hangs a :class:`Runtime` on the app context as ``ctx.runtime`` (additive attribute; created on first
use so tests and the screenshot pipeline get it for free). Nothing here starts the WhatsApp engine until the user opens
the WhatsApp settings, presses Reconnect, or starts a WhatsApp send.

Milestone O safety: on startup every message left in 'sending' by a crash becomes 'needs_review' (never retried);
runs are started with a per-account pool (caps, warm-up, rotation), can be limited to "send next N", persist their
state (a fault pause survives a restart and only the user - or a schedule the user created - starts the next run) and
loudly notify on auto-pause.

Threading: the OutreachRunner runs on a QThread (``RunnerWorker``); the WhatsApp sender talks to the Baileys engine over
local HTTP and is safe to call from that worker thread (see services/whatsapp.py).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from .. import paths
from ..services import accounts as acct_mod
from ..services import email_auth, outreach, schedule_exec
from ..services.scheduler import Scheduler, saved_searches
from ..workers import Worker

log = logging.getLogger(__name__)

TICK_MS = 60_000
CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}
EMAIL_ROTATE_KEY = "email.rotate"


def active_project(ctx) -> int | None:
    """Active project id (None = All projects) - works with or without F1's context additions."""
    try:
        pid = getattr(ctx, "active_project_id", None)
        if pid is not None or hasattr(type(ctx), "active_project_id"):
            return pid
        return ctx.repo.get_active_project_id()
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# runner thread
# ---------------------------------------------------------------------------
class RunnerWorker(Worker):
    """Runs one OutreachRunner. Events cross to the GUI thread through the ``events`` signal."""
    events = Signal(str, dict)

    def __init__(self, runner: outreach.OutreachRunner, parent=None) -> None:
        super().__init__(parent)
        self.runner = runner
        runner.on_event = lambda name, payload: self.events.emit(name, dict(payload))

    def cancel(self) -> None:
        super().cancel()
        self.runner.cancel()

    def pause(self) -> None:          # the runner has its own pause flag; Worker.checkpoint is unused
        self.runner.pause()

    def resume(self) -> None:
        self.runner.resume()

    def work(self) -> Any:
        return self.runner.run()


@dataclass
class ChannelState:
    state: str = "idle"                # idle | running | paused | finished
    reason: str = ""                   # runner finish reason
    message: str = ""
    waiting_reason: str = ""
    wait_until: float = 0.0            # time.monotonic() deadline of the current wait
    current: str = ""                  # lead being sent right now
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    last_error: str = ""
    needs_review: int = 0
    pause_code: str = ""               # machine code of the auto-pause (see outreach.PAUSE_INFO)
    max_messages: int | None = None    # "send next N" of this run
    source: str = "manual"             # manual | schedule
    schedule_run_id: int | None = None
    account: str = ""                  # label of the account sending right now
    run_params: dict = field(default_factory=dict)


class OutreachController(QObject):
    """UI-facing facade over the runner threads (one per channel)."""
    stateChanged = Signal(str)                 # channel
    statusChanged = Signal(str)                # channel - status line / counters changed
    queueChanged = Signal()                    # something in the queue changed (sent/failed/skipped/...)
    runFinished = Signal(str, str, str)        # channel, reason, message
    faultChanged = Signal(str)                 # channel - a fault pause was raised / cleared
    reviewChanged = Signal()                   # needs_review items appeared / were resolved

    def __init__(self, ctx, runtime: "Runtime", runner_kwargs: dict[str, Any] | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.repo = ctx.repo
        self.runtime = runtime
        self.runner_kwargs = dict(runner_kwargs or {})   # tests inject clock/sleep/rng/tz here
        self.states = {ch: ChannelState() for ch in outreach.CHANNELS}
        self.workers: dict[str, RunnerWorker] = {}
        self.runners: dict[str, outreach.OutreachRunner] = {}

    # ---- state ----
    def state(self, channel: str) -> str:
        return self.states[channel].state

    def is_active(self, channel: str) -> bool:
        return self.states[channel].state in ("running", "paused")

    def is_running(self, channel: str) -> bool:
        return self.states[channel].state == "running"

    def _set_state(self, channel: str, state: str) -> None:
        self.states[channel].state = state
        self.stateChanged.emit(channel)
        self.statusChanged.emit(channel)

    # ---- persisted fault / review state (survives a restart) ----
    def fault(self, channel: str) -> dict[str, Any] | None:
        """The persisted auto-pause of the last run ({'code', 'message', 'ts', 'params', ...}) or None."""
        st = outreach.load_run_state(self.repo, channel)
        return st if st.get("state") in ("fault", "interrupted") else None

    def dismiss_fault(self, channel: str) -> None:
        outreach.clear_run_state(self.repo, channel)
        self.faultChanged.emit(channel)

    def review_count(self, channel: str | None = None) -> int:
        return int(self.repo.queue_counts(channel).get("needs_review", 0))

    # ---- counters / status line ----
    def limits(self, channel: str) -> outreach.Limits:
        return outreach.Limits.load(self.repo, channel).normalized()

    def _time_kwargs(self) -> dict[str, Any]:
        return {k: v for k, v in self.runner_kwargs.items() if k in ("clock", "tz")}

    def counters(self, channel: str) -> dict[str, int]:
        """sent_today / cap / pending / failed for the header strip (per-account caps summed when accounts exist)."""
        r = self.runners.get(channel)
        counts = self.repo.queue_counts(channel)
        kw = self._time_kwargs()
        pool = r.pool if r is not None and r.pool is not None else None
        if pool is None and self.runtime.has_accounts(channel):
            pool = self.runtime.pool(channel)
        if pool is not None:
            now = kw.get("clock", time.time)()
            return {"sent_today": pool.total_sent(now), "cap": pool.total_cap(now),
                    "pending": counts.get("pending", 0), "failed": counts.get("failed", 0),
                    "sent": counts.get("sent", 0), "needs_review": counts.get("needs_review", 0)}
        if r is None:
            r = outreach.OutreachRunner(self.repo, channel, lambda *_: (False, "n/a"), **kw)
        now = r.clock()
        return {"sent_today": r.sent_today(now), "cap": r.cap_today(now), "pending": counts.get("pending", 0),
                "failed": counts.get("failed", 0), "sent": counts.get("sent", 0),
                "needs_review": counts.get("needs_review", 0)}

    def status_text(self, channel: str) -> str:
        st = self.states[channel]
        if st.state == "idle":
            n = self.repo.queue_counts(channel).get("pending", 0)
            return "Ready to send" if n else "Nothing in the queue"
        if st.state == "paused":
            return "Paused"
        if st.state == "finished":
            if st.reason == "daily_cap":
                c = self.counters(channel)
                return f"Daily cap reached ({c['sent_today']}/{c['cap']})"
            return st.message or "Stopped"
        c = self.counters(channel)
        why = st.waiting_reason
        if why == "delay":
            left = max(0, round(st.wait_until - time.monotonic()))
            return f"Waiting {left}s — next send"
        if why == "quiet_hours":
            lim = self.limits(channel)
            return f"Quiet hours — sending resumes at {lim.quiet_end:02d}:00"
        if why == "daily_cap":
            return f"Daily cap reached ({c['sent_today']}/{c['cap']})"
        if why == "scheduled":
            left = max(0, round(st.wait_until - time.monotonic()))
            return f"Waiting for a scheduled message ({_dur(left)})"
        if st.current:
            via = f" via {st.account}" if st.account else ""
            return f"Sending to {st.current}{via}…"
        return "Starting…"

    # ---- control ----
    def can_start(self, channel: str, pool: Any = None) -> tuple[bool, str]:
        if self.repo.queue_counts(channel).get("pending", 0) == 0:
            return False, "There is nothing to send: the queue has no pending messages."
        if pool is not None:
            if not pool.accounts:
                return False, f"Set up a {CHANNEL_NAME[channel]} account first."
            if not any(u["usable"] for u in pool.usage()):
                return False, f"No {CHANNEL_NAME[channel]} account can send right now ({pool.describe_unavailable()})."
            return True, ""
        if self.runtime.has_send_override(channel):      # tests / custom senders manage their own connection
            return True, ""
        if channel == "email" and not email_auth.list_accounts(self.repo):
            return False, "Connect an email account first (Settings > Email accounts)."
        if channel == "whatsapp":
            status = self.runtime.whatsapp_status()
            if status in ("qr", "error"):
                return False, "WhatsApp isn't connected. Open Settings > WhatsApp and scan the QR code."
            if status == "logged_out" and not self.runtime.wa_saved_login():
                return False, "WhatsApp isn't connected. Open Settings > WhatsApp and scan the QR code."
        return True, ""

    def start(self, channel: str, *, max_messages: int | None = None, accounts: list[str] | None = None,
              rotate: bool | None = None, campaign_id: int | None = None, limits: outreach.Limits | None = None,
              source: str = "manual", schedule_run_id: int | None = None) -> tuple[bool, str]:
        """Start a guarded run. ``max_messages`` = "send next N"; ``accounts`` = account ids to use (None = the
        active/default one, or all of them when rotation is on)."""
        if self.is_active(channel):
            return False, "Already running."
        kw = dict(self.runner_kwargs)
        pool = None
        if channel == "whatsapp" and not self.runtime.has_send_override(channel) and self.runtime.has_accounts(channel):
            self.runtime.whatsapp_session().start()      # saved logins reconnect now; the sender waits for them
        if self.runtime.has_accounts(channel):
            pool = self.runtime.pool(channel, accounts, rotate, limits)
        ok, msg = self.can_start(channel, pool)
        if not ok:
            return False, msg
        send_fn = self.runtime.send_fn(channel)        # GUI thread: creates the sender / starts the session
        params = {"max_messages": max_messages, "accounts": accounts, "rotate": bool(pool.rotate) if pool else False,
                  "campaign_id": campaign_id, "source": source}
        if limits is not None:
            kw["limits"] = limits
        runner = outreach.OutreachRunner(self.repo, channel, send_fn, pool=pool, max_messages=max_messages,
                                         campaign_id=campaign_id, run_params=params, **kw)
        w = RunnerWorker(runner)
        w.events.connect(lambda name, payload, ch=channel: self._on_event(ch, name, payload))
        w.error.connect(lambda msg, ch=channel: self._on_crash(ch, msg))
        w.finished.connect(lambda ch=channel, ww=w: self._thread_done(ch, ww))
        self.runners[channel] = runner
        self.workers[channel] = w
        self.states[channel] = ChannelState(state="running", max_messages=max_messages, source=source,
                                            schedule_run_id=schedule_run_id, run_params=params)
        # the user (or their schedule) explicitly starts a new run: the previous fault banner is done with
        outreach.clear_run_state(self.repo, channel)
        self.faultChanged.emit(channel)
        self.stateChanged.emit(channel)
        w.start()
        self.statusChanged.emit(channel)
        return True, ""

    def pause(self, channel: str) -> None:
        w = self.workers.get(channel)
        if w is not None and self.states[channel].state == "running":
            w.pause()
            self.states[channel].wait_until = 0
            self._set_state(channel, "paused")

    def resume(self, channel: str) -> None:
        w = self.workers.get(channel)
        if w is not None and self.states[channel].state == "paused":
            w.resume()
            self.states[channel].waiting_reason = ""
            self._set_state(channel, "running")

    def stop(self, channel: str) -> None:
        w = self.workers.get(channel)
        if w is not None and self.is_active(channel):
            self.states[channel].reason = "cancelled"
            w.cancel()

    def stop_all(self, wait_ms: int = 5000) -> None:
        for ch, w in list(self.workers.items()):
            if w is not None and w.isRunning():
                w.cancel()
        for w in list(self.workers.values()):
            if w is not None:
                w.wait(wait_ms)

    # ---- events (GUI thread) ----
    def _on_event(self, channel: str, name: str, p: dict) -> None:
        st = self.states[channel]
        if name == "sending":
            st.current = p.get("name") or ""
            st.account = p.get("account") or ""
            st.waiting_reason = ""
        elif name == "sent":
            st.sent += 1
            st.current = ""
            st.waiting_reason = ""
        elif name == "failed":
            st.failed += 1
            st.current = ""
            st.last_error = str(p.get("error") or "")
        elif name == "needs_review":
            st.needs_review += 1
            st.current = ""
            self.reviewChanged.emit()
        elif name == "needs_review_found":
            self.reviewChanged.emit()
        elif name == "skipped":
            st.skipped += 1
        elif name == "waiting":
            st.waiting_reason = str(p.get("reason") or "")
            st.wait_until = time.monotonic() + float(p.get("seconds") or 0)
            st.current = ""
        elif name == "auto_paused":
            st.pause_code = str(p.get("code") or "")
            st.message = str(p.get("message") or "")
            self.runtime.notify("Sending paused", st.message, "danger")
        elif name == "account_paused":
            self.runtime.notify("An account was paused", str(p.get("message") or p.get("code") or ""), "warning")
        elif name == "finished":
            st.reason = str(p.get("reason") or "")
            st.message = str(p.get("message") or "")
            st.pause_code = str(p.get("code") or st.pause_code or "")
            st.waiting_reason = ""
        if name in ("sent", "failed", "skipped", "sending", "needs_review"):
            self.queueChanged.emit()
        self.statusChanged.emit(channel)

    def _on_crash(self, channel: str, msg: str) -> None:
        st = self.states[channel]
        st.reason, st.message = "error", f"Stopped because of an error: {msg}"
        st.pause_code = "unexpected_error"
        try:   # anything left in 'sending' MAY have gone out: it is recovered as needs_review, never retried
            outreach.save_run_state(self.repo, channel, {
                "state": "fault", "code": "unexpected_error", "message": st.message,
                "ts": outreach.utc_str(time.time()), "params": st.run_params})
            self.faultChanged.emit(channel)
        except Exception:  # noqa: BLE001
            log.exception("could not persist the crash state")
        self.runtime.notify("Sending stopped", st.message, "danger")

    def _thread_done(self, channel: str, w: RunnerWorker) -> None:
        st = self.states[channel]
        r = self.runners.get(channel)
        if st.reason == "error":
            reason, msg = "error", st.message
        else:
            reason = (r.finish_reason if r and r.finish_reason else st.reason) or "cancelled"
            msg = (r.finish_message if r else "") or st.message
        if reason == "cancelled" and not msg:
            msg = "Stopped"
        st.reason, st.message, st.state = reason, msg, "finished"
        if r is not None and r.pause_code:
            st.pause_code = r.pause_code
        st.waiting_reason = ""
        st.current = ""
        self.runtime.scheduler.note_finished(channel, reason)
        if st.schedule_run_id is not None:
            status = ("paused" if reason in ("aborted", "channel_unavailable", "error") else
                      "cancelled" if reason == "cancelled" else "done")
            try:
                self.runtime.scheduler.finish_run(st.schedule_run_id, status, st.sent, st.failed, st.skipped,
                                                  msg if status != "done" or reason != "queue_empty" else "")
                self.runtime.schedulesChanged.emit()
            except Exception:  # noqa: BLE001
                log.exception("could not finish the schedule run")
        if self.workers.get(channel) is w:
            self.workers.pop(channel, None)
        w.deleteLater()
        self.stateChanged.emit(channel)
        self.statusChanged.emit(channel)
        self.queueChanged.emit()
        self.faultChanged.emit(channel)
        self.reviewChanged.emit()
        self.runFinished.emit(channel, reason, msg)


def _dur(s: int) -> str:
    if s >= 3600:
        return f"{s // 3600} h {s % 3600 // 60} min"
    if s >= 60:
        return f"{s // 60} min"
    return f"{s}s"


# ---------------------------------------------------------------------------
# runtime
# ---------------------------------------------------------------------------
class Runtime(QObject):
    """Owns the shared WhatsApp session, the controller and the scheduler for one AppContext."""
    whatsappStatusChanged = Signal(str)
    watchFinished = Signal(int)                # number of new leads found by a background-watch run
    schedulesChanged = Signal()                # a schedule was created / edited / ran / finished
    accountsChanged = Signal(str)              # channel - account list / status / rotation changed

    def __init__(self, ctx, session_factory: Callable[[], Any] | None = None,
                 sender_factory: Callable[[Any], Any] | None = None,
                 send_fns: dict[str, Callable[..., Any]] | None = None,
                 runner_kwargs: dict[str, Any] | None = None,
                 scraper_factory: Callable[..., Any] | None = None,
                 clock: Callable[[], float] = time.time, tz=None, autostart_timer: bool = True) -> None:
        super().__init__(ctx)
        self.ctx = ctx
        self.repo = ctx.repo
        self._session_factory = session_factory
        self._sender_factory = sender_factory
        self._send_fns = dict(send_fns or {})
        self._scraper_factory = scraper_factory
        self._session = None
        self._wa_sender = None
        self._watch_worker = None
        self._watch_scrapers: list[Any] = []
        self.panels: list[Any] = []            # WhatsApp panels holding a view on the shared page
        self.clock = clock
        self.tz = tz
        # crash recovery FIRST: anything left in 'sending' may have been delivered -> needs_review, never retried
        self.recovered: list[int] = []
        try:
            self.recovered = outreach.recover_interrupted(self.repo)
        except Exception:  # noqa: BLE001
            log.exception("startup recovery failed")
        self.controller = OutreachController(ctx, self, runner_kwargs, self)
        self.scheduler = Scheduler(self.repo, clock, tz, self._auto_resume, self.start_watch,
                                   schedule_fn=self._start_schedule)
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        if autostart_timer:
            self.timer.start()
            QTimer.singleShot(4000, self.tick)   # catch a schedule that came due while LeadGen was closed

    # ---- notifications (persistent banners are drawn by the Outreach page from the DB state) ----
    def notify(self, title: str, message: str, kind: str = "warning") -> None:
        try:
            self.ctx.toast(f"{title}: {message}", kind, timeout=12000)
            tray = getattr(self.ctx, "tray", None)
            if tray is not None:
                tray.notify(title, message)
            else:
                win = getattr(self.ctx, "window", None)
                if win is not None:
                    from PySide6.QtWidgets import QApplication
                    QApplication.alert(win, 0)
        except Exception:  # noqa: BLE001
            log.exception("notification failed")

    # ---- WhatsApp (lazy, ONE session per process) ----
    def has_session(self) -> bool:
        return self._session is not None

    def whatsapp_session(self):
        """Create the shared session on first use. GUI thread only."""
        if self._session is None:
            if self._session_factory is not None:
                self._session = self._session_factory()
            else:
                from ..services.whatsapp import WhatsAppSession
                self._session = WhatsAppSession(self)
            self._session.statusChanged.connect(self.whatsappStatusChanged)
            acc_sig = getattr(self._session, "accountsChanged", None)
            if acc_sig is not None:
                acc_sig.connect(lambda: self.accountsChanged.emit("whatsapp"))
        return self._session

    def whatsapp_status(self) -> str:
        return self._session.status if self._session is not None else "logged_out"

    def wa_saved_login(self) -> bool:
        if self._session is not None:
            return self._session.has_saved_login()
        try:
            return any((paths.wa_accounts_dir() / str(r["id"]) / "creds.json").is_file()
                       for r in self.repo.list_wa_accounts())
        except Exception:  # noqa: BLE001
            return False

    def whatsapp_connect(self) -> None:
        """Start (or restart) the shared session, e.g. from a 'Reconnect' button."""
        self.whatsapp_session().start()

    def wa_sender(self):
        if self._wa_sender is None:
            sess = self.whatsapp_session()
            if self._sender_factory is not None:
                self._wa_sender = self._sender_factory(sess)
            else:
                from ..services.whatsapp import WhatsAppSender
                self._wa_sender = WhatsAppSender(sess, parent=self)
        return self._wa_sender

    def has_send_override(self, channel: str) -> bool:
        return channel in self._send_fns

    def send_fn(self, channel: str) -> Callable[..., Any]:
        """The channel's send_fn(item, lead) for the runner. Call on the GUI thread."""
        if channel in self._send_fns:
            return self._send_fns[channel]
        if channel == "whatsapp":
            sess = self.whatsapp_session()
            if sess.status in ("logged_out",) or not getattr(sess, "_started", True):
                sess.start()              # saved login -> reconnects without the user opening Settings
            return self.wa_sender().send_fn
        from ..services.email_sender import EmailSender
        return EmailSender(repo=self.repo).send_fn

    def channel_status(self, channel: str) -> tuple[str, str]:
        """('connected'|'starting'|'disconnected'|'attention', human text) for callouts."""
        if channel == "whatsapp":
            s = self.whatsapp_status()
            if s == "connected":
                return "connected", getattr(self._session, "detail", "") or "WhatsApp is connected"
            if s in ("starting", "connecting"):
                return "starting", "Connecting to WhatsApp…"
            if s == "logged_out" and self.wa_saved_login() and self._session is None:
                return "disconnected", "WhatsApp is not started"
            return "disconnected", "WhatsApp is not connected"
        accs = email_auth.list_accounts(self.repo)
        if not accs:
            return "disconnected", "No email account connected"
        default = email_auth.get_default_account(self.repo) or accs[0]
        if default.needs_reauth:
            return "attention", f"{default.email} needs you to sign in again"
        return "connected", f"Sending as {default.email}"

    # ---- accounts (both channels) ----
    def account_status(self, channel: str, account_id: str) -> str | None:
        """Live state of one account ('connected', 'qr', 'logged_out', ...) or None to use the stored status."""
        if self.has_send_override(channel):
            return "connected"         # a custom sender (tests / embedding) manages its own connection
        if channel != "whatsapp":
            return None
        sess = self._session
        if sess is None:
            return "disconnected" if not self.has_send_override(channel) else None
        acc_fn = getattr(sess, "account", None)
        if acc_fn is None:
            return None
        try:
            a = acc_fn(int(account_id))
        except (TypeError, ValueError):
            return None
        state = (a or {}).get("state") or "logged_out"
        if state == "logged_out" and getattr(sess, "_started_boot", False) and                 (paths.wa_accounts_dir() / str(account_id) / "creds.json").is_file():
            return "starting"          # engine booting: the saved login is being reconnected right now
        return state

    def accounts(self, channel: str) -> list[acct_mod.AccountInfo]:
        return acct_mod.load_accounts(self.repo, channel, self.account_status)

    def has_accounts(self, channel: str) -> bool:
        try:
            return bool(self.accounts(channel))
        except Exception:  # noqa: BLE001
            return False

    def rotate_enabled(self, channel: str) -> bool:
        if channel == "whatsapp":
            return (self.repo.get_setting("wa.send_mode", "active") or "active") == "rotate"
        return (self.repo.get_setting(EMAIL_ROTATE_KEY, "0") or "0") == "1"

    def set_rotate(self, channel: str, on: bool) -> None:
        if channel == "whatsapp":
            sess = self._session
            if sess is not None and hasattr(sess, "set_send_mode"):
                sess.set_send_mode("rotate" if on else "active")
            else:
                self.repo.set_setting("wa.send_mode", "rotate" if on else "active")
        else:
            self.repo.set_setting(EMAIL_ROTATE_KEY, "1" if on else "0")
        self.accountsChanged.emit(channel)

    def switch_account(self, channel: str, account_id: str) -> None:
        """Make this the account used for single-account sends (WhatsApp: 'active', Email: 'default')."""
        if channel == "whatsapp":
            sess = self._session
            if sess is not None and hasattr(sess, "set_active"):
                sess.set_active(int(account_id))
            else:
                self.repo.set_active_wa_account(int(account_id))
        else:
            email_auth.set_default_account(account_id, self.repo)
            self.ctx.settingsChanged.emit("email_accounts")
        self.accountsChanged.emit(channel)

    def logout_account(self, channel: str, account_id: str) -> None:
        """WhatsApp: log out and delete ONLY that account's login folder. Email: forget the saved password/token
        (the account stays in the list and asks to sign in again)."""
        if channel == "whatsapp":
            self.whatsapp_session().logout_account(int(account_id))
        else:
            email_auth.delete_secret(account_id)
            email_auth.set_status(account_id, email_auth.STATUS_REAUTH, self.repo)
            self.ctx.settingsChanged.emit("email_accounts")
        self.accountsChanged.emit(channel)

    def remove_account(self, channel: str, account_id: str) -> None:
        if channel == "whatsapp":
            self.whatsapp_session().remove_account(int(account_id))
        else:
            email_auth.remove_account(account_id, self.repo)
            self.ctx.settingsChanged.emit("email_accounts")
        self.accountsChanged.emit(channel)

    def pool(self, channel: str, accounts: list[str] | None = None, rotate: bool | None = None,
             limits: outreach.Limits | None = None) -> acct_mod.AccountPool:
        kw = self.controller._time_kwargs() if hasattr(self, "controller") else {}
        rot = self.rotate_enabled(channel) if rotate is None else rotate
        return acct_mod.AccountPool.build(self.repo, channel, accounts, rot, self.account_status, limits,
                                          kw.get("clock", self.clock), kw.get("tz", self.tz))

    def preflight(self, channel: str, n: int = 0, accounts: list[str] | None = None, rotate: bool | None = None,
                  campaign_id: int | None = None, limits: outreach.Limits | None = None):
        from ..services.preflight import build_preflight
        kw = self.controller._time_kwargs()
        rot = self.rotate_enabled(channel) if rotate is None else rotate
        return build_preflight(self.repo, channel, n, accounts=accounts, rotate=rot, campaign_id=campaign_id,
                               limits=limits, status_fn=self.account_status, clock=kw.get("clock", self.clock),
                               tz=kw.get("tz", self.tz))

    # ---- scheduler ----
    def tick(self) -> dict[str, Any]:
        out = self.scheduler.tick()
        if out.get("schedules"):
            self.schedulesChanged.emit()
        return out

    def _auto_resume(self, channel: str) -> bool:
        if self.controller.is_active(channel):
            return False
        ok, _ = self.controller.start(channel)
        if ok:
            self.ctx.toast(f"{CHANNEL_NAME[channel]} sending resumed automatically", "info")
        return ok

    def _start_schedule(self, row: Any, run_id: int, late: bool) -> tuple[bool, str]:
        """Scheduler callback: same guarded path as a manual run (pre-flight, history window, caps, auto-pause)."""
        channel = row["channel"]
        name = row["name"]
        if self.controller.is_active(channel):
            reason = f"Another {CHANNEL_NAME[channel]} run is already active."
            self.notify(f"Schedule '{name}' did not run", reason, "warning")
            return False, reason
        if channel == "whatsapp" and not self.has_send_override(channel):
            try:
                self.whatsapp_session().start()          # make sure saved logins are connecting
            except Exception:  # noqa: BLE001
                log.exception("could not start the WhatsApp session for a schedule")
        kw = self.controller._time_kwargs()
        now = kw.get("clock", self.clock)()
        plan = schedule_exec.prepare_run(self.repo, row, now=now, tz=kw.get("tz", self.tz),
                                         status_fn=self.account_status)
        if not plan.ok:
            self.notify(f"Schedule '{name}' did not run", plan.reason, "warning")
            return False, plan.reason
        ok, msg = self.controller.start(channel, max_messages=plan.max_messages, accounts=plan.accounts,
                                        rotate=plan.rotate, campaign_id=plan.campaign_id, limits=plan.limits,
                                        source="schedule", schedule_run_id=run_id)
        if not ok:
            self.notify(f"Schedule '{name}' did not run", msg, "warning")
            return False, msg
        self.ctx.toast(f"Schedule '{name}' started: up to {plan.max_messages} {CHANNEL_NAME[channel]} messages",
                       "info", timeout=6000)
        return True, ""

    def run_schedule_now(self, schedule_id: int) -> tuple[bool, str]:
        ok, reason, _ = self.scheduler.run_now(schedule_id)
        self.schedulesChanged.emit()
        return ok, reason

    def start_watch(self) -> bool:
        """Re-run the saved searches of the active project on a worker. False if busy / nothing to run."""
        if self._watch_running():
            return False
        pid = active_project(self.ctx)
        pairs = saved_searches(self.repo, pid)
        if not pairs:
            return False
        cc = self.ctx.country_code
        factory = self._scraper_factory
        repo = self.repo

        def job(worker) -> int:
            cls = factory
            if cls is None:
                from ..services.scraper import MapsScraper as cls  # noqa: N813
            new = 0
            for niche, city in pairs:
                worker.checkpoint()
                sc = cls(repo, headless=True, default_cc=cc, project_id=pid)
                self._watch_scrapers[:] = [sc]
                stats = sc.run([niche], [city])
                new += int(stats.get("new", 0)) if isinstance(stats, dict) else 0
            return new

        def done(res: Any) -> None:
            n = res if isinstance(res, int) else 0
            if isinstance(res, dict) and res.get("cancelled"):
                return
            self.watchFinished.emit(n)
            if n:
                self.ctx.toast(f"{n} new lead{'s' if n != 1 else ''} found", "success",
                               action=("View", lambda: self.ctx.navigate("leads")))
                try:
                    self.ctx.leadsChanged.emit()
                except Exception:  # noqa: BLE001
                    pass

        self._watch_worker = self.ctx.run(job, pass_worker=True, on_result=done)
        return True

    def _watch_running(self) -> bool:
        try:
            return self._watch_worker is not None and self._watch_worker.isRunning()
        except RuntimeError:          # the QThread was deleted after finishing
            self._watch_worker = None
            return False

    # ---- teardown ----
    def _stop_engine(self) -> None:
        """Cancel every runner thread, the background watch and its scrapers, and the shared WhatsApp session (which
        kills the Baileys sidecar process, ``WaEngine.stop()``). Shared by ``shutdown()`` and ``stop_for_relock()``."""
        self.timer.stop()
        self.controller.stop_all(5000)
        if self._watch_running():
            self._watch_worker.cancel()
            for sc in list(self._watch_scrapers):
                sc.cancel()
            self._watch_worker.wait(5000)
        if self._session is not None:
            try:
                self._session.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("WhatsApp session shutdown failed")
            self._session = None
        self._wa_sender = None

    def shutdown(self) -> None:
        """App exit: stop runner threads, then the WhatsApp session (page before profile). Idempotent."""
        self._stop_engine()
        for panel in list(self.panels):
            try:
                panel.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("WhatsApp panel shutdown failed")
        self.panels.clear()

    def stop_for_relock(self) -> None:
        """License lost while the app is running (revoked / expired / machine_mismatch, learned immediately - not
        only at the next scheduled check): stop every background service AT ONCE, no restart required. Unlike
        ``shutdown()`` this does not tear down the WhatsApp settings panel (a harmless, already-hidden widget behind
        the lock screen); everything else recreates itself lazily once the app is licensed again."""
        self._stop_engine()

    def resume_after_relock(self) -> None:
        """Licensed again after ``stop_for_relock()``: restart the background tick. The WhatsApp session and any
        outreach runner are recreated lazily on next use."""
        if not self.timer.isActive():
            self.timer.start()


def attach(ctx, **kwargs: Any) -> Runtime:
    """Return ctx.runtime, creating it on first use."""
    rt = getattr(ctx, "runtime", None)
    if rt is None:
        rt = Runtime(ctx, **kwargs)
        ctx.runtime = rt
    return rt


def of(ctx) -> Runtime:
    return attach(ctx)
