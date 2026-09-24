"""Cron parsing (many cases) and the task scheduler with a fake clock: at-most-once, missed-run policy, one-off,
edit/enable rules, run history, and how a due schedule becomes a guarded run plan."""
from datetime import datetime, timedelta, timezone

import pytest

from leadgen.services import cron, outreach, scheduler
from leadgen.services.accounts import AccountPool
from leadgen.services.outreach import utc_str
from leadgen.services.schedule_exec import max_messages, prepare_run, schedule_limits
from leadgen.services.scheduler import Scheduler, describe_schedule, evaluate

from .test_outreach import FakeTime, lim, mk_lead

UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))


def dt(*a):
    return datetime(*a)


# ---------------------------------------------------------------- cron: validation
@pytest.mark.parametrize("expr", [
    "* * * * *", "0 9 * * 1-5", "*/15 * * * *", "0,30 8-18 * * mon-fri", "0 0 1 jan *", "5/20 * * * *", "0 0 * * 7",
    "10-50/10 * * * *", "0 0 29 2 *", "0 12 * * SUN", "  0   9  *  *  1  ", "@daily", "@hourly", "@weekly",
    "@monthly", "@yearly", "@annually", "@midnight", "59 23 31 12 *", "0 0 15 * 3", "1,2,3,4,5 * * * *",
])
def test_valid_expressions(expr):
    assert cron.validate(expr) is None
    assert cron.parse(expr).expr


@pytest.mark.parametrize("expr,needle", [
    ("", "Enter a cron expression"), ("   ", "Enter a cron expression"), ("* * * *", "5 fields"),
    ("* * * * * *", "5 fields"), ("60 * * * *", "out of range for minute"), ("* 24 * * *", "out of range for hour"),
    ("* * 0 * *", "out of range for day of month"), ("* * 32 * *", "out of range for day of month"),
    ("* * * 13 *", "out of range for month"), ("* * * 0 *", "out of range for month"),
    ("* * * * 8", "out of range for day of week"), ("a * * * *", "not a valid minute"),
    ("*/0 * * * *", "step"), ("*/x * * * *", "step"), ("5-1 * * * *", "backwards"), ("1,,2 * * * *", "Empty item"),
    ("1- * * * *", "Empty value"), ("* * * foo *", "not a valid month"), ("* * * * funday", "not a valid day of week"),
    ("0 0 30 2 *", "never runs"), ("0 0 31 4,6,9,11 *", "never runs"), ("*/ * * * *", "step"),
    ("-5 * * * *", "Empty value"), ("1.5 * * * *", "not a valid"),
])
def test_invalid_expressions_have_friendly_errors(expr, needle):
    err = cron.validate(expr)
    assert err and needle.lower() in err.lower()
    with pytest.raises(cron.CronError):
        cron.parse(expr)


def test_field_expansion():
    s = cron.parse("10-50/10 */6 1,15 jan-mar mon-wed")
    assert s.minutes == {10, 20, 30, 40, 50} and s.hours == {0, 6, 12, 18} and s.doms == {1, 15}
    assert s.months == {1, 2, 3} and s.dows == {1, 2, 3}
    assert cron.parse("0 0 * * 7").dows == {0} and cron.parse("0 0 * * 0,7").dows == {0}
    assert cron.parse("5/20 * * * *").minutes == {5, 25, 45}
    assert cron.parse("@weekly").expr == "0 0 * * 0"


# ---------------------------------------------------------------- cron: next runs
def runs(expr, after, n=5):
    return cron.next_runs(expr, after, n)


def test_every_15_minutes_strictly_after():
    assert runs("*/15 * * * *", dt(2026, 9, 24, 10, 0), 3) == [dt(2026, 9, 24, 10, 15), dt(2026, 9, 24, 10, 30),
                                                              dt(2026, 9, 24, 10, 45)]
    assert runs("*/15 * * * *", dt(2026, 9, 24, 10, 7, 59), 1) == [dt(2026, 9, 24, 10, 15)]      # seconds ignored


def test_weekdays_skip_the_weekend():
    # 2026-09-25 is a Friday
    assert runs("0 10 * * 1-5", dt(2026, 9, 25, 10, 0), 3) == [dt(2026, 9, 28, 10, 0), dt(2026, 9, 29, 10, 0),
                                                              dt(2026, 9, 30, 10, 0)]
    assert runs("0 10 * * mon-fri", dt(2026, 9, 25, 9, 59), 1) == [dt(2026, 9, 25, 10, 0)]


