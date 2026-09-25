"""Live announcements client (fake local websocket server) + check interval / on-demand refresh / LOUT keys."""
import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QHostAddress
from PySide6.QtWebSockets import QWebSocketProtocol, QWebSocketServer
from PySide6.QtWidgets import QApplication

from leadgen.licensing import keyformat
from leadgen.licensing.refresher import BackgroundRefresher
from leadgen.services import live_announcements as la
from licensing_reference import keys

from .licensing_support import Env


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def pump(cond, ms=4000):
    end = time.time() + ms / 1000
    while time.time() < end:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return cond()


class FakeServer:
    """Accepts sockets, records the Authorization header, lets a test push text / close with a code."""

    def __init__(self):
        self.srv = QWebSocketServer("fake", QWebSocketServer.SslMode.NonSecureMode)
        assert self.srv.listen(QHostAddress.SpecialAddress.LocalHost, 0)
        self.srv.newConnection.connect(self._new)
        self.socks, self.auth, self.received = [], [], []

    @property
    def url(self):
        return f"http://127.0.0.1:{self.srv.serverPort()}"

    def _new(self):
        s = self.srv.nextPendingConnection()
        self.socks.append(s)
        self.auth.append(bytes(s.request().rawHeader("Authorization")).decode())
        s.textMessageReceived.connect(lambda m: self.received.append(m))
        s.sendTextMessage(json.dumps({"type": "hello"}))

    def push(self, obj):
        for s in self.socks:
            s.sendTextMessage(obj if isinstance(obj, str) else json.dumps(obj))

    def close(self):
        self.srv.close()
        for s in self.socks:
            s.abort()


def mk(server, token="TOK", **kw):
    kw.setdefault("backoff_base", 0.05)
    kw.setdefault("backoff_max", 0.2)
    kw.setdefault("rng", lambda: 1.0)
    return la.LiveAnnouncements(server.url, lambda: token, **kw)


def ann(i="a_1", **kw):
    return {"type": "announcement", "id": i, "level": "warning", "title": "T", "body": "B", **kw}


def test_live_url_rules():
    assert la.live_url("https://x.example") == "wss://x.example/v1/live"
    assert la.live_url("http://127.0.0.1:8787") == "ws://127.0.0.1:8787/v1/live"
    for bad in ("http://evil.example", "ftp://x", "", "https://"):
        with pytest.raises(ValueError):
            la.live_url(bad)


def test_connect_auth_message_dedupe_and_only_token_sent(app):
    srv = FakeServer()
    c = mk(srv)
    got, states = [], []
    c.announcementReceived.connect(got.append)
    c.stateChanged.connect(states.append)
    c.start()
    assert pump(lambda: c.state == "connected")
    assert srv.auth == ["Bearer TOK"] and states[:2] == ["connecting", "connected"]
    srv.push(ann("a_1", url="javascript:alert(1)", plan="week"))
    srv.push(ann("a_1"))                                   # duplicate id: dropped
    srv.push(ann("a_2", level="bogus"))
    srv.push("not json")
    srv.push({"type": "announcement", "id": "", "title": "x", "body": "y"})   # malformed: dropped
    assert pump(lambda: len(got) == 2)
    pump(lambda: False, 150)
    assert [a["id"] for a in got] == ["a_1", "a_2"]
    assert got[0]["url"] is None and got[0]["plan"] == "week" and got[1]["level"] == "info"
    c._send_ping()
    assert pump(lambda: srv.received == ["ping"])          # the only client message is the bare keep-alive
    c.stop()
    srv.close()
    assert c.state == "off"


def test_refresh_message_emits_signal(app):
    srv = FakeServer()
    c = mk(srv)
    n = []
    c.refreshRequested.connect(lambda: n.append(1))
    c.start()
    assert pump(lambda: c.state == "connected")
    srv.push({"type": "refresh"})
    assert pump(lambda: n)
    c.stop()
    srv.close()


def test_reconnects_with_backoff_after_drop(app):
    srv = FakeServer()
    c = mk(srv)
    c.start()
    assert pump(lambda: c.state == "connected")
    srv.socks[0].close()
    assert pump(lambda: len(srv.socks) == 2 and c.state == "connected")
    assert len(srv.auth) == 2
    c.stop()
    srv.close()


def test_backoff_grows_and_is_capped_and_jittered():
    d = [la.backoff_delay(i, rng=lambda: 1.0, base=2, cap=300) for i in range(12)]
    assert d[:4] == [2, 4, 8, 16] and d[-1] == 300 and d == sorted(d)
    assert la.backoff_delay(3, rng=lambda: 0.0, base=2, cap=300) == 8.0        # jitter floor is half


def test_falls_back_silently_when_server_unreachable(app):
    srv = FakeServer()
    url = srv.url
    srv.close()
    c = la.LiveAnnouncements(url, lambda: "TOK", backoff_base=0.05, backoff_max=0.2, rng=lambda: 1.0, connect_timeout=1.0)
    got = []
    c.announcementReceived.connect(got.append)
    c.start()
    assert pump(lambda: c.state == "waiting", 8000)         # no exception, no announcement: polling carries on
    assert pump(lambda: c._attempt >= 3, 12000) and c.last_delay <= 0.2
    c.stop()
    assert got == [] and c.state == "off"


