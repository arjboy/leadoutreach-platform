"""Milestone O safety core: crash recovery, contact history, per-account caps + rotation, auto-pause triggers,
pre-flight, lead sources, status numbers, warning-dialog logic, send log, migration v4. No Qt, fake clock + senders."""
import csv
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from leadgen.db import migrations
from leadgen.db.connection import Database
from leadgen.services import (email_auth, history_check, lead_sources, msg_stats, outreach, preflight, queue_view,
                              sendlog)
from leadgen.services.accounts import AccountPool
from leadgen.services.outreach import (ChannelUnavailable, Limits, OutreachRunner, SendError, classify_failure,
                                       enqueue, utc_str)

from .test_outreach import FakeSender, FakeTime, T0, UTC, lim, mk_lead, names, runner

CONNECTED = lambda ch, aid: "connected"  # noqa: E731


def wa_accounts(repo, n=2, caps=None):
    ids = [repo.add_wa_account(f"Acc{i + 1}") for i in range(n)]
    for i, c in zip(ids, caps or []):
        repo.update_wa_account(i, daily_cap=c)
    return [str(i) for i in ids]


def pool_for(repo, ft, accounts=None, rotate=False, status_fn=CONNECTED, channel="whatsapp", limits=None):
    return AccountPool.build(repo, channel, accounts, rotate, status_fn, limits or lim(), ft.time, UTC)


def fill_queue(repo, n, channel="whatsapp", start=0, **kw):
    ids = [mk_lead(repo, start + i) for i in range(n)]
    enqueue(repo, ids, channel, body="Hi {name}", **kw)
    return ids


# ---------------------------------------------------------------- crash recovery: sending -> needs_review, no resend
def test_marker_is_durable_before_the_send_call(repo):
    ft = FakeTime()
    ids = fill_queue(repo, 2)
    seen = []

    def send(item, lead):
        row = repo.get_queue_item(item["id"])
        seen.append((row["status"], row["attempt_id"], row["attempts"], item["attempt_id"]))
        return True, None
    runner(repo, ft, send).run()
    assert len(seen) == 2
    for status, attempt, attempts, payload_attempt in seen:
        assert status == "sending" and attempt and attempt == payload_attempt and attempts == 1
    assert repo.queue_counts("whatsapp") == {"sent": 2}


def test_crash_mid_send_becomes_needs_review_and_is_never_resent(repo):
    ft = FakeTime()
    ids = fill_queue(repo, 3)

    class Crash(BaseException):     # simulates the process dying: nothing after the send call runs
        pass

    def dying(item, lead):
        raise Crash()
    r = runner(repo, ft, dying)
    with pytest.raises(Crash):
        r.run()
    first = repo.list_queue("whatsapp", "sending")
    assert len(first) == 1                                    # durable marker survived the "crash"
    qid = first[0]["id"]
    assert outreach.load_run_state(repo, "whatsapp")["state"] == "running"

    # app restart: startup recovery
    recovered = outreach.recover_interrupted(repo)
    assert recovered == [qid]
    row = repo.get_queue_item(qid)
    assert row["status"] == "needs_review" and row["error_code"] == "interrupted" and "may or may not" in row["error"]
    assert outreach.load_run_state(repo, "whatsapp")["state"] == "interrupted"
    hist = repo.contact_rows(repo.get_lead(row["lead_id"])["phone_norm"], results=("needs_review",))
    assert len(hist) == 1 and hist[0]["queue_id"] == qid
    assert repo.get_activity(row["lead_id"])[0]["kind"] == "needs_review"

    # the next run sends the OTHER two and never touches the interrupted one
    send = FakeSender(ft)
    runner(repo, ft, send).run()
    sent_leads = {c[2]["id"] for c in send.calls}
    assert row["lead_id"] not in sent_leads and len(send.calls) == 2
    assert repo.get_queue_item(qid)["status"] == "needs_review"
    # the runner itself also recovers a stale 'sending' item (no double send even without startup recovery)
    lid = mk_lead(repo, 9)
    enqueue(repo, [lid], "whatsapp", body="x")
    stale = repo.list_queue("whatsapp", "pending")[0]["id"]
    repo.claim_queue_item(stale, "att", "")
    send2 = FakeSender(ft)
    runner(repo, ft, send2).run()
    assert not send2.calls and repo.get_queue_item(stale)["status"] == "needs_review"


def test_needs_review_counts_toward_the_cap_and_blocks_duplicates(repo):
    ft = FakeTime()
    a = mk_lead(repo, 1)
    enqueue(repo, [a], "whatsapp", body="x")
    qid = repo.list_queue("whatsapp")[0]["id"]
    repo.claim_queue_item(qid, "att", "", at=utc_str(ft.t))
    repo.interrupted_to_review("whatsapp", "interrupted")
    day = datetime(2026, 9, 24, tzinfo=UTC)
    assert repo.count_sent_between("whatsapp", utc_str(day.timestamp()), utc_str((day + timedelta(days=1)).timestamp())) == 1
    c = enqueue(repo, [a], "whatsapp", body="again", allow_resend=True)
    assert c["duplicate"] == 1 and c["queued"] == 0             # even with the override: it is under review


def test_resolve_review_delivered_retry_skip(repo):
    ft = FakeTime()
    ids = fill_queue(repo, 3)
    for q in repo.list_queue("whatsapp"):
        repo.claim_queue_item(q["id"], "a", "", at=utc_str(ft.t))
    repo.interrupted_to_review("whatsapp", "x")
    qs = [q["id"] for q in repo.list_queue("whatsapp", "needs_review")]
    assert len(qs) == 3
    assert queue_view.resolve_review(repo, [qs[0]], "delivered", now=utc_str(ft.t)) == 1
    assert queue_view.resolve_review(repo, [qs[1]], "retry", now=utc_str(ft.t)) == 1
    assert queue_view.resolve_review(repo, [qs[2]], "skip", now=utc_str(ft.t)) == 1
    assert queue_view.resolve_review(repo, [qs[0]], "skip") == 0        # only needs_review items can be resolved
    assert repo.get_queue_item(qs[0])["status"] == "sent" and repo.get_lead(ids[0])["status"] == "sent"
    assert repo.get_queue_item(qs[1])["status"] == "pending" and repo.get_queue_item(qs[1])["override_history"] == 1
    assert repo.get_queue_item(qs[2])["status"] == "skipped"
    # 'delivered' keeps the contact record (never re-messaged in the window); 'retry'/'skip' clear it
    p0, p1, p2 = (repo.get_lead(i)["phone_norm"] for i in ids)
    assert repo.contact_rows(p0) and not repo.contact_rows(p1) and not repo.contact_rows(p2)
    # the retried item is now allowed to go (override) and is sent exactly once
    send = FakeSender(ft)
    runner(repo, ft, send).run()
    assert [c[2]["id"] for c in send.calls] == [ids[1]]
    with pytest.raises(ValueError):
        queue_view.resolve_review(repo, qs, "bogus")