def test_rolls_over_hour_day_month_year():
    assert runs("30 * * * *", dt(2026, 9, 24, 23, 45), 2) == [dt(2026, 9, 25, 0, 30), dt(2026, 9, 25, 1, 30)]
    assert runs("0 0 1 * *", dt(2026, 12, 31, 23, 59), 2) == [dt(2027, 1, 1), dt(2027, 2, 1)]
    assert runs("59 23 31 12 *", dt(2026, 12, 31, 23, 59), 1) == [dt(2027, 12, 31, 23, 59)]


def test_month_lengths_and_leap_years():
    assert runs("0 0 31 * *", dt(2026, 1, 31, 0, 0), 4) == [dt(2026, 3, 31), dt(2026, 5, 31), dt(2026, 7, 31),
                                                            dt(2026, 8, 31)]
    assert runs("0 0 29 2 *", dt(2026, 1, 1, 0, 0), 2) == [dt(2028, 2, 29), dt(2032, 2, 29)]
    assert runs("0 0 30 * *", dt(2026, 1, 1), 3) == [dt(2026, 1, 30), dt(2026, 3, 30), dt(2026, 4, 30)]


def test_day_of_month_or_day_of_week_when_both_restricted():
    # the 1st of the month OR any Monday (Vixie semantics)
    got = runs("0 9 1 * mon", dt(2026, 9, 24, 12, 0), 4)
    assert got == [dt(2026, 9, 28, 9, 0), dt(2026, 10, 1, 9, 0), dt(2026, 10, 5, 9, 0), dt(2026, 10, 12, 9, 0)]
    # only dom restricted -> only that day; only dow restricted -> only that weekday
    assert runs("0 9 15 * *", dt(2026, 9, 24), 1) == [dt(2026, 10, 15, 9, 0)]
    assert runs("0 9 * * 0", dt(2026, 9, 24), 1) == [dt(2026, 9, 27, 9, 0)]        # Sunday
    assert runs("0 9 * * 7", dt(2026, 9, 24), 1) == [dt(2026, 9, 27, 9, 0)]        # 7 is Sunday too


def test_lists_ranges_steps_and_names():
    assert runs("0,30 9-10 * * *", dt(2026, 9, 24, 0, 0), 5) == [
        dt(2026, 9, 24, 9, 0), dt(2026, 9, 24, 9, 30), dt(2026, 9, 24, 10, 0), dt(2026, 9, 24, 10, 30),
        dt(2026, 9, 25, 9, 0)]
    assert runs("0 0 1 jan,jul *", dt(2026, 9, 24), 2) == [dt(2027, 1, 1), dt(2027, 7, 1)]
    assert runs("0 */8 * * *", dt(2026, 9, 24, 0, 0), 3) == [dt(2026, 9, 24, 8), dt(2026, 9, 24, 16), dt(2026, 9, 25, 0)]


def test_macros():
    assert runs("@hourly", dt(2026, 9, 24, 10, 20), 2) == [dt(2026, 9, 24, 11, 0), dt(2026, 9, 24, 12, 0)]
    assert runs("@daily", dt(2026, 9, 24, 10, 20), 1) == [dt(2026, 9, 25, 0, 0)]
    assert runs("@weekly", dt(2026, 9, 24, 10, 20), 1) == [dt(2026, 9, 27, 0, 0)]
    assert runs("@monthly", dt(2026, 9, 24, 10, 20), 1) == [dt(2026, 10, 1, 0, 0)]
    assert runs("@yearly", dt(2026, 9, 24, 10, 20), 1) == [dt(2027, 1, 1, 0, 0)]


def test_between_and_matches_and_describe():
    s = cron.parse("0 9 * * mon-fri")
    got = cron.between(s, dt(2026, 9, 24, 8, 0), dt(2026, 9, 28, 9, 0))
    assert got == [dt(2026, 9, 24, 9), dt(2026, 9, 25, 9), dt(2026, 9, 28, 9)]
    assert cron.between(s, dt(2026, 9, 24, 9, 0), dt(2026, 9, 24, 9, 0)) == []              # start is exclusive
    assert s.matches(dt(2026, 9, 24, 9, 0)) and not s.matches(dt(2026, 9, 26, 9, 0))         # Saturday
    assert cron.describe("30 9 * * *") == "every day at 09:30"
    assert cron.describe("0 10 * * 1,3") == "Mon, Wed at 10:00"
    assert cron.describe("*/5 * * * *") == "*/5 * * * *" and cron.describe("junk") == "junk"


