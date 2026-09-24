import random
from datetime import datetime, timedelta, timezone

import pytest

from leadgen.services import outreach
from leadgen.services.outreach import (ChannelUnavailable, Limits, OutreachRunner, enqueue, looks_like_opt_out,
                                       mark_opt_out, merge_template, utc_str)

UTC = timezone.utc
T0 = datetime(2026, 9, 24, 10, 0, 0, tzinfo=UTC).timestamp()  # Thursday 10:00 UTC


class FakeTime:
    def __init__(self, start: float = T0) -> None:
        self.t = float(start)
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        assert s >= 0
        self.sleeps.append(s)
        self.t += s


class FakeSender:
    """send_fn double: results is a list of (ok, err) consumed in order (default ok)."""

    def __init__(self, ft: FakeTime, results=None) -> None:
        self.ft = ft
        self.results = list(results or [])
        self.calls: list[tuple[float, dict, dict]] = []

    def __call__(self, item, lead):
        self.calls.append((self.ft.t, item, lead))
        r = self.results.pop(0) if self.results else (True, None)
        if isinstance(r, BaseException):
            raise r
        return r


def lim(**kw) -> Limits:
    base = dict(daily_cap=30, min_delay_s=45, max_delay_s=120, quiet_start=21, quiet_end=9, warmup=False,
                stop_after_consecutive_failures=3)
    base.update(kw)
    return Limits(**base)


def mk_lead(repo, i: int, **kw) -> int:
    d = {"name": f"Shop {i} Ltd", "phone": f"98123{i:05d}", "city": "Pune", "niche": "salon",
         "email": f"shop{i}@example.com"}
    d.update(kw)
    lid, _ = repo.upsert_lead(d)
    return lid


def runner(repo, ft, send, channel="whatsapp", events=None, **kw):
    limits = kw.pop("limits", lim())
    return OutreachRunner(repo, channel, send, limits, clock=ft.time, sleep=ft.sleep,
                          on_event=(lambda n, p: events.append((n, p))) if events is not None else None,
                          rng=random.Random(7), tz=UTC, **kw)


def names(events):
    return [n for n, _ in events]


# ---------------------------------------------------------------- merge_template
def test_merge_all_tags():
    lead = {"name": "Glow Beauty Salon", "city": "Pune", "niche": "salon"}
    s = {"my_name": "Arth", "my_signature": "- Arth, WebStudio"}
    out = merge_template("Hi {first_name} ({name}) in {city}, {niche}? {my_name}\n{my_signature}", lead, s)
    assert out == "Hi Glow (Glow Beauty Salon) in Pune, salon? Arth\n- Arth, WebStudio"


def test_merge_unknown_and_literal_braces_untouched():
    out = merge_template("Hi {name} {unknown} {} { name } {1abc}", {"name": "A"}, {})
    assert out == "Hi A {unknown} {} { name } {1abc}"


def test_merge_missing_fields_are_blank_and_safe():
    assert merge_template("Hi {first_name}, {city}!{my_name}", {}, None) == "Hi , !"
    assert merge_template("Hi {name}", None) == "Hi "
    assert merge_template("Hi {name}", {"name": None}) == "Hi "
    assert merge_template("", {"name": "x"}) == ""


def test_merge_with_sqlite_row(repo):
    lid = mk_lead(repo, 1, name="  Zen Spa  ")
    assert merge_template("{first_name}|{name}|{city}", repo.get_lead(lid)) == "Zen|Zen Spa|Pune"


def test_sender_from_settings(repo):
    repo.set_setting("my_name", "Arth")
    repo.set_setting("signature", "sig")
    assert outreach.sender_from_settings(repo) == {"my_name": "Arth", "my_signature": "sig"}


def test_opt_out_keywords():
    assert looks_like_opt_out("Please STOP messaging")
    assert looks_like_opt_out("unsubscribe")
    assert looks_like_opt_out("remove me from list")
    assert not looks_like_opt_out("unstoppable growth")
    assert not looks_like_opt_out("")
    assert not looks_like_opt_out("Sounds good, send details")


