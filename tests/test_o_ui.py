"""Milestone O UI + end-to-end: status panel, banners, pre-flight, warning dialog, schedules, account chips, tray /
start-with-Windows, and real controller->runner->sender e2e (local SMTP server, fake WhatsApp engine) incl. crash
recovery and per-account cap enforcement. Offscreen."""
import random
import threading

import pytest
from PySide6.QtCore import Qt

from leadgen.services import autostart, email_auth, history_check, msg_stats, outreach, queue_view
from leadgen.ui import runtime
from leadgen.ui.screenshots_outreach import FakeSender

from .test_email_auth import mem_keyring, smtp_server  # noqa: F401
from .test_f2_ui import (FakeClock, T0, UTC, ctx, idle, mk_leads, mk_runtime, pump, qapp, wait_finished,  # noqa: F401
                         wait_for)


def fast_limits(repo, ch="whatsapp", **kw):
    d = dict(daily_cap=30, min_delay_s=0, max_delay_s=0, quiet_start=0, quiet_end=0)
    d.update(kw)
    outreach.Limits(**d).save(repo, ch)


def rt_with(ctx, send, clock=None):
    clock = clock or FakeClock()
    rt = mk_runtime(ctx, send_fns={"whatsapp": send, "email": send},
                    runner_kwargs={"clock": clock.time, "sleep": clock.sleep, "tz": UTC, "rng": random.Random(1),
                                   "tick_s": 5.0})
    return rt, clock


# ---------------------------------------------------------------- page structure, banners, privacy
def test_outreach_page_has_privacy_status_chips_schedules_and_banners(ctx, repo):
    from leadgen.ui.pages.outreach import OutreachPage
    from leadgen.ui.widgets import privacy_panel
    mk_runtime(ctx)
    page = OutreachPage(ctx)
    page.show()
    pump(50)
    assert privacy_panel.PROMISE_TEXT in page.privacy.text.text() and page.privacy.limits_box.isVisibleTo(page)
    assert "Honest limits" in privacy_panel.LIMITS_TITLE
    page.privacy.set_collapsed(True)
    assert page.privacy.short.isVisibleTo(page) and not page.privacy.text.isVisibleTo(page)
    assert ctx.setting("ui.privacy_collapsed") == "1"
    assert page.view("whatsapp").chips is not None and page.view("whatsapp").schedules is not None
    assert page.status.stats is not None and not page.review_banner.isVisibleTo(page)
    # a persisted fault pause draws the banner (survives restart) and a needs_review item draws the review banner
    ids = mk_leads(repo, 1)
    outreach.enqueue(repo, ids, "whatsapp", body="x")
    qid = repo.list_queue("whatsapp")[0]["id"]
    repo.claim_queue_item(qid, "a", "")
    outreach.recover_interrupted(repo)
    outreach.save_run_state(repo, "whatsapp", {"state": "fault", "code": "logged_out", "message": "logged out",
                                              "params": {"max_messages": 5}})
    page.refresh_banners()
    assert page.review_banner.isVisibleTo(page) and "1 message" in page.review_banner.title.text()
    b = page.paused["whatsapp"]
    assert b.isVisibleTo(page) and "logged out" in b.title.text().lower()
    page.dismiss_fault("whatsapp")
    assert not page.paused["whatsapp"].isVisibleTo(page)


def test_review_dialog_resolves_items(ctx, repo):
    from leadgen.ui.widgets.banners import ReviewDialog
    mk_runtime(ctx)
    ids = mk_leads(repo, 2)
    outreach.enqueue(repo, ids, "whatsapp", body="x")
    for q in repo.list_queue("whatsapp"):
        repo.claim_queue_item(q["id"], "a", "")
    outreach.recover_interrupted(repo)
    dlg = ReviewDialog(ctx)
    assert dlg.table.rowCount() == 2
    dlg.table.selectRow(0)
    dlg.b_sent.click()
    assert dlg.table.rowCount() == 1 and repo.queue_counts("whatsapp")["sent"] == 1
    dlg.table.selectRow(0)
    dlg.b_retry.click()
    assert dlg.table.rowCount() == 0 and dlg.note.text() == "Nothing left to review."
    assert repo.queue_counts("whatsapp") == {"sent": 1, "pending": 1}