def test_remove_items_never_deletes_needs_review(repo):
    ft = FakeTime()
    fill_queue(repo, 1)
    q = repo.list_queue("whatsapp")[0]["id"]
    repo.claim_queue_item(q, "a", "")
    repo.interrupted_to_review("whatsapp", "x")
    assert queue_view.remove_items(repo, [q]) == 0 and repo.get_queue_item(q)["status"] == "needs_review"


# ---------------------------------------------------------------- global contact history window
def test_contact_history_window_across_projects_and_accounts(repo):
    ft = FakeTime()
    p1, p2 = repo.create_project("One"), repo.create_project("Two")
    a, _ = repo.upsert_lead({"name": "Shop", "phone": "9812300001", "email": "s@x.com"}, project_id=p1)
    b, _ = repo.upsert_lead({"name": "Shop (dup in project two)", "phone": "9812300001"}, project_id=p2)
    accs = wa_accounts(repo, 2)
    enqueue(repo, [a], "whatsapp", body="hi")
    send = FakeSender(ft)
    runner(repo, ft, send, pool=pool_for(repo, ft, [accs[0]])).run()
    assert len(send.calls) == 1
    assert repo.get_queue_item(repo.list_queue("whatsapp")[0]["id"])["account_id"] == accs[0]

    # same phone, other project, other account, 5 days later: blocked at enqueue
    ft.t += 5 * 86400
    c = enqueue(repo, [b], "whatsapp", body="hi")
    assert c["queued"] == 0 and c["recently_contacted"] == 1
    plan = queue_view.plan_enqueue(repo, [b], "whatsapp", body="hi", now=ft.t)
    assert plan["counts"]["recently_contacted"] == 1 and plan["counts"]["queued"] == 0     # dry run mirrors enqueue
    # the user's explicit override queues it and the runner honours the override
    c = enqueue(repo, [b], "whatsapp", body="hi", allow_resend=True)
    assert c["queued"] == 1
    send2 = FakeSender(ft)
    runner(repo, ft, send2, pool=pool_for(repo, ft, [accs[1]])).run()
    assert len(send2.calls) == 1 and send2.calls[0][1]["account_id"] == accs[1]

    # beyond the window (default 30 days) it is allowed again without override
    ft.t += 40 * 86400
    c = enqueue(repo, [b], "whatsapp", body="later", now=ft.t)
    assert c["queued"] == 1
    # a window of 0 disables the guard entirely
    assert repo.contact_history_days() == 30
    repo.set_setting("outreach.history_days", "0")
    assert enqueue(repo, [a], "whatsapp", body="zero", allow_resend=False)["recently_contacted"] == 0


def test_runner_guard_blocks_items_queued_before_the_history_existed(repo):
    ft = FakeTime()
    p1, p2 = repo.create_project("One"), repo.create_project("Two")
    a, _ = repo.upsert_lead({"name": "A", "phone": "9812300002"}, project_id=p1)
    b, _ = repo.upsert_lead({"name": "B", "phone": "9812300002"}, project_id=p2)
    repo.add_contact(a, "whatsapp", repo.get_lead(a)["phone_norm"], "1", utc_str(ft.t - 3 * 86400), "sent", None)
    repo.add_queue_item(b, "whatsapp", "hello")                       # bypasses enqueue on purpose
    send = FakeSender(ft)
    r = runner(repo, ft, send)
    r.run()
    assert not send.calls
    it = repo.list_queue("whatsapp")[0]
    assert it["status"] == "skipped" and it["error"] == "contact_history"
    # email channel is checked by address, independent of the phone
    assert not repo.contacted_since("email", "a@x.com", utc_str(ft.t - 86400))


# ---------------------------------------------------------------- rotation + per-account caps + warm-up
def test_rotation_round_robin_skips_capped_and_disconnected_accounts(repo):
    ft = FakeTime()
    a1, a2, a3 = wa_accounts(repo, 3, caps=[2, 3, 5])
    status = {a1: "connected", a2: "connected", a3: "logged_out"}
    fill_queue(repo, 10)
    send = FakeSender(ft)
    pool = pool_for(repo, ft, [a1, a2, a3], rotate=True, status_fn=lambda ch, i: status[i])
    r = runner(repo, ft, send, pool=pool)
    r.run()
    used = [c[1]["account_id"] for c in send.calls]
    assert used[:4] == [a1, a2, a1, a2]                       # round robin
    assert used.count(a1) == 2 and used.count(a2) == 3 and a3 not in used
    assert r.finish_reason == "daily_cap" and len(send.calls) == 5
    assert repo.queue_counts("whatsapp") == {"sent": 5, "pending": 5}
    # a3 reconnects: rotation resumes with it (its own cap 5) - a1/a2 stay capped
    status[a3] = "connected"
    send2 = FakeSender(ft)
    r2 = runner(repo, ft, send2, pool=pool_for(repo, ft, [a1, a2, a3], rotate=True, status_fn=lambda ch, i: status[i]))
    r2.run()
    assert {c[1]["account_id"] for c in send2.calls} == {a3} and len(send2.calls) == 5


def test_single_account_mode_uses_only_that_account_and_its_cap(repo):
    ft = FakeTime()
    a1, a2 = wa_accounts(repo, 2, caps=[2, 9])
    fill_queue(repo, 5)
    send = FakeSender(ft)
    r = runner(repo, ft, send, pool=pool_for(repo, ft, [a1], rotate=False))
    r.run()
    assert [c[1]["account_id"] for c in send.calls] == [a1, a1] and r.finish_reason == "daily_cap"


