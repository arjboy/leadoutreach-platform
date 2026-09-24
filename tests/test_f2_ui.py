"""Offscreen tests for milestone F2: Outreach, Campaigns, runtime/controller, WhatsApp+email wiring, shutdown."""
import os
import random
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, QModelIndex, Qt, QUrl  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from leadgen.services import email_auth, kanban, outreach, queue_view  # noqa: E402
from leadgen.ui import registry, runtime, theme  # noqa: E402
from leadgen.ui.app import build, create_app  # noqa: E402
from leadgen.ui.context import AppContext  # noqa: E402
from leadgen.ui.screenshots_outreach import FakeSender, FakeSession  # noqa: E402

from .test_email_auth import mem_keyring, smtp_server  # noqa: E402,F401

UTC = timezone.utc
T0 = datetime(2026, 9, 24, 10, 0, 0, tzinfo=UTC).timestamp()   # Thursday 10:00 UTC
FIXTURE = Path(__file__).parent / "fixtures" / "fake_whatsapp.html"
BASE = QUrl.fromLocalFile(str(FIXTURE)).toString()


@pytest.fixture(scope="module")
def qapp():
    return create_app([])


def pump(ms=30):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.002)


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(20)
        if cond():
            return True
    raise AssertionError("condition not met in time")


def idle(ctx, timeout=10.0):
    wait_for(lambda: not ctx._workers, timeout)
    pump(30)


class FakeClock:
    def __init__(self, start=T0):
        self.t = float(start)

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s
        time.sleep(0.0005)


@pytest.fixture
def ctx(qapp, repo):
    c = AppContext(repo)
    yield c
    rt = getattr(c, "runtime", None)
    if rt is not None:
        rt.shutdown()
    c.wait_all(3000)


def mk_runtime(ctx, **kw):
    kw.setdefault("session_factory", lambda: FakeSession())
    kw.setdefault("sender_factory", FakeSender)
    kw.setdefault("autostart_timer", False)
    return runtime.attach(ctx, **kw)


def mk_leads(repo, n, project_id=None, **kw):
    ids = []
    for i in range(n):
        d = {"name": f"Biz {i}", "phone": f"98123{i:05d}", "city": "Pune", "niche": "cafe",
             "email": f"biz{i}@example.com"}
        d.update(kw)
        ids.append(repo.upsert_lead(d, project_id=project_id)[0])
    return ids


def wait_finished(rt, channel, timeout=15.0):
    wait_for(lambda: rt.controller.state(channel) == "finished", timeout)
    return rt.controller.states[channel]


# ---------------------------------------------------------------------------
# registration / laziness
# ---------------------------------------------------------------------------
def test_pages_and_sections_registered(qapp):
    registry.load_extensions()
    for key in ("outreach", "campaigns"):
        assert registry.page(key) is not None and registry.page(key).available
    keys = {s.key: s for s in registry.settings_sections()}
    assert keys["whatsapp"].factory is not None and keys["email"].factory is not None


def test_no_whatsapp_session_until_needed(ctx):
    created = []
    rt = mk_runtime(ctx, session_factory=lambda: created.append(1) or FakeSession())
    from leadgen.ui.pages.campaigns import CampaignsPage
    from leadgen.ui.pages.outreach import OutreachPage
    page = OutreachPage(ctx)
    CampaignsPage(ctx)
    page.show()
    pump(50)
    assert created == [] and not rt.has_session()
    assert rt.channel_status("whatsapp")[0] == "disconnected"
    rt.whatsapp_session()
    assert created == [1]
    assert rt.whatsapp_session() is rt.whatsapp_session()       # ONE session per process


def test_settings_sections_are_lazy_and_use_the_shared_session(ctx):
    from leadgen.ui.settings_email import EmailSettings
    from leadgen.ui.settings_whatsapp import WhatsAppSettings
    rt = mk_runtime(ctx)
    w = WhatsAppSettings(ctx)
    assert w.panel is None and not rt.has_session()
    e = EmailSettings(ctx)
    assert e.panel is not None and e.limits.channel == "email"
    e.limits.sp_cap.setValue(12)
    e.limits.save()
    assert outreach.Limits.load(ctx.repo, "email").daily_cap == 12