def test_stops_when_token_gone_or_disabled(app):
    srv = FakeServer()
    tok = {"v": "TOK"}
    c = la.LiveAnnouncements(srv.url, lambda: tok["v"], backoff_base=0.05, backoff_max=0.1, rng=lambda: 1.0)
    c.start()
    assert pump(lambda: c.state == "connected")
    tok["v"] = None                                        # signed out / revoked: the next reconnect finds no token
    srv.socks[0].close()
    assert pump(lambda: c.state == "off")
    n = len(srv.socks)
    pump(lambda: False, 300)
    assert len(srv.socks) == n
    off = la.LiveAnnouncements(srv.url, lambda: "TOK", enabled_provider=lambda: False)
    off.start()
    pump(lambda: False, 200)
    assert off.state == "off" and len(srv.socks) == n
    srv.close()


def test_close_code_4003_requests_a_refresh(app):
    srv = FakeServer()
    c = mk(srv)
    n = []
    c.refreshRequested.connect(lambda: n.append(1))
    c.start()
    assert pump(lambda: c.state == "connected")
    srv.socks[0].close(QWebSocketProtocol.CloseCode(4003), "revoked")
    assert pump(lambda: n)
    c.stop()
    srv.close()


def test_setting_helpers():
    class R:
        d = {}

        def get_setting(self, k):
            return self.d.get(k)

        def set_setting(self, k, v):
            self.d[k] = v
    r = R()
    assert la.is_enabled(r) is True
    la.set_enabled(r, False)
    assert la.is_enabled(r) is False


# ---------------------------------------------------------------- interval + on-demand refresh + keys
@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_interval_default_and_server_value_clamped(env):
    _, key = env.key()
    c = env.client()
    assert c.check_interval() == 3600                      # nothing known yet
    c.activate(key)
    assert c.check_interval() == 3600                      # the server default
    env.settings.check_interval_seconds = 10
    c.refresh()
    assert c.check_interval() == 300                       # clamped to the minimum
    env.settings.check_interval_seconds = 999999
    c.refresh()
    assert c.check_interval() == 86400
    env.settings.check_interval_seconds = 1800
    c.refresh()
    assert c.check_interval() == 1800


def test_refresher_uses_server_interval_with_jitter():
    waits = []

    class FakeClient:
        def refresh_safe(self):
            return object(), None

        def check_interval(self):
            return 1000

    r = BackgroundRefresher(FakeClient())
    r._stop.wait = lambda w: waits.append(w) or True
    r._run()
    assert 900 <= waits[0] <= 1100


def test_refresh_announcements_rate_limited_to_once_per_30s(env):
    _, key = env.key()
    now = {"t": 1000.0}
    c = env.client()
    c.monotonic = lambda: now["t"]
    c.activate(key)
    calls = []
    orig = c._post
    c._post = lambda path, body: calls.append(path) or orig(path, body)
    c.refresh_announcements(force=True)
    c.refresh_announcements(force=True)                    # inside 30 s: served from cache, no request
    assert calls == ["/v1/validate"]
    now["t"] += 31
    c.refresh_announcements(force=True)
    assert len(calls) == 2
    now["t"] += 31
    c.refresh_announcements()                              # not forced: younger than the 1 h interval -> skipped
    assert len(calls) == 2
    assert c.last_announcement_error is None


def test_refresh_announcements_never_raises_offline(env):
    _, key = env.key()
    c = env.client()
    c.activate(key)

    def down(*a):
        raise OSError("down")
    c.http = down
    assert isinstance(c.refresh_announcements(force=True), list)
    assert c.last_announcement_error == "network"


def test_new_keys_use_lout_and_lgen_still_accepted():
    k = keys.generate_key()
    assert k.startswith("LOUT-") and len(k) == 29
    assert keyformat.normalize_key(k.lower().replace("-", " ")) == k
    body = k.replace("-", "")[4:]
    legacy = "-".join(["LGEN", body[0:4], body[4:8], body[8:12], body[12:16], body[16:20]])
    assert keyformat.normalize_key(legacy) == legacy and keys.normalize_key(legacy) == legacy
    assert keyformat.normalize_key("LOUT-AAAA-AAAA-AAAA-AAAA-AAAA") is None


def test_transfers_remaining_in_activate_and_validate(env):
    _, key = env.key(transfers=2)
    c = env.client()
    c.activate(key)
    assert c.details()["transfers_remaining"] == 2
    r = env.post("/v1/validate", {"token": c.store.load().token, "machine": c.fp.as_machine(), "app_version": "1.0.0"})
    assert r.json()["license"]["transfers_remaining"] == 2 and r.json()["check_interval_seconds"] == 3600