def test_per_account_warmup_is_tracked_separately(repo):
    ft = FakeTime()
    a1, a2 = wa_accounts(repo, 2)
    limits = lim(warmup=True, warmup_start=2, warmup_step=3, daily_cap=30)
    fill_queue(repo, 12)
    # day 1: a1 sends its 2-message warm-up allowance
    r = runner(repo, ft, FakeSender(ft), pool=pool_for(repo, ft, [a1], limits=limits), limits=limits)
    r.run()
    assert r.stats.sent == 2
    # day 2: a1 is on day 2 (cap 5) while brand-new a2 is still on its own day 1 (cap 2)
    ft.t += 86400
    pool = pool_for(repo, ft, [a1, a2], rotate=True, limits=limits)
    u = {x["id"]: x for x in pool.usage(ft.t)}
    assert u[a1]["cap"] == 5 and u[a2]["cap"] == 2
    send = FakeSender(ft)
    runner(repo, ft, send, pool=pool, limits=limits).run()
    used = [c[1]["account_id"] for c in send.calls]
    assert used.count(a1) == 5 and used.count(a2) == 2


def test_email_rotation_with_per_account_caps(repo):
    ft = FakeTime()
    for addr in ("one@x.com", "two@x.com"):
        email_auth._upsert(email_auth.Account(id=f"smtp:{addr}", provider="smtp", email=addr), repo)
    from leadgen.services.accounts import set_email_cap
    set_email_cap(repo, "smtp:one@x.com", 1)
    set_email_cap(repo, "smtp:two@x.com", 2)
    fill_queue(repo, 6, channel="email")
    send = FakeSender(ft)
    pool = AccountPool.build(repo, "email", None, True, None, Limits.defaults("email"), ft.time, UTC)
    assert [a.id for a in pool.accounts] == ["smtp:one@x.com", "smtp:two@x.com"]
    r = runner(repo, ft, send, channel="email", pool=pool, limits=lim())
    r.run()
    used = [c[1]["account_id"] for c in send.calls]
    assert used == ["smtp:one@x.com", "smtp:two@x.com", "smtp:two@x.com"] and r.finish_reason == "daily_cap"
    # an account that needs a fresh sign-in is never picked
    email_auth.set_status("smtp:two@x.com", email_auth.STATUS_REAUTH, repo)
    pool2 = AccountPool.build(repo, "email", None, True, None, Limits.defaults("email"), ft.time, UTC)
    assert [u["usable"] for u in pool2.usage(ft.t)] == [True, False]


# ---------------------------------------------------------------- auto-pause triggers
def _paused(r):
    return r.finish_reason == "aborted" and r.pause_code


def test_pause_consecutive_failures_persists_state(repo):
    ft = FakeTime()
    fill_queue(repo, 5)
    ev = []
    r = runner(repo, ft, FakeSender(ft, [(False, "weird")] * 5), events=ev)
    r.run()
    assert r.pause_code == "consecutive_failures" and "3 consecutive" in r.finish_message
    st = outreach.load_run_state(repo, "whatsapp")
    assert st["state"] == "fault" and st["code"] == "consecutive_failures" and st["failed"] == 3
    assert "auto_paused" in names(ev) and repo.queue_counts("whatsapp") == {"failed": 3, "pending": 2}
    # a fresh run clears the fault state (the user explicitly resumed)
    r2 = runner(repo, ft, FakeSender(ft))
    r2.run()
    assert outreach.load_run_state(repo, "whatsapp")["state"] == "finished"


@pytest.mark.parametrize("err,code", [
    (SendError("rate_limited", "rate_limited"), "rate_limited"),
    ("WhatsApp is limiting this account right now.", "rate_limited"),
    (SendError("Gmail sending limit reached.", "quota"), "rate_limited"),
    (SendError("Sign in again for x", "auth"), "auth_failed"),
])
def test_pause_immediately_on_rate_limit_and_auth(repo, err, code):
    ft = FakeTime()
    fill_queue(repo, 4)
    send = FakeSender(ft, [(False, err)])
    r = runner(repo, ft, send)
    r.run()
    assert len(send.calls) == 1 and r.pause_code == code and _paused(r)
    assert repo.queue_counts("whatsapp") == {"failed": 1, "pending": 3}


def test_ack_timeout_goes_to_needs_review_pauses_and_is_not_retried(repo):
    ft = FakeTime()
    ids = fill_queue(repo, 3)
    send = FakeSender(ft, [(False, SendError("timeout", "timeout", uncertain=True))])
    r = runner(repo, ft, send)
    r.run()
    assert r.pause_code == "ack_timeout" and len(send.calls) == 1
    it = repo.list_queue("whatsapp", "needs_review")[0]
    assert it["error_code"] == "timeout" and repo.get_lead(it["lead_id"])["status"] == "queued"
    assert repo.contact_rows(repo.get_lead(it["lead_id"])["phone_norm"], results=("needs_review",))
    assert r.stats.needs_review == 1 and r.stats.failed == 0
    r2 = runner(repo, ft, FakeSender(ft))
    r2.run()
    assert repo.get_queue_item(it["id"])["status"] == "needs_review"      # never retried by itself
    # plain "timeout" string from any sender is uncertain as well
    assert classify_failure("timeout").uncertain and classify_failure("timeout").pause == "ack_timeout"


def test_logged_out_channel_unavailable_requeues_and_names_the_code(repo):
    ft = FakeTime()
    fill_queue(repo, 2)
    r = runner(repo, ft, FakeSender(ft, [ChannelUnavailable("This WhatsApp account was logged out.", "logged_out")]))
    r.run()
    assert r.finish_reason == "channel_unavailable" and r.pause_code == "logged_out"
    assert repo.queue_counts("whatsapp") == {"pending": 2}
    assert outreach.load_run_state(repo, "whatsapp")["code"] == "logged_out"