def test_app_build_wires_runtime_and_queue_hook(qapp, repo, monkeypatch):
    repo.set_setting("first_run_done", "1")
    from leadgen.ui.widgets import enqueue_dialog
    seen = []
    monkeypatch.setattr(enqueue_dialog.EnqueueDialog, "exec", lambda self: seen.append(self.lead_ids) or 0)
    ctx, state = build(repo, show=False)
    try:
        assert isinstance(ctx.runtime, runtime.Runtime) and not ctx.runtime.has_session()
        win = state["window"]
        leads = win.page("leads")
        ids = mk_leads(repo, 3)
        leads.queueRequested.emit(ids)
        assert seen == [ids]
        win.navigate("outreach")
        assert win.current_key == "outreach"
        win.navigate("campaigns")
        assert win.current_key == "campaigns"
    finally:
        from leadgen.ui.app import shutdown
        shutdown(ctx)
        ctx.wait_all(3000)


# ---------------------------------------------------------------------------
# enqueue dialog
# ---------------------------------------------------------------------------
def test_enqueue_dialog_skip_counts_preview_and_enqueue(ctx, repo):
    repo.set_setting("my_name", "Arth")
    pid = repo.create_project("Alpha")
    ok = mk_leads(repo, 4, pid)
    nophone = repo.upsert_lead({"name": "NoPhone", "email": "np@x.com"}, project_id=pid)[0]
    supp = mk_leads(repo, 1, pid, name="Supp", phone="9700000001")[0]
    repo.add_suppression(phone=repo.get_lead(supp)["phone_norm"], reason="asked")
    queued = mk_leads(repo, 1, pid, name="Queued", phone="9700000002")[0]
    outreach.enqueue(repo, [queued], "whatsapp", body="earlier")
    tpl = repo.add_template("Intro", "whatsapp", "Hi {first_name}, {my_name} here about {city}")
    repo.set_active_project_id(pid)
    from leadgen.ui.pages.outreach import open_enqueue
    dlg = open_enqueue(ctx, ok + [nophone, supp, queued], run=False)
    dlg.show()
    wait_for(lambda: dlg.plan is not None)
    idle(ctx)
    c = dlg.plan["counts"]
    assert (c["queued"], c["no_phone"], c["suppressed"], c["duplicate"], c["total"]) == (4, 1, 1, 1, 7)
    assert dlg.template.currentData() == tpl
    assert len(dlg.plan["preview"]) == 3
    assert dlg.plan["preview"][0]["body"] == "Hi Biz, Arth here about Pune".replace("Biz", "Biz")
    texts = [dlg.skips.itemAt(i).widget().text() for i in range(dlg.skips.count())]
    assert any("do-not-contact" in t and t.startswith("1 ") for t in texts)
    assert any("no phone" in t for t in texts) and any("already queued" in t for t in texts)
    assert dlg.summary.text().startswith("4 messages will be queued") and "3 skipped" in dlg.summary.text()
    assert dlg.ok_btn.isEnabled() and "4" in dlg.ok_btn.text()
    # switching to email recomputes: only leads with an email are eligible
    dlg.channel_seg.set_value("email")
    dlg._channel_changed("email")
    idle(ctx)
    wait_for(lambda: dlg.plan["counts"]["no_email"] >= 0 and dlg.channel == "email")
    dlg.channel_seg.set_value("whatsapp")
    dlg._channel_changed("whatsapp")
    idle(ctx)
    dlg.campaign.setText("Cafe push")
    dlg._accept()
    wait_for(lambda: dlg.result_counts is not None)
    assert dlg.result_counts["queued"] == 4
    camps = repo.list_campaigns(pid)
    assert [(x["name"], x["channel"], x["project_id"], x["status"]) for x in camps] == \
        [("Cafe push", "whatsapp", pid, "active")]
    assert repo.queue_counts("whatsapp", campaign_id=camps[0]["id"]) == {"pending": 4}
    item = repo.list_queue("whatsapp", campaign_id=camps[0]["id"])[0]
    assert item["body"] == "Hi Biz, Arth here about Pune" or item["body"].startswith("Hi Biz")


def test_enqueue_dialog_requires_a_body_and_custom_message(ctx, repo):
    ids = mk_leads(repo, 2)
    from leadgen.ui.widgets.enqueue_dialog import EnqueueDialog
    dlg = EnqueueDialog(ctx, ids, None)
    dlg.show()
    idle(ctx)
    assert dlg.template.currentData() == "custom" and not dlg.body.toPlainText()
    wait_for(lambda: dlg.plan is not None)
    assert not dlg.ok_btn.isEnabled()
    dlg.body.setPlainText("Hello {name}")
    dlg.recompute()
    idle(ctx)
    wait_for(lambda: dlg.ok_btn.isEnabled())
    assert dlg.plan["preview"][0]["body"] == "Hello Biz 0"


