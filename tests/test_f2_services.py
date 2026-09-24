"""Queue view helpers, enqueue dry-run parity, opt-out paste parsing and the scheduler (no Qt)."""
from datetime import datetime, timedelta, timezone

import pytest

from leadgen.services import outreach, queue_view
from leadgen.services.scheduler import Scheduler, saved_searches

UTC = timezone.utc
T0 = datetime(2026, 9, 24, 10, 0, 0, tzinfo=UTC).timestamp()


def mk(repo, i, **kw):
    d = {"name": f"Shop {i}", "phone": f"98123{i:05d}", "city": "Pune", "niche": "salon",
         "email": f"shop{i}@example.com"}
    d.update(kw)
    return repo.upsert_lead(d)[0]


# ---------------------------------------------------------------- queue view
def test_queue_query_filters_and_project(repo):
    p1 = repo.create_project("Alpha")
    p2 = repo.create_project("Beta")
    a = [repo.upsert_lead({"name": f"A{i}", "phone": f"98000{i:05d}"}, project_id=p1)[0] for i in range(3)]
    b = [repo.upsert_lead({"name": f"B{i}", "phone": f"97000{i:05d}"}, project_id=p2)[0] for i in range(2)]
    outreach.enqueue(repo, a + b, "whatsapp", body="hi {name}")
    ids = [r["id"] for r in queue_view.query_queue(repo, "whatsapp", project_id=p1)]
    assert len(ids) == 3
    assert queue_view.count_queue(repo, "whatsapp", project_id=p2) == 2
    assert queue_view.count_queue(repo, "whatsapp") == 5
    assert queue_view.count_queue(repo, "email") == 0
    assert queue_view.count_queue(repo, "whatsapp", text="B1") == 1
    assert queue_view.count_queue(repo, "whatsapp", text="%") == 0      # LIKE wildcards are escaped
    repo.set_queue_status(ids[0], "failed", "boom")
    assert queue_view.status_counts(repo, "whatsapp", project_id=p1) == {
        "pending": 2, "sending": 0, "sent": 0, "failed": 1, "skipped": 0, "needs_review": 0}
    rows = queue_view.query_queue(repo, "whatsapp", ["failed"], p1)
    assert [r["error"] for r in rows] == ["boom"] and rows[0]["lead_name"].startswith("A")


def test_bulk_retry_cancel_remove(repo):
    leads = [mk(repo, i) for i in range(4)]
    outreach.enqueue(repo, leads, "email", body="x", subject="s")
    items = [r["id"] for r in repo.list_queue("email")]
    repo.set_queue_status(items[0], "failed", "smtp")
    repo.set_queue_status(items[1], "sending")
    assert queue_view.retry_items(repo, items) == 1            # only failed/skipped move
    assert repo.get_queue_item(items[0])["status"] == "pending" and repo.get_queue_item(items[0])["error"] == ""
    assert queue_view.cancel_items(repo, items) == 3           # the sending one is untouched
    assert repo.get_queue_item(items[1])["status"] == "sending"
    assert repo.get_lead(leads[0])["status"] == "new"          # released back
    assert queue_view.remove_items(repo, items) == 3           # sending survives
    assert repo.get_queue_item(items[1]) is not None
    assert repo.get_queue_item(items[0]) is None