# ---------------------------------------------------------------- scheduler
def mk_sched(repo, ft, tz=UTC, starts=None):
    calls = []

    def start(row, run_id, late):
        calls.append((row["id"], run_id, late))
        return (True, "") if starts is None else starts(row, run_id, late)
    return Scheduler(repo, ft.time, tz, schedule_fn=start), calls


def at(y, m, d, h, mi=0, tz=UTC):
    return datetime(y, m, d, h, mi, tzinfo=tz).timestamp()


def add(sch, **kw):
    base = dict(name="Morning push", kind="weekly", time_hhmm="10:00", weekdays="0,1,2,3,4", channel="whatsapp",
                count=5)
    base.update(kw)
    return sch.add_schedule(**base)


def test_weekly_runs_on_time_once_per_slot_and_records_history(repo):
    ft = FakeTime(at(2026, 9, 24, 9, 0))                         # Thursday 09:00
    sch, calls = mk_sched(repo, ft)
    sid = add(sch)
    assert repo.get_schedule(sid)["last_slot"] == utc_str(ft.t)
    assert sch.tick(ft.t)["schedules"] == []
    ft.t = at(2026, 9, 24, 10, 0) + 30                           # 30 s after the planned time
    out = sch.tick(ft.t)
    assert out["schedules"] == [(sid, "started")] and len(calls) == 1
    run = repo.list_schedule_runs(sid)[0]
    assert run["status"] == "running" and run["planned_at"] == "2026-09-24 10:00:00" and run["trigger"] == "schedule"
    ft.t += 60
    assert sch.tick(ft.t)["schedules"] == [] and len(calls) == 1          # at-most-once per planned slot
    ft.t = at(2026, 9, 25, 10, 1)                                            # next day (Friday) on time
    assert sch.tick(ft.t)["schedules"] == [(sid, "started")] and len(calls) == 2
    ft.t = at(2026, 9, 26, 10, 0)                                            # Saturday: not selected
    assert sch.tick(ft.t)["schedules"] == []
    sch.finish_run(run["id"], "done", sent=4, failed=1, skipped=2)
    r = repo.list_schedule_runs(sid)[-1]
    assert (r["status"], r["sent"], r["failed"], r["skipped"]) == ("done", 4, 1, 2) and r["finished_at"]


def test_new_or_edited_schedule_never_fires_retroactively(repo):
    ft = FakeTime(at(2026, 9, 24, 11, 0))
    sch, calls = mk_sched(repo, ft)
    sid = add(sch, time_hhmm="10:00")                                # planned time is already past today
    assert sch.tick(ft.t)["schedules"] == [] and not calls
    ft.t = at(2026, 9, 25, 10, 0)
    assert sch.tick(ft.t)["schedules"] == [(sid, "started")]
    # editing the time to something already passed does not fire either
    ft.t = at(2026, 9, 28, 12, 0)
    sch.update_schedule(sid, time_hhmm="11:00")
    assert sch.tick(ft.t)["schedules"] == [] and len(calls) == 1
    # disabling stops it, re-enabling does not replay what was missed meanwhile
    sch.set_enabled(sid, False)
    ft.t = at(2026, 9, 29, 10, 30)
    assert sch.tick(ft.t)["schedules"] == []
    sch.set_enabled(sid, True)
    assert sch.tick(ft.t)["schedules"] == []
    ft.t = at(2026, 9, 30, 11, 0)
    assert sch.tick(ft.t)["schedules"] == [(sid, "started")]


def test_missed_run_policy_run_late_within_grace(repo):
    ft = FakeTime(at(2026, 9, 24, 9, 0))
    sch, calls = mk_sched(repo, ft)
    sid = add(sch, missed_policy="run_late", grace_minutes=60)
    ft.t = at(2026, 9, 24, 10, 40)                                 # app was closed; opened 40 min late
    out = sch.tick(ft.t)
    assert out["schedules"] == [(sid, "started")] and calls[0][2] is True
    run = repo.list_schedule_runs(sid)[0]
    assert "40 min late" in run["reason"] and run["status"] == "running"