# ---------------------------------------------------------------- limits
def test_limits_defaults_and_roundtrip(repo):
    wa = Limits.load(repo, "whatsapp")
    assert (wa.daily_cap, wa.min_delay_s, wa.max_delay_s) == (30, 45, 120)
    em = Limits.load(repo, "email")
    assert (em.daily_cap, em.min_delay_s, em.max_delay_s) == (40, 20, 60)
    wa.daily_cap, wa.warmup, wa.quiet_start, wa.quiet_end = 12, True, 22, 7
    wa.save(repo, "whatsapp")
    again = Limits.load(repo, "whatsapp")
    assert (again.daily_cap, again.warmup, again.quiet_start, again.quiet_end) == (12, True, 22, 7)
    assert Limits.load(repo, "email").daily_cap == 40  # per channel


def test_limits_normalize_bad_values(repo):
    repo.set_setting("limits.whatsapp", '{"daily_cap": "abc", "min_delay_s": 90, "max_delay_s": 10, '
                                        '"quiet_start": 30, "warmup": "true", "bogus": 1}')
    lm = Limits.load(repo, "whatsapp")
    assert lm.daily_cap == 30 and lm.min_delay_s == 90 and lm.max_delay_s == 90
    assert lm.quiet_start == 23 and lm.warmup is True
    repo.set_setting("limits.whatsapp", "not json")
    assert Limits.load(repo, "whatsapp").daily_cap == 30


def test_warmup_ramp_and_quiet_hours_math():
    lm = lim(daily_cap=18, warmup=True, warmup_start=5, warmup_step=5)
    assert [lm.cap_for_day(d) for d in (1, 2, 3, 4, 5)] == [5, 10, 15, 18, 18]
    assert lim(warmup=False, daily_cap=18).cap_for_day(1) == 18
    q = lim(quiet_start=21, quiet_end=9)
    assert [h for h in range(24) if q.in_quiet_hours(h)] == [0, 1, 2, 3, 4, 5, 6, 7, 8, 21, 22, 23]
    q2 = lim(quiet_start=13, quiet_end=15)
    assert [h for h in range(24) if q2.in_quiet_hours(h)] == [13, 14]
    assert not any(lim(quiet_start=5, quiet_end=5).in_quiet_hours(h) for h in range(24))


# ---------------------------------------------------------------- enqueue
def test_enqueue_counts_and_skips(repo):
    ok1 = mk_lead(repo, 1)
    ok2 = mk_lead(repo, 2)
    nophone, _ = repo.upsert_lead({"name": "No Phone", "city": "Pune", "email": "np@example.com"})
    supp = mk_lead(repo, 4)
    repo.add_suppression(phone=repo.get_lead(supp)["phone_norm"], reason="asked")
    opted = mk_lead(repo, 5, status="optout")
    bad = mk_lead(repo, 6, status="bad")
    supp_email = mk_lead(repo, 7, email="Blocked@Example.com")
    repo.add_suppression(email="blocked@example.com")
    c = enqueue(repo, [ok1, ok2, nophone, supp, opted, bad, supp_email, 99999, ok1], "whatsapp",
                body="Hi {first_name} from {city}", sender={"my_name": "A"})
    assert c == {"queued": 2, "duplicate": 1, "recently_contacted": 0, "suppressed": 2, "no_phone": 1, "no_email": 0, "opted_out": 1,
                 "bad": 1, "missing": 1, "total": 9}
    items = repo.list_queue("whatsapp")
    assert [i["lead_id"] for i in items] == [ok1, ok2]
    assert items[0]["body"] == "Hi Shop from Pune" and items[0]["status"] == "pending"
    assert repo.get_lead(ok1)["status"] == "queued"
    # enqueue again: all duplicates
    c2 = enqueue(repo, [ok1, ok2], "whatsapp", body="x")
    assert c2["duplicate"] == 2 and c2["queued"] == 0