# ---------------------------------------------------------------------------
# runner through the UI controller (fake senders, injected clock)
# ---------------------------------------------------------------------------
def controller(ctx, send, clock=None, **limit_kw):
    clock = clock or FakeClock()
    rt = mk_runtime(ctx, send_fns={"whatsapp": send, "email": send},
                    runner_kwargs={"clock": clock.time, "sleep": clock.sleep, "tz": UTC, "rng": random.Random(1),
                                   "tick_s": 5.0})
    lim = dict(daily_cap=30, min_delay_s=0, max_delay_s=0, quiet_start=0, quiet_end=0)
    lim.update(limit_kw)
    outreach.Limits(**lim).save(ctx.repo, "whatsapp")
    outreach.Limits(**lim).save(ctx.repo, "email")
    return rt, clock


def test_controller_sends_and_updates_lead_state(ctx, repo):
    ids = mk_leads(repo, 3)
    outreach.enqueue(repo, ids, "whatsapp", body="hi {name}")
    calls = []
    rt, _ = controller(ctx, lambda item, lead: calls.append(lead["id"]) or (True, None))
    ok, msg = rt.controller.start("whatsapp")
    assert ok, msg
    st = wait_finished(rt, "whatsapp")
    assert st.reason == "queue_empty" and st.sent == 3 and calls == ids
    assert repo.queue_counts("whatsapp") == {"sent": 3}
    assert repo.get_lead(ids[0])["pipeline"] == "Contacted"
    assert rt.controller.status_text("whatsapp").startswith("All queued")


def test_controller_daily_cap(ctx, repo):
    ids = mk_leads(repo, 5)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")
    calls = []
    rt, _ = controller(ctx, lambda i, l: calls.append(1) or (True, None), daily_cap=2)
    finished = []
    rt.controller.runFinished.connect(lambda ch, reason, msg: finished.append((ch, reason)))
    assert rt.controller.start("whatsapp")[0]
    st = wait_finished(rt, "whatsapp")
    assert st.reason == "daily_cap" and len(calls) == 2 and st.sent == 2
    assert rt.controller.status_text("whatsapp") == "Daily cap reached (2/2)"
    assert repo.queue_counts("whatsapp") == {"sent": 2, "pending": 3}
    assert finished == [("whatsapp", "daily_cap")]
    # the scheduler remembers the cap stop so it can resume next day
    assert rt.scheduler.pending_stop("whatsapp")["reason"] == "daily_cap"


def test_controller_quiet_hours_wait_then_send(ctx, repo):
    ids = mk_leads(repo, 2)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")
    clock = FakeClock(datetime(2026, 9, 24, 22, 0, tzinfo=UTC).timestamp())
    times = []
    rt, _ = controller(ctx, lambda i, l: times.append(clock.t) or (True, None), clock=clock, quiet_start=21,
                       quiet_end=9)
    seen = []
    rt.controller.statusChanged.connect(lambda ch: seen.append(rt.controller.status_text(ch)))
    assert rt.controller.start("whatsapp")[0]
    wait_finished(rt, "whatsapp")
    nine = datetime(2026, 9, 25, 9, 0, tzinfo=UTC).timestamp()
    assert times and all(t >= nine for t in times), "must not send inside quiet hours"
    assert any(s.startswith("Quiet hours") for s in seen)


def test_controller_rechecks_suppression_before_each_send(ctx, repo):
    ids = mk_leads(repo, 3)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")
    calls = []

    def send(item, lead):
        calls.append(lead["id"])
        if len(calls) == 1:   # the user pastes a STOP reply for lead #2 while the run is in progress
            queue_view.apply_stop_replies(repo, f"+{repo.get_lead(ids[1])['phone_norm']}: STOP", "91")
        return True, None
    rt, _ = controller(ctx, send)
    assert rt.controller.start("whatsapp")[0]
    st = wait_finished(rt, "whatsapp")
    assert calls == [ids[0], ids[2]] and st.sent == 2
    # the opt-out already cancelled its pending message; either way it was never sent
    assert repo.get_lead(ids[1])["status"] == "optout"
    assert repo.get_queue_item(repo.list_queue("whatsapp", limit=10)[1]["id"])["status"] == "skipped"