def test_missed_run_beyond_grace_or_skip_policy_is_recorded_not_run(repo):
    ft = FakeTime(at(2026, 9, 24, 9, 0))
    sch, calls = mk_sched(repo, ft)
    late = add(sch, name="late", missed_policy="run_late", grace_minutes=30)
    skip = add(sch, name="skip", missed_policy="skip", grace_minutes=600)
    ft.t = at(2026, 9, 24, 10, 45)                                  # 45 min late: beyond 30, and 'skip' never runs late
    out = dict(sch.tick(ft.t)["schedules"])
    assert out == {late: "missed", skip: "missed"} and not calls
    for sid, why in ((late, "more than 30 min late"), (skip, "skip policy")):
        r = repo.list_schedule_runs(sid)[0]
        assert r["status"] == "skipped" and "Missed" in r["reason"] and why in r["reason"] and r["started_at"]
    assert sch.tick(ft.t)["schedules"] == []                       # handled once
    # 'skip' policy still runs when it is on time
    ft.t = at(2026, 9, 25, 10, 1)
    assert dict(sch.tick(ft.t)["schedules"]) == {late: "started", skip: "started"}


def test_several_missed_slots_run_only_the_latest_and_note_the_rest(repo):
    ft = FakeTime(at(2026, 9, 21, 9, 0))                              # Monday
    sch, calls = mk_sched(repo, ft)
    sid = add(sch, missed_policy="run_late", grace_minutes=120)
    ft.t = at(2026, 9, 24, 10, 30)                                    # Thursday: Mon, Tue, Wed, Thu 10:00 all pending
    assert sch.tick(ft.t)["schedules"] == [(sid, "started")] and len(calls) == 1
    r = repo.list_schedule_runs(sid)
    assert len(r) == 1 and r[0]["planned_at"] == "2026-09-24 10:00:00" and "3 earlier runs also missed" in r[0]["reason"]
    # nothing but missed ones -> a single 'missed' row
    ft2 = FakeTime(at(2026, 9, 21, 9, 0))
    sch2, calls2 = mk_sched(repo, ft2)
    sid2 = add(sch2, name="b", missed_policy="skip")
    ft2.t = at(2026, 9, 24, 12, 0)
    assert sch2.tick(ft2.t)["schedules"] == [(sid2, "missed")] and not calls2
    assert len(repo.list_schedule_runs(sid2)) == 1


def test_one_off_runs_once_then_disables_itself(repo):
    ft = FakeTime(at(2026, 9, 24, 9, 0))
    sch, calls = mk_sched(repo, ft)
    sid = sch.add_schedule(name="once", kind="once", run_at="2026-09-24 14:30", channel="email", count=3)
    ft.t = at(2026, 9, 24, 14, 0)
    assert sch.tick(ft.t)["schedules"] == []
    ft.t = at(2026, 9, 24, 14, 31)
    assert sch.tick(ft.t)["schedules"] == [(sid, "started")]
    assert repo.get_schedule(sid)["enabled"] == 0
    ft.t = at(2026, 9, 25, 14, 31)
    assert sch.tick(ft.t)["schedules"] == [] and len(calls) == 1
    assert sch.next_run(repo.get_schedule(sid)) is None
    # a one-off in the past when created never fires
    sid2 = sch.add_schedule(name="old", kind="once", run_at="2026-09-01 08:00", channel="email", count=1)
    ft.t += 3600
    assert sch.tick(ft.t)["schedules"] == []
    # a one-off missed while closed: skipped by policy / grace
    sid3 = sch.add_schedule(name="missed", kind="once", run_at="2026-09-25 18:00", channel="email", count=1,
                            missed_policy="skip")
    ft.t = at(2026, 9, 26, 9, 0)
    assert sch.tick(ft.t)["schedules"] == [(sid3, "missed")] and repo.get_schedule(sid3)["enabled"] == 0


def test_cron_kind_and_timezone_are_local(repo):
    ft = FakeTime(at(2026, 9, 24, 8, 0, IST))
    sch, calls = mk_sched(repo, ft, tz=IST)
    sid = sch.add_schedule(name="c", kind="cron", cron_expr="30 9 * * 1-5", channel="whatsapp", count=2)
    ft.t = at(2026, 9, 24, 9, 30, IST) + 20                            # 09:30 IST = 04:00 UTC
    assert sch.tick(ft.t)["schedules"] == [(sid, "started")]
    nxt = sch.next_run(repo.get_schedule(sid), ft.t)
    assert nxt == at(2026, 9, 25, 9, 30, IST)
    prev = sch.preview(repo.get_schedule(sid), 5, ft.t)
    assert len(prev) == 5 and prev[0] == nxt and datetime.fromtimestamp(prev[1], IST).weekday() == 0   # Fri -> Mon: skips the weekend


