"""Plan limits and feature gates in the engine (no UI): scraper quota, searches, messages, accounts, projects."""
import json

import pytest

from leadgen import entitlements as E
from leadgen.db.repo import Repo
from leadgen.services import (accounts, email_auth, enrichment, exporter, importer, outreach, preflight, scheduler,
                              usage_meter)

from .test_email_auth import mem_keyring  # noqa: F401  (fixture)
from .test_outreach import FakeSender, FakeTime, lim, mk_lead, runner
from .test_scraper_parsing import FakeDriver, U, mk, pages4


def plan(monkeypatch, limits=None, features=None, policy=None):
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"limits": limits or {}, "features": features or {},
                                              "policy": policy or {}}))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(E.ENV_VAR, raising=False)
    E.set_provider(None)


@pytest.fixture
def repo(tmp_path):
    r = Repo(tmp_path / "t.db")
    yield r
    r.close()


# ---------------------------------------------------------------- scraper quota
def test_scraper_stops_saving_at_the_daily_lead_quota(repo, monkeypatch):
    plan(monkeypatch, {"leads_per_day": 2})
    d = FakeDriver(pages4(), U)
    r = mk(repo, d).run(["photographers"], ["Bhopal"])
    assert r["new"] == 2 and repo.count_leads() == 2
    assert r["limit_reached"] == "leads_per_day" and r["error"] is None and not r["cancelled"]
    assert r["limit_message"].startswith("Your plan allows 2 new leads per day — you've used all of them. "
                                         "It resets at midnight.")
    assert d.quit_called and sum("/place/" in u for u in d.visited) == 2      # the 3rd place page was never opened
    assert usage_meter.meter_for(repo).used("leads_added") == 2
    r2 = mk(repo, FakeDriver(pages4(), U)).run(["photographers"], ["Bhopal"])   # same day again: nothing new
    assert r2["new"] == 0 and r2["limit_reached"] == "leads_per_day" and repo.count_leads() == 2


def test_duplicates_do_not_use_the_quota(repo, monkeypatch):
    repo.upsert_lead({"name": "Alpha", "phone": "089828 40562", "place_url": U[0]})
    plan(monkeypatch, {"leads_per_day": 2})
    r = mk(repo, FakeDriver(pages4(), U)).run(["photographers"], ["Bhopal"])
    assert r["new"] == 2 and r["duplicates"] >= 1 and repo.count_leads() == 3
    assert usage_meter.meter_for(repo).used("leads_added") == 2


def test_monthly_lead_quota(repo, monkeypatch):
    plan(monkeypatch, {"leads_per_month": 1, "leads_per_day": 50})
    r = mk(repo, FakeDriver(pages4(), U)).run(["photographers"], ["Bhopal"])
    assert r["new"] == 1 and r["limit_reached"] == "leads_per_month" and "1st of next month" in r["limit_message"]


def test_searches_per_day_stops_new_searches(repo, monkeypatch):
    plan(monkeypatch, {"searches_per_day": 1})
    d = FakeDriver(pages4(), U)
    r = mk(repo, d).run(["photographers", "florists"], ["Bhopal"])
    assert r["queries"] == 1 and r["limit_reached"] == "searches_per_day"
    assert r["limit_message"].startswith("Your plan allows 1 search per day — you've used all of it.")
    r2 = mk(repo, FakeDriver(pages4(), U)).run(["x"], ["y"])
    assert r2["queries"] == 0 and r2["limit_reached"] == "searches_per_day"
    plan(monkeypatch, {"searches_per_day": 0})
    r3 = mk(repo, FakeDriver(pages4(), U)).run(["x"], ["y"])
    assert r3["queries"] == 0 and r3["limit_reached"] == "searches_per_day"
    assert "doesn't include" in r3["limit_message"]


def test_unlimited_scrape_is_unchanged(repo):
    r = mk(repo, FakeDriver(pages4(), U)).run(["photographers"], ["Bhopal"])
    assert r["new"] == 4 and r["limit_reached"] is None


# ---------------------------------------------------------------- messages
def _queue(repo, n, channel="whatsapp"):
    ids = [mk_lead(repo, i) for i in range(n)]
    outreach.enqueue(repo, ids, channel, body="Hi {name}", history_days=0)
    return ids


def test_runner_stops_at_messages_per_day_and_resumes_next_day(repo, monkeypatch):
    plan(monkeypatch, {"messages_per_day": 2})
    _queue(repo, 5)
    ft = FakeTime()
    send = FakeSender(ft)
    ev = []
    r = runner(repo, ft, send, events=ev, limits=lim(min_delay_s=0, max_delay_s=0))
    r.run()
    assert len(send.calls) == 2 and r.finish_reason == "plan_limit" and r.stats.sent == 2
    assert "Your plan allows 2 messages per day" in r.finish_message and r.pause_code == "plan_limit"
    assert usage_meter.UsageMeter(repo, ft.time).used("messages_sent") == 2
    assert repo.queue_counts("whatsapp").get("pending") == 3                # untouched, not failed
    # same day, new run: still blocked, nothing double counted
    r2 = runner(repo, ft, send, limits=lim(min_delay_s=0, max_delay_s=0))
    r2.run()
    assert len(send.calls) == 2 and r2.finish_reason == "plan_limit"
    assert usage_meter.UsageMeter(repo, ft.time).used("messages_sent") == 2
    ft.t += 24 * 3600                                                        # tomorrow
    r3 = runner(repo, ft, send, limits=lim(min_delay_s=0, max_delay_s=0))
    r3.run()
    assert len(send.calls) == 4 and usage_meter.UsageMeter(repo, ft.time).used("messages_sent") == 2