def test_logged_out_account_rotates_to_the_next_account_then_pauses_when_none_left(repo):
    ft = FakeTime()
    a1, a2 = wa_accounts(repo, 2)
    fill_queue(repo, 4)
    calls = []

    def send(item, lead):
        calls.append(item["account_id"])
        if item["account_id"] == a1:
            raise ChannelUnavailable("logged out", "logged_out")
        return True, None
    ev = []
    r = runner(repo, ft, send, pool=pool_for(repo, ft, [a1, a2], rotate=True), events=ev)
    r.run()
    assert calls[0] == a1 and set(calls[1:]) == {a2} and r.stats.sent == 4     # a1 dropped, a2 carried on
    assert "account_paused" in names(ev)
    # everything down -> pause with the reason
    ft2 = FakeTime()
    fill_queue(repo, 2, start=50)
    r2 = runner(repo, ft2, lambda i, l: (True, None), pool=pool_for(repo, ft2, [a1, a2], rotate=True,
                                                                  status_fn=lambda ch, i: "logged_out"))
    r2.run()
    assert r2.finish_reason == "channel_unavailable" and r2.pause_code == "account_disconnected"
    assert "logged out" in r2.finish_message.lower()


def test_bounce_streak_pauses_and_success_resets_it(repo):
    ft = FakeTime()
    fill_queue(repo, 8, channel="email")
    bounce = SendError("Recipient address rejected (bounce).", "recipient")
    send = FakeSender(ft, [(False, bounce)] * 3)
    r = runner(repo, ft, send, channel="email", limits=lim(stop_after_consecutive_failures=99, stop_after_bounces=3))
    r.run()
    assert r.pause_code == "bounce_rate" and r.stats.failed == 3 and _paused(r)
    assert all(repo.get_lead(x["lead_id"])["status"] == "bad" for x in repo.list_queue("email", "failed"))
    # bounce, bounce, ok, bounce, bounce -> streak resets on success, no pause
    send2 = FakeSender(ft, [(False, bounce), (False, bounce), (True, None), (False, bounce), (False, bounce)])
    r2 = runner(repo, ft, send2, channel="email", limits=lim(stop_after_consecutive_failures=99, stop_after_bounces=3))
    r2.run()
    assert r2.pause_code == "" and r2.finish_reason == "queue_empty"


def test_unexpected_exception_and_db_error_fail_safe(repo, monkeypatch):
    ft = FakeTime()
    fill_queue(repo, 2)
    r = runner(repo, ft, FakeSender(ft, [ValueError("boom")]))
    r.run()
    assert r.pause_code == "unexpected_error"
    assert repo.list_queue("whatsapp", "needs_review")[0]["error"].startswith("ValueError")
    # the send succeeded but the result cannot be saved: the item stays 'sending' (-> needs_review on restart)
    ft2 = FakeTime()
    repo.cancel_pending("whatsapp")
    fill_queue(repo, 1, start=60)
    orig = repo.add_contact

    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(repo, "add_contact", broken)
    r2 = runner(repo, ft2, FakeSender(ft2))
    r2.run()
    monkeypatch.setattr(repo, "add_contact", orig)
    assert r2.pause_code == "db_error"
    stuck = repo.list_queue("whatsapp", ["sending", "needs_review"])
    assert stuck and repo.get_queue_item(stuck[-1]["id"])["status"] == "sending"
    assert outreach.recover_interrupted(repo)               # restart -> needs_review, never resent


def test_batch_send_next_n_and_campaign_filter(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(6)]
    cid = repo.create_campaign("C", "whatsapp")
    enqueue(repo, ids[:3], "whatsapp", body="x", campaign_id=cid)
    enqueue(repo, ids[3:], "whatsapp", body="y")
    send = FakeSender(ft)
    r = runner(repo, ft, send, max_messages=2, campaign_id=cid)
    r.run()
    assert r.finish_reason == "batch_done" and len(send.calls) == 2
    assert {c[2]["id"] for c in send.calls} <= set(ids[:3])
    assert repo.queue_counts("whatsapp") == {"sent": 2, "pending": 4}
    r2 = runner(repo, ft, FakeSender(ft), max_messages=0)
    r2.run()
    assert r2.finish_reason == "batch_done" and r2.stats.sent == 0
    # failures count toward the batch too (N = hard upper bound on attempts)
    r3 = runner(repo, ft, FakeSender(ft, [(False, "invalid_number")] * 3), max_messages=3)
    r3.run()
    assert r3.attempts == 3 and r3.finish_reason == "batch_done"


def test_persisted_running_state_survives_and_start_clears_fault_for_the_next_run(repo):
    ft = FakeTime()
    fill_queue(repo, 1)
    outreach.save_run_state(repo, "whatsapp", {"state": "fault", "code": "logged_out", "message": "x"})
    pf = preflight.build_preflight(repo, "whatsapp", 1, pool=pool_for(repo, ft, wa_accounts(repo, 1)), clock=ft.time,
                                   tz=UTC, limits=lim())
    assert any("last run was paused" in w for w in pf.warnings)
    runner(repo, ft, FakeSender(ft)).run()
    assert outreach.load_run_state(repo, "whatsapp")["state"] == "finished"


# ---------------------------------------------------------------- pre-flight numbers
def test_preflight_numbers_and_first_three_messages(repo):
    ft = FakeTime()
    a1, a2 = wa_accounts(repo, 2, caps=[3, 4])
    ids = [mk_lead(repo, i) for i in range(12)]
    enqueue(repo, ids, "whatsapp", body="Hello {first_name}!")
    repo.set_setting("wa.typing_mode", "natural")
    limits = lim(min_delay_s=40, max_delay_s=80)
    pf = preflight.build_preflight(repo, "whatsapp", 20, accounts=[a1, a2], rotate=True, status_fn=CONNECTED,
                                   clock=ft.time, tz=UTC, limits=limits)
    assert pf.pending == 12 and pf.caps_remaining == 7 and pf.planned == 7 and pf.can_start
    assert [u["remaining"] for u in pf.accounts] == [3, 4]
    assert [f["account"] for f in pf.first] == ["Acc1", "Acc2", "Acc1"] and len(pf.first) == 3
    assert pf.first[0]["body"] == "Hello Shop!"
    assert pf.est_seconds == pytest.approx(6 * 60 + 7 * 5.0)         # (planned-1) * avg gap + planned * overhead
    assert any("Only 7 of the 20" in w for w in pf.warnings)
    pf2 = preflight.build_preflight(repo, "whatsapp", 3, accounts=[a1], status_fn=CONNECTED, clock=ft.time, tz=UTC,
                                    limits=limits)
    assert pf2.planned == 3 and pf2.requested == 3 and not pf2.warnings
    assert preflight.fmt_duration(45) == "45 s" and preflight.fmt_duration(3900) == "1 h 5 min"