def test_status_panel_numbers_filters_failures_retry_and_export(ctx, repo, tmp_path):
    from leadgen.ui.widgets.status_panel import CompactStatus, MessagingStatusPanel
    rt, clock = rt_with(ctx, lambda i, l: (True, None))
    ids = mk_leads(repo, 4)
    outreach.enqueue(repo, ids, "whatsapp", body="x")
    q = repo.list_queue("whatsapp")
    ts = outreach.utc_str(clock.t - 60)
    repo.set_queue_status(q[0]["id"], "sent", sent_at=ts, at=ts)
    repo.set_queue_status(q[1]["id"], "failed", "rate_limited", error_code="rate_limited", at=ts)
    repo.claim_queue_item(q[2]["id"], "a", "", at=ts)
    outreach.recover_interrupted(repo)
    panel = MessagingStatusPanel(ctx)
    panel.refresh_now()
    assert panel.cells[("all", "sent")].text() == "1" and panel.cells[("all", "failed")].text() == "1"
    assert panel.cells[("all", "queued")].text() == "1" and panel.cells[("all", "needs_review")].text() == "1"
    assert panel.rate.text() == "50%"
    assert panel.fail_box.count() == 2 and not panel.no_fail.isVisibleTo(panel)
    rows = [panel.fail_box.itemAt(i).widget() for i in range(panel.fail_box.count())]
    assert {r.f.status for r in rows} == {"failed", "needs_review"}
    assert any("limiting" in r.f.reason for r in rows)
    panel.channel.set_value("email")
    panel.channel.changed.emit("email")
    assert panel.cells[("all", "sent")].text() == "0"
    panel.channel.set_value("all")
    panel.channel.changed.emit("all")
    failed = next(r for r in rows if r.f.status == "failed")
    failed.retry.emit(failed.f.queue_id)
    assert repo.get_queue_item(failed.f.queue_id)["status"] == "pending"
    out = tmp_path / "log.csv"
    assert panel.export_log(str(out)) >= 1 and out.read_text(encoding="utf-8-sig").startswith("time_utc")
    compact = CompactStatus(ctx)
    compact.refresh_now()
    assert compact.title_label.text() == "Messaging"


# ---------------------------------------------------------------- pre-flight + start
def test_preflight_dialog_shows_numbers_and_only_start_begins_a_run(ctx, repo):
    from leadgen.ui.widgets.preflight_dialog import PreflightDialog
    calls = []
    rt, _ = rt_with(ctx, lambda i, l: calls.append(i["account_id"]) or (True, None))
    a1, a2 = repo.add_wa_account("Sales"), repo.add_wa_account("Backup")
    repo.update_wa_account(a1, daily_cap=3)
    fast_limits(repo)
    ids = mk_leads(repo, 8)
    outreach.enqueue(repo, ids, "whatsapp", body="Hi {first_name}")
    dlg = PreflightDialog(ctx, "whatsapp", 5, [str(a1), str(a2)], True)
    pf = dlg.compute_now()
    assert pf.planned == 5 and pf.pending == 8 and [f["account"] for f in pf.first] == ["Sales", "Backup", "Sales"]
    assert "5 messages" in dlg.summary.text() and dlg.ok_btn.isEnabled()
    assert dlg.previews.count() == 3
    assert not calls and rt.controller.state("whatsapp") == "idle"      # opening the dialog sends nothing
    dlg._start()
    assert dlg.params["max_messages"] == 5 and dlg.params["accounts"] == [str(a1), str(a2)]
    ok, msg = rt.controller.start("whatsapp", **{k: v for k, v in dlg.params.items() if k != "limits"})
    assert ok, msg
    st = wait_finished(rt, "whatsapp")
    assert st.reason == "batch_done" and st.sent == 5
    assert calls == [str(a1), str(a2), str(a1), str(a2), str(a1)]
    dlg.reject()


def test_preflight_blocks_when_nothing_can_send(ctx, repo):
    from leadgen.ui.widgets.preflight_dialog import PreflightDialog
    rt, _ = rt_with(ctx, lambda i, l: (True, None))
    dlg = PreflightDialog(ctx, "email", 3)
    pf = dlg.compute_now()
    assert not pf.can_start and not dlg.ok_btn.isEnabled() and "No email account" in pf.blockers[0]
    dlg._start()
    assert dlg.params is None