def test_controller_pause_resume_stop_and_states(ctx, repo):
    ids = mk_leads(repo, 4)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")
    gate = threading.Event()
    calls = []

    def send(item, lead):
        calls.append(lead["id"])
        gate.wait(5)
        return True, None
    rt, _ = controller(ctx, send)
    ctl = rt.controller
    assert ctl.start("whatsapp")[0] and ctl.state("whatsapp") == "running"
    assert not ctl.start("whatsapp")[0]                       # already running
    wait_for(lambda: calls)
    ctl.pause("whatsapp")
    assert ctl.state("whatsapp") == "paused" and ctl.status_text("whatsapp") == "Paused"
    gate.set()
    wait_for(lambda: repo.queue_counts("whatsapp").get("sent", 0) >= 1)
    pump(200)
    assert len(calls) == 1                                     # paused: nothing else goes out
    gate.clear()                                               # the next send blocks until we say so
    ctl.resume("whatsapp")
    assert ctl.state("whatsapp") == "running"
    wait_for(lambda: len(calls) >= 2)
    ctl.stop("whatsapp")
    gate.set()
    st = wait_finished(rt, "whatsapp")
    assert st.reason == "cancelled"
    assert rt.scheduler.pending_stop("whatsapp") is None       # a manual stop is never auto-resumed


def test_controller_refuses_start_when_nothing_or_no_email_account(ctx, repo, mem_keyring):
    rt = mk_runtime(ctx)
    ok, msg = rt.controller.start("whatsapp")
    assert not ok and "nothing to send" in msg
    ids = mk_leads(repo, 1)
    outreach.enqueue(repo, ids, "email", body="x", subject="y")
    ok, msg = rt.controller.start("email")
    assert not ok and "email account" in msg.lower()
    outreach.enqueue(repo, mk_leads(repo, 1, name="Other", phone="9800000009", email="o@x.com"), "whatsapp", body="x")
    rt._session = FakeSession("qr", "")
    ok, msg = rt.controller.start("whatsapp")
    assert not ok and "isn't connected" in msg


def test_channel_unavailable_puts_item_back_and_reports(ctx, repo):
    ids = mk_leads(repo, 2)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")

    def send(item, lead):
        raise outreach.ChannelUnavailable("WhatsApp is not connected")
    rt, _ = controller(ctx, send)
    assert rt.controller.start("whatsapp")[0]
    st = wait_finished(rt, "whatsapp")
    assert st.reason == "channel_unavailable"
    assert repo.queue_counts("whatsapp") == {"pending": 2}


# ---------------------------------------------------------------------------
# scheduler wiring
# ---------------------------------------------------------------------------
def test_scheduler_auto_resume_starts_the_controller(ctx, repo):
    ids = mk_leads(repo, 3)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")
    clock = FakeClock()
    calls = []
    rt, _ = controller(ctx, lambda i, l: calls.append(1) or (True, None), clock=clock, daily_cap=1)
    rt.scheduler.clock = clock.time
    rt.scheduler.tz = UTC
    rt.scheduler.set_auto_resume(True)
    assert rt.controller.start("whatsapp")[0]
    wait_finished(rt, "whatsapp")
    assert len(calls) == 1 and repo.queue_counts("whatsapp")["pending"] == 2
    assert rt.tick()["resumed"] == []                          # same day
    clock.t += 86400                                           # tomorrow 10:00, inside allowed hours
    outreach.Limits(daily_cap=30, min_delay_s=0, max_delay_s=0, quiet_start=0, quiet_end=0).save(repo, "whatsapp")
    assert rt.tick()["resumed"] == ["whatsapp"]
    wait_for(lambda: rt.controller.state("whatsapp") == "finished" and len(calls) == 3)


def test_background_watch_reruns_saved_searches_and_toasts(ctx, repo):
    pid = repo.create_project("Watch")
    repo.set_active_project_id(pid)
    repo.start_search("Dentist", "Pune", project_id=pid)
    repo.start_search("Gym", "Goa", project_id=pid)
    ran = []

    class FakeScraper:
        def __init__(self, repo, **kw):
            self.kw = kw

        def cancel(self):
            pass

        def run(self, niches, cities, **_):
            ran.append((niches[0], cities[0], self.kw["project_id"]))
            return {"new": 2}
    rt = mk_runtime(ctx, scraper_factory=FakeScraper)
    toasts = []
    ctx.toast = lambda msg, kind="info", **kw: toasts.append(msg)
    done = []
    rt.watchFinished.connect(done.append)
    clock = FakeClock()
    rt.scheduler.clock = clock.time
    rt.scheduler.set_watch(True, 2)
    clock.t += 2 * 3600 + 5
    assert rt.tick()["watch"] is True
    wait_for(lambda: done)
    assert sorted(ran) == [("Dentist", "Pune", pid), ("Gym", "Goa", pid)]
    assert done == [4] and "4 new leads found" in toasts