def test_plan_enqueue_matches_real_enqueue(repo):
    good = mk(repo, 1)
    nophone = mk(repo, 2, phone="", email="np@example.com")
    noemail = mk(repo, 3, email="")
    supp = mk(repo, 4)
    repo.add_suppression(phone=repo.get_lead(supp)["phone_norm"], reason="x")
    opt = mk(repo, 5)
    outreach.mark_opt_out(repo, opt, "stop")
    bad = mk(repo, 6)
    repo.update_lead(bad, {"status": "bad"})
    queued = mk(repo, 7)
    outreach.enqueue(repo, [queued], "whatsapp", body="hello")
    ids = [good, nophone, noemail, supp, opt, bad, queued, good, 99999]
    for channel in ("whatsapp", "email"):
        plan = queue_view.plan_enqueue(repo, ids, channel, body="Hi {first_name} from {my_name}", subject="Hello {name}")
        # dry-run wrote nothing
        assert repo.queue_counts(channel) == ({"pending": 1} if channel == "whatsapp" else {})
        real = outreach.enqueue(repo, ids, channel, body="Hi {first_name} from {my_name}", subject="Hello")
        assert plan["counts"] == real, channel
        assert len(plan["eligible"]) == real["queued"]
        assert len(plan["preview"]) <= 3
    wa = queue_view.plan_enqueue(repo, [good], "whatsapp", body="x")           # good is queued now
    assert wa["counts"]["duplicate"] == 1
    assert wa["counts"]["queued"] == 0


def test_plan_preview_merges_first_three(repo):
    repo.set_setting("my_name", "Arth")
    ids = [mk(repo, i, name=f"Biz {i}") for i in range(10)]
    plan = queue_view.plan_enqueue(repo, ids, "whatsapp", body="Hi {name}, {my_name}")
    assert [p["body"] for p in plan["preview"]] == ["Hi Biz 0, Arth", "Hi Biz 1, Arth", "Hi Biz 2, Arth"]
    assert plan["counts"]["queued"] == 10


def test_skip_lines_order_and_text():
    lines = queue_view.skip_lines({"duplicate": 2, "suppressed": 1, "no_phone": 0})
    assert [k for k, _, _ in lines] == ["suppressed", "duplicate"]
    assert lines[0][1] == 1 and "do-not-contact" in lines[0][2]


def test_apply_stop_replies(repo):
    a = mk(repo, 1, phone="98765 43210")
    b = mk(repo, 2, phone="9811122233", email="b@x.com")
    outreach.enqueue(repo, [a, b], "whatsapp", body="hi")
    text = ("[10:21, 24/09/2026] +91 98765 43210: STOP\n"
            "+91 98111 22233 - please unsubscribe me\n"
            "+91 90000 11111: thanks, sounds good\n"          # no opt-out word -> ignored
            "+91 77777 66666: stop messaging me\n"            # unknown number -> suppression only
            "someone@corp.com: unsubscribe\n\n")
    res = queue_view.apply_stop_replies(repo, text, "91")
    assert res["leads"] == 2 and res["added"] == 2 and res["ignored"] == 1
    assert repo.get_lead(a)["status"] == "optout" and repo.get_lead(b)["status"] == "optout"
    assert repo.queue_counts("whatsapp") == {"skipped": 2}
    assert repo.is_suppressed("917777766666") and repo.is_suppressed(email="someone@corp.com")
    assert not repo.is_suppressed("919000011111")
    again = queue_view.apply_stop_replies(repo, text, "91")             # idempotent
    assert again["added"] == 0


# ---------------------------------------------------------------- scheduler
class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def sched(repo, clock, **kw):
    calls = {"resume": [], "watch": 0}

    def resume(ch):
        calls["resume"].append(ch)
        return True

    def watch():
        calls["watch"] += 1
        return True
    return Scheduler(repo, clock, UTC, resume, watch, **kw), calls


def queue_pending(repo, n=2):
    outreach.enqueue(repo, [mk(repo, i) for i in range(n)], "whatsapp", body="x")


def test_auto_resume_next_day_after_cap(repo):
    clock = Clock()
    s, calls = sched(repo, clock)
    queue_pending(repo)
    s.note_finished("whatsapp", "daily_cap")
    assert s.tick()["resumed"] == []                      # opt-in only
    s.set_auto_resume(True)
    assert s.tick()["resumed"] == []                      # same local day
    clock.t = datetime(2026, 9, 25, 3, 0, tzinfo=UTC).timestamp()
    assert s.tick()["resumed"] == []                      # next day but inside quiet hours (21-09)
    clock.t = datetime(2026, 9, 25, 9, 30, tzinfo=UTC).timestamp()
    assert s.tick()["resumed"] == ["whatsapp"] and calls["resume"] == ["whatsapp"]
    assert s.pending_stop("whatsapp") is None
    assert s.tick()["resumed"] == []                      # only once


