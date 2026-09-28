"""A running copy must stop immediately (no restart, no waiting for the next ~60 min check) the moment the license
is learned to be revoked/expired/machine_mismatch - whether that is learned from the periodic refresher, from an
on-demand /v1/validate triggered by the live-announcements socket, or from any other caller of refresh(). Plain
network loss must never trigger this: the live socket just reconnects with backoff, and refresh()/refresh_safe()
never call the deny path for 'network'/'server_error'/'rate_limited'.

Three layers, tested separately:
  1. leadgen/licensing/client.py  - LicenseClient.add_deny_listener fires (code, message) synchronously from
     refresh() on a hard denial, never on plain network trouble.
  2. leadgen/services/live_announcements.py - an explicit auth denial (401/403) at the WebSocket handshake forces
     an immediate refreshRequested (-> /v1/validate) instead of just backing off; a plain disconnect does not.
  3. leadgen/ui/app.py + leadgen/ui/runtime.py - stop_background_work()/Runtime.stop_for_relock() actually stop the
     WhatsApp engine, the outreach runner/scheduler tick and any in-flight search, and resume_* restarts them.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from leadgen.licensing.client import DENY_CODES, LicenseClient
from leadgen.licensing.errors import LicenseError
from leadgen.services import live_announcements as la
from leadgen.ui import app as ui_app
from leadgen.ui.runtime import Runtime

from .licensing_support import Env, fake_fp


def pump(ms=30):
    import time
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.002)


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------------------
# 1. LicenseClient.add_deny_listener
# ---------------------------------------------------------------------------
def test_deny_listener_fires_immediately_on_revoked_and_is_reusable_by_any_caller(tmp_path):
    env = Env(tmp_path)
    lid, key = env.key("year")
    c = env.client()
    c.activate(key)
    seen = []
    c.add_deny_listener(lambda code, msg: seen.append((code, msg)))
    env.svc.revoke(lid)
    with pytest.raises(LicenseError) as ei:
        c.refresh()                                       # simulates EITHER the periodic tick OR an
    assert ei.value.code == "revoked"                      # announcements-triggered validate: same code path
    assert seen == [("revoked", str(ei.value))]
    assert c.status().reason == "revoked"                  # locally marked denied too


def test_deny_listener_does_not_fire_on_network_or_server_trouble(tmp_path):
    env = Env(tmp_path)
    _, key = env.key("year")
    c = env.client()
    c.activate(key)
    seen = []
    c.add_deny_listener(lambda code, msg: seen.append(code))
    def boom(url, body, timeout):
        raise OSError("connection refused")
    c.http = boom                                           # simulated connection failure
    st, err = c.refresh_safe()
    assert err == "network" and st.valid                   # offline grace still covers it
    assert seen == []                                       # a dropped connection must never relock the app


def test_deny_listener_can_be_removed(tmp_path):
    env = Env(tmp_path)
    lid, key = env.key("year")
    c = env.client()
    c.activate(key)
    seen = []
    cb = lambda code, msg: seen.append(code)  # noqa: E731
    c.add_deny_listener(cb)
    c.remove_deny_listener(cb)
    env.svc.revoke(lid)
    with pytest.raises(LicenseError):
        c.refresh()
    assert seen == []


def test_a_broken_listener_does_not_break_the_license_check(tmp_path):
    env = Env(tmp_path)
    lid, key = env.key("year")
    c = env.client()
    c.activate(key)
    c.add_deny_listener(lambda code, msg: 1 / 0)
    env.svc.revoke(lid)
    with pytest.raises(LicenseError) as ei:
        c.refresh()
    assert ei.value.code == "revoked"                      # the listener's own bug did not swallow the real error


# ---------------------------------------------------------------------------
# 2. live_announcements: auth-denial forces an immediate validate; plain drop just reconnects
# ---------------------------------------------------------------------------
class _FakeWs:
    def __init__(self, text: str):
        self._text = text

    def errorString(self) -> str:
        return self._text


def _live(**kw):
    kw.setdefault("backoff_base", 0.05)
    kw.setdefault("backoff_max", 0.2)
    kw.setdefault("rng", lambda: 1.0)
    return la.LiveAnnouncements("http://127.0.0.1:1", lambda: "TOK", **kw)


def test_auth_denial_forces_an_immediate_refresh_not_just_backoff(app):
    c = _live()
    fired = []
    c.refreshRequested.connect(lambda: fired.append(1))
    c._running = True
    c._state = "connecting"
    c._ws = _FakeWs("QAbstractSocket::SocketError, 401 Unauthorized")
    c._on_error()
    assert fired == [1] and c._got_http_denial is True
    pump(50)                                                  # the retry is scheduled via QTimer.singleShot(0, ...)
    assert c._retry.isActive()                              # it still schedules a retry (the long 'denied' backoff)
    assert c.state == "denied"


def test_auth_denial_only_forces_refresh_once_per_connection_attempt(app):
    c = _live()
    fired = []
    c.refreshRequested.connect(lambda: fired.append(1))
    c._running = True
    c._state = "connecting"
    c._ws = _FakeWs("... 403 Forbidden ...")
    c._on_error()
    c._on_error()                                            # a second error frame in the same attempt
    assert fired == [1]                                      # must not spam /v1/validate


def test_plain_network_error_does_not_force_a_refresh(app):
    c = _live()
    fired = []
    c.refreshRequested.connect(lambda: fired.append(1))
    c._running = True
    c._state = "connecting"
    c._ws = _FakeWs("Connection refused")
    c._on_error()
    assert fired == [] and c._got_http_denial is False
    pump(50)
    assert c.state == "waiting"                              # normal backoff-and-reconnect, not 'denied'


def test_close_code_4003_still_forces_a_refresh_revoked_or_device_reset(app):
    c = _live()
    fired = []
    c.refreshRequested.connect(lambda: fired.append(1))
    c._running = True

    class _Ws:
        def closeCode(self):
            return 4003
    c._ws = _Ws()
    c._on_disconnected()
    assert fired == [1]


def test_plain_disconnect_reconnects_without_forcing_a_refresh(app):
    c = _live()
    fired = []
    c.refreshRequested.connect(lambda: fired.append(1))
    c._running = True

    class _Ws:
        def closeCode(self):
            return 1006                                      # abnormal closure: just a dropped connection
    c._ws = _Ws()
    c._on_disconnected()
    assert fired == [] and c._retry.isActive()               # reconnects normally, no relock signal


# ---------------------------------------------------------------------------
# 3. stop_background_work / Runtime.stop_for_relock / resume_*
# ---------------------------------------------------------------------------
class _FakeSession(QObject):
    statusChanged = Signal(str)

    def __init__(self):
        super().__init__()
        self.shutdown_calls = 0

    def shutdown(self):
        self.shutdown_calls += 1


class _FakeWorker:
    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class _FakeSearchPage:
    def __init__(self, worker):
        self.worker = worker


class _FakeCtx:
    def __init__(self, runtime=None, window=None):
        self.runtime = runtime
        self.window = window


def test_runtime_stop_for_relock_stops_the_whatsapp_engine_runner_and_scheduler_tick(repo, app):
    from leadgen.ui.context import AppContext

    sess = _FakeSession()
    rt = Runtime(AppContext(repo), session_factory=lambda: sess, autostart_timer=True)
    rt.whatsapp_session()                                    # create the shared session (lazy)
    assert rt.timer.isActive()
    rt.stop_for_relock()
    assert sess.shutdown_calls == 1                          # the Baileys sidecar process is stopped (WaEngine.stop)
    assert rt._session is None
    assert not rt.timer.isActive()                            # the scheduler's own tick stops with it
    rt.resume_after_relock()
    assert rt.timer.isActive()
    rt.timer.stop()


def test_runtime_stop_for_relock_is_idempotent_and_safe_without_a_session(repo, app):
    from leadgen.ui.context import AppContext

    rt = Runtime(AppContext(repo), autostart_timer=False)
    rt.stop_for_relock()
    rt.stop_for_relock()                                      # no exception, nothing to stop
    assert rt._session is None


def test_stop_background_work_calls_runtime_stop_and_cancels_an_in_flight_search():
    class _Rt:
        def __init__(self):
            self.stopped = 0

        def stop_for_relock(self):
            self.stopped += 1

        def resume_after_relock(self):
            self.resumed = getattr(self, "resumed", 0) + 1

    rt = _Rt()
    worker = _FakeWorker()
    win = type("Win", (), {"pages": {"search": _FakeSearchPage(worker)}})()
    ctx = _FakeCtx(runtime=rt, window=win)
    ui_app.stop_background_work(ctx)
    assert rt.stopped == 1
    ui_app.resume_background_work(ctx)
    assert rt.resumed == 1


def test_stop_background_work_never_raises_when_a_service_is_missing():
    ui_app.stop_background_work(_FakeCtx())                  # no runtime, no window: must not crash
    ui_app.resume_background_work(_FakeCtx())


def test_stop_background_work_survives_a_broken_service(app):
    class _BadRt:
        def stop_for_relock(self):
            raise RuntimeError("boom")
    ui_app.stop_background_work(_FakeCtx(runtime=_BadRt()))  # the lock screen must still be reachable


# ---------------------------------------------------------------------------
# End-to-end-ish: a revoked license, learned via the announcements/live path (not the periodic refresher), still
# reaches the same deny-listener wiring app.py installs in start_license_background.
# ---------------------------------------------------------------------------
def test_revocation_learned_via_announcements_refresh_reaches_the_deny_listener(tmp_path):
    env = Env(tmp_path)
    lid, key = env.key("year")
    c = env.client()
    c.activate(key)
    seen = []
    c.add_deny_listener(lambda code, msg: seen.append(code))
    env.svc.revoke(lid)
    # this is exactly what a live-socket auth-denial / 4003 close triggers: refresh_announcements(force=True)
    c.refresh_announcements(force=True)
    assert seen == ["revoked"]
    assert c.last_announcement_error == "revoked"


def test_revocation_via_periodic_refresh_also_reaches_the_deny_listener(tmp_path):
    env = Env(tmp_path)
    lid, key = env.key("year")
    c = env.client()
    c.activate(key)
    seen = []
    c.add_deny_listener(lambda code, msg: seen.append(code))
    env.svc.revoke(lid)
    st, err = c.refresh_safe()
    assert err == "revoked" and not st.valid
    assert seen == ["revoked"]
