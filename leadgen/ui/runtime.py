"""Process-wide outreach runtime: ONE lazily-created WhatsApp session, the runner controller and the scheduler.

``attach(ctx)`` hangs a :class:`Runtime` on the app context as ``ctx.runtime`` (additive attribute; created on first
use so tests and the screenshot pipeline get it for free). Nothing here starts Chromium until the user opens the
WhatsApp settings, presses Reconnect, or starts a WhatsApp send.

Threading: the OutreachRunner runs on a QThread (``RunnerWorker``); all sender objects that touch QtWebEngine are
created on the GUI thread (``Runtime.send_fn``) and marshal the actual work to it (see services/whatsapp.py).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from .. import paths
from ..services import email_auth, outreach
from ..services.scheduler import Scheduler, saved_searches
from ..workers import Worker

log = logging.getLogger(__name__)

TICK_MS = 60_000
CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}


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


class OutreachController(QObject):
    """UI-facing facade over the runner threads (one per channel)."""
    stateChanged = Signal(str)                 # channel
    statusChanged = Signal(str)                # channel - status line / counters changed
    queueChanged = Signal()                    # something in the queue changed (sent/failed/skipped/...)
    runFinished = Signal(str, str, str)        # channel, reason, message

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

    # ---- counters / status line ----
    def limits(self, channel: str) -> outreach.Limits:
        return outreach.Limits.load(self.repo, channel).normalized()

    def counters(self, channel: str) -> dict[str, int]:
        """sent_today / cap / pending / failed for the header strip."""
        r = self.runners.get(channel)
        if r is None:
            kw = {k: v for k, v in self.runner_kwargs.items() if k in ("clock", "tz")}
            r = outreach.OutreachRunner(self.repo, channel, lambda *_: (False, "n/a"), **kw)
        counts = self.repo.queue_counts(channel)
        now = r.clock()
        return {"sent_today": r.sent_today(now), "cap": r.cap_today(now), "pending": counts.get("pending", 0),
                "failed": counts.get("failed", 0), "sent": counts.get("sent", 0)}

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
            return f"Sending to {st.current}…"
        return "Starting…"

    # ---- control ----
    def can_start(self, channel: str) -> tuple[bool, str]:
        if self.repo.queue_counts(channel).get("pending", 0) == 0:
            return False, "There is nothing to send: the queue has no pending messages."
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

    def start(self, channel: str) -> tuple[bool, str]:
        if self.is_active(channel):
            return False, "Already running."
        ok, msg = self.can_start(channel)
        if not ok:
            return False, msg
        send_fn = self.runtime.send_fn(channel)        # GUI thread: creates the sender / starts the session
        runner = outreach.OutreachRunner(self.repo, channel, send_fn, **self.runner_kwargs)
        w = RunnerWorker(runner)
        w.events.connect(lambda name, payload, ch=channel: self._on_event(ch, name, payload))
        w.error.connect(lambda msg, ch=channel: self._on_crash(ch, msg))
        w.finished.connect(lambda ch=channel, ww=w: self._thread_done(ch, ww))
        self.runners[channel] = runner
        self.workers[channel] = w
        self.states[channel] = ChannelState(state="running")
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
            if w.isRunning():
                w.cancel()
        for w in list(self.workers.values()):
            w.wait(wait_ms)

    # ---- events (GUI thread) ----
    def _on_event(self, channel: str, name: str, p: dict) -> None:
        st = self.states[channel]
        if name == "sending":
            st.current = p.get("name") or ""
            st.waiting_reason = ""
        elif name == "sent":
            st.sent += 1
            st.current = ""
            st.waiting_reason = ""
        elif name == "failed":
            st.failed += 1
            st.current = ""
            st.last_error = str(p.get("error") or "")
        elif name == "skipped":
            st.skipped += 1
        elif name == "waiting":
            st.waiting_reason = str(p.get("reason") or "")
            st.wait_until = time.monotonic() + float(p.get("seconds") or 0)
            st.current = ""
        elif name == "finished":
            st.reason = str(p.get("reason") or "")
            st.message = str(p.get("message") or "")
            st.waiting_reason = ""
        if name in ("sent", "failed", "skipped", "sending"):
            self.queueChanged.emit()
        self.statusChanged.emit(channel)

    def _on_crash(self, channel: str, msg: str) -> None:
        st = self.states[channel]
        st.reason, st.message = "error", f"Stopped because of an error: {msg}"
        self.ctx.toast(st.message, "danger")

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
        st.waiting_reason = ""
        st.current = ""
        self.runtime.scheduler.note_finished(channel, reason)
        if self.workers.get(channel) is w:
            self.workers.pop(channel, None)
        w.deleteLater()
        self.stateChanged.emit(channel)
        self.statusChanged.emit(channel)
        self.queueChanged.emit()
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
        self.controller = OutreachController(ctx, self, runner_kwargs, self)
        self.scheduler = Scheduler(self.repo, clock, tz, self._auto_resume, self.start_watch)
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        if autostart_timer:
            self.timer.start()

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
        return self._session

    def whatsapp_status(self) -> str:
        return self._session.status if self._session is not None else "logged_out"

    def wa_saved_login(self) -> bool:
        if self._session is not None:
            return self._session.has_saved_login()
        try:
            d = paths.wa_profile_dir()
            return d.exists() and any(p.name in ("IndexedDB", "Local Storage", "Service Worker")
                                      for p in d.iterdir())
        except OSError:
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

    # ---- scheduler ----
    def tick(self) -> dict[str, Any]:
        return self.scheduler.tick()

    def _auto_resume(self, channel: str) -> bool:
        if self.controller.is_active(channel):
            return False
        ok, _ = self.controller.start(channel)
        if ok:
            self.ctx.toast(f"{CHANNEL_NAME[channel]} sending resumed automatically", "info")
        return ok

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
    def shutdown(self) -> None:
        """Stop runner threads, then the WhatsApp session (page before profile). Idempotent."""
        self.timer.stop()
        self.controller.stop_all(5000)
        if self._watch_running():
            self._watch_worker.cancel()
            for sc in list(self._watch_scrapers):
                sc.cancel()
            self._watch_worker.wait(5000)
        for panel in list(self.panels):
            try:
                panel.shutdown()          # detach the web view from the page before the page is deleted
            except Exception:  # noqa: BLE001
                log.exception("WhatsApp panel shutdown failed")
        self.panels.clear()
        if self._session is not None:
            try:
                self._session.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("WhatsApp session shutdown failed")
            self._session = None
        self._wa_sender = None


def attach(ctx, **kwargs: Any) -> Runtime:
    """Return ctx.runtime, creating it on first use."""
    rt = getattr(ctx, "runtime", None)
    if rt is None:
        rt = Runtime(ctx, **kwargs)
        ctx.runtime = rt
    return rt


def of(ctx) -> Runtime:
    return attach(ctx)