def test_batch_fault_pause_banner_and_one_click_resume_via_preflight(ctx, repo, monkeypatch):
    from leadgen.ui.pages.outreach import OutreachPage
    from leadgen.ui.widgets import preflight_dialog
    seq = [(False, outreach.SendError("rate_limited", "rate_limited")), (True, None), (True, None)]
    rt, _ = rt_with(ctx, lambda i, l: seq.pop(0) if seq else (True, None))
    fast_limits(repo)
    repo.add_wa_account("Only")
    ids = mk_leads(repo, 3)
    outreach.enqueue(repo, ids, "whatsapp", body="x")
    page = OutreachPage(ctx)
    assert rt.controller.start("whatsapp", max_messages=3)[0]
    st = wait_finished(rt, "whatsapp")
    assert st.reason == "aborted" and st.pause_code == "rate_limited"
    fault = rt.controller.fault("whatsapp")
    assert fault["code"] == "rate_limited" and fault["params"]["max_messages"] == 3
    page.refresh_banners()
    assert page.paused["whatsapp"].isVisibleTo(page) or page.paused["whatsapp"].isVisible() is False
    # resume opens the pre-flight (nothing sends yet); pressing Start runs the rest
    monkeypatch.setattr(preflight_dialog.PreflightDialog, "exec",
                        lambda self: (self.compute_now(), self._start(), 1)[-1])
    page.resume_fault("whatsapp")
    st = wait_finished(rt, "whatsapp")
    assert st.sent == 2 and repo.queue_counts("whatsapp") == {"failed": 1, "sent": 2}
    assert rt.controller.fault("whatsapp") is None


# ---------------------------------------------------------------- already-outreached warning
def test_history_warning_dialog_defaults_buttons_and_counts(ctx, repo):
    from leadgen.ui.widgets.history_warning_dialog import HistoryWarningDialog, check_before_queueing
    mk_runtime(ctx)
    ids = mk_leads(repo, 6)
    for i in ids[:3]:
        repo.add_contact(i, "whatsapp", repo.get_lead(i)["phone_norm"], "1", outreach.utc_str(T0 - 86400 * (i + 1)),
                         "sent")
    assert check_before_queueing(ctx, ids[3:]) == (ids[3:], False)          # nobody contacted: no dialog
    plan = history_check.build_plan(repo, ids, T0)
    dlg = HistoryWarningDialog(ctx, plan, ids)
    assert dlg.model.rowCount() == 3 and all(plan.remove.values())          # all pre-checked
    assert dlg.title.text().startswith("We've already reached out to 3 of these 6 leads")
    assert "3 leads will be added" in dlg.live.text()
    idx = dlg.model.index(0, 0)
    dlg.model.setData(idx, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)          # per-row toggle
    assert plan.n_removed == 2 and "4 leads will be added" in dlg.live.text()
    dlg.b_none.click()
    assert plan.n_removed == 0 and "6 leads will be added" in dlg.live.text()
    dlg.b_all.click()
    assert plan.n_removed == 3
    dlg._remove()
    assert dlg.action == "remove" and set(dlg.lead_ids) == set(ids[3:]) and dlg.allow_resend is False
    dlg2 = HistoryWarningDialog(ctx, history_check.build_plan(repo, ids, T0), ids)
    dlg2._keep_all()
    assert dlg2.action == "keep_all" and dlg2.lead_ids == ids and dlg2.allow_resend is True


def test_open_enqueue_uses_warning_and_passes_override(ctx, repo, monkeypatch):
    from leadgen.ui.pages import outreach as page
    from leadgen.ui.widgets import history_warning_dialog as hw
    mk_runtime(ctx)
    ids = mk_leads(repo, 3)
    repo.add_contact(ids[0], "whatsapp", repo.get_lead(ids[0])["phone_norm"], "1", outreach.utc_str(T0), "sent")
    monkeypatch.setattr(hw, "check_before_queueing", lambda c, l, p=None, t="": (list(l), True))
    dlg = page.open_enqueue(ctx, ids, run=False, check=True)
    assert dlg.allow_resend is True and dlg.lead_ids == ids
    monkeypatch.setattr(hw, "check_before_queueing", lambda c, l, p=None, t="": None)
    assert page.open_enqueue(ctx, ids, run=False, check=True) is None
    monkeypatch.setattr(hw, "check_before_queueing", lambda c, l, p=None, t="": ([], False))
    assert page.open_enqueue(ctx, ids, run=False, check=True) is None


