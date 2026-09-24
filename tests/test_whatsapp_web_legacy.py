"""Offscreen tests for WhatsAppSession / WhatsAppSender against a LOCAL fake WhatsApp page
(tests/fixtures/fake_whatsapp.html). No network, no real WhatsApp."""
import os
import random
import threading
import time
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QUrl  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402,F401  (must be imported before QApplication)
from PySide6.QtWidgets import QApplication  # noqa: E402

from leadgen.services import whatsapp as wa  # noqa: E402
from leadgen.services.outreach import ChannelUnavailable, Limits, OutreachRunner, enqueue  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "fake_whatsapp.html"
BASE = QUrl.fromLocalFile(str(FIXTURE)).toString()


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def wait_for(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        QTest.qWait(25)
    return pred()


@pytest.fixture
def make_session(qapp, tmp_path):
    made = []

    def factory(home="stage=chats", send_extra="", **kw):
        opts = dict(profile_dir=tmp_path / f"wa_{len(made)}", home_url=f"{BASE}?{home}",
                    send_url=f"{BASE}?phone={{phone}}&text={{text}}{send_extra}",
                    status_poll_ms=80, job_poll_ms=60, open_timeout_s=8, confirm_timeout_s=3,
                    human_pause_s=(0.02, 0.05), min_gap_s=0, rng=random.Random(3),
                    storage_name=f"t-{uuid.uuid4().hex[:8]}")
        opts.update(kw)
        s = wa.WhatsAppSession(**opts)
        s.statuses = []
        s.statusChanged.connect(s.statuses.append)
        made.append(s)
        return s

    yield factory
    for s in made:
        s.shutdown()
    QTest.qWait(50)


def connected(s):
    s.start()
    assert wait_for(s.is_connected), (s.status, s.detail)
    return s


def send(s, phone, text, timeout=15):
    out = []
    s.sendFinished.connect(lambda t, ok, err: out.append((t, ok, err)))
    s.send_message("tok", phone, text)
    assert wait_for(lambda: out, timeout), "no sendFinished"
    return out[0]


def page_eval(s, js, timeout=5):
    box = []
    s.page.runJavaScript(js, 0, box.append)
    assert wait_for(lambda: box, timeout)
    return box[0]


# ---------------------------------------------------------------- pure helpers
def test_chrome_user_agent():
    qt = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
          "QtWebEngine/6.11.2 Chrome/140.0.0.0 Safari/537.36")
    ua = wa.chrome_user_agent(qt)
    assert "QtWebEngine" not in ua and "Chrome/140.0.0.0" in ua and ua.startswith("Mozilla/5.0")
    old = wa.chrome_user_agent("Mozilla/5.0 (X11) QtWebEngine/5.15 Chrome/87.0.4280.144 Safari/537.36")
    assert f"Chrome/{wa.FALLBACK_CHROME}" in old and "Windows NT 10.0" in old
    assert f"Chrome/{wa.FALLBACK_CHROME}" in wa.chrome_user_agent("")


def test_helpers():
    assert wa.digits_only("+91 98123-45678") == "919812345678"
    assert wa.parse_me('"919812345678:12@c.us"') == "919812345678"
    assert wa.parse_me("919812345678@c.us") == "919812345678"
    assert wa.parse_me("") == ""


def test_profile_is_persistent_in_given_dir(make_session, tmp_path):
    s = make_session()
    assert Path(s.profile.persistentStoragePath()) == tmp_path / "wa_0"
    assert not s.profile.isOffTheRecord()
    assert "QtWebEngine" not in s.profile.httpUserAgent() and "Chrome/" in s.profile.httpUserAgent()


def test_default_profile_dir_is_portable_data_dir(qapp, data_dir):
    s = wa.WhatsAppSession(storage_name=f"t-{uuid.uuid4().hex[:8]}")
    try:
        assert Path(s.profile.persistentStoragePath()) == data_dir / "wa_profile"
    finally:
        s.shutdown()


def test_build_send_url_encodes_text(make_session):
    s = make_session(send_url="https://web.whatsapp.com/send?phone={phone}&text={text}")
    url = s.build_send_url("+91 98123 45678", "Hi there & welcome?\nLine 2")
    assert url == ("https://web.whatsapp.com/send?phone=919812345678"
                   "&text=Hi%20there%20%26%20welcome%3F%0ALine%202")