def test_starter_refusal_or_exception_is_recorded_and_others_still_run(repo):
    ft = FakeTime(at(2026, 9, 24, 9, 0))

    def start(row, run_id, late):
        if row["name"] == "refuse":
            return False, "WhatsApp is not connected"
        if row["name"] == "boom":
            raise RuntimeError("kaput")
        return True, ""
    sch, _ = mk_sched(repo, ft, starts=start)
    a, b, c = add(sch, name="refuse"), add(sch, name="boom"), add(sch, name="fine")
    ft.t = at(2026, 9, 24, 10, 0) + 5
    res = dict(sch.tick(ft.t)["schedules"])
    assert res[a] == "skipped" and res[c] == "started" and b not in res
    ra = repo.list_schedule_runs(a)[0]
    assert ra["status"] == "skipped" and ra["reason"] == "WhatsApp is not connected"
    assert repo.get_schedule(b)["last_slot"] == "2026-09-24 10:00:00"      # marker written first: no re-fire storm
    assert sch.tick(ft.t + 60)["schedules"] == []


def test_run_now_is_recorded_as_manual_and_uses_the_same_starter(repo):
    ft = FakeTime(at(2026, 9, 24, 9, 0))
    sch, calls = mk_sched(repo, ft)
    sid = add(sch)
    ok, reason, run_id = sch.run_now(sid)
    assert ok and calls == [(sid, run_id, False)]
    assert repo.list_schedule_runs(sid)[0]["trigger"] == "manual"
    sch2 = Scheduler(repo, ft.time, UTC, schedule_fn=lambda r, i, l: (False, "nope"))
    ok, reason, run_id = sch2.run_now(sid)
    assert not ok and reason == "nope" and repo.list_schedule_runs(sid)[0]["status"] == "skipped"
    assert sch2.run_now(999)[0] is False
    assert Scheduler(repo, ft.time, UTC).run_now(sid)[0] is False       # no runner attached


def test_validation_of_schedules(repo):
    ft = FakeTime()
    sch, _ = mk_sched(repo, ft)
    bad = [
        dict(kind="weekly", weekdays=""), dict(kind="weekly", time_hhmm="25:00"), dict(kind="weekly", time_hhmm="9am"),
        dict(kind="cron", cron_expr="61 * * * *"), dict(kind="cron", cron_expr=""), dict(kind="once", run_at="soon"),
        dict(count=0), dict(channel="sms"), dict(source_mode="fresh", template_id=None),
        dict(delay_min=90, delay_max=30), dict(missed_policy="whenever"),
    ]
    for kw in bad:
        with pytest.raises(ValueError):
            add(sch, **kw)
    assert repo.list_schedules() == []
    sid = add(sch)
    with pytest.raises(ValueError):
        sch.update_schedule(sid, cron_expr="* * *", kind="cron")
    with pytest.raises(ValueError):
        sch.update_schedule(999, count=1)
    assert scheduler.validate_schedule({"channel": "email", "count": 1, "kind": "cron", "cron_expr": "0 9 * * *",
                                        "source_mode": "queue", "missed_policy": "skip", "delay_min": 1,
                                        "delay_max": 2}) is None


def test_describe_and_helpers():
    row = lambda **k: {"kind": "weekly", "time_hhmm": "10:00", "weekdays": "0,1,2,3,4", "run_at": "", "cron_expr": "", **k}  # noqa: E731
    assert describe_schedule(row()) == "weekdays at 10:00"
    assert describe_schedule(row(weekdays="0,2,4")) == "Mon, Wed, Fri at 10:00"
    assert describe_schedule(row(weekdays="0,1,2,3,4,5,6")) == "every day at 10:00"
    assert describe_schedule(row(kind="once", run_at="2026-10-01 09:30")) == "once on 2026-10-01 09:30"
    assert describe_schedule(row(kind="cron", cron_expr="0 9 * * 1")) == "cron: 0 9 * * 1"
    assert scheduler.to_cron(row(weekdays="6,0")) == "0 10 * * 1,0"                 # Mon + Sun in cron numbering (Sunday = 0)
    assert scheduler.to_cron(row(weekdays="0,1,2,3,4,5,6")) == "0 10 * * *"
    assert scheduler.parse_weekdays("4, 1,x,9,1") == [1, 4]
    assert scheduler.parse_hhmm("07:05") == (7, 5)
    with pytest.raises(ValueError):
        scheduler.parse_hhmm("7")


