"""WhatsApp engine (Baileys sidecar) - Python side, against a FAKE bridge (tests/fake_bridge.py).

No network and no real WhatsApp. The node-side unit tests run via `node --test` when node is available.
"""
import os
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop  # noqa: E402

from leadgen import paths  # noqa: E402
from leadgen.db.migrations import MIGRATIONS, current_version  # noqa: E402
from leadgen.services import wa_baileys as wb  # noqa: E402
from leadgen.services.outreach import ChannelUnavailable  # noqa: E402
from leadgen.ui.app import create_app  # noqa: E402

from .fake_bridge import FakeBridge, TOKEN  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WA_DIR = ROOT / "leadgen" / "wa_engine"


def pump(ms=30):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.002)


def wait_for(cond, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(20)
        if cond():
            return True
    raise AssertionError("condition not met in time")


@pytest.fixture(scope="module")
def qapp():
    return create_app([])


@pytest.fixture
def bridge():
    b = FakeBridge()
    yield b
    b.close()


@pytest.fixture
def engine(bridge):
    return bridge.engine()


def connected(bridge, aid="1", phone="919999999999"):
    bridge.set_state(str(aid), "connected", phone=phone, hasAuth=True)


# ------------------------------------------------------------------ migration + registry
def test_migration_v3_creates_accounts_table(repo):
    assert current_version(repo.db) == MIGRATIONS[-1][0] >= 3
    cols = {r["name"] for r in repo.db.conn().execute("PRAGMA table_info(whatsapp_accounts)")}
    assert cols == {"id", "label", "phone", "jid", "status", "daily_cap", "created_at", "last_connected"}


def test_migration_v3_from_v2_keeps_data(tmp_path):
    from leadgen.db.connection import Database
    from leadgen.db import migrations as m
    db = Database(tmp_path / "old.db")
    real = m.MIGRATIONS
    m.MIGRATIONS = real[:2]
    try:
        assert m.migrate(db) == 2
    finally:
        m.MIGRATIONS = real
    db.conn().execute("INSERT INTO settings(key, value) VALUES ('k', 'v')")
    assert m.migrate(db) == m.MIGRATIONS[-1][0]
    assert db.conn().execute("SELECT value FROM settings WHERE key='k'").fetchone()["value"] == "v"
    db.close()


def test_account_crud_and_active(repo):
    assert repo.get_active_wa_account_id() is None
    a = repo.add_wa_account("Sales")
    b = repo.add_wa_account("")
    assert repo.get_wa_account(b)["label"] == "Account 2"
    assert repo.get_active_wa_account_id() == a            # falls back to the first
    repo.set_active_wa_account(b)
    assert repo.get_active_wa_account_id() == b
    repo.rename_wa_account(a, "Main")
    with pytest.raises(ValueError):
        repo.rename_wa_account(a, "  ")
    repo.update_wa_account(a, daily_cap=15)
    assert repo.get_wa_account(a)["daily_cap"] == 15
    repo.set_wa_status(a, "connected", phone="9198")
    row = repo.get_wa_account(a)
    assert row["status"] == "connected" and row["phone"] == "9198" and row["last_connected"]
    with pytest.raises(ValueError):
        repo.update_wa_account(a, bogus=1)
    repo.remove_wa_account(b)
    assert repo.get_active_wa_account_id() == a
    assert [r["id"] for r in repo.list_wa_accounts()] == [a]


def test_account_dirs_live_under_data_dir(data_dir):
    d = paths.wa_account_dir(7)
    assert d == data_dir / "wa_accounts" / "7" and d.is_dir()


# ------------------------------------------------------------------ manager / http client
def test_token_enforced_and_health(bridge):
    good = bridge.engine()
    assert good.health()["ok"]
    bad = wb.WaEngine.attach(bridge.port, "wrong")
    with pytest.raises(wb.EngineError) as e:
        bad.health()
    assert e.value.code == "unauthorized" and e.value.status == 401


def test_unreachable_engine_is_engine_error():
    e = wb.WaEngine.attach(1, TOKEN)            # nothing listens on port 1
    with pytest.raises(wb.EngineError) as ex:
        e.health()
    assert ex.value.code == "engine_error"


def test_endpoint_mirroring(bridge, engine, tmp_path):
    st = engine.connect(1, tmp_path)
    assert st["state"] == "qr" and st["qr"]
    assert engine.status(1)["state"] == "qr"
    assert engine.pair_code(1, "919812345678") == "ABCD-EFGH"
    connected(bridge)
    assert engine.check(1, ["919812345678"])[0]["exists"] is True
    assert engine.receipt(1, "MSG1")["status"] == "sent"
    assert engine.inbox(1, 0)["items"] == []
    assert engine.logout(1, tmp_path)["state"] == "logged_out"
    assert [a["id"] for a in engine.list_accounts()] == ["1"]


def test_verify_numbers_batches(bridge, engine):
    connected(bridge)
    bridge.not_on_whatsapp.add("911111111111")
    seen = []
    res = wb.verify_numbers(engine, 1, [f"91{i:010d}" for i in range(5)] + ["911111111111", ""], batch=2,
                            progress=lambda d, t: seen.append((d, t)))
    assert res["911111111111"] is False and res["910000000000"] is True and len(res) == 6
    assert seen[-1] == (6, 6)
    assert sum(1 for m, p, _ in bridge.requests if p.endswith("/check")) == 3
    bridge.check_error = "boom"
    assert wb.verify_numbers(engine, 1, ["919812345678"]) == {"919812345678": None}


def test_qr_rendering_is_a_real_png_and_crisp():
    data = "2@" + "abcDEF123+/=," * 12
    png = wb.qr_png(data, scale=4)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    fit = wb.qr_png_fit(data, 288)
    from PySide6.QtGui import QImage
    img = QImage.fromData(fit, "PNG")
    assert 200 <= img.width() <= 288 and img.width() == img.height()
    assert "<svg" in wb.qr_svg(data)


def test_human_messages_cover_every_code():
    for code in ("not_connected", "not_on_whatsapp", "timeout", "rate_limited", "logged_out", "engine_missing"):
        assert wb.human(code) and wb.human(code) != code


def test_typing_delay_bounded_randomized_proportional():
    rng = random.Random(1)
    short = [wb.typing_delay_ms("hi", rng) for _ in range(20)]
    long_ = [wb.typing_delay_ms("x" * 120, rng) for _ in range(20)]
    huge = wb.typing_delay_ms("x" * 100000, rng)
    assert min(short) >= 700 and max(short) < 3000
    assert sum(long_) / 20 > sum(short) / 20 and len(set(long_)) > 5
    assert huge == 8000


def test_find_node_order(monkeypatch, tmp_path):
    fake = tmp_path / "mynode.exe"
    fake.write_text("x")
    monkeypatch.setenv("LEADGEN_NODE", str(fake))
    node = wb.find_node()
    assert node == fake or node.name in ("node.exe", "node")   # bundled copy wins if present
    monkeypatch.setattr(shutil, "which", lambda *_: None)
    monkeypatch.setenv("LEADGEN_NODE", str(tmp_path / "missing"))
    if not (WA_DIR / "node" / "node.exe").exists():
        with pytest.raises(wb.EngineMissing) as e:
            wb.find_node()
        assert "Node.js" in str(e.value) and "nodejs.org" in str(e.value)


# ------------------------------------------------------------------ sidecar process lifecycle (real node, stub script)
needs_node = pytest.mark.skipif(shutil.which("node") is None and not os.environ.get("LEADGEN_NODE"),
                                reason="node not available")


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@needs_node
def test_sidecar_lifecycle_token_and_no_orphans(tmp_path):
    e = wb.WaEngine(node_path=wb.find_node(), script=ROOT / "tests" / "_stub_engine.js",
                    log_path=tmp_path / "wa.log", startup_timeout=15)
    e.start()
    pid = e.pid
    assert e.is_running() and e.health()["pid"] == pid
    with pytest.raises(wb.EngineError):
        wb.WaEngine.attach(e.port, "nope").health()
    # parent "dies": the pipe closes -> the sidecar must exit on its own
    e._proc.stdin.close()
    end = time.time() + 5
    while time.time() < end and _alive(pid):
        time.sleep(0.1)
    assert not _alive(pid), "sidecar outlived its parent's stdin"
    # ensure_running restarts it; stop() leaves nothing behind
    e.ensure_running()
    assert e.is_running() and e.pid != pid
    pid2 = e.pid
    e.stop()
    end = time.time() + 5
    while time.time() < end and _alive(pid2):
        time.sleep(0.1)
    assert not _alive(pid2)


def test_missing_engine_files_give_clear_error(tmp_path):
    e = wb.WaEngine(node_path=sys.executable, script=tmp_path / "nope.js")
    with pytest.raises(wb.EngineMissing):
        e.start()


# ------------------------------------------------------------------ send flow
def flow(engine, text="Hello there", **kw):
    return wb.send_flow(engine, 1, "919812345678", text, rng=random.Random(2), sleep=lambda s: None, **kw)


def test_flow_success_steps_and_typing(bridge, engine):
    connected(bridge)
    steps = []
    r = flow(engine, on_step=steps.append)
    assert r.ok and r.message_id == "MSG1" and r.ack == "sent" and r.text is None
    assert steps == ["check", "typing", "sending", "sent"]
    sent = bridge.sent[0]
    assert sent["to"] == "919812345678" and 700 <= sent["typingMs"] <= 8000


def test_flow_not_on_whatsapp_fails_fast_without_sending(bridge, engine):
    connected(bridge)
    bridge.not_on_whatsapp.add("919812345678")
    t0 = time.monotonic()
    r = flow(engine)
    assert not r.ok and r.error == "not_on_whatsapp" and not bridge.sent
    assert time.monotonic() - t0 < 1.0
    assert "not on WhatsApp" in r.text


def test_flow_check_failure_does_not_block_send(bridge, engine):
    connected(bridge)
    bridge.check_error = "usync_failed"
    assert flow(engine).ok and len(bridge.sent) == 1


def test_flow_not_connected_and_logged_out(bridge, engine):
    assert flow(engine).error == "logged_out"          # never linked
    bridge.set_state("1", "connecting")
    assert flow(engine).error == "not_connected"
    bridge.set_state("1", "qr", hasAuth=True)
    assert flow(engine).error == "not_connected"
    assert not bridge.sent


def test_flow_server_errors_map(bridge, engine):
    connected(bridge)
    bridge.send_answer = {"ok": False, "error": "rate_limited", "ack": "error"}
    r = flow(engine)
    assert r.error == "rate_limited" and "limiting" in r.text
    bridge.send_answer = {"ok": False, "error": "timeout"}
    assert flow(engine).error == "timeout"


def test_flow_http_timeout_is_timeout(bridge, engine):
    connected(bridge)
    bridge.send_delay = 1.5
    r = wb.send_flow(engine, 1, "919812345678", "hi", rng=random.Random(1), check_first=False, send_timeout=0.3,
                     max_typing_ms=0)
    assert r.error == "timeout"


def test_flow_input_validation_and_cancel(bridge, engine):
    connected(bridge)
    assert flow(engine, text="  ").error == "empty_message"
    assert wb.send_flow(engine, 1, "", "hi").error == "no_phone"
    ev = threading.Event()
    ev.set()
    assert flow(engine, cancel=ev).error == "cancelled" and not bridge.sent


def test_flow_engine_down_is_engine_error(bridge, engine):
    connected(bridge)
    bridge.close()
    r = flow(engine)
    assert r.error in ("engine_error", "not_connected") and not r.ok


def test_wait_delivery(bridge, engine):
    connected(bridge)
    bridge.receipts["MSG1"] = "delivered"
    assert wb.wait_delivery(engine, 1, "MSG1", timeout=2, poll=0.05) == "delivered"
    assert wb.wait_delivery(engine, 1, "MSG2", timeout=0.2, poll=0.05) == "sent"


# ------------------------------------------------------------------ facade + sender (Qt)
@pytest.fixture
def session(qapp, repo, bridge):
    from leadgen.services.whatsapp import WhatsAppSession
    s = WhatsAppSession(repo=repo, engine=bridge.engine(), poll_s=0.05, rng=random.Random(4))
    yield s
    s.shutdown()


def test_facade_add_account_shows_qr_and_status_signals(session, bridge, repo):
    got = {"status": [], "qr": 0, "acct": []}
    session.statusChanged.connect(got["status"].append)
    session.qrChanged.connect(lambda: got.__setitem__("qr", got["qr"] + 1))
    session.accountStatusChanged.connect(lambda i, s: got["acct"].append((i, s)))
    aid = session.add_account("Sales")
    assert repo.get_active_wa_account_id() == aid
    wait_for(lambda: got["qr"] >= 1)
    a = session.account(aid)
    assert a["state"] == "qr" and a["qr"].startswith("2@") and a["label"] == "Sales"
    assert (aid, "qr") in got["acct"] and session.status == "qr"
    assert repo.get_wa_account(aid)["status"] == "qr"
    connected(bridge, aid)
    wait_for(lambda: session.is_connected())
    assert got["status"][-1] == "connected" and session.me == "919999999999"
    assert repo.get_wa_account(aid)["phone"] == "919999999999"
    assert repo.get_wa_account(aid)["last_connected"]


def test_facade_pair_code(session, bridge):
    aid = session.add_account("P")
    codes = []
    session.pairCodeReady.connect(lambda i, c: codes.append((i, c)))
    wait_for(lambda: session.account(aid)["state"] == "qr")
    session.request_pair_code(aid, "+91 98123 45678")
    wait_for(lambda: codes)
    assert codes[0] == (aid, "ABCD-EFGH")
    assert any(p.endswith("/pair-code") and b["phone"] == "919812345678" for _, p, b in bridge.requests)


def test_facade_logout_deletes_only_that_accounts_auth_dir(session, bridge, repo):
    a1, a2 = repo.add_wa_account("A"), repo.add_wa_account("B")
    for a in (a1, a2):
        (paths.wa_account_dir(a) / "creds.json").write_text("{}")
    connected(bridge, a1)
    connected(bridge, a2)
    session.start()
    wait_for(lambda: session.status == "connected")
    session.remove_account(a1)
    wait_for(lambda: repo.get_wa_account(a1) is None)
    assert not (paths.wa_accounts_dir() / str(a1)).exists()
    assert (paths.wa_accounts_dir() / str(a2) / "creds.json").is_file()
    assert repo.get_wa_account(a2) is not None
    session.logout_account(a2)
    wait_for(lambda: not (paths.wa_accounts_dir() / str(a2)).exists())
    assert repo.get_wa_account(a2)["status"] == "logged_out"


def test_facade_start_reconnects_saved_logins_only(session, bridge, repo):
    a1, a2 = repo.add_wa_account("Saved"), repo.add_wa_account("Fresh")
    (paths.wa_account_dir(a1) / "creds.json").write_text("{}")
    assert session.has_saved_login()
    session.start()
    wait_for(lambda: any(p == f"/accounts/{a1}/connect" for _, p, _ in bridge.requests))
    pump(100)
    assert not any(p == f"/accounts/{a2}/connect" for _, p, _ in bridge.requests)


def test_facade_send_message_progress_and_finish(session, bridge, repo):
    aid = repo.add_wa_account("S")
    connected(bridge, aid)
    bridge.receipts["MSG1"] = "delivered"
    session.start()
    wait_for(lambda: session.is_connected())
    steps, done = [], []
    session.sendProgress.connect(lambda t, s: steps.append(s))
    session.sendFinished.connect(lambda t, ok, err: done.append((t, ok, err)))
    session.send_message("tok1", "919812345678", "hello")
    wait_for(lambda: done)
    assert done[0] == ("tok1", True, "")
    assert steps[:3] == ["check", "typing", "sending"] and "delivered" in steps
    bridge.not_on_whatsapp.add("919800000000")
    session.send_message("tok2", "919800000000", "hello")
    wait_for(lambda: len(done) == 2)
    assert done[1] == ("tok2", False, "not_on_whatsapp")


def test_facade_rotation_and_per_account_cap(session, bridge, repo):
    a1, a2 = repo.add_wa_account("A"), repo.add_wa_account("B")
    connected(bridge, a1)
    connected(bridge, a2)
    session.start()
    wait_for(lambda: session.is_connected())
    repo.update_wa_account(a1, daily_cap=1)
    r = session.send_blocking("919812345678", "one", check_first=False, connect_grace_s=0)
    assert r.ok and r.account_id == a1                       # active account first
    r = session.send_blocking("919812345679", "two", check_first=False, connect_grace_s=0)
    assert not r.ok and r.error == "account_cap"             # active is at its cap
    session.set_send_mode("rotate")
    used = {session.send_blocking(f"91981234{i:04d}", "x", check_first=False, connect_grace_s=0).account_id
            for i in range(4)}
    assert used == {a2}                                      # a1 capped, rotation uses the other


def test_sender_contract_ok_skip_and_channel_down(session, bridge, repo, qapp):
    from leadgen.services.whatsapp import WhatsAppSender
    sender = WhatsAppSender(session)
    lead = {"phone_norm": "919812345678"}
    with pytest.raises(ChannelUnavailable):
        sender.send_fn({"id": 1, "body": "hi"}, lead)        # no account at all
    aid = repo.add_wa_account("S")
    with pytest.raises(ChannelUnavailable):
        WhatsAppSender(session, connect_grace_s=0).send_fn({"id": 1, "body": "hi"}, lead)   # logged out
    connected(bridge, aid)
    session.start()
    wait_for(lambda: session.is_connected())
    out = {}
    th = threading.Thread(target=lambda: out.update(r=sender.send_fn({"id": 1, "body": "hi"}, lead)))
    th.start()
    while th.is_alive():
        pump(20)
    assert out["r"] == (True, None)
    bridge.not_on_whatsapp.add("919800000000")
    assert sender.send_fn({"id": 2, "body": "hi"}, {"phone_norm": "919800000000"}) == (False, "not_on_whatsapp")
    assert sender.send("", "hi") == (False, "no_phone")
    bridge.send_answer = {"ok": False, "error": "rate_limited"}
    ok, err = sender.send_fn({"id": 3, "body": "hi"}, lead)
    assert not ok and err == "rate_limited"


def test_facade_survives_engine_missing(qapp, repo):
    from leadgen.services.whatsapp import WhatsAppSession
    eng = wb.WaEngine(node_path=sys.executable, script=Path("does-not-exist.js"))
    s = WhatsAppSession(repo=repo, engine=eng, poll_s=0.05)
    errs = []
    s.actionFailed.connect(errs.append)
    s.add_account("X")
    wait_for(lambda: errs)
    assert s.status == "error" and "engine files are missing" in errs[0]
    s.shutdown()


# ------------------------------------------------------------------ panel (offscreen)
def test_panel_renders_accounts_qr_and_test_send(qapp, repo, bridge):
    from leadgen.services.whatsapp import WhatsAppSession
    from leadgen.ui.widgets.whatsapp_panel import NOTICE_TEXT, PRIVACY_TEXT, WhatsAppPanel
    s = WhatsAppSession(repo=repo, engine=bridge.engine(), poll_s=0.05, rng=random.Random(5))
    p = WhatsAppPanel(repo=repo, session=s, autostart=False)
    p.resize(900, 1400)
    p.show()
    assert "restricted or banned" in NOTICE_TEXT and "data folder" in PRIVACY_TEXT
    assert not p.empty.isHidden() and p.pill_text() == "Logged out" and not p.btn_test.isEnabled()
    aid = s.add_account("Sales")
    p._link_id = aid
    wait_for(lambda: p.qr_pixmap() is not None)
    assert p.link.isVisible() and not p.qr_pixmap().isNull()
    assert p.pill_text() == "Scan QR"
    connected(bridge, aid)
    wait_for(lambda: s.is_connected())
    assert p.pill_text().startswith("Connected as")
    assert len(p._rows) == 1 and p._rows[0].pill.text().endswith("Connected")
    # test send: steps -> delivered
    bridge.receipts["MSG1"] = "delivered"
    p.test_phone.setText("98123 45678")
    wait_for(lambda: p.btn_test.isEnabled())
    p.send_test()
    assert not p.btn_test.isEnabled() and p.btn_cancel.isVisible()
    wait_for(lambda: p._test_token == "")
    assert "Delivered" in p.test_result.text() and not p.btn_cancel.isVisible()
    assert bridge.sent and bridge.sent[0]["to"] == "919812345678"
    # cancel resets immediately
    bridge.send_delay = 1.0
    p.send_test()
    p.cancel_test()
    assert p._test_token == "" and "Cancelled" in p.test_result.text()
    p.shutdown()
    p.close()
    s.shutdown()


# ------------------------------------------------------------------ node-side unit tests
@needs_node
def test_node_helper_unit_tests():
    node = wb.find_node()
    r = subprocess.run([str(node), "--test", "test_helpers.test.mjs"], cwd=WA_DIR, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


@needs_node
@pytest.mark.skipif(not os.environ.get("LEADGEN_WA_NETWORK"), reason="set LEADGEN_WA_NETWORK=1 for the live-QR smoke")
def test_real_bridge_reaches_qr(tmp_path):
    e = wb.WaEngine(log_path=tmp_path / "wa.log")
    try:
        e.start()
        e.connect("smoke", tmp_path / "auth")
        end = time.time() + 40
        st = {}
        while time.time() < end:
            st = e.status("smoke")
            if st.get("qr"):
                break
            time.sleep(0.5)
        assert st.get("state") == "qr" and st["qr"]
    finally:
        e.stop()


# ------------------------------------------------------------------ typing mode (off | fast | natural)
def test_typing_delay_ranges_per_mode():
    rng = random.Random(11)
    assert {wb.typing_delay_ms("x" * n, rng, mode="off") for n in (1, 50, 5000)} == {0}
    fast_short = [wb.typing_delay_ms("hi", rng, mode="fast") for _ in range(60)]
    fast_long = [wb.typing_delay_ms("x" * 2000, rng, mode="fast") for _ in range(60)]
    for v in fast_short + fast_long:
        assert 600 <= v <= 1500                       # about 0.6-1.5 s regardless of length
    assert abs(sum(fast_short) / 60 - sum(fast_long) / 60) < 250
    nat = [wb.typing_delay_ms("x" * 120, rng, mode="natural") for _ in range(30)]
    assert max(nat) > 1500 and wb.typing_delay_ms("x" * 100000, rng, mode="natural") == 8000
    assert wb.typing_delay_ms("hi", rng) >= 700       # default = natural
    assert wb.normalize_typing_mode("garbage") == "natural" and wb.normalize_typing_mode("OFF") == "off"


def test_flow_typing_modes_and_timings(bridge, engine):
    connected(bridge)
    r_off = flow(engine, typing_mode="off")
    r_fast = flow(engine, typing_mode="fast")
    r_nat = flow(engine, typing_mode="natural")
    typing = [b["typingMs"] for b in bridge.sent]
    assert typing[0] == 0 and 600 <= typing[1] <= 1500 and 700 <= typing[2] <= 8000
    assert r_off.ok and r_off.timings["typing_ms"] == 0
    for k in ("check_ms", "typing_ms", "send_ms", "total_ms"):
        assert k in r_off.timings and r_off.timings[k] >= 0
    assert r_off.timings["total_ms"] >= r_off.timings["check_ms"] + r_off.timings["send_ms"]
    assert r_fast.ok and r_nat.ok
    # off still does the number check and waits for the ack
    assert r_off.steps == ["check", "typing", "sending", "sent"] and r_off.ack == "sent"


def test_session_campaign_default_natural_and_test_message_uses_off(session, bridge, repo):
    aid = repo.add_wa_account("A")
    connected(bridge, aid)
    session.start()
    wait_for(lambda: session.is_connected())
    assert session.typing_mode() == "natural"                       # campaigns / scheduled runs
    res = session.send_blocking("919812345678", "campaign hello")
    assert res.ok and 700 <= bridge.sent[-1]["typingMs"] <= 8000
    finished = []
    timings = []
    session.sendFinished.connect(lambda t, ok, e: finished.append((t, ok, e)))
    session.sendTimings.connect(lambda t, d: timings.append((t, d)))
    session.send_message("tok1", "919812345678", "test hello")     # test message defaults to typing OFF
    wait_for(lambda: finished)
    assert finished[0][1] and bridge.sent[-1]["text"] == "test hello" and bridge.sent[-1]["typingMs"] == 0
    assert timings[0][0] == "tok1" and timings[0][1]["typing_ms"] == 0 and timings[0][1]["total_ms"] >= 0
    session.set_typing_mode("fast")
    assert session.typing_mode() == "fast" and repo.get_setting("wa.typing_mode") == "fast"
    assert session.send_blocking("919812345678", "x").ok and 600 <= bridge.sent[-1]["typingMs"] <= 1500
    session.set_typing_mode("nonsense")
    assert session.typing_mode() == "natural"


def test_panel_typing_selector_and_timing_text(qapp, repo, bridge):
    from leadgen.services.whatsapp import WhatsAppSession
    from leadgen.ui.widgets.whatsapp_panel import WhatsAppPanel
    s = WhatsAppSession(repo=repo, engine=bridge.engine(), poll_s=0.05, rng=random.Random(4))
    try:
        panel = WhatsAppPanel(repo=repo, session=s, autostart=False)
        assert panel.typing.currentData() == "natural" and panel.typing.count() == 3
        panel.typing.setCurrentIndex(panel.typing.findData("off"))
        assert repo.get_setting("wa.typing_mode") == "off"
        txt = WhatsAppPanel.timing_text({"check_ms": 310, "typing_ms": 0, "send_ms": 820, "total_ms": 1200})
        assert "check 310 ms" in txt and "typing 0 ms" in txt and "send + ack 820 ms" in txt and "total 1.2 s" in txt
        assert WhatsAppPanel.timing_text({}) == ""
        panel.shutdown()
    finally:
        s.shutdown()


# ------------------------------------------------------------------ WhatsApp Web version: pinned, refreshed from WhatsApp only when rejected
def _connect_bodies(bridge):
    return [b for _, p, b in bridge.requests if p.endswith("/connect")]


def test_connect_enables_the_automatic_version_fix_by_default(session, bridge, repo):
    aid = session.add_account("V")
    wait_for(lambda: _connect_bodies(bridge))
    body = _connect_bodies(bridge)[-1]
    assert "fetchVersion" not in body                                        # pinned version first: no lookup up front
    assert body.get("versionFallback") == "auto"                             # ...but fix a 405 rejection by itself
    assert session.version_fetch_mode() == "auto"


def test_explicit_lookup_and_opt_in_fallback_are_passed_to_the_engine(session, bridge, repo):
    aid = session.add_account("V")
    wait_for(lambda: _connect_bodies(bridge))
    session.connect_account(aid, fetch_version=True)                         # the user pressed "Look up and retry"
    wait_for(lambda: len(_connect_bodies(bridge)) >= 2)
    assert _connect_bodies(bridge)[-1]["fetchVersion"] is True
    session.set_version_fetch_mode("off")                                    # the user turned the automatic fix off
    assert repo.get_setting("wa.version_fetch") == "off"
    session.connect_account(aid)
    wait_for(lambda: len(_connect_bodies(bridge)) >= 3)
    last = _connect_bodies(bridge)[-1]
    assert "versionFallback" not in last and "fetchVersion" not in last
    session.set_version_fetch_mode("auto")
    assert session.version_fetch_mode() == "auto"
    session.set_version_fetch_mode("whatever")                               # anything but "auto" means off
    assert session.version_fetch_mode() == "off"


def test_version_rejected_state_is_surfaced_and_panel_offers_one_time_lookup(qapp, repo, bridge):
    from leadgen.services.whatsapp import WhatsAppSession
    from leadgen.ui.widgets.whatsapp_panel import WhatsAppPanel
    s = WhatsAppSession(repo=repo, engine=bridge.engine(), poll_s=0.05, rng=random.Random(4))
    try:
        aid = repo.add_wa_account("Old")
        panel = WhatsAppPanel(repo=repo, session=s, autostart=False)
        bridge.set_state(str(aid), "error", versionOutdated=True, detail="WhatsApp did not accept the version")
        s.start()
        wait_for(lambda: (s.account(aid) or {}).get("version_outdated"))
        wait_for(lambda: not panel.version_box.isHidden())
        assert "web.whatsapp.com" in panel.version_text.text() and panel.version_auto.isChecked() is True
        before = len(_connect_bodies(bridge))
        panel.btn_version.click()
        wait_for(lambda: len(_connect_bodies(bridge)) > before)
        assert _connect_bodies(bridge)[-1]["fetchVersion"] is True and panel.version_box.isHidden()
        panel.version_auto.setChecked(False)
        assert repo.get_setting("wa.version_fetch") == "off"
        panel.shutdown()
    finally:
        s.shutdown()


def test_pinned_version_file_and_bridge_do_not_fetch_by_default():
    import json
    root = Path(__file__).resolve().parent.parent / "leadgen" / "wa_engine"
    pin = json.loads((root / "wa_version.json").read_text(encoding="utf-8"))["version"]
    assert len(pin) == 3 and all(isinstance(n, int) for n in pin) and pin[0] == 2
    js = (root / "bridge.js").read_text(encoding="utf-8")
    assert "cachedVersion || PINNED_VERSION" in js and "await resolveVersion();" in js
    # the only call site of the lookup is guarded by the explicit per-connect flag
    guarded = js.split("async function versionFor(a) {")[1].split("}\n")[0]
    assert "if (a.fetchVersion)" in guarded
    assert js.count("resolveVersion()") == 2         # its definition and the single guarded call
    # a lookup may never downgrade below the pin, and the build must actually ship the pin file
    assert "newest(found, PINNED_VERSION)" in js and "parseClientRevision" in js
    prep = (Path(__file__).resolve().parent.parent / "build" / "prepare_engine.ps1").read_text(encoding="utf-8")
    assert '"wa_version.json"' in prep