def test_preflight_skip_counts_blockers_and_warnings(repo):
    ft = FakeTime()
    a1, a2 = wa_accounts(repo, 2)
    ids = [mk_lead(repo, i) for i in range(6)]
    enqueue(repo, ids, "whatsapp", body="x")
    repo.add_suppression(phone=repo.get_lead(ids[0])["phone_norm"])       # suppressed AFTER queueing
    repo.update_lead(ids[1], {"status": "optout"})
    repo.add_contact(ids[2], "whatsapp", repo.get_lead(ids[2])["phone_norm"], "1", utc_str(ft.t - 86400 * 3), "sent")
    st = {a1: "connected", a2: "logged_out"}
    pf = preflight.build_preflight(repo, "whatsapp", 0, accounts=[a1, a2], rotate=True, status_fn=lambda c, i: st[i],
                                   clock=ft.time, tz=UTC, limits=lim())
    assert pf.skips == {"suppressed": 1, "opted_out": 1, "contact_history": 1}
    assert pf.planned == 3 and pf.pending == 6
    assert any("Acc2" in w and "logged out" in w for w in pf.warnings)
    assert [t for _, n, t in pf.skip_lines if n] and pf.skip_lines[0][1] == 1
    # nothing connected -> blocked with the reason
    pf2 = preflight.build_preflight(repo, "whatsapp", 5, accounts=[a1, a2], status_fn=lambda c, i: "logged_out",
                                    clock=ft.time, tz=UTC, limits=lim())
    assert not pf2.can_start and "No selected account can send" in pf2.blockers[0]
    # no accounts at all
    pf3 = preflight.build_preflight(repo, "email", 5, clock=ft.time, tz=UTC, limits=lim())
    assert not pf3.can_start and "No email account" in pf3.blockers[0]
    # capped accounts
    for i in range(3):
        repo.add_queue_item(ids[3], "whatsapp", "x")
    limits = lim(daily_cap=1)
    r = runner(repo, ft, FakeSender(ft), pool=pool_for(repo, ft, [a1], limits=limits), limits=limits, max_messages=1)
    r.run()
    pf4 = preflight.build_preflight(repo, "whatsapp", 5, accounts=[a1], status_fn=CONNECTED, clock=ft.time, tz=UTC,
                                    limits=limits)
    assert not pf4.can_start and "daily limit" in pf4.blockers[0]


def test_preflight_quiet_hours_delay_the_estimate(repo):
    ft = FakeTime(datetime(2026, 9, 24, 22, 0, tzinfo=UTC).timestamp())        # 22:00, quiet 21-09
    a1 = wa_accounts(repo, 1)[0]
    fill_queue(repo, 2)
    pf = preflight.build_preflight(repo, "whatsapp", 2, accounts=[a1], status_fn=CONNECTED, clock=ft.time, tz=UTC,
                                   limits=lim())
    assert pf.quiet_now and pf.starts_in_s == pytest.approx(11 * 3600) and pf.est_seconds > 11 * 3600
    assert any("Quiet hours" in w for w in pf.warnings)


# ---------------------------------------------------------------- lead sources
def seed_leads(repo, n=20, project=None, **kw):
    out = []
    for i in range(n):
        d = {"name": f"L{i}", "phone": f"98200{i:05d}", "email": f"l{i}@ex.com", "city": "Pune" if i % 2 else "Delhi",
             "rating": 3.5 if i % 3 == 0 else 4.7, "website": "" if i % 3 == 0 else "http://x.com"}
        d.update(kw)
        out.append(repo.upsert_lead(d, project_id=project)[0])
    return out


def test_fresh_excludes_every_kind_of_contacted_lead(repo):
    p = repo.create_project("P")
    ids = seed_leads(repo, 12, project=p)
    ft = FakeTime()
    repo.add_contact(ids[0], "email", "l0@ex.com", "x", utc_str(ft.t - 999 * 86400), "sent")     # emailed long ago
    repo.add_contact(ids[1], "whatsapp", repo.get_lead(ids[1])["phone_norm"], "1", utc_str(ft.t), "needs_review")
    repo.add_contact(ids[2], "whatsapp", repo.get_lead(ids[2])["phone_norm"], "1", utc_str(ft.t), "failed")   # not contacted
    enqueue(repo, [ids[3]], "whatsapp", body="x")                       # queued
    repo.update_lead(ids[4], {"status": "optout"})
    repo.update_lead(ids[5], {"status": "bad"})
    repo.add_suppression(phone=repo.get_lead(ids[6])["phone_norm"])
    repo.update_lead(ids[7], {"phone": ""})                             # no phone
    repo.update_lead(ids[8], {"pipeline": "Contacted"})                 # contacted outside the app
    other, _ = repo.upsert_lead({"name": "twin", "phone": repo.get_lead(ids[9])["phone"]}, project_id=repo.create_project("Q"))
    repo.add_contact(other, "whatsapp", repo.get_lead(ids[9])["phone_norm"], "1", utc_str(ft.t), "sent")   # twin in another project
    fresh = lead_sources.fresh_ids(repo, p, channel="whatsapp")
    assert set(fresh) == {ids[2], ids[10], ids[11]}
    # "fresh" means never contacted on ANY channel: a WhatsApp contact makes the lead non-fresh for email too
    em = lead_sources.fresh_ids(repo, p, channel="email")
    assert set(em) == {ids[2], ids[7], ids[10], ids[11]}            # ids[7] has no phone but has an email
    assert lead_sources.count_fresh(repo, p, None, "whatsapp") == 3