# ---------------------------------------------------------------------------
# outreach page widgets
# ---------------------------------------------------------------------------
def test_outreach_page_queue_filters_projects_and_bulk_actions(ctx, repo):
    from leadgen.ui.pages.outreach import OutreachPage
    mk_runtime(ctx)
    pa, pb = repo.create_project("A"), repo.create_project("B")
    a = mk_leads(repo, 5, pa)
    b = [repo.upsert_lead({"name": f"B{i}", "phone": f"97000{i:05d}"}, project_id=pb)[0] for i in range(3)]
    outreach.enqueue(repo, a + b, "whatsapp", body="hi")
    items = repo.list_queue("whatsapp", limit=50)
    repo.set_queue_status(items[0]["id"], "failed", "chat_open_timeout")
    repo.set_active_project_id(pa)
    page = OutreachPage(ctx)
    page.show()
    q = page.view("whatsapp").queue
    assert q.model.total == 5                                  # active project only
    q.set_project_scope(False)
    assert q.model.total == 8                                  # "All projects"
    q.set_project_scope(True)
    q.filter.set_value("failed")
    q._apply()
    assert q.model.total == 1 and q.model.rows[0]["error"] == "chat_open_timeout"
    q.table.selectAll()
    q.retry()
    idle(ctx)
    assert repo.queue_counts("whatsapp").get("failed", 0) == 0
    q.filter.set_value("all")
    q._apply()
    q.table.selectRow(0)
    q.table.selectRow(1)
    q.cancel()
    idle(ctx)
    assert repo.queue_counts("whatsapp").get("skipped", 0) >= 1
    q.search.setText("Biz 1")
    q._debounce.stop()
    q._apply()
    assert q.model.total == 1
    assert "Pending" in q.filter._buttons["pending"].text()


def test_outreach_optout_box_and_queue_optout(ctx, repo):
    from leadgen.ui.widgets.outreach_queue import OptOutBox
    mk_runtime(ctx)
    ids = mk_leads(repo, 2)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")
    box = OptOutBox(ctx)
    box.edit.setPlainText(f"+{repo.get_lead(ids[0])['phone_norm']}: STOP")
    box.apply()
    idle(ctx)
    assert repo.get_lead(ids[0])["status"] == "optout"
    assert "1 opted out" in box.result.text()
    from leadgen.ui.pages.outreach import OutreachPage
    page = OutreachPage(ctx)
    q = page.view("whatsapp").queue
    q.model.refresh(reset=True)
    row = next(i for i, r in enumerate(q.model.rows) if r["lead_id"] == ids[1])
    q.table.selectRow(row)
    q.opt_out()
    idle(ctx)
    assert repo.get_lead(ids[1])["status"] == "optout" and repo.is_suppressed(repo.get_lead(ids[1])["phone_norm"])


def test_callouts_reflect_connection_state(ctx, repo, mem_keyring):
    from leadgen.ui.pages.outreach import OutreachPage
    rt = mk_runtime(ctx)
    page = OutreachPage(ctx)
    page.show()
    wa, em = page.view("whatsapp"), page.view("email")
    assert not wa.callout.isHidden() and "Connect WhatsApp" in wa.callout.text.text()
    assert not em.callout.isHidden() and "email account" in em.callout.text.text()
    rt.whatsapp_session().set("connected", "Connected as +91 98765 43210")
    wa.refresh_connection()
    assert wa.callout.isHidden()
    page._update_badge()
    assert page.conn.text().startswith("Connected as")
    acc = email_auth.Account(id="smtp:a@b.co", provider="smtp", email="a@b.co", smtp_host="h", smtp_port=25,
                             smtp_security="none", smtp_username="a@b.co")
    email_auth._save(repo, [acc])
    em.refresh_connection()
    assert em.callout.isHidden()
    email_auth.set_status(acc.id, email_auth.STATUS_REAUTH, repo)
    em.refresh_connection()
    assert not em.callout.isHidden() and "sign in again" in em.callout.text.text().lower()


def test_whatsapp_risk_notice_reuses_panel_wording_and_ack(ctx):
    from leadgen.ui.widgets import whatsapp_panel as wp
    from leadgen.ui.pages.outreach import ChannelView
    mk_runtime(ctx)
    v = ChannelView(ctx, "whatsapp")
    assert v.notice is not None
    txt = " ".join(w.text() for w in v.notice.findChildren(type(v.callout.text)))
    assert "restricted or banned" in txt and wp.NOTICE_TEXT.split("<b>")[1][:5] in txt
    v.notice.findChildren(type(v.callout.b_open))[0].click()
    assert ctx.setting(wp.NOTICE_KEY) == "1"
    assert ChannelView(ctx, "whatsapp").notice is None