def test_enqueue_email_requires_email_and_template(repo):
    a = mk_lead(repo, 1)
    b = mk_lead(repo, 2, email="")
    tid = repo.add_template("Intro", "email", "Hello {name}", subject="For {city}")
    c = enqueue(repo, [a, b], "email", template_id=tid, campaign_id=None)
    assert c["queued"] == 1 and c["no_email"] == 1
    it = repo.list_queue("email")[0]
    assert (it["body"], it["subject"], it["template_id"]) == ("Hello Shop 1 Ltd", "For Pune", tid)
    wa_tid = repo.add_template("WA", "whatsapp", "yo")
    with pytest.raises(ValueError):
        enqueue(repo, [a], "email", template_id=wa_tid)
    with pytest.raises(ValueError):
        enqueue(repo, [a], "email", body="   ")
    with pytest.raises(ValueError):
        enqueue(repo, [a], "sms", body="x")
    with pytest.raises(ValueError):
        enqueue(repo, [a], "email", template_id=424242)


def test_enqueue_dedupes_sent_unless_allow_resend(repo):
    a = mk_lead(repo, 1)
    enqueue(repo, [a], "whatsapp", body="one")
    item = repo.list_queue("whatsapp")[0]
    repo.set_queue_status(item["id"], "sent", sent_at=utc_str(T0))
    assert enqueue(repo, [a], "whatsapp", body="two", now=T0)["recently_contacted"] == 1
    assert enqueue(repo, [a], "whatsapp", body="two", now=T0 + 40 * 86400)["queued"] == 1      # outside the window
    repo.cancel_pending("whatsapp")
    assert enqueue(repo, [a], "whatsapp", body="two", allow_resend=True, now=T0)["queued"] == 1
    # a failed/skipped earlier item does not block re-queueing
    b = mk_lead(repo, 2)
    enqueue(repo, [b], "whatsapp", body="x")
    bi = [i for i in repo.list_queue("whatsapp") if i["lead_id"] == b][0]
    repo.set_queue_status(bi["id"], "failed", "boom")
    assert enqueue(repo, [b], "whatsapp", body="x")["queued"] == 1


def test_enqueue_schedule_start_formats(repo):
    a, b, c = mk_lead(repo, 1), mk_lead(repo, 2), mk_lead(repo, 3)
    enqueue(repo, [a], "whatsapp", body="x", schedule_start=T0 + 60)
    enqueue(repo, [b], "whatsapp", body="x", schedule_start=datetime(2026, 9, 24, 12, 0, tzinfo=UTC))
    enqueue(repo, [c], "whatsapp", body="x", schedule_start="2026-09-24T13:00:00")
    got = {i["lead_id"]: i["scheduled_at"] for i in repo.list_queue("whatsapp")}
    assert got == {a: "2026-09-24 10:01:00", b: "2026-09-24 12:00:00", c: "2026-09-24 13:00:00"}
    with pytest.raises(ValueError):
        enqueue(repo, [a], "email", body="x", schedule_start="garbage")


def test_mark_opt_out(repo):
    a = mk_lead(repo, 1)
    enqueue(repo, [a], "whatsapp", body="x")
    enqueue(repo, [a], "email", body="x")
    assert mark_opt_out(repo, a, "replied STOP")
    lead = repo.get_lead(a)
    assert lead["status"] == "optout"
    assert repo.is_suppressed(lead["phone_norm"]) and repo.is_suppressed(email=lead["email"])
    assert {i["status"] for i in repo.list_queue()} == {"skipped"}
    assert repo.get_activity(a)[0]["kind"] == "optout"
    assert mark_opt_out(repo, 99999) is False
    # already-suppressed phone does not block adding the email
    b = mk_lead(repo, 2)
    repo.add_suppression(phone=repo.get_lead(b)["phone_norm"])
    mark_opt_out(repo, b)
    assert repo.is_suppressed(email=repo.get_lead(b)["email"])