def test_fresh_ordering_score_then_newest_and_filters(repo):
    p = repo.create_project("P")
    a = repo.upsert_lead({"name": "low-old", "phone": "9820000001", "rating": 4.8, "website": "http://a.com"}, project_id=p)[0]
    b = repo.upsert_lead({"name": "high-old", "phone": "9820000002", "rating": 2.0}, project_id=p)[0]
    c = repo.upsert_lead({"name": "high-new", "phone": "9820000003", "rating": 2.0, "city": "Goa"}, project_id=p)[0]
    d = repo.upsert_lead({"name": "med", "phone": "9820000004", "rating": 4.2, "website": "http://b.com"}, project_id=p)[0]
    repo.db.conn().execute("UPDATE leads SET created_at = '2026-01-01 00:00:00' WHERE id IN (?, ?)", (a, b))
    assert repo.get_lead(b)["score"] == "High" and repo.get_lead(a)["score"] == "Low"
    got = lead_sources.select_leads(repo, p, "fresh", 10)
    assert got == [c, b, d, a]                                # High newest, High older, Medium, Low
    assert lead_sources.select_leads(repo, p, "fresh", 2) == [c, b]
    assert lead_sources.select_leads(repo, p, "fresh", 10, {"city": "Goa"}) == [c]
    assert lead_sources.select_leads(repo, p, "fresh", 10, {"score": "Medium"}) == [d]
    # WhatsApp verification: verified first, known-not-on-WhatsApp excluded
    repo.set_wa_verified({repo.get_lead(a)["phone_norm"]: True, repo.get_lead(c)["phone_norm"]: False})
    got2 = lead_sources.select_leads(repo, p, "fresh", 10)
    assert got2[0] == a and c not in got2
    assert lead_sources.select_leads(repo, p, "fresh", 10, verified_only=True) == [a]


def test_random_fresh_is_seedable_and_uniform_over_the_fresh_set(repo):
    p = repo.create_project("P")
    ids = seed_leads(repo, 30, project=p)
    repo.update_lead(ids[0], {"status": "optout"})
    a = lead_sources.select_leads(repo, p, "random_fresh", 8, seed=42)
    b = lead_sources.select_leads(repo, p, "random_fresh", 8, seed=42)
    c = lead_sources.select_leads(repo, p, "random_fresh", 8, seed=43)
    assert a == b and a != c and len(set(a)) == 8 and ids[0] not in a
    seen = set()
    for s in range(60):
        seen |= set(lead_sources.select_leads(repo, p, "random_fresh", 5, seed=s))
    assert len(seen) > 20                                        # really samples across the whole set
    assert len(lead_sources.select_leads(repo, p, "random_fresh", 500, seed=1)) == 29      # n > pool = all of it


def test_selected_and_from_campaign_modes_exclude_suppressed(repo):
    p = repo.create_project("P")
    ids = seed_leads(repo, 6, project=p)
    repo.add_suppression(email="l1@ex.com")
    got = lead_sources.select_leads(repo, p, "selected", selected_ids=[ids[0], ids[1], ids[2], 9999, ids[0]])
    assert got == [ids[0], ids[2]]                              # suppressed / missing / duplicate dropped
    cid = repo.create_campaign("C", "whatsapp")
    enqueue(repo, ids[2:5], "whatsapp", body="x", campaign_id=cid)
    assert lead_sources.select_leads(repo, p, "from_campaign", campaign_id=cid) == ids[2:5]
    assert lead_sources.select_leads(repo, p, "from_campaign", 2, campaign_id=cid) == ids[2:4]
    with pytest.raises(ValueError):
        lead_sources.select_leads(repo, p, "nope")


def test_verify_numbers_marks_leads(repo):
    p = repo.create_project("P")
    ids = seed_leads(repo, 5, project=p)
    phones = [repo.get_lead(i)["phone_norm"] for i in ids]
    calls = []

    def verify(part):
        calls.append(list(part))
        return {ph: (True if phones.index(ph) % 3 == 0 else False if phones.index(ph) % 3 == 1 else None)
                for ph in part}
    prog = []
    res = lead_sources.verify_leads(repo, ids, verify, chunk=2, progress=lambda a, b: prog.append((a, b)))
    assert res["checked"] == 5 and res["on_whatsapp"] == 2 and res["not_on_whatsapp"] == 2 and res["unknown"] == 1
    assert [len(c) for c in calls] == [2, 2, 1] and prog[-1] == (5, 5)
    assert [repo.get_lead(i)["wa_verified"] for i in ids] == [1, 0, None, 1, 0]
    assert repo.get_lead(ids[0])["wa_verified_at"]
    cancelled = lead_sources.verify_leads(repo, ids, verify, chunk=2, cancel=lambda: True)
    assert cancelled["checked"] == 0