def test_runner_can_wait_across_midnight_for_the_plan(repo, monkeypatch):
    plan(monkeypatch, {"messages_per_day": 1})
    _queue(repo, 3)
    ft = FakeTime()
    send = FakeSender(ft)
    r = runner(repo, ft, send, limits=lim(min_delay_s=0, max_delay_s=0), wait_across_days=True,
               max_wait_s=30 * 3600, tick_s=3600)
    r.max_messages = None
    # run a couple of steps by hand: after the first send the next step is a plan_limit wait until midnight
    assert r.run_once().kind == "sent"
    st = r.run_once()
    assert st.kind == "wait" and st.reason == "plan_limit" and 0 < st.wait_s <= 24 * 3600


def test_messages_are_counted_across_channels(repo, monkeypatch):
    plan(monkeypatch, {"messages_per_day": 2})
    ids = [mk_lead(repo, i) for i in range(4)]
    outreach.enqueue(repo, ids[:2], "whatsapp", body="Hi", history_days=0)
    outreach.enqueue(repo, ids[2:], "email", body="Hi", subject="S", history_days=0)
    ft = FakeTime()
    a = runner(repo, ft, FakeSender(ft), limits=lim(min_delay_s=0, max_delay_s=0), channel="whatsapp",
               max_messages=1)
    a.run()
    b = runner(repo, ft, FakeSender(ft), limits=lim(min_delay_s=0, max_delay_s=0), channel="email")
    b.run()
    assert a.stats.sent == 1 and b.stats.sent == 1 and b.finish_reason == "plan_limit"
    c = runner(repo, ft, FakeSender(ft), limits=lim(min_delay_s=0, max_delay_s=0), channel="whatsapp")
    c.run()
    assert c.stats.sent == 0 and c.finish_reason == "plan_limit"


def test_failed_sends_are_not_counted(repo, monkeypatch):
    plan(monkeypatch, {"messages_per_day": 5})
    _queue(repo, 2)
    ft = FakeTime()
    r = runner(repo, ft, FakeSender(ft, [(False, "invalid_number"), (True, None)]),
               limits=lim(min_delay_s=0, max_delay_s=0))
    r.run()
    assert usage_meter.UsageMeter(repo, ft.time).used("messages_sent") == 1


def test_enqueue_refuses_a_plan_without_messages_and_reports_overflow(repo, monkeypatch):
    ids = [mk_lead(repo, i) for i in range(4)]
    plan(monkeypatch, {"messages_per_day": 0})
    with pytest.raises(E.PlanLimitError) as ei:
        outreach.enqueue(repo, ids, "whatsapp", body="Hi", history_days=0)
    assert "doesn't include" in str(ei.value) and repo.queue_counts("whatsapp") == {}
    plan(monkeypatch, {"messages_per_day": 3})
    c = outreach.enqueue(repo, ids, "whatsapp", body="Hi", history_days=0)
    assert c["queued"] == 4 and outreach.plan_overflow_today(repo, c["queued"]) == 1
    plan(monkeypatch, {})
    assert outreach.plan_overflow_today(repo, 4) == 0


def test_preflight_honours_the_plan_allowance(repo, monkeypatch):
    plan(monkeypatch, {"messages_per_day": 3})
    repo.add_wa_account("Main")
    _queue(repo, 10)
    ft = FakeTime()
    pf = preflight.build_preflight(repo, "whatsapp", 0, clock=ft.time, limits=lim(),
                                   status_fn=lambda ch, i: "connected")
    assert pf.planned == 3 and pf.caps_remaining == 3 and any("plan allows 3" in w for w in pf.warnings)
    meter = usage_meter.UsageMeter(repo, ft.time)
    meter.add("messages_sent", 3)
    pf = preflight.build_preflight(repo, "whatsapp", 0, clock=ft.time, limits=lim(),
                                   status_fn=lambda ch, i: "connected")
    assert not pf.can_start and any("used all of them" in b for b in pf.blockers)


def test_scheduler_resumes_a_plan_limit_stop_next_day(repo):
    assert "plan_limit" in scheduler.RESUMABLE_REASONS