# ---------------------------------------------------------------- status detection
def test_qr_then_login_transitions(make_session):
    s = make_session(home="stage=qr&login_after=700")
    qr_signals = []
    s.qrChanged.connect(lambda: qr_signals.append(1))
    assert s.status == "logged_out"
    s.start()
    assert wait_for(lambda: s.status == "qr")
    assert qr_signals
    assert wait_for(s.is_connected)
    assert s.statuses[0] == "starting"
    assert s.statuses.index("qr") < s.statuses.index("connected")
    assert set(s.statuses) <= {"starting", "connecting", "qr", "connected"}
    assert s.me == "919999912345"
    assert "+919999912345" in s.detail


def test_loading_is_connecting(make_session):
    s = make_session(home="stage=loading")
    s.start()
    assert wait_for(lambda: s.status == "connecting")


def test_loading_then_qr(make_session):
    s = make_session(home="stage=qr&loading_ms=400")
    s.start()
    assert wait_for(lambda: s.status == "qr")
    assert "connecting" in s.statuses


def test_use_here_screen(make_session):
    s = make_session(home="stage=use_here")
    s.start()
    assert wait_for(lambda: s.status == "error")
    assert "another window" in s.detail
    s.use_here()
    assert wait_for(lambda: s.page.title() == "use-here-clicked")


def test_unsupported_browser_screen(make_session):
    s = make_session(home="stage=unsupported")
    s.start()
    assert wait_for(lambda: s.status == "error")
    assert "not supported" in s.detail


def test_chat_text_does_not_trigger_dialog_detection(make_session):
    # the fake chat list contains the words "use here stop" - must not be read as the use-here dialog
    s = connected(make_session(home="stage=chats"))
    QTest.qWait(300)
    assert s.status == "connected"


def test_selectors_are_injectable(make_session):
    s = make_session(home="stage=chats&listid=my-list")
    s.start()
    assert wait_for(lambda: s.status not in ("starting", "logged_out"))
    QTest.qWait(400)
    assert s.status != "connected"  # default selectors don't know #my-list
    s2 = make_session(home="stage=chats&listid=my-list",
                      selectors={"chat_list": "#my-list", "text_exclude": "#my-list, #main"})
    connected(s2)


def test_load_failure_is_error(make_session):
    s = make_session(home="stage=qr")
    s.home_url = "http://127.0.0.1:9/nothing-here"
    s.start()
    assert wait_for(lambda: s.status == "error", 15)
    assert "internet" in s.detail


def test_logout_clears_and_returns_to_qr(make_session):
    s = connected(make_session(home="stage=chats"))
    assert page_eval(s, "localStorage.getItem('last-wid-md')")
    s.home_url = f"{BASE}?stage=qr"
    s.logout()
    assert s.status == "logged_out" and s.me == ""
    assert wait_for(lambda: s.status == "qr", 10)
    assert not page_eval(s, "localStorage.getItem('last-wid-md')")  # JS null arrives as ''/None


# ---------------------------------------------------------------- send flow
def test_send_success_click(make_session):
    s = connected(make_session())
    tok, ok, err = send(s, "919812345678", "Hi Glow Salon! 😀 Quick question about your website?")
    assert (tok, ok, err) == ("tok", True, "")
    assert page_eval(s, "document.querySelectorAll('div.message-out').length") == 1
    assert page_eval(s, "document.title") == "attempts:1"
    assert wait_for(s.is_connected)


def test_send_invalid_number(make_session):
    s = connected(make_session())
    assert send(s, "0000011111", "hello")[1:] == (False, "invalid_number")


def test_send_not_confirmed(make_session):
    s = connected(make_session(confirm_timeout_s=1.0))
    assert send(s, "1112223334", "hello there")[1:] == (False, "not_confirmed")
    assert page_eval(s, "document.title") == "attempts:1"  # clicked exactly once


def test_old_identical_bubbles_do_not_fake_confirmation(make_session):
    s = connected(make_session(send_extra="&prior=2", confirm_timeout_s=1.0))
    assert send(s, "1112223334", "same template text")[1:] == (False, "not_confirmed")


def test_send_enter_fallback_without_button(make_session):
    s = connected(make_session())
    assert send(s, "2223334445", "enter key path")[1:] == (True, "")


def test_send_types_text_when_prefill_missing(make_session):
    s = connected(make_session())
    assert send(s, "4445556667", "typed by us")[1:] == (True, "")
    assert "typed by us" in page_eval(s, "document.querySelector('div.message-out').innerText")


def test_send_pending_delivery_is_ok_with_note(make_session):
    s = connected(make_session(confirm_timeout_s=1.0))
    assert send(s, "3334445556", "clock only")[1:] == (True, "pending_delivery")


def test_send_chat_open_timeout(make_session):
    s = connected(make_session(send_extra="&open_ms=60000", open_timeout_s=1.0))
    assert send(s, "919812345678", "x")[1:] == (False, "chat_open_timeout")