def test_auto_resume_ignores_manual_stop_and_empty_queue(repo):
    clock = Clock()
    s, calls = sched(repo, clock)
    s.set_auto_resume(True)
    queue_pending(repo)
    s.note_finished("whatsapp", "cancelled")              # user pressed Stop
    clock.t += 86400 * 2
    assert s.tick()["resumed"] == []
    s.note_finished("whatsapp", "daily_cap")
    repo.cancel_pending("whatsapp")                        # nothing left to send
    clock.t += 86400
    assert s.tick()["resumed"] == [] and calls["resume"] == []


def test_auto_resume_long_wait_needs_delay_and_allowed_hours(repo):
    clock = Clock(datetime(2026, 9, 24, 9, 30, tzinfo=UTC).timestamp())
    s, calls = sched(repo, clock)
    s.set_auto_resume(True)
    queue_pending(repo)
    s.note_finished("whatsapp", "scheduled")
    assert s.tick()["resumed"] == []
    clock.t += 61
    assert s.tick()["resumed"] == ["whatsapp"]


def test_resume_fn_false_keeps_flag_and_error_is_isolated(repo):
    clock = Clock()
    s = Scheduler(repo, clock, UTC, resume_fn=lambda ch: False)
    s.set_auto_resume(True)
    queue_pending(repo)
    s.note_finished("whatsapp", "daily_cap")
    clock.t += 86400
    assert s.tick()["resumed"] == [] and s.pending_stop("whatsapp") is not None

    def boom(ch):
        raise RuntimeError("x")
    s2 = Scheduler(repo, clock, UTC, resume_fn=boom)
    assert s2.tick()["resumed"] == []


def test_watch_interval(repo):
    clock = Clock()
    s, calls = sched(repo, clock)
    assert s.tick()["watch"] is False and s.next_watch_at() is None
    s.set_watch(True, 6)
    assert s.next_watch_at() == pytest.approx(T0 + 6 * 3600)
    clock.t = T0 + 5 * 3600
    assert s.tick()["watch"] is False
    clock.t = T0 + 6 * 3600 + 1
    assert s.tick()["watch"] is True and calls["watch"] == 1
    clock.t += 3600
    assert s.tick()["watch"] is False
    clock.t += 6 * 3600
    assert s.tick()["watch"] is True and calls["watch"] == 2
    s.set_watch(False)
    clock.t += 99 * 3600
    assert s.tick()["watch"] is False


def test_watch_busy_retries_next_tick_and_hours_clamped(repo):
    clock = Clock()
    state = {"ok": False}
    s = Scheduler(repo, clock, UTC, watch_fn=lambda: state["ok"])
    s.set_watch(True, 0)
    assert s.watch_hours == 1
    s.set_watch(True, 10**6)
    assert s.watch_hours == 24 * 14
    s.set_watch(True, 1)
    clock.t += 3601
    assert s.tick()["watch"] is False                     # fn said busy -> not marked
    state["ok"] = True
    clock.t += 60
    assert s.tick()["watch"] is True


def test_saved_searches_are_per_project_and_distinct(repo):
    p1 = repo.create_project("One")
    p2 = repo.create_project("Two")
    for n, c, p in (("Dentist", "Pune", p1), ("dentist", "PUNE", p1), ("Salon", "Delhi", p1), ("Gym", "Goa", p2)):
        repo.start_search(n, c, project_id=p)
    assert saved_searches(repo, p1) == [("Salon", "Delhi"), ("dentist", "PUNE")] or \
        saved_searches(repo, p1) == [("Salon", "Delhi"), ("Dentist", "Pune")]
    assert saved_searches(repo, p2) == [("Gym", "Goa")]
    assert len(saved_searches(repo, None)) == 3