# ---------------------------------------------------------------- repo queue helpers
def test_repo_queue_helpers(repo):
    a, b = mk_lead(repo, 1), mk_lead(repo, 2)
    i1 = repo.add_queue_item(a, "whatsapp", "x")
    i2 = repo.add_queue_item(b, "whatsapp", "y", scheduled_at="2026-09-24 09:00:00")
    i3 = repo.add_queue_item(b, "email", "z", scheduled_at="2030-01-01 00:00:00")
    assert repo.next_due_queue_item("whatsapp", "2026-09-24 10:00:00")["id"] == i1  # NULL = asap first
    assert repo.claim_queue_item(i1) and not repo.claim_queue_item(i1)
    assert repo.next_due_queue_item("whatsapp", "2026-09-24 10:00:00")["id"] == i2
    assert repo.next_due_queue_item("email", "2026-09-24 10:00:00") is None
    assert repo.next_scheduled_at("email") == "2030-01-01 00:00:00"
    assert repo.queue_counts("whatsapp") == {"sending": 1, "pending": 1}
    assert repo.interrupted_to_review("whatsapp", "interrupted") == [i1]
    assert repo.get_queue_item(i1)["status"] == "needs_review"
    assert repo.cancel_pending("whatsapp") == 1
    assert repo.get_queue_item(i2)["error"] == "cancelled"
    assert repo.get_queue_item(i3)["status"] == "pending"
    repo.set_queue_status(i3, "sent", sent_at="2026-09-24 10:00:05")
    assert repo.count_sent_between("email", "2026-09-24 00:00:00", "2026-09-25 00:00:00") == 1
    assert repo.last_sent_at("email") == "2026-09-24 10:00:05"
    assert repo.sent_hours("email", "2026-09-25 00:00:00") == ["2026-09-24 10"]
    assert repo.lead_sent_since(b, "email", "2026-09-24 10:00:00")
    assert not repo.lead_sent_since(b, "email", "2026-09-24 11:00:00")
    assert repo.has_queue_item(b, "email") and not repo.has_queue_item(a, "email")


# ---------------------------------------------------------------- runner: happy path
def test_runner_sends_all_with_randomized_delays_and_updates(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(3)]
    repo.update_lead(ids[2], {"pipeline": "Replied"})  # will be skipped as closed
    repo.update_lead(ids[2], {"pipeline": "New"})
    enqueue(repo, ids, "whatsapp", body="Hi {first_name}")
    send = FakeSender(ft)
    ev = []
    r = runner(repo, ft, send, events=ev)
    stats = r.run()
    assert (stats.sent, stats.failed, stats.skipped) == (3, 0, 0)
    assert r.finish_reason == "queue_empty"
    times = [c[0] for c in send.calls]
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert all(45 <= g <= 120 for g in gaps), gaps
    assert len(set(round(g, 3) for g in gaps)) == len(gaps)  # randomized
    assert send.calls[0][1]["body"] == "Hi Shop" and send.calls[0][2]["phone_norm"] == "919812300000"
    assert names(ev)[0] == "started" and names(ev)[-1] == "finished"
    assert names(ev).count("sent") == 3
    waits = [p for n, p in ev if n == "waiting"]
    assert len(waits) == 2 and all(p["reason"] == "delay" and 45 <= p["seconds"] <= 120 for p in waits)
    for lid in ids:
        lead = repo.get_lead(lid)
        assert (lead["status"], lead["pipeline"]) == ("sent", "Contacted")
        assert lead["last_contacted"]
        assert repo.get_activity(lid)[0]["kind"] == "whatsapp_sent"
    for it in repo.list_queue("whatsapp"):
        assert it["status"] == "sent" and it["sent_at"] and it["error"] == ""
    # sent_at comes from the injected clock
    assert repo.list_queue("whatsapp")[0]["sent_at"] == utc_str(times[0])


def test_runner_does_not_downgrade_pipeline(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1, pipeline="Contacted")
    enqueue(repo, [a], "whatsapp", body="x")
    runner(repo, ft, FakeSender(ft)).run()
    assert repo.get_lead(a)["pipeline"] == "Contacted"