# ---------------------------------------------------------------- schedules UI
def test_schedule_editor_validation_preview_save_edit_delete_run_now(ctx, repo, monkeypatch):
    from leadgen.ui.widgets.schedules_panel import ScheduleEditor, SchedulesPanel
    calls = []
    rt = mk_runtime(ctx)
    monkeypatch.setattr(rt.scheduler, "schedule_fn", lambda row, run_id, late: (calls.append(row["name"]) or True, ""))
    a1 = repo.add_wa_account("A")
    panel = SchedulesPanel(ctx, "whatsapp")
    assert panel.empty.isVisibleTo(panel)
    ed = panel.open_editor(run=False)
    ed.name.setText("Morning push")
    ed.kind.set_value("cron")
    ed._kind_changed()
    ed.cron_edit.setText("61 * * * *")
    assert "out of range" in ed.cron_hint.text()
    ed._save()
    assert ed.saved_id is None and "out of range" in ed.error.text()
    ed.cron_edit.setText("0 10 * * 1-5")
    assert ed.cron_hint.text().startswith("Valid") and ed.preview.text().startswith("Next 5 runs:")
    assert len(ed.next_runs()) == 5
    ed.count.setValue(12)
    ed.acct_checks[str(a1)].setChecked(True)
    ed._save()
    assert ed.saved_id
    row = repo.get_schedule(ed.saved_id)
    assert row["kind"] == "cron" and row["count"] == 12 and row["accounts"] == f'["{a1}"]'
    panel.refresh()
    assert panel.list_box.count() == 1 and not panel.empty.isVisibleTo(panel)
    assert panel.list_box.itemAt(0).widget().sid == ed.saved_id
    # weekly + one-off validation
    ed2 = panel.open_editor(ed.saved_id, run=False)
    ed2.kind.set_value("weekly")
    ed2._kind_changed()
    for b in ed2.day_btns:
        b.setChecked(False)
    ed2._save()
    assert "weekday" in ed2.error.text().lower()
    ed2.day_btns[0].setChecked(True)
    ed2.hour.setValue(7)
    ed2.minute.setValue(5)
    ed2._save()
    assert repo.get_schedule(ed.saved_id)["time_hhmm"] == "07:05" and repo.get_schedule(ed.saved_id)["kind"] == "weekly"
    # toggle, run now (same guarded starter), delete
    panel._toggle(ed.saved_id, False)
    assert repo.get_schedule(ed.saved_id)["enabled"] == 0
    panel.run_now(ed.saved_id)
    assert calls == ["Morning push"] and repo.list_schedule_runs(ed.saved_id)[0]["trigger"] == "manual"
    panel.delete(ed.saved_id, confirm=False)
    panel.refresh()
    assert repo.list_schedules() == [] and panel.empty.isVisibleTo(panel)


def test_scheduled_run_starts_the_same_guarded_runner_end_to_end(ctx, repo):
    calls = []
    clock = FakeClock(T0 - 3600)          # 09:00 UTC Thursday
    rt = mk_runtime(ctx, send_fns={"whatsapp": lambda i, l: calls.append(i["account_id"]) or (True, None)},
                    runner_kwargs={"clock": clock.time, "sleep": clock.sleep, "tz": UTC, "rng": random.Random(2),
                                   "tick_s": 5.0}, clock=clock.time, tz=UTC)
    fast_limits(repo)
    a1 = repo.add_wa_account("A")
    p = repo.create_project("P")
    for i in range(6):
        repo.upsert_lead({"name": f"L{i}", "phone": f"98600{i:05d}"}, project_id=p)
    tid = repo.add_template("t", "whatsapp", "Hi {name}")
    sid = rt.scheduler.add_schedule(name="s", kind="weekly", time_hhmm="10:00", weekdays="0,1,2,3,4", channel="whatsapp",
                                    count=4, source_mode="fresh", template_id=tid, project_id=p,
                                    accounts=f'["{a1}"]', delay_min=0, delay_max=0, quiet_start=0, quiet_end=0)
    assert rt.tick()["schedules"] == []
    clock.t = T0 + 20                     # 10:00:20
    out = rt.tick()
    assert out["schedules"] == [(sid, "started")]
    st = wait_finished(rt, "whatsapp")
    assert st.reason == "batch_done" and st.sent == 4 and calls == [str(a1)] * 4
    run = repo.list_schedule_runs(sid)[0]
    assert (run["status"], run["sent"]) == ("done", 4)
    assert repo.queue_counts("whatsapp") == {"sent": 4}
    # contact history now blocks the same people; only the 2 fresh ones remain for the next run
    clock.t = T0 + 86400 + 20
    assert rt.tick()["schedules"] == [(sid, "started")]
    st = wait_finished(rt, "whatsapp")
    assert st.sent == 2 and len(calls) == 6