def test_evaluate_directly(repo):
    ft = FakeTime(at(2026, 9, 24, 9, 0))
    sch, _ = mk_sched(repo, ft)
    sid = add(sch, grace_minutes=10)
    row = repo.get_schedule(sid)
    assert evaluate(row, at(2026, 9, 24, 9, 59), UTC).action == "none"
    d = evaluate(row, at(2026, 9, 24, 10, 1), UTC)
    assert d.action == "run" and d.slot == at(2026, 9, 24, 10, 0)
    assert evaluate(row, at(2026, 9, 24, 10, 8), UTC).action == "late"
    assert evaluate(row, at(2026, 9, 24, 10, 11), UTC).action == "missed"
    repo.update_schedule(sid, enabled=0)
    assert evaluate(repo.get_schedule(sid), at(2026, 9, 24, 10, 1), UTC).action == "none"


def test_auto_resume_does_not_restart_a_faulted_channel(repo):
    ft = FakeTime()
    repo.set_setting("sched.auto_resume", "1")
    fired = []
    sch = Scheduler(repo, ft.time, UTC, resume_fn=lambda ch: fired.append(ch) or True)
    lid = mk_lead(repo, 1)
    outreach.enqueue(repo, [lid], "whatsapp", body="x")
    sch.note_finished("whatsapp", "daily_cap")
    ft.t += 2 * 86400
    outreach.save_run_state(repo, "whatsapp", {"state": "fault", "code": "logged_out"})
    assert sch.tick(ft.t)["resumed"] == [] and not fired
    outreach.clear_run_state(repo, "whatsapp")
    assert sch.tick(ft.t)["resumed"] == ["whatsapp"]


# ---------------------------------------------------------------- schedule -> guarded run plan
def sched_row(repo, sch, **kw):
    sid = add(sch, **kw)
    return repo.get_schedule(sid)


def test_prepare_run_fresh_mode_queues_and_builds_preflight(repo):
    ft = FakeTime(at(2026, 9, 24, 10, 0))
    sch, _ = mk_sched(repo, ft)
    p = repo.create_project("P")
    for i in range(8):
        repo.upsert_lead({"name": f"L{i}", "phone": f"98300{i:05d}"}, project_id=p)
    a1 = repo.add_wa_account("A")
    tid = repo.add_template("t", "whatsapp", "Hi {name}")
    row = sched_row(repo, sch, source_mode="fresh", template_id=tid, project_id=p, count=5, accounts=f'["{a1}"]',
                    delay_min=30, delay_max=40)
    plan = prepare_run(repo, row, now=ft.t, tz=UTC, status_fn=lambda c, i: "connected", seed=1)
    assert plan.ok and plan.queued == 5 and plan.max_messages == 5 and plan.accounts == [str(a1)]
    assert plan.preflight.planned == 5 and plan.limits.min_delay_s == 30 and plan.limits.max_delay_s == 40
    assert repo.get_campaign(plan.campaign_id)["name"] == "Schedule: Morning push"
    assert repo.queue_counts("whatsapp") == {"pending": 5}
    # next run picks 3 more (only 3 fresh leads left) and reuses the same campaign
    plan2 = prepare_run(repo, repo.get_schedule(row["id"]), now=ft.t, tz=UTC, status_fn=lambda c, i: "connected")
    assert plan2.ok and plan2.queued == 3 and plan2.campaign_id == plan.campaign_id
    plan3 = prepare_run(repo, repo.get_schedule(row["id"]), now=ft.t, tz=UTC, status_fn=lambda c, i: "connected")
    assert not plan3.ok and "No fresh leads" in plan3.reason