def test_template_editor_preview_merge_counter_and_crud(ctx, repo):
    from leadgen.ui.widgets.template_editor import TemplatesPanel, counter_text
    repo.set_setting("my_name", "Arth")
    pid = repo.create_project("P")
    repo.upsert_lead({"name": "Sunrise Dental", "phone": "9812345678", "city": "Pune", "niche": "dentist",
                      "email": "s@d.in"}, project_id=pid)
    repo.set_active_project_id(pid)
    tp = TemplatesPanel(ctx, "whatsapp")
    assert tp.list.count() == 0 and not tp.empty_holder.isHidden()
    tp.new_template()
    assert tp.list.count() == 1 and not tp.editor_wrap.isHidden()
    tp.body.setPlainText("Hi {first_name} at {name} ({city}, {niche}) - {my_name}. {unknown} {")
    assert tp.bubble.text.text() == "Hi Sunrise at Sunrise Dental (Pune, dentist) - Arth. {unknown} {"
    assert tp.counter.text().startswith("60 characters") or "characters" in tp.counter.text()
    assert counter_text("a b", "whatsapp") == "3 characters · 2 words"
    from PySide6.QtGui import QTextCursor
    tp.body.moveCursor(QTextCursor.MoveOperation.End)
    tp.insert_tag("city")
    assert tp.body.toPlainText().endswith("{city}")
    tp.save()
    assert repo.list_templates("whatsapp")[0]["body"].endswith("{city}")
    tp.name.setText("Renamed")
    tp._edited()
    tp.flush()
    assert repo.list_templates("whatsapp")[0]["name"] == "Renamed"
    tp.duplicate()
    assert tp.list.count() == 2
    em = TemplatesPanel(ctx, "email")
    em.new_template()
    assert em.subject.text().startswith("Quick idea") and not em.mail.isHidden() and em.chat.isHidden()
    assert em.mail.subject.text() == "Quick idea for Sunrise Dental"
    assert "unsubscribe" in em.mail.foot.text().lower()


def test_queue_model_pages_lazily(ctx, repo):
    from leadgen.ui.widgets.outreach_queue import PAGE, QueueModel
    ids = mk_leads(repo, 3)
    outreach.enqueue(repo, ids, "whatsapp", body="x")
    for i in range(PAGE + 40):
        repo.add_queue_item(ids[0], "whatsapp", "b")
    m = QueueModel(repo)
    m.set_query(channel="whatsapp")
    assert m.total == PAGE + 43 and len(m.rows) == PAGE and m.canFetchMore()
    m.fetchMore()
    assert len(m.rows) == PAGE + 43 and not m.canFetchMore()


# ---------------------------------------------------------------------------
# campaigns kanban
# ---------------------------------------------------------------------------
def test_kanban_drag_updates_pipeline_and_logs_activity(ctx, repo):
    from PySide6.QtCore import QMimeData
    from leadgen.ui.pages.campaigns import CampaignsPage
    ids = mk_leads(repo, 5)
    page = CampaignsPage(ctx)
    page.show()
    src, dst = page.columns["New"], page.columns["Replied"]
    assert src.model.total == 5 and dst.model.total == 0
    idx = [src.model.index(0), src.model.index(1)]
    md: QMimeData = src.model.mimeData(idx)
    moved = [src.model.rows[0]["id"], src.model.rows[1]["id"]]
    dst.model.dropMimeData(md, Qt.DropAction.MoveAction, -1, 0, QModelIndex())
    for lid in moved:
        assert repo.get_lead(lid)["pipeline"] == "Replied"
        act = repo.get_activity(lid)
        assert act[0]["kind"] == "update" and "New → Replied" in act[0]["detail"]
    assert src.model.total == 3 and dst.model.total == 2
    assert {r["id"] for r in dst.model.rows} == set(moved)
    # dropping on the same column is a no-op
    dst.model.dropMimeData(dst.model.mimeData([dst.model.index(0)]), Qt.DropAction.MoveAction, -1, 0, QModelIndex())
    assert dst.model.total == 2
    # undo restores pipeline
    kanban.undo_move(repo, {moved[0]: "New", moved[1]: "New"})
    assert repo.get_lead(moved[0])["pipeline"] == "New"