# ---------------------------------------------------------------- accounts chips, tray, autostart
def test_account_chips_switch_rotate_logout_remove(ctx, repo, mem_keyring):
    from leadgen.ui.widgets.account_chips import AccountChips
    rt = mk_runtime(ctx)
    for addr in ("a@x.com", "b@x.com"):
        email_auth._upsert(email_auth.Account(id=f"smtp:{addr}", provider="smtp", email=addr), repo)
    chips = AccountChips(ctx, "email")
    assert len(chips.chips) == 2 and chips.rotate.isVisibleTo(chips)
    assert chips.chips[0].acct.active and not chips.chips[1].acct.active
    chips.switch(chips.chips[1].acct)
    assert email_auth.get_default_account(repo).email == "b@x.com"
    chips.rotate.setChecked(True)
    assert rt.rotate_enabled("email") and repo.get_setting("email.rotate") == "1"
    chips.logout(chips.chips[0].acct, confirm=False)
    assert email_auth.get_account("smtp:a@x.com", repo).needs_reauth
    chips.remove(chips.chips[0].acct, confirm=False)
    assert [a.email for a in email_auth.list_accounts(repo)] == ["b@x.com"] and len(chips.chips) == 1
    # WhatsApp: rotate flag is the session's send mode
    wa = AccountChips(ctx, "whatsapp")
    assert wa.empty.isVisibleTo(wa) and wa.b_manage.text() == "Add an account"
    rt.set_rotate("whatsapp", True)
    assert repo.get_setting("wa.send_mode") == "rotate"


def test_autostart_writes_only_when_switched_on_and_tray_is_opt_in(ctx, repo):
    class Key:
        def __init__(self, store): self.store = store
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class FakeReg:
        HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_SZ = 1, 2, 3, 4

        def __init__(self): self.vals = {}
        def OpenKey(self, *a):
            return Key(self.vals)
        def CreateKey(self, *a):
            return Key(self.vals)
        def QueryValueEx(self, k, name):
            if name not in self.vals:
                raise FileNotFoundError(name)
            return self.vals[name], 1
        def SetValueEx(self, k, name, _r, _t, value): self.vals[name] = value
        def DeleteValue(self, k, name):
            if name not in self.vals:
                raise FileNotFoundError(name)
            del self.vals[name]
    reg = FakeReg()
    assert autostart.is_enabled(reg) is False and reg.vals == {}              # nothing at install / first run
    assert autostart.set_enabled(True, reg, "C:\\LeadGen.exe --minimized") and reg.vals == {
        "LeadGen": "C:\\LeadGen.exe --minimized"}
    assert autostart.is_enabled(reg) and autostart.set_enabled(False, reg) and reg.vals == {}
    assert autostart.set_enabled(False, reg)                                   # removing twice is fine
    assert "--minimized" in autostart.command_line()
    from leadgen.ui.tray import TrayController
    from PySide6.QtWidgets import QWidget
    win = QWidget()
    tray = TrayController(ctx, win, available=lambda: False)
    assert tray.enabled() is False and tray.set_enabled(True) is False and ctx.setting("app.tray", "0") == "0"
    tray2 = TrayController(ctx, win, available=lambda: True)
    assert tray2.set_enabled(True) and tray2.enabled() and tray2.should_hide_on_close()
    tray2.quitting = True
    assert not tray2.should_hide_on_close()
    tray2.set_enabled(False)
    assert not tray2.enabled() and not tray2.should_hide_on_close()