def test_runner_email_channel(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    enqueue(repo, [a], "email", body="Hello", subject="Hi {name}")
    send = FakeSender(ft)
    r = runner(repo, ft, send, channel="email", limits=Limits.defaults("email"))
    r.run()
    assert send.calls[0][1]["subject"] == "Hi Shop 1 Ltd"
    assert repo.get_activity(a)[0]["kind"] == "email_sent"


def test_runner_orders_by_scheduled_at(repo):
    ft = FakeTime()
    a, b, c = mk_lead(repo, 1), mk_lead(repo, 2), mk_lead(repo, 3)
    repo.add_queue_item(a, "whatsapp", "a", scheduled_at="2026-09-24 09:30:00")
    repo.add_queue_item(b, "whatsapp", "b", scheduled_at="2026-09-24 09:00:00")
    repo.add_queue_item(c, "whatsapp", "c", scheduled_at="2026-09-24 09:45:00")
    send = FakeSender(ft)
    runner(repo, ft, send).run()
    assert [x[1]["body"] for x in send.calls] == ["b", "a", "c"]


# ---------------------------------------------------------------- daily cap / warm-up
def test_daily_cap_stops_then_resumes_next_day(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(4)]
    enqueue(repo, ids, "whatsapp", body="x")
    send = FakeSender(ft)
    r = runner(repo, ft, send, limits=lim(daily_cap=2))
    r.run()
    assert r.finish_reason == "daily_cap" and "Daily limit" in r.finish_message
    assert len(send.calls) == 2
    assert repo.queue_counts("whatsapp") == {"sent": 2, "pending": 2}
    ft.t += 24 * 3600
    r2 = runner(repo, ft, send, limits=lim(daily_cap=2))
    r2.run()
    assert len(send.calls) == 4 and r2.finish_reason == "queue_empty"


def test_daily_cap_counts_earlier_sends_today(repo):
    ft = FakeTime()
    old = mk_lead(repo, 99)
    i = repo.add_queue_item(old, "whatsapp", "earlier")
    repo.set_queue_status(i, "sent", sent_at=utc_str(T0 - 3 * 3600))  # 07:00 today
    y = repo.add_queue_item(old, "whatsapp", "yesterday")
    repo.set_queue_status(y, "sent", sent_at=utc_str(T0 - 11 * 3600))  # 23:00 yesterday (not today)
    enqueue(repo, [mk_lead(repo, 1), mk_lead(repo, 2)], "whatsapp", body="x")
    send = FakeSender(ft)
    r = runner(repo, ft, send, limits=lim(daily_cap=2))
    assert r.sent_today() == 1
    r.run()
    assert len(send.calls) == 1 and r.finish_reason == "daily_cap"


def test_daily_cap_wait_across_days(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(3)]
    enqueue(repo, ids, "whatsapp", body="x")
    send = FakeSender(ft)
    ev = []
    r = runner(repo, ft, send, events=ev, limits=lim(daily_cap=2, quiet_start=0, quiet_end=0),
               wait_across_days=True, max_wait_s=48 * 3600)
    r.run()
    assert len(send.calls) == 3
    assert any(n == "waiting" and p["reason"] == "daily_cap" for n, p in ev)
    third = datetime.fromtimestamp(send.calls[2][0], UTC)
    assert third.date() == datetime(2026, 9, 25).date()


def test_warmup_ramp_across_days(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(20)]
    enqueue(repo, ids, "whatsapp", body="x")
    send = FakeSender(ft)
    lm = lim(daily_cap=30, warmup=True, warmup_start=5, warmup_step=5, min_delay_s=1, max_delay_s=2)
    per_day = []
    for day in range(3):
        r = runner(repo, ft, send, limits=lm)
        assert r.day_index() == day + 1
        before = len(send.calls)
        r.run()
        per_day.append(len(send.calls) - before)
        ft.t += 24 * 3600
    assert per_day == [5, 10, 5]  # day3 cap 15 but only 5 left


def test_warmup_day_index_counts_only_days_with_sends(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    for days_ago in (10, 10, 3):  # two distinct past sending days
        i = repo.add_queue_item(a, "whatsapp", "x")
        repo.set_queue_status(i, "sent", sent_at=utc_str(T0 - days_ago * 86400))
    r = runner(repo, ft, FakeSender(ft), limits=lim(warmup=True, warmup_start=5, warmup_step=5))
    assert r.day_index() == 3 and r.cap_today() == 15


# ---------------------------------------------------------------- quiet hours / scheduling
def test_quiet_hours_wait_then_send(repo):
    ft = FakeTime(datetime(2026, 9, 24, 22, 30, tzinfo=UTC).timestamp())
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x")
    send = FakeSender(ft)
    ev = []
    r = runner(repo, ft, send, events=ev)
    st = r.run_once()
    assert st.kind == "wait" and st.reason == "quiet_hours"
    assert st.wait_s == pytest.approx(10.5 * 3600)
    assert not send.calls
    r.run()
    assert len(send.calls) == 1
    assert datetime.fromtimestamp(send.calls[0][0], UTC).hour == 9
    assert ("waiting", ) == tuple(n for n, p in ev if n == "waiting" and p["reason"] == "quiet_hours")


def test_quiet_hours_longer_than_max_wait_finishes(repo):
    ft = FakeTime(datetime(2026, 9, 24, 22, 0, tzinfo=UTC).timestamp())
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x")
    r = runner(repo, ft, FakeSender(ft), max_wait_s=3600)
    r.run()
    assert r.finish_reason == "quiet_hours"


def test_scheduled_items_wait_until_due(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x", schedule_start=T0 + 600)
    send = FakeSender(ft)
    r = runner(repo, ft, send)
    assert r.run_once().reason == "scheduled"
    r.run()
    assert len(send.calls) == 1 and send.calls[0][0] >= T0 + 600
    enqueue(repo, [mk_lead(repo, 2)], "whatsapp", body="x", schedule_start=T0 + 30 * 86400)
    r2 = runner(repo, ft, send)
    r2.run()
    assert r2.finish_reason == "scheduled" and len(send.calls) == 1


def test_delay_respected_across_runs(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    i = repo.add_queue_item(a, "whatsapp", "x")
    repo.set_queue_status(i, "sent", sent_at=utc_str(T0 - 10))
    enqueue(repo, [mk_lead(repo, 2)], "whatsapp", body="y")
    send = FakeSender(ft)
    r = runner(repo, ft, send)
    st = r.run_once()
    assert st.kind == "wait" and st.reason == "delay" and 35 <= st.wait_s <= 110
    r.run()
    assert send.calls[0][0] - (T0 - 10) >= 45


# ---------------------------------------------------------------- suppression / eligibility re-check
def test_suppression_rechecked_before_send(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    enqueue(repo, [a], "whatsapp", body="x")
    repo.add_suppression(phone=repo.get_lead(a)["phone_norm"], reason="complained")
    send = FakeSender(ft)
    ev = []
    stats = runner(repo, ft, send, events=ev).run()
    assert not send.calls and stats.skipped == 1
    it = repo.list_queue("whatsapp")[0]
    assert (it["status"], it["error"]) == ("skipped", "suppressed")
    assert repo.get_lead(a)["status"] == "new"  # queued -> new, nothing pending
    assert repo.get_activity(a)[0]["kind"] == "outreach_skipped"
    assert ("skipped", "suppressed") in [(n, p.get("reason")) for n, p in ev]


def test_suppression_added_during_delay_is_honoured(repo):
    ft = FakeTime()
    a, b = mk_lead(repo, 1), mk_lead(repo, 2)
    enqueue(repo, [a, b], "whatsapp", body="x")
    send = FakeSender(ft)

    def on_event(name, payload):
        if name == "waiting" and payload["reason"] == "delay":
            repo.add_suppression(email=repo.get_lead(b)["email"], reason="replied stop")

    r = OutreachRunner(repo, "whatsapp", send, lim(), clock=ft.time, sleep=ft.sleep, on_event=on_event,
                       rng=random.Random(1), tz=UTC)
    r.run()
    assert [c[2]["id"] for c in send.calls] == [a]
    assert repo.list_queue("whatsapp")[1]["error"] == "suppressed"


@pytest.mark.parametrize("fields,reason", [
    ({"status": "optout"}, "opted_out"),
    ({"status": "bad"}, "bad_lead"),
    ({"status": "replied"}, "lead_closed"),
    ({"pipeline": "Won"}, "lead_closed"),
    ({"phone": "", "phone_norm": ""}, "no_phone"),
])
def test_ineligible_leads_skipped(repo, fields, reason):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    enqueue(repo, [a], "whatsapp", body="x")
    repo.update_lead(a, fields)
    send = FakeSender(ft)
    runner(repo, ft, send).run()
    assert not send.calls
    assert repo.list_queue("whatsapp")[0]["error"] == reason


def test_recently_contacted_is_skipped(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    enqueue(repo, [a], "whatsapp", body="one")
    send = FakeSender(ft)
    runner(repo, ft, send).run()
    enqueue(repo, [a], "whatsapp", body="two", allow_resend=True)
    runner(repo, ft, send).run()
    assert len(send.calls) == 1
    assert repo.list_queue("whatsapp", "skipped")[0]["error"] == "recently_contacted"


def test_stale_sending_marked_needs_review_not_resent(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    i = repo.add_queue_item(a, "whatsapp", "x")
    repo.claim_queue_item(i)
    send = FakeSender(ft)
    runner(repo, ft, send).run()
    assert not send.calls
    assert repo.get_queue_item(i)["status"] == "needs_review"
    assert "interrupted" in repo.get_queue_item(i)["error"]


# ---------------------------------------------------------------- failures
def test_abort_after_consecutive_failures(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(5)]
    enqueue(repo, ids, "whatsapp", body="x")
    send = FakeSender(ft, [(False, "not_confirmed")] * 5)
    ev = []
    r = runner(repo, ft, send, events=ev)
    stats = r.run()
    assert len(send.calls) == 3 and stats.failed == 3
    assert r.finish_reason == "aborted" and "3 consecutive" in r.finish_message
    assert "not_confirmed" in r.finish_message
    assert repo.queue_counts("whatsapp") == {"failed": 3, "pending": 2}
    assert repo.get_activity(ids[0])[0]["kind"] == "failed"
    assert repo.get_lead(ids[0])["status"] == "new"
    assert repo.get_lead(ids[4])["status"] == "queued"
    assert ev[-1][1]["reason"] == "aborted"


def test_success_resets_failure_streak(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(6)]
    enqueue(repo, ids, "whatsapp", body="x")
    F, S = (False, "e"), (True, None)
    send = FakeSender(ft, [F, F, S, F, F, S])
    r = runner(repo, ft, send)
    stats = r.run()
    assert (stats.sent, stats.failed) == (2, 4) and r.finish_reason == "queue_empty"


def test_invalid_number_marks_bad_and_is_not_fatal(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(4)]
    enqueue(repo, ids, "whatsapp", body="x")
    send = FakeSender(ft, [(False, "invalid_number")] * 3 + [(True, None)])
    r = runner(repo, ft, send)
    r.run()
    assert r.finish_reason == "queue_empty"
    assert repo.get_lead(ids[0])["status"] == "bad"
    assert repo.get_lead(ids[3])["status"] == "sent"


def test_send_fn_exception_is_needs_review_and_pauses(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x")
    send = FakeSender(ft, [RuntimeError("page crashed")])
    r = runner(repo, ft, send)
    r.run()
    it = repo.list_queue("whatsapp")[0]
    # a raising sender may have sent before it raised: fail SAFE (needs_review, never retried) and stop loudly
    assert it["status"] == "needs_review" and "RuntimeError: page crashed" in it["error"]
    assert r.finish_reason == "aborted" and r.pause_code == "unexpected_error"


def test_channel_unavailable_requeues_and_stops(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(2)]
    enqueue(repo, ids, "whatsapp", body="x")
    send = FakeSender(ft, [ChannelUnavailable("WhatsApp is not connected")])
    r = runner(repo, ft, send)
    r.run()
    assert r.finish_reason == "channel_unavailable" and "not connected" in r.finish_message
    assert repo.queue_counts("whatsapp") == {"pending": 2}
    assert r.consecutive_failures == 0


def test_ok_with_note_is_stored(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x")
    runner(repo, ft, FakeSender(ft, [(True, "pending_delivery")])).run()
    it = repo.list_queue("whatsapp")[0]
    assert (it["status"], it["error"]) == ("sent", "pending_delivery")


# ---------------------------------------------------------------- pause / cancel
def test_cancel_stops_run(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, i) for i in range(3)], "whatsapp", body="x")
    send = FakeSender(ft)
    holder = {}

    def on_event(name, payload):
        if name == "sent":
            holder["r"].cancel()

    r = OutreachRunner(repo, "whatsapp", send, lim(), clock=ft.time, sleep=ft.sleep, on_event=on_event,
                       rng=random.Random(1), tz=UTC)
    holder["r"] = r
    r.run()
    assert len(send.calls) == 1 and r.finish_reason == "cancelled"
    assert repo.queue_counts("whatsapp") == {"sent": 1, "pending": 2}


def test_cancel_during_wait_is_prompt(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, i) for i in range(2)], "whatsapp", body="x")
    send = FakeSender(ft)
    holder = {}

    def sleep(s):
        ft.sleep(s)
        if ft.t - send.calls[0][0] > 5:
            holder["r"].cancel()

    r = OutreachRunner(repo, "whatsapp", send, lim(), clock=ft.time, sleep=sleep, rng=random.Random(1), tz=UTC,
                       tick_s=1.0)
    holder["r"] = r
    r.run()
    assert len(send.calls) == 1 and r.finish_reason == "cancelled"
    assert ft.t - send.calls[0][0] < 10  # did not sit out the whole 45-120 s delay


def test_pause_and_resume(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, i) for i in range(3)], "whatsapp", body="x")
    send = FakeSender(ft)
    ev = []
    holder = {"paused_sleeps": 0}

    def on_event(name, payload):
        ev.append(name)
        if name == "sent" and len(send.calls) == 1:
            holder["r"].pause()

    def sleep(s):
        ft.sleep(s)
        if holder["r"].paused:
            holder["paused_sleeps"] += 1
            if holder["paused_sleeps"] >= 5:
                holder["r"].resume()

    r = OutreachRunner(repo, "whatsapp", send, lim(), clock=ft.time, sleep=sleep, on_event=on_event,
                       rng=random.Random(1), tz=UTC)
    holder["r"] = r
    r.run()
    assert len(send.calls) == 3 and r.finish_reason == "queue_empty"
    assert ev.index("paused") < ev.index("resumed")
    assert ev.count("paused") == 1
    assert r.run_once().kind == "idle"


def test_run_once_reports_paused_and_cancelled(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x")
    r = runner(repo, ft, FakeSender(ft))
    r.pause()
    assert r.run_once().kind == "paused"
    r.resume()
    r.cancel()
    assert r.run_once().kind == "cancelled"


def test_on_event_exception_does_not_break_loop(repo):
    ft = FakeTime()
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x")

    def boom(name, payload):
        raise ValueError("ui bug")

    r = OutreachRunner(repo, "whatsapp", FakeSender(ft), lim(), clock=ft.time, sleep=ft.sleep, on_event=boom,
                       tz=UTC)
    assert r.run().sent == 1


def test_runner_invalid_channel(repo):
    with pytest.raises(ValueError):
        OutreachRunner(repo, "sms", lambda i, l: (True, None))


def test_runner_loads_limits_from_settings(repo):
    lm = Limits.defaults("whatsapp")
    lm.daily_cap = 3
    lm.save(repo, "whatsapp")
    r = OutreachRunner(repo, "whatsapp", lambda i, l: (True, None), tz=UTC)
    assert r.limits.daily_cap == 3


def test_local_timezone_day_boundaries(repo):
    """Quiet hours and 'today' follow the configured zone, not UTC."""
    ist = timezone(timedelta(hours=5, minutes=30))
    ft = FakeTime(datetime(2026, 9, 24, 16, 0, tzinfo=UTC).timestamp())  # 21:30 IST
    enqueue(repo, [mk_lead(repo, 1)], "whatsapp", body="x")
    r = OutreachRunner(repo, "whatsapp", FakeSender(ft), lim(), clock=ft.time, sleep=ft.sleep, tz=ist)
    st = r.run_once()
    assert st.reason == "quiet_hours" and st.wait_s == pytest.approx(11.5 * 3600)