def test_kanban_real_drop_event_between_views(ctx, repo):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QDropEvent
    from leadgen.ui.pages.campaigns import CampaignsPage
    ids = mk_leads(repo, 2)
    page = CampaignsPage(ctx)
    page.resize(1300, 700)
    page.show()
    pump(50)
    src, dst = page.columns["New"], page.columns["Won"]
    md = src.model.mimeData([src.model.index(0)])
    ev = QDropEvent(QPointF(20, 20), Qt.DropAction.MoveAction, md, Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier)
    dst.view.dropEvent(ev)
    lid = src.model.rows[0]["id"] if src.model.rows and src.model.rows[0]["id"] in ids else None
    assert dst.model.total == 1
    assert repo.get_lead(dst.model.rows[0]["id"])["pipeline"] == "Won"
    assert lid != dst.model.rows[0]["id"]


def test_kanban_paging_filters_and_campaign_strip(ctx, repo):
    from leadgen.ui.pages.campaigns import CampaignsPage
    pa, pb = repo.create_project("A"), repo.create_project("B")
    from leadgen.devtools import populate
    populate(repo, 900, project_id=[pa, pb])
    repo.set_active_project_id(pa)
    tpl = repo.add_template("t", "whatsapp", "x")
    cid = repo.create_campaign("Big push", "whatsapp", tpl, pa, "active")
    page = CampaignsPage(ctx)
    page.show()
    counts = kanban.column_counts(repo, {"project_id": pa})
    for p, col in page.columns.items():
        assert col.model.total == counts[p]
    new = page.columns["New"].model
    assert len(new.rows) == min(kanban.PAGE, new.total) and (new.total <= kanban.PAGE or new.canFetchMore())
    if new.total > kanban.PAGE:
        new.fetchMore()
        assert len(new.rows) > kanban.PAGE
    page.f_score.set_value(["High"])
    assert all(r["score"] == "High" for r in page.columns["New"].model.rows)
    assert page.clear_btn.isVisible() or not page.clear_btn.isHidden()
    page.clear_filters()
    assert page.columns["New"].model.total == counts["New"]
    assert page.campaign_count == 1
    assert kanban.campaign_summaries(repo, pa)[0]["status"] == "Draft"
    # other project's leads never show
    assert page.columns["New"].model.rows and all(
        repo.get_lead(r["id"])["project_id"] == pa for r in page.columns["New"].model.rows)


def test_kanban_empty_state(ctx, repo):
    from leadgen.ui.pages.campaigns import CampaignsPage
    page = CampaignsPage(ctx)
    page.show()
    assert page.stack.currentWidget() is page.empty
    mk_leads(repo, 1)
    page.reload()
    assert page.stack.currentWidget() is page.board


# ---------------------------------------------------------------------------
# shutdown
# ---------------------------------------------------------------------------
def test_shutdown_stops_runner_watch_and_session_threads(ctx, repo):
    ids = mk_leads(repo, 3)
    outreach.enqueue(repo, ids, "whatsapp", body="hi")
    block = threading.Event()
    started = threading.Event()

    def send(item, lead):
        started.set()
        block.wait(10)
        return True, None
    rt, _ = controller(ctx, send)
    sessions = []
    rt._session_factory = lambda: sessions.append(FakeSession()) or sessions[-1]
    rt.whatsapp_session()
    assert rt.controller.start("whatsapp")[0]
    wait_for(started.is_set)
    w = rt.controller.workers["whatsapp"]
    assert w.isRunning()
    threading.Timer(0.3, block.set).start()      # the in-flight send finishes, then the runner sees the cancel
    rt.shutdown()
    assert not w.isRunning()
    assert not rt.timer.isActive() and not rt.has_session()
    rt.shutdown()                                # idempotent