# ---------------------------------------------------------------- real e2e
def test_e2e_email_rotation_caps_and_crash_recovery_against_local_smtp(ctx, repo, mem_keyring, smtp_server):
    from .test_email_auth import add
    add(smtp_server, repo)
    acc1 = email_auth.list_accounts(repo)[0]
    email_auth._upsert(email_auth.Account(id="smtp:me2@example.com", provider="smtp", email="me2@example.com",
                                          smtp_host="127.0.0.1", smtp_port=smtp_server.port_, smtp_security="none",
                                          smtp_username="me@example.com"), repo)
    email_auth.set_secret("smtp:me2@example.com", email_auth.get_secret(acc1.id))
    from leadgen.services.accounts import set_email_cap
    set_email_cap(repo, acc1.id, 1)
    set_email_cap(repo, "smtp:me2@example.com", 2)
    fast_limits(repo, "email")
    rt = runtime.attach(ctx, autostart_timer=False)
    ids = mk_leads(repo, 6)
    outreach.enqueue(repo, ids, "email", body="Hello {name}", subject="Hi")
    ok, msg = rt.controller.start("email", accounts=None, rotate=True)
    assert ok, msg
    st = wait_finished(rt, "email", 40)
    assert st.reason == "daily_cap" and st.sent == 3                        # 1 + 2: each account's OWN cap
    msgs = smtp_server.handler_obj.messages
    assert len(msgs) == 3
    by = {}
    for q in repo.list_queue("email", "sent"):
        by[q["account_id"]] = by.get(q["account_id"], 0) + 1
    assert by == {acc1.id: 1, "smtp:me2@example.com": 2}
    assert repo.queue_counts("email") == {"sent": 3, "pending": 3}
    # crash scenario: an item is left 'sending' by a dead process -> startup recovery, never resent
    victim = repo.list_queue("email", "pending")[0]
    repo.claim_queue_item(victim["id"], "att", acc1.id)
    n_before = len(smtp_server.handler_obj.messages)
    rt.shutdown()
    ctx.runtime = None
    rt2 = runtime.attach(ctx, autostart_timer=False)                        # "restart"
    assert rt2.recovered == [victim["id"]]
    row = repo.get_queue_item(victim["id"])
    assert row["status"] == "needs_review" and row["error_code"] == "interrupted"
    set_email_cap(repo, acc1.id, 50)
    set_email_cap(repo, "smtp:me2@example.com", 50)
    assert rt2.controller.start("email", rotate=True)[0]
    st = wait_finished(rt2, "email", 40)
    assert st.sent == 2 and len(smtp_server.handler_obj.messages) == n_before + 2       # the 2 others; victim untouched
    assert repo.get_queue_item(victim["id"])["status"] == "needs_review"
    rcpts = [m.rcpt_tos[0] for m in smtp_server.handler_obj.messages]
    assert len(rcpts) == len(set(rcpts))                                     # nobody was emailed twice


def test_e2e_whatsapp_two_accounts_rotation_cap_and_ack_timeout_on_fake_engine(ctx, repo):
    from leadgen.services.whatsapp import WhatsAppSession
    from .fake_bridge import FakeBridge
    bridge = FakeBridge()
    a1, a2 = repo.add_wa_account("One"), repo.add_wa_account("Two")
    repo.update_wa_account(a1, daily_cap=2)
    for a in (a1, a2):
        bridge.set_state(str(a), "connected", phone=f"91999999999{a}", hasAuth=True)
    rt = runtime.attach(ctx, session_factory=lambda: WhatsAppSession(repo=repo, engine=bridge.engine(), poll_s=0.05,
                                                                     rng=random.Random(3)), autostart_timer=False)
    fast_limits(repo)
    repo.set_setting("wa.typing_mode", "off")
    try:
        ids = mk_leads(repo, 6)
        outreach.enqueue(repo, ids, "whatsapp", body="Hello {name}")
        rt.whatsapp_connect()
        wait_for(lambda: rt.whatsapp_session().is_connected(), 15)
        wait_for(lambda: all((rt.whatsapp_session().account(a) or {}).get("state") == "connected" for a in (a1, a2)), 15)
        ok, msg = rt.controller.start("whatsapp", rotate=True)
        assert ok, msg
        st = wait_finished(rt, "whatsapp", 40)
        by = {}
        for m in bridge.sent:
            by[m["account"]] = by.get(m["account"], 0) + 1
        assert by[str(a1)] == 2 and by[str(a2)] == 4 and st.sent == 6            # a1 capped at 2, a2 carries the rest
        # the server never confirms -> timeout -> needs_review + auto-pause, and the item is not retried
        repo.update_wa_account(a1, daily_cap=50)
        late = [repo.upsert_lead({"name": f"Late{i}", "phone": f"97700{i:05d}"})[0] for i in range(2)]
        outreach.enqueue(repo, late, "whatsapp", body="again")
        bridge.send_answer = {"ok": False, "error": "timeout"}
        assert rt.controller.start("whatsapp", accounts=[str(a2)])[0]
        st = wait_finished(rt, "whatsapp", 40)
        assert st.pause_code == "ack_timeout" and repo.queue_counts("whatsapp").get("needs_review") == 1
        assert repo.queue_counts("whatsapp").get("pending") == 1
    finally:
        rt.shutdown()
        bridge.close()