def test_send_guards(make_session):
    s = make_session()
    assert send(s, "919812345678", "x")[1:] == (False, "not_connected")
    connected(s)
    assert send(s, "12", "x")[1:] == (False, "invalid_number")
    assert send(s, "919812345678", "   ")[1:] == (False, "empty_message")
    out = []
    s.sendFinished.connect(lambda t, ok, err: out.append((t, ok, err)))
    s.send_message("a", "919812345678", "first")
    s.send_message("b", "919812345678", "second")
    assert ("b", False, "busy") in out
    assert wait_for(lambda: any(t == "a" for t, _, _ in out), 15)


def test_min_gap_between_sends(make_session):
    s = connected(make_session(min_gap_s=1.5))
    send(s, "919812345678", "one")
    t0 = time.monotonic()
    tok, ok, _ = send(s, "919812345679", "two")
    assert ok and time.monotonic() - t0 >= 1.4


# ---------------------------------------------------------------- sender adapter (thread marshalling)
def test_sender_from_worker_thread(make_session):
    s = connected(make_session())
    sender = wa.WhatsAppSender(s, timeout_s=20)
    result = {}

    def work():
        result["r"] = sender.send_fn({"id": 5, "body": "from worker"}, {"phone_norm": "919812345678"})
        result["thread"] = threading.current_thread().name

    th = threading.Thread(target=work, name="runner-thread")
    th.start()
    assert wait_for(lambda: "r" in result, 20)
    th.join(1)
    assert result["r"] == (True, None) and result["thread"] == "runner-thread"


def test_sender_on_gui_thread_uses_local_loop(make_session):
    s = connected(make_session())
    sender = wa.WhatsAppSender(s, timeout_s=20)
    assert sender({"id": 1, "body": "gui thread"}, {"phone_norm": "919812345678"}) == (True, None)
    assert sender.send_fn({"id": 2, "body": "x"}, {"phone_norm": "0001112223"}) == (False, "invalid_number")
    assert sender.send_fn({"id": 3, "body": "x"}, {"phone_norm": ""}) == (False, "no_phone")


def test_sender_raises_channel_unavailable_when_not_connected(make_session):
    s = make_session()
    sender = wa.WhatsAppSender(s)
    with pytest.raises(ChannelUnavailable):
        sender.send_fn({"id": 1, "body": "x"}, {"phone_norm": "919812345678"})


def test_sender_timeout_cancels_job(make_session):
    s = connected(make_session(send_extra="&open_ms=60000", open_timeout_s=30))
    sender = wa.WhatsAppSender(s, timeout_s=0.8)
    assert sender.send_fn({"id": 1, "body": "x"}, {"phone_norm": "919812345678"}) == (False, "timeout")
    assert wait_for(lambda: not s.is_busy(), 3)


def test_runner_end_to_end_on_worker_thread(make_session, repo):
    """OutreachRunner (worker thread) -> WhatsAppSender -> WhatsAppSession (GUI thread) -> fake page."""
    s = connected(make_session())
    sender = wa.WhatsAppSender(s, timeout_s=20)
    ids = []
    for i, ph in enumerate(["9812345601", "0000012345", "9812345603"]):
        lid, _ = repo.upsert_lead({"name": f"Shop {i}", "phone": ph, "city": "Pune"})
        ids.append(lid)
    repo.update_lead(ids[1], {"phone_norm": "0000012345"})  # invalid number in the fake page
    enqueue(repo, ids, "whatsapp", body="Hi {name}, quick question")
    events = []
    lim = Limits(daily_cap=10, min_delay_s=0.05, max_delay_s=0.1, quiet_start=0, quiet_end=0)
    r = OutreachRunner(repo, "whatsapp", sender.send_fn, lim, on_event=lambda n, p: events.append(n),
                       tick_s=0.05)
    done = {}
    th = threading.Thread(target=lambda: done.setdefault("stats", r.run()))
    th.start()
    assert wait_for(lambda: "stats" in done, 60)
    th.join(1)
    st = done["stats"]
    assert (st.sent, st.failed) == (2, 1), (st, [dict(x) for x in repo.list_queue("whatsapp")])
    assert repo.get_lead(ids[0])["status"] == "sent"
    assert repo.get_lead(ids[1])["status"] == "bad"
    assert r.finish_reason == "queue_empty"


# ---------------------------------------------------------------- panel widget
@pytest.fixture
def make_panel(make_session, repo):
    from leadgen.ui.widgets.whatsapp_panel import WhatsAppPanel
    panels = []

    def factory(home="stage=qr&login_after=600", **kw):
        s = make_session(home=home, **kw)
        p = WhatsAppPanel(repo=repo, session=s, autostart=False)
        p.resize(1000, 1200)
        p.show()
        panels.append(p)
        return p

    yield factory
    for p in panels:
        p.view.setPage(None)
        p.close()
        p.deleteLater()
    QTest.qWait(30)