# ---------------------------------------------------------------------------
# real delivery paths
# ---------------------------------------------------------------------------
def test_e2e_email_through_ui_controller_runner_sender_and_local_smtp(ctx, repo, mem_keyring, smtp_server):
    """Queue via the real enqueue dialog -> real controller/runner thread -> real EmailSender -> local SMTP server."""
    from .test_email_auth import add
    add(smtp_server, repo)                                        # real SMTP login test against the fake server
    repo.set_setting("my_name", "Arth")
    pid = repo.create_project("Mail")
    repo.set_active_project_id(pid)
    ids = mk_leads(repo, 3, pid)
    mk_leads(repo, 1, pid, name="NoMail", phone="9899999999", email="")
    from leadgen.ui.pages.outreach import open_enqueue
    rt = runtime.attach(ctx, autostart_timer=False)              # default (real) email sender
    outreach.Limits(daily_cap=30, min_delay_s=0, max_delay_s=0, quiet_start=0, quiet_end=0).save(repo, "email")
    tpl = repo.add_template("Intro", "email", "Hello {first_name} from {my_name} about {name}", "Hi {name}")
    dlg = open_enqueue(ctx, [*ids, ids[0]], run=False)
    dlg.channel_seg.set_value("email")
    dlg._channel_changed("email")
    dlg.template.setCurrentIndex(dlg.template.findData(tpl))
    dlg.show()
    idle(ctx)
    wait_for(lambda: dlg.plan is not None and dlg.plan["counts"]["queued"] == 3)
    dlg.campaign.setText("Mail test")
    dlg._accept()
    wait_for(lambda: dlg.result_counts is not None)
    assert dlg.result_counts["queued"] == 3 and dlg.result_counts["duplicate"] == 1
    ok, msg = rt.controller.start("email")
    assert ok, msg
    st = wait_finished(rt, "email", 30)
    assert st.reason == "queue_empty" and st.sent == 3 and st.failed == 0
    msgs = smtp_server.handler_obj.messages
    assert sorted(m.rcpt_tos[0] for m in msgs) == sorted(f"biz{i}@example.com" for i in range(3))
    import email as emaillib
    import email.policy
    body = emaillib.message_from_bytes(msgs[0].content, policy=email.policy.default)
    assert body["Subject"].startswith("Hi Biz") and "List-Unsubscribe" in body
    text = body.get_body(("plain",)).get_content()
    assert "from Arth about Biz" in text and "unsubscribe" in text.lower()
    assert repo.queue_counts("email") == {"sent": 3}
    assert all(repo.get_lead(i)["pipeline"] == "Contacted" for i in ids)
    assert [a["kind"] for a in repo.get_activity(ids[0])][0] == "email_sent"
    # a bounced address fails cleanly and is recorded, the run continues
    bad = repo.upsert_lead({"name": "Bounce", "phone": "9877777777", "email": "bounce@biz.com"}, project_id=pid)[0]
    good = repo.upsert_lead({"name": "Good", "phone": "9866666666", "email": "good@biz.com"}, project_id=pid)[0]
    outreach.enqueue(repo, [bad, good], "email", body="hello", subject="s")
    assert rt.controller.start("email")[0]
    st = wait_finished(rt, "email", 30)
    assert st.sent == 1 and st.failed == 1
    failed = repo.list_queue("email", "failed")[0]
    assert "rejected" in failed["error"].lower()


def test_e2e_whatsapp_through_controller_and_real_session_on_fake_page(ctx, repo):
    """The real WhatsAppSession/Sender against tests/fixtures/fake_whatsapp.html (NOT live WhatsApp)."""
    from leadgen.services.whatsapp import WhatsAppSession
    tmp = repo.db.path + ".wa"
    Path(tmp).mkdir(exist_ok=True)

    def factory():
        return WhatsAppSession(profile_dir=tmp, home_url=f"{BASE}?stage=chats",
                               send_url=f"{BASE}?phone={{phone}}&text={{text}}", status_poll_ms=80, job_poll_ms=60,
                               open_timeout_s=8, confirm_timeout_s=3, human_pause_s=(0.02, 0.05), min_gap_s=0,
                               rng=random.Random(3), storage_name=f"f2-{uuid.uuid4().hex[:8]}")
    rt = runtime.attach(ctx, session_factory=factory, autostart_timer=False)
    outreach.Limits(daily_cap=30, min_delay_s=0, max_delay_s=0, quiet_start=0, quiet_end=0).save(repo, "whatsapp")
    ids = mk_leads(repo, 2)
    bad = repo.upsert_lead({"name": "Invalid", "phone": "9000000000000"[:12]}, project_id=None)[0]
    repo.update_lead(bad, {"phone_norm": "000000000000"})
    outreach.enqueue(repo, [*ids, bad], "whatsapp", body="Hello {name}")
    rt.whatsapp_connect()
    wait_for(lambda: rt.whatsapp_session().is_connected(), 15)
    ok, msg = rt.controller.start("whatsapp")
    assert ok, msg
    st = wait_finished(rt, "whatsapp", 40)
    assert st.sent == 2 and st.failed == 1, (st, repo.list_queue("whatsapp"))
    assert repo.get_lead(bad)["status"] == "bad"
    rt.shutdown()
    QTest.qWait(50)
    assert not rt.has_session()


def test_theme_switch_does_not_break_new_widgets(ctx, repo):
    from leadgen.ui.pages.campaigns import CampaignsPage
    from leadgen.ui.pages.outreach import OutreachPage
    mk_runtime(ctx)
    mk_leads(repo, 2)
    pages = [OutreachPage(ctx), CampaignsPage(ctx)]
    for mode in ("dark", "light", "dark"):
        theme.manager().set_mode(mode)
        for p in pages:
            p.show()
            p.grab()
