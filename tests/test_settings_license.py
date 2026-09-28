"""Offscreen tests for Settings > License with a fake backend (no network, no licensing package)."""
import time

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop
from PySide6.QtWidgets import QApplication

from leadgen.licensing.client import LicenseStatus
from leadgen.ui.app import create_app
from leadgen.ui.context import AppContext
from leadgen.ui.pages import settings_license as sl
from leadgen.ui.pages.activation import ActionResult, LicenseInfo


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
    raise AssertionError("condition not met")


class FakeBackend:
    def __init__(self, info=None, result=None):
        self.i = info or LicenseInfo(valid=True, plan="year", summary="Year license, 300 days left",
                                     status_text="Active", activated_at=1.75e9, expires_at=1.78e9,
                                     last_check=1.76e9, transfers_left=1)
        self.result = result or ActionResult(True, "ok", "", 0)
        self.calls = []

    def info(self):
        return self.i

    def sign_out(self):
        self.calls.append("sign_out")
        return self.result

    def deregister(self):
        self.calls.append("deregister")
        return self.result


@pytest.fixture
def ctx(repo):
    create_app([])
    c = AppContext(repo)
    yield c
    c.wait_all(3000)
    for w in QApplication.topLevelWidgets():
        w.close()
        w.deleteLater()
    pump(20)


def section(ctx, backend, answer=True, relocks=None):
    ctx.license_backend = backend
    if relocks is not None:
        ctx.request_relock = lambda code, msg: relocks.append((code, msg))
    s = sl.LicenseSection(ctx)
    s._ask = lambda *a, **k: answer
    return s


def plan_env(monkeypatch, limits=None, features=None):
    import json

    from leadgen import entitlements as E
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"limits": limits or {}, "features": features or {}}))


def test_entitlements_table_shows_limits_used_and_features(ctx, monkeypatch):
    plan_env(monkeypatch, {"leads_per_day": 10, "messages_per_day": 0}, {"export": False, "campaigns": False})
    from leadgen.services import usage_meter
    usage_meter.meter_for(ctx.repo).add("leads_added", 9)
    ctx.plan.refresh()
    s = section(ctx, FakeBackend())
    texts = [s.limits_grid.itemAtPosition(r, 0).widget().text() for r in range(s.limits_grid.rowCount())
            if s.limits_grid.itemAtPosition(r, 0)]
    assert "New leads per day" in texts and "Messages per day" in texts
    assert s.no_limits_label.isHidden()
    vals = [s.limits_grid.itemAtPosition(r, 1).widget().text() for r in range(s.limits_grid.rowCount())
           if s.limits_grid.itemAtPosition(r, 1)]
    assert "9 / 10" in vals and "0 / 0" in vals
    badges = [s.features_flow.itemAt(i).widget() for i in range(s.features_flow.count())]
    export_badge = next(b for b in badges if b.text() == "Export")
    campaigns_badge = next(b for b in badges if b.text() == "Campaigns")
    assert export_badge._role == "neutral" and campaigns_badge._role == "neutral"
    schedules_badge = next(b for b in badges if b.text() == "Schedules")
    assert schedules_badge._role == "success"


def test_entitlements_table_says_unlimited_when_plan_has_no_limits(ctx, monkeypatch):
    from leadgen import entitlements as E
    monkeypatch.delenv(E.ENV_VAR, raising=False)
    E.set_provider(None)
    ctx.plan.refresh()
    s = section(ctx, FakeBackend())
    assert not s.no_limits_label.isHidden() and s.limits_grid.count() == 0


def test_entitlements_table_updates_live_on_plan_change(ctx, monkeypatch):
    plan_env(monkeypatch, {"leads_per_day": 5})
    ctx.plan.refresh()
    s = section(ctx, FakeBackend())
    assert s.no_limits_label.isHidden() and s.limits_grid.count() >= 1
    plan_env(monkeypatch, {})
    ctx.plan.refresh()
    assert s.no_limits_label.isHidden() is False


def test_dev_channel_message(ctx):
    s = section(ctx, None)
    assert s.dev_label.text() == "Development build — license not required"
    assert not hasattr(s, "sign_out_btn")


def test_shows_plan_dates_transfers(ctx):
    s = section(ctx, FakeBackend())
    assert s.plan_label.text() == "Year license, 300 days left"
    assert s.values["transfers"].text() == "1" and s.values["expires"].text() != "Lifetime"
    assert s.dereg_btn.isEnabled()
    s = section(ctx, FakeBackend(LicenseInfo(valid=True, summary="Lifetime license", status_text="Active",
                                             lifetime=True, transfers_left=None)))
    assert s.values["expires"].text() == "Lifetime" and s.values["transfers"].text() == "Not known yet"


def test_wording_custom_days_and_hours():
    def st(days):
        return LicenseStatus(valid=True, plan="custom", days_left=days)
    assert st(3.2).summary() == "Custom license, 3 days left"
    assert st(1.0).summary() == "Custom license, 1 day left"
    assert st(0.5).summary() == "Custom license, 12 hours left"
    assert st(1 / 24).summary() == "Custom license, 1 hour left"


def test_no_transfers_disables_deregister_with_reason(ctx):
    b = FakeBackend(LicenseInfo(valid=True, summary="Year license, 5 days left", transfers_left=0))
    s = section(ctx, b)
    assert not s.dereg_btn.isEnabled() and "No transfers left" in s.dereg_hint.text()
    s.deregister()
    assert b.calls == []


def test_offline_disables_deregister(ctx):
    s = section(ctx, FakeBackend(LicenseInfo(valid=True, summary="x", transfers_left=1, offline=True)))
    assert not s.dereg_btn.isEnabled() and "offline" in s.dereg_hint.text()


def test_sign_out_relocks(ctx):
    b, relocks = FakeBackend(), []
    s = section(ctx, b, relocks=relocks)
    s.sign_out()
    wait_for(lambda: relocks)
    assert b.calls == ["sign_out"] and relocks[0][0] == "not_activated"


def test_deregister_relocks_and_cancel_does_nothing(ctx):
    b, relocks = FakeBackend(), []
    s = section(ctx, b, answer=False, relocks=relocks)
    s.deregister()
    s.sign_out()
    pump(100)
    assert b.calls == [] and not relocks
    s._ask = lambda *a, **k: True
    s.deregister()
    wait_for(lambda: relocks)
    assert b.calls == ["deregister"]


@pytest.mark.parametrize("code,text", [("no_transfers_left", "no transfers left"), ("network", "internet"),
                                       ("revoked", "revoked"), ("expired", "expired")])
def test_deregister_errors_are_plain_and_keep_the_license(ctx, code, text):
    b, relocks = FakeBackend(result=ActionResult(False, code, "")), []
    s = section(ctx, b, relocks=relocks)
    s.deregister()
    wait_for(lambda: not s.busy_row.isVisibleTo(s) and not s._busy and s.notice.isVisibleTo(s))
    assert text in s.notice_text.text().lower() and not relocks
    assert s.sign_out_btn.isEnabled()


def test_usage_switch_is_the_single_setting(ctx):
    from leadgen import usage_setting
    s = section(ctx, FakeBackend())
    s.usage.box.setChecked(False)
    assert not usage_setting.is_enabled(ctx.repo)
    ctx.set_setting(usage_setting.SETTING_KEY, "1")
    assert s.usage.box.isChecked()