def test_panel_status_flow_and_browser_visibility(make_panel):
    p = make_panel()
    assert p.pill_text() == "Not logged in"
    assert not p.btn_test.isEnabled()
    p.btn_login.click()
    assert wait_for(lambda: p.pill_text() == "Scan QR")
    assert p.view.isVisible()
    assert wait_for(lambda: p.session.is_connected())
    assert p.pill_text() == "Connected as +91 99999 12345"
    assert not p.view.isVisible()          # collapses once connected
    assert p.btn_test.isEnabled() and not p.btn_login.isVisible()
    p.btn_toggle.click()
    assert p.view.isVisible() and p.btn_toggle.text() == "Hide browser"


def test_panel_test_send(make_panel):
    p = make_panel(home="stage=chats")
    p.login()
    assert wait_for(p.session.is_connected)
    p.test_phone.setText("98123 45678")
    p.test_text.setText("hello from the panel")
    p.btn_test.click()
    assert "Sending to +91 98123 45678" in p.test_result.text()
    assert not p.btn_test.isEnabled()
    assert wait_for(lambda: p.test_result.text().startswith("Sent"), 15), p.test_result.text()
    assert p.btn_test.isEnabled()
    p.test_phone.setText("0000011111")
    p.btn_test.click()
    # normalize_phone strips leading zeros -> too short -> rejected before sending
    assert "valid phone" in p.test_result.text()


def test_panel_limits_roundtrip(make_panel, repo):
    p = make_panel()
    assert p.sp_cap.value() == 30 and p.sp_min.value() == 45 and p.sp_max.value() == 120
    assert not p.sp_ws.isEnabled()
    p.sp_cap.setValue(12)
    p.sp_min.setValue(90)
    p.sp_max.setValue(60)
    p.cb_warm.setChecked(True)
    assert p.sp_ws.isEnabled()
    p.sp_qs.setValue(22)
    p.sp_qe.setValue(8)
    p.btn_save.click()
    assert "Max delay raised" in p.lim_msg.text()
    lm = Limits.load(repo, "whatsapp")
    assert (lm.daily_cap, lm.min_delay_s, lm.max_delay_s, lm.warmup, lm.quiet_start, lm.quiet_end) == \
        (12, 90, 90, True, 22, 8)
    p2 = make_panel()
    assert p2.sp_cap.value() == 12 and p2.cb_warm.isChecked()


def test_panel_notice_is_one_time(make_panel, repo):
    p = make_panel()
    assert p.notice.isVisible()
    p.btn_notice.click()
    assert not p.notice.isVisible()
    assert repo.get_setting("whatsapp.notice_ack") == "1"
    assert not make_panel().notice.isVisible()


def test_panel_logout_needs_two_clicks(make_panel):
    p = make_panel(home="stage=chats")
    p.login()
    assert wait_for(p.session.is_connected)
    p.btn_logout.click()
    assert p.session.is_connected() and "again" in p.btn_logout.text()
    p.session.home_url = p.session.home_url.replace("stage=chats", "stage=qr")
    p.btn_logout.click()
    assert p.pill_text() == "Not logged in"
    assert wait_for(lambda: p.pill_text() == "Scan QR", 10)
    assert p.view.isVisible()


def test_panel_sender_is_shared(make_panel):
    p = make_panel()
    assert p.sender() is p.sender()


def test_sender_waits_out_connecting_blip_then_gives_up(make_session):
    s = make_session()
    sender = wa.WhatsAppSender(s, connect_grace_s=0.4)
    s.status = "connecting"
    out = {}

    def work():
        t0 = time.monotonic()
        try:
            sender.send_fn({"id": 1, "body": "x"}, {"phone_norm": "919812345678"})
        except ChannelUnavailable:
            out["waited"] = time.monotonic() - t0

    th = threading.Thread(target=work)
    th.start()
    assert wait_for(lambda: "waited" in out, 5)
    assert out["waited"] >= 0.35


def test_sender_proceeds_when_connection_returns(make_session):
    s = connected(make_session())
    sender = wa.WhatsAppSender(s, connect_grace_s=5)
    s.status = "connecting"  # simulate a resync blip; the next status poll restores 'connected'
    out = {}
    th = threading.Thread(target=lambda: out.setdefault(
        "r", sender.send_fn({"id": 1, "body": "after blip"}, {"phone_norm": "919812345678"})))
    th.start()
    assert wait_for(lambda: "r" in out, 20)
    assert out["r"] == (True, None)
