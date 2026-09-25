"""Local plan-usage counters: rollover, month, clock rollback, tamper, limits."""
from datetime import datetime

import pytest

from leadgen import entitlements as E
from leadgen.db.repo import Repo
from leadgen.services import usage_meter as um


def ts(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm).timestamp()


class Clk:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def repo(tmp_path):
    r = Repo(tmp_path / "t.db")
    yield r
    r.close()


def make(repo, clk, **limits):
    ent = E.Entitlements(limits)
    return um.UsageMeter(repo, clk, key=b"k" * 32, ent=lambda: ent), ent


def test_counts_per_day_and_month_and_resets_at_midnight(repo):
    clk = Clk(ts(2026, 3, 10, 23, 50))
    m, ent = make(repo, clk, leads_per_day=3, leads_per_month=5)
    m.add("leads_added", 2)
    assert m.used("leads_added") == 2 and m.used("leads_added", "month") == 2
    assert m.reached("leads_added") is None and m.remaining("leads_added") == 1
    m.add("leads_added")
    assert m.reached("leads_added") == "leads_per_day" and m.remaining("leads_added") == 0
    clk.t = ts(2026, 3, 11, 0, 5)                       # local midnight passed: new day, same month
    assert m.used("leads_added") == 0 and m.used("leads_added", "month") == 3
    assert m.reached("leads_added") is None
    m.add("leads_added", 2)
    assert m.reached("leads_added") == "leads_per_month"     # month total 5 of 5
    clk.t = ts(2026, 4, 1, 0, 1)
    assert m.used("leads_added", "month") == 0 and m.reached("leads_added") is None


def test_unlimited_zero_and_other_metrics(repo):
    clk = Clk(ts(2026, 3, 10))
    m, _ = make(repo, clk, searches_per_day=0, messages_per_day=2)
    assert m.reached("searches") == "searches_per_day"        # 0 = blocked outright
    assert m.reached("leads_added") is None and m.remaining("leads_added") is None
    m.add("messages_sent", 2)
    assert m.reached("messages_sent") == "messages_per_day" and m.remaining("searches") == 0
    m.add("nonsense")                                        # unknown metric ignored
    m.add("messages_sent", 0)


def test_clock_rollback_does_not_reopen_the_day_or_month(repo):
    clk = Clk(ts(2026, 3, 31, 12))
    m, _ = make(repo, clk, leads_per_day=2, leads_per_month=10)
    m.add("leads_added", 2)
    assert m.reached("leads_added") == "leads_per_day"
    clk.t = ts(2026, 3, 31, 12) - 5 * 3600                   # a few hours back, same day
    assert m.reached("leads_added") == "leads_per_day"
    clk.t = ts(2026, 3, 30, 9)                               # a whole day back
    assert m.reached("leads_added") == "leads_per_day" and m.used("leads_added") == 2
    clk.t = ts(2026, 4, 2, 9)
    assert m.used("leads_added") == 0
    clk.t = ts(2026, 3, 15, 9)                               # back into last month: still April for us
    assert m.used("leads_added", "month") == 0 and m.now() >= ts(2026, 4, 2, 9)


def test_tampered_row_counts_as_limit_reached_not_zero(repo):
    clk = Clk(ts(2026, 3, 10))
    m, _ = make(repo, clk, leads_per_day=5, leads_per_month=50, messages_per_day=5)
    m.add("leads_added", 5)
    repo.db.conn().execute("UPDATE usage_counters SET count=0 WHERE metric='leads_added' AND scope='day'")
    assert m.used("leads_added") >= um.TAMPERED and m.reached("leads_added") == "leads_per_day"
    m.add("leads_added")                                     # counting does not repair it
    assert m.reached("leads_added") == "leads_per_day"
    assert m.reached("messages_sent") is None                # other metrics unaffected
    row = m.snapshot()[0]
    assert row["used"] == 5 and row["remaining"] == 0
    clk.t = ts(2026, 3, 11)
    assert m.reached("leads_added") is None                  # a fresh day is a fresh row


def test_garbage_and_negative_rows_are_tamper(repo):
    clk = Clk(ts(2026, 3, 10))
    m, _ = make(repo, clk, searches_per_day=5)
    m.add("searches")
    c = repo.db.conn()
    c.execute("UPDATE usage_counters SET mac='' WHERE metric='searches' AND scope='day'")
    assert m.reached("searches") == "searches_per_day"
    c.execute("DELETE FROM usage_counters WHERE metric='searches'")
    c.execute("INSERT INTO usage_counters VALUES('day', ?, 'searches', -3, 'x')", (um._period("day", clk.t),))
    assert m.reached("searches") == "searches_per_day"


def test_wrong_key_means_tamper(repo):
    clk = Clk(ts(2026, 3, 10))
    m, ent = make(repo, clk, searches_per_day=5)
    m.add("searches")
    m2 = um.UsageMeter(repo, clk, key=b"z" * 32, ent=lambda: ent)       # e.g. the key file was deleted and recreated
    assert m2.reached("searches") == "searches_per_day"


def test_real_install_key_persists_and_is_regenerated_when_deleted(tmp_path):
    from leadgen import keystore
    repo = Repo(tmp_path / "x.db")
    clk = Clk(ts(2026, 3, 10))
    ent = E.Entitlements({"searches_per_day": 5})
    m = um.UsageMeter(repo, clk, ent=lambda: ent)
    m.add("searches", 2)
    assert (tmp_path / keystore.FILE_NAME).exists()
    assert um.UsageMeter(repo, clk, ent=lambda: ent).used("searches") == 2      # same key
    (tmp_path / keystore.FILE_NAME).unlink()
    m3 = um.UsageMeter(repo, clk, ent=lambda: ent)
    assert m3.reached("searches") == "searches_per_day"                          # new key: old row fails
    repo.close()


def test_messages_and_snapshot(repo):
    clk = Clk(ts(2026, 3, 10))
    m, ent = make(repo, clk, leads_per_day=10, searches_per_day=5)
    m.add("leads_added", 8)
    snap = {r["name"]: r for r in m.snapshot()}
    assert snap["leads_per_day"]["used"] == 8 and snap["leads_per_day"]["ratio"] == 0.8
    assert snap["messages_per_day"]["limit"] is None and snap["messages_per_day"]["ratio"] is None
    assert um.level(0.79) == "ok" and um.level(0.8) == "warn" and um.level(1.0) == "full" and um.level(None) == "unlimited"
    assert m.message("leads_per_day") == "Your plan allows 10 new leads per day — you've used all of them. It resets at midnight."
    assert "1st of next month" in um.limit_message("leads_per_month", 5)
    assert um.limit_message("searches_per_day", 0) == "Your plan doesn't include searches."
    assert 0 < m.seconds_to_reset("leads_per_day") <= 86400
    assert m.seconds_to_reset("leads_per_month") > 86400 * 15


def test_concurrent_adds_do_not_lose_counts(repo):
    import threading
    clk = Clk(ts(2026, 3, 10))
    m, _ = make(repo, clk, searches_per_day=1000)

    def work():
        for _ in range(20):
            m.add("searches")
    ts_ = [threading.Thread(target=work) for _ in range(5)]
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    assert m.used("searches") == 100