# ---------------------------------------------------------------- accounts / projects
def test_whatsapp_account_limit(repo, monkeypatch):
    plan(monkeypatch, {"whatsapp_accounts": 1})
    repo.add_wa_account("One")
    with pytest.raises(E.PlanLimitError) as ei:
        repo.add_wa_account("Two")
    assert str(ei.value) == "Your plan allows 1 WhatsApp account. Remove one to add another."
    assert len(repo.list_wa_accounts()) == 1
    plan(monkeypatch, {"whatsapp_accounts": 0})
    with pytest.raises(E.PlanLimitError, match="doesn't include WhatsApp"):
        repo.add_wa_account("x")


def test_email_account_limit_and_google_signin_gate(repo, monkeypatch, mem_keyring):  # noqa: F811
    plan(monkeypatch, {"email_accounts": 1}, {"google_signin": False})
    a = email_auth.smtp_add_account("a@example.com", "smtp.example.com", 465, "ssl", "", "pw", verify=False, repo=repo)
    assert a.email == "a@example.com"
    with pytest.raises(E.PlanLimitError, match="allows 1 email account"):
        email_auth.smtp_add_account("b@example.com", "smtp.example.com", 465, "ssl", "", "pw", verify=False, repo=repo)
    email_auth.smtp_add_account("a@example.com", "smtp.example.com", 465, "ssl", "", "pw2", verify=False, repo=repo)
    assert len(email_auth.list_accounts(repo)) == 1                      # re-adding the same account is fine
    with pytest.raises(E.PlanLimitError, match="Sign in with Google is not included"):
        email_auth.google_sign_in(open_browser=False, repo=repo, flow_factory=lambda c: 1 / 0)
    plan(monkeypatch, {"email_accounts": 0})
    with pytest.raises(E.PlanLimitError, match="doesn't include email"):
        email_auth.smtp_add_account("c@example.com", "smtp.example.com", 465, "ssl", "", "pw", verify=False, repo=repo)


def test_project_limit(repo, monkeypatch):
    plan(monkeypatch, {"projects": 2})
    repo.create_project("A")
    repo.create_project("B")
    with pytest.raises(E.PlanLimitError) as ei:
        repo.create_project("C")
    assert str(ei.value) == "Your plan allows 2 projects. Delete one to create another."
    assert len(repo.list_projects(include_archived=True)) == 2


def test_default_project_is_still_created_when_projects_are_blocked(repo, monkeypatch):
    plan(monkeypatch, {"projects": 0})
    assert isinstance(repo.ensure_default_project(), int)
    with pytest.raises(E.PlanLimitError):
        repo.create_project("More")


# ---------------------------------------------------------------- feature gates
def test_locked_features_are_refused_in_the_engine(repo, monkeypatch, tmp_path):
    plan(monkeypatch, features={k: False for k in E.FEATURE_KEYS})
    csv = tmp_path / "x.csv"
    csv.write_text("name,phone\nA,9812300000\n", encoding="utf-8")
    with pytest.raises(E.PlanLimitError, match="Import is not included"):
        importer.import_csv(csv, repo)
    with pytest.raises(E.PlanLimitError, match="Import is not included"):
        importer.import_xlsx(tmp_path / "none.xlsx", repo)
    with pytest.raises(E.PlanLimitError, match="Export is not included"):
        exporter.export_csv(tmp_path / "o.csv", repo=repo)
    with pytest.raises(E.PlanLimitError, match="Export is not included"):
        exporter.export_xlsx(tmp_path / "o.xlsx", repo=repo)
    with pytest.raises(E.PlanLimitError, match="Contact enrichment is not included"):
        enrichment.enrich_leads(repo, [1])
    with pytest.raises(E.PlanLimitError, match="Campaigns is not included"):
        repo.create_campaign("c", "whatsapp")
    sch = scheduler.Scheduler(repo)
    with pytest.raises(E.PlanLimitError, match="Schedules is not included"):
        sch.add_schedule(name="s", channel="whatsapp")
    assert sch.run_schedules(1.0) == []
    ok, why, _ = sch.run_now(1)
    assert not ok and "not included" in why
    assert not (tmp_path / "o.csv").exists()


def test_rotation_is_ignored_when_locked(repo, monkeypatch):
    repo.add_wa_account("A")
    repo.add_wa_account("B")
    pool = accounts.AccountPool.build(repo, "whatsapp", None, True, lambda c, i: "connected")
    assert pool.rotate and len(pool.accounts) == 2
    plan(monkeypatch, features={"rotation": False})
    pool = accounts.AccountPool.build(repo, "whatsapp", None, True, lambda c, i: "connected")
    assert not pool.rotate and len(pool.accounts) == 1


def test_features_unlocked_by_default_and_import_export_work(repo, tmp_path):
    csv = tmp_path / "x.csv"
    csv.write_text("name,phone\nA,9812300000\n", encoding="utf-8")
    assert importer.import_csv(csv, repo)["added"] == 1
    assert exporter.export_csv(tmp_path / "o.csv", repo=repo) == 1
    # imports are not counted against the lead quota
    assert usage_meter.meter_for(repo).used("leads_added") == 0