def test_prepare_run_random_fresh_is_seedable_and_caps_by_max_per_run(repo):
    ft = FakeTime(at(2026, 9, 24, 10, 0))
    sch, _ = mk_sched(repo, ft)
    p = repo.create_project("P")
    ids = [repo.upsert_lead({"name": f"L{i}", "phone": f"98400{i:05d}"}, project_id=p)[0] for i in range(20)]
    a1 = repo.add_wa_account("A")
    tid = repo.add_template("t", "whatsapp", "Hi")
    row = sched_row(repo, sch, source_mode="random_fresh", template_id=tid, project_id=p, count=6, max_per_run=4,
                    accounts=f'["{a1}"]')
    assert max_messages(row) == 4
    p1 = prepare_run(repo, row, now=ft.t, tz=UTC, status_fn=lambda c, i: "connected", seed=7, dry_run=True)
    p2 = prepare_run(repo, row, now=ft.t, tz=UTC, status_fn=lambda c, i: "connected", seed=7, dry_run=True)
    assert p1.lead_ids == p2.lead_ids and len(p1.lead_ids) == 4 and repo.queue_counts("whatsapp") == {}


def test_prepare_run_blocks_without_queueing_leads(repo):
    ft = FakeTime(at(2026, 9, 24, 22, 0))                                   # 22:00 = quiet hours
    sch, _ = mk_sched(repo, ft)
    p = repo.create_project("P")
    for i in range(3):
        repo.upsert_lead({"name": f"L{i}", "phone": f"98500{i:05d}"}, project_id=p)
    a1 = repo.add_wa_account("A")
    tid = repo.add_template("t", "whatsapp", "Hi")
    row = sched_row(repo, sch, source_mode="fresh", template_id=tid, project_id=p, count=3, accounts=f'["{a1}"]')
    ok_status = lambda c, i: "connected"  # noqa: E731
    plan = prepare_run(repo, row, now=ft.t, tz=UTC, status_fn=ok_status)
    assert not plan.ok and "Quiet hours" in plan.reason and repo.queue_counts("whatsapp") == {}
    row2 = repo.get_schedule(row["id"])
    ft.t = at(2026, 9, 24, 11, 0)
    plan = prepare_run(repo, row2, now=ft.t, tz=UTC, status_fn=lambda c, i: "logged_out")
    assert not plan.ok and "No selected account can send" in plan.reason and repo.queue_counts("whatsapp") == {}
    outreach.save_run_state(repo, "whatsapp", {"state": "fault", "code": "logged_out", "message": "logged out"})
    plan = prepare_run(repo, row2, now=ft.t, tz=UTC, status_fn=ok_status)
    assert not plan.ok and "paused by a problem" in plan.reason and repo.queue_counts("whatsapp") == {}
    outreach.clear_run_state(repo, "whatsapp")
    # quiet hours are ignored when the schedule opts out of them
    ft.t = at(2026, 9, 24, 22, 0)
    repo.update_schedule(row["id"], respect_quiet=0)
    plan = prepare_run(repo, repo.get_schedule(row["id"]), now=ft.t, tz=UTC, status_fn=ok_status)
    assert plan.ok and plan.queued == 3
    assert schedule_limits(repo, repo.get_schedule(row["id"])).in_quiet_hours(22) is False


def test_prepare_run_queue_mode_uses_existing_queue_and_campaign(repo):
    ft = FakeTime(at(2026, 9, 24, 10, 0))
    sch, _ = mk_sched(repo, ft)
    a1 = repo.add_wa_account("A")
    cid = repo.create_campaign("C", "whatsapp")
    ids = [mk_lead(repo, i) for i in range(6)]
    outreach.enqueue(repo, ids[:4], "whatsapp", body="x", campaign_id=cid)
    outreach.enqueue(repo, ids[4:], "whatsapp", body="y")
    row = sched_row(repo, sch, source_mode="queue", campaign_id=cid, count=10, accounts=f'["{a1}"]')
    plan = prepare_run(repo, row, now=ft.t, tz=UTC, status_fn=lambda c, i: "connected")
    assert plan.ok and plan.queued == 0 and plan.campaign_id == cid and plan.preflight.planned == 4
    row_all = sched_row(repo, sch, name="all", source_mode="queue", count=10, accounts=f'["{a1}"]')
    plan2 = prepare_run(repo, row_all, now=ft.t, tz=UTC, status_fn=lambda c, i: "connected")
    assert plan2.ok and plan2.preflight.planned == 6 and plan2.campaign_id is None
    empty = sched_row(repo, sch, name="empty", source_mode="queue", campaign_id=repo.create_campaign("E", "whatsapp"),
                      accounts=f'["{a1}"]')
    plan3 = prepare_run(repo, empty, now=ft.t, tz=UTC, status_fn=lambda c, i: "connected")
    assert not plan3.ok and "Nothing eligible" in plan3.reason