# ---------------------------------------------------------------- status numbers
def test_status_panel_aggregates_periods_filters_and_failures(repo):
    ft = FakeTime(datetime(2026, 9, 24, 12, 0, tzinfo=UTC).timestamp())
    a1, a2 = wa_accounts(repo, 2)
    p1, p2 = repo.create_project("One"), repo.create_project("Two")
    l1 = [repo.upsert_lead({"name": f"A{i}", "phone": f"97100{i:05d}"}, project_id=p1)[0] for i in range(6)]
    l2 = [repo.upsert_lead({"name": f"B{i}", "phone": f"97200{i:05d}"}, project_id=p2)[0] for i in range(3)]
    cid = repo.create_campaign("Camp", "whatsapp", project_id=p1)
    enqueue(repo, l1, "whatsapp", body="x", campaign_id=cid, allow_resend=True)
    enqueue(repo, l2, "whatsapp", body="y", allow_resend=True)
    q = {r["lead_id"]: r["id"] for r in repo.list_queue("whatsapp")}
    day = lambda d, h=9: utc_str(datetime(2026, 9, d, h, 0, tzinfo=UTC).timestamp())  # noqa: E731
    repo.claim_queue_item(q[l1[0]], "a", a1, at=day(24)); repo.set_queue_status(q[l1[0]], "sent", sent_at=day(24), at=day(24))
    repo.claim_queue_item(q[l1[1]], "a", a2, at=day(23)); repo.set_queue_status(q[l1[1]], "sent", sent_at=day(23), at=day(23))
    repo.claim_queue_item(q[l1[2]], "a", a1, at=day(10)); repo.set_queue_status(q[l1[2]], "sent", sent_at=day(10), at=day(10))
    repo.claim_queue_item(q[l1[3]], "a", a1, at=day(24)); repo.set_queue_status(q[l1[3]], "failed", "rate_limited", error_code="rate_limited", at=day(24, 11))
    repo.set_queue_status(q[l1[4]], "skipped", "suppressed", error_code="suppressed", at=day(24))
    repo.claim_queue_item(q[l2[0]], "a", a2, at=day(24)); repo.set_queue_status(q[l2[0]], "sent", sent_at=day(24, 10), at=day(24, 10))
    repo.claim_queue_item(q[l2[1]], "a", a2, at=day(24)); repo.set_queue_status(q[l2[1]], "needs_review", "t", error_code="timeout", at=day(24, 11))
    s = msg_stats.compute(repo, now=ft.t, tz=UTC)
    assert s.periods["today"] == {"sent": 2, "failed": 1, "queued": 2, "skipped": 1, "needs_review": 1}
    assert s.periods["week"]["sent"] == 3 and s.periods["all"]["sent"] == 4
    assert s.success_rate == pytest.approx(4 / 5) and s.success_rate_7d == pytest.approx(3 / 4)
    assert msg_stats.rate_text(s.success_rate) == "80%" and msg_stats.rate_text(None) == "n/a"
    by_proj = msg_stats.compute(repo, msg_stats.Filters(project_id=p2), now=ft.t, tz=UTC)
    assert by_proj.periods["all"]["sent"] == 1 and by_proj.periods["all"]["needs_review"] == 1
    assert msg_stats.compute(repo, msg_stats.Filters(campaign_id=cid), now=ft.t, tz=UTC).periods["all"]["sent"] == 3
    assert msg_stats.compute(repo, msg_stats.Filters(account_id=a2), now=ft.t, tz=UTC).periods["all"]["sent"] == 2
    assert msg_stats.compute(repo, msg_stats.Filters(channel="email"), now=ft.t, tz=UTC).periods["all"]["sent"] == 0
    d = dict(s.per_day)
    assert len(s.per_day) == 14 and d["2026-09-24"] == 2 and d["2026-09-23"] == 1 and "2026-09-10" not in d
    kinds = [(f.status, f.code, f.reason) for f in s.failures]
    assert kinds[0][:2] == ("needs_review", "timeout") and kinds[1][:2] == ("failed", "rate_limited")
    assert "limiting" in s.failures[1].reason and s.failures[1].advice
    assert len(msg_stats.recent_failures(repo, limit=1)) == 1
    # per-account usage (cap bars)
    pool = pool_for(repo, ft, [a1, a2], rotate=True)
    assert {u["id"]: u["sent_today"] for u in pool.usage(ft.t)} == {a1: 1, a2: 2}      # sent + needs_review count


def test_send_log_csv_export(repo, tmp_path):
    ft = FakeTime()
    a1 = wa_accounts(repo, 1)[0]
    ids = fill_queue(repo, 3)
    send = FakeSender(ft, [(True, None), (False, SendError("Network problem.", "network")),
                           (True, None)])
    runner(repo, ft, send, pool=pool_for(repo, ft, [a1]), limits=lim(stop_after_consecutive_failures=9)).run()
    out = tmp_path / "log.csv"
    n = sendlog.export_send_log(repo, out)
    rows = list(csv.DictReader(open(out, encoding="utf-8-sig", newline="")))
    assert n == len(rows) == 3
    assert set(rows[0]) == set(sendlog.COLUMNS)
    st = [r["result"] for r in rows]
    assert st.count("Sent") == 2 and st.count("Failed") == 1
    failed = next(r for r in rows if r["result"] == "Failed")
    assert failed["reason_code"] == "network" and "Network" in failed["reason"] and failed["account"] == "Acc1"
    assert rows[0]["to"].startswith("91") and rows[0]["lead"].startswith("Shop")
    assert sendlog.export_send_log(repo, tmp_path / "e.csv", channel="email") == 0


# ---------------------------------------------------------------- warning dialog logic
def test_already_outreached_plan_prechecked_select_clear_and_counts(repo):
    ft = FakeTime()
    ids = [mk_lead(repo, i) for i in range(10)]
    now = ft.t
    repo.add_contact(ids[0], "whatsapp", repo.get_lead(ids[0])["phone_norm"], "1", utc_str(now - 2 * 3600), "sent")
    repo.add_contact(ids[1], "email", "shop1@example.com", "smtp:x", utc_str(now - 3 * 86400), "sent")
    repo.add_contact(ids[2], "whatsapp", repo.get_lead(ids[2])["phone_norm"], "1", utc_str(now - 200 * 86400), "sent")
    repo.add_contact(ids[2], "whatsapp", repo.get_lead(ids[2])["phone_norm"], "1", utc_str(now - 300 * 86400), "sent")
    assert history_check.build_plan(repo, ids[5:], now) is None
    plan = history_check.build_plan(repo, ids, now)
    assert plan.total == 10 and plan.n_contacted == 3
    assert [c.lead_id for c in plan.contacted] == [ids[0], ids[1], ids[2]]        # most recent first
    c0, c1, c2 = plan.contacted
    assert c0.channel == "whatsapp" and c0.within_window and c0.days_ago < 1
    assert c1.channel == "email" and c1.within_window and history_check.ago_text(c1.days_ago) == "3 days ago"
    assert not c2.within_window and c2.times == 2 and history_check.ago_text(c2.days_ago) == "6 months ago"
    assert plan.headline().startswith("We've already reached out to 3 of these 10 leads.")
    # pre-checked = remove everyone by default (safe)
    assert plan.n_removed == 3 and plan.n_kept == 7 and plan.live_count().startswith("7 leads will be added")
    plan.toggle(ids[1])
    assert plan.n_removed == 2 and plan.n_kept == 8
    plan.clear_all()
    assert plan.n_removed == 0 and plan.n_kept == 10 and "removed" not in plan.live_count()
    plan.select_all()
    assert plan.n_removed == 3
    plan.toggle(ids[0], False)
    keep, resend = plan.remove_selected_and_continue(ids)
    assert ids[1] not in keep and ids[2] not in keep and ids[0] in keep and resend is True
    plan.select_all()
    keep2, resend2 = plan.remove_selected_and_continue(ids)
    assert len(keep2) == 7 and resend2 is False
    assert history_check.RemovalPlan.keep_all_and_send_again(ids) == (ids, True)
    assert history_check.ago_text(0.2) == "today" and history_check.ago_text(1) == "yesterday"
    assert history_check.ago_text(20) == "2 weeks ago" and history_check.ago_text(800) == "2 years ago"
    assert plan.toggle(999) is None and plan.n_removed == 3            # unknown ids are ignored


def test_prior_contacts_match_on_email_or_phone_and_show_account_and_campaign(repo):
    ft = FakeTime()
    a1 = wa_accounts(repo, 1)[0]
    cid = repo.create_campaign("Diwali push", "whatsapp")
    lead = mk_lead(repo, 1)
    twin = repo.upsert_lead({"name": "Twin", "phone": "9000000000", "email": "shop1@example.com"},
                            project_id=repo.create_project("Other"))[0]
    repo.add_contact(lead, "whatsapp", repo.get_lead(lead)["phone_norm"], a1, utc_str(ft.t - 86400), "sent", None, cid)
    hit = history_check.find_prior_contacts(repo, [twin, lead], ft.t)
    assert {h.lead_id for h in hit} == {lead}
    h = hit[0]
    assert h.account == "Acc1" and h.campaign == "Diwali push" and h.channel == "whatsapp"
    # a lead sharing only the EMAIL is caught as well (contacted by email earlier)
    repo.add_contact(lead, "email", "shop1@example.com", "smtp:me@x.com", utc_str(ft.t - 3600), "sent")
    hit2 = {x.lead_id: x for x in history_check.find_prior_contacts(repo, [twin, lead], ft.t)}
    assert set(hit2) == {twin, lead} and hit2[twin].channel == "email" and hit2[twin].account == "me@x.com"


# ---------------------------------------------------------------- migration v4 from v3 with data
def test_migration_v4_from_v3_keeps_every_row_and_backfills_history(tmp_path):
    db = Database(tmp_path / "old.db")
    real = migrations.MIGRATIONS
    migrations.MIGRATIONS = real[:3]
    try:
        assert migrations.migrate(db) == 3
    finally:
        migrations.MIGRATIONS = real
    c = db.conn()
    c.execute("INSERT INTO projects(name, created_at) VALUES ('P', datetime('now'))")
    for i in range(4):
        c.execute("INSERT INTO leads(name, phone, phone_norm, email, created_at, updated_at, project_id) "
                  "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'), 1)",
                  (f"L{i}", f"9{i}", f"919800000{i}", f"Mail{i}@X.com"))
    c.execute("INSERT INTO campaigns(name, channel, created_at, project_id) VALUES ('C', 'whatsapp', datetime('now'), 1)")
    rows = [(1, "whatsapp", "sent", "2026-09-01 10:00:00"), (2, "email", "sent", "2026-09-02 10:00:00"),
            (3, "whatsapp", "pending", None), (4, "whatsapp", "sending", None), (1, "email", "failed", None)]
    for lid, ch, st, sent in rows:
        c.execute("INSERT INTO outreach_queue(lead_id, channel, body, status, sent_at, campaign_id, error) "
                  "VALUES (?, ?, 'body', ?, ?, 1, ?)", (lid, ch, st, sent, "boom" if st == "failed" else ""))
    c.execute("INSERT INTO settings(key, value) VALUES ('k', 'v')")
    assert migrations.migrate(db) == 5
    q = c.execute("SELECT * FROM outreach_queue ORDER BY id").fetchall()
    assert [r["status"] for r in q] == ["sent", "sent", "pending", "sending", "failed"] and q[4]["error"] == "boom"
    assert [r["attempts"] for r in q] == [1, 1, 0, 1, 1] and q[0]["campaign_id"] == 1 and q[0]["sent_at"]
    assert all(r["attempt_id"] == "" and r["account_id"] == "" and r["override_history"] == 0 for r in q)
    h = c.execute("SELECT * FROM contact_history ORDER BY queue_id").fetchall()
    assert [(r["channel"], r["target"], r["result"], r["queue_id"]) for r in h] == [
        ("whatsapp", "9198000000", "sent", 1), ("email", "mail1@x.com", "sent", 2)]      # email lower-cased
    assert h[0]["ts"] == "2026-09-01 10:00:00" and h[0]["project_id"] == 1
    c.execute("INSERT INTO outreach_queue(lead_id, channel, body, status) VALUES (1, 'whatsapp', 'x', 'needs_review')")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO outreach_queue(lead_id, channel, body, status) VALUES (1, 'whatsapp', 'x', 'bogus')")
    assert c.execute("SELECT value FROM settings WHERE key = 'k'").fetchone()["value"] == "v"
    new_id = c.execute("INSERT INTO outreach_queue(lead_id, channel, body) VALUES (1, 'email', 'z')").lastrowid
    assert new_id > 5                                                     # AUTOINCREMENT continues, ids are stable
    for tbl in ("schedules", "schedule_runs", "contact_history"):
        assert c.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0] >= 0
    assert "wa_verified" in [r["name"] for r in c.execute("PRAGMA table_info(leads)")]
    assert {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")} >= {
        "ix_queue_status", "ix_queue_lead", "ix_queue_campaign", "ux_hist_queue"}
    assert migrations.migrate(db) == 5 and migrations.current_version(db) == 5
    db.close()


def test_history_survives_lead_deletion(repo):
    ft = FakeTime()
    lead = mk_lead(repo, 1)
    phone = repo.get_lead(lead)["phone_norm"]
    fill_queue_one = enqueue(repo, [lead], "whatsapp", body="x")
    runner(repo, ft, FakeSender(ft)).run()
    repo.delete_lead(lead)
    assert repo.contact_rows(phone)                                        # the number can never look "fresh" again
    new = repo.upsert_lead({"name": "Re-scraped", "phone": "98123" + "00001"})[0]
    assert lead_sources.fresh_ids(repo, None) == []


def test_classify_failure_table():
    f = classify_failure
    assert f("not_on_whatsapp").non_fatal and f("invalid_email").non_fatal
    assert f(SendError("x", "recipient")).bounce and f(SendError("x", "recipient")).non_fatal
    assert f("something odd").pause == "" and not f("something odd").non_fatal
    assert f("Gmail refused: quota exceeded").pause == "rate_limited"
    assert f("Google login expired or was revoked. Sign in with Google again.").pause == "auth_failed"
    assert f(SendError("whatever", "send_failed", uncertain=True)).uncertain
    assert outreach.pause_text("ack_timeout").startswith("A send was not confirmed")
    assert "Check the details" in outreach.pause_text("nope")
