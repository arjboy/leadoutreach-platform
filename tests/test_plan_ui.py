"""Offscreen UI tests for plan enforcement: usage meters, locked-feature UI, colour thresholds. No crash, no live
window pumping beyond what's needed (kept separate from test_ui.py's heavier window fixtures to avoid the unrelated
outreach-runner-thread flakiness there)."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from leadgen import entitlements as E  # noqa: E402
from leadgen.services import usage_meter  # noqa: E402
from leadgen.ui.app import create_app  # noqa: E402
from leadgen.ui.context import AppContext  # noqa: E402
from leadgen.ui.widgets import plan_widgets as pw  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    return create_app([])


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(E.ENV_VAR, raising=False)
    E.set_provider(None)
    yield
    E.set_provider(None)


@pytest.fixture
def ctx(qapp, repo):
    c = AppContext(repo)
    yield c
    c.wait_all(2000)


def plan(monkeypatch, limits=None, features=None):
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"limits": limits or {}, "features": features or {}}))


# ---------------------------------------------------------------- level thresholds
def test_level_thresholds():
    assert usage_meter.level(None) == "unlimited"
    assert usage_meter.level(0.0) == "ok" and usage_meter.level(0.79) == "ok"
    assert usage_meter.level(0.8) == "warn" and usage_meter.level(0.99) == "warn"
    assert usage_meter.level(1.0) == "full"


# ---------------------------------------------------------------- TodayCard / UsageChip
def test_today_card_shows_meters_and_reacts_to_plan_change(ctx, monkeypatch):
    plan(monkeypatch, {"leads_per_day": 10, "messages_per_day": 5})
    ctx.plan.refresh()
    card = pw.TodayCard(ctx)
    leads_row = card.rows["leads_per_day"]
    assert not leads_row.isHidden() and "0 / 10" in leads_row.value.text()
    assert card.rows["leads_per_month"].isHidden()          # no monthly limit on this plan: row is hidden
    usage_meter.meter_for(ctx.repo).add("leads_added", 9)
    ctx.plan.usageChanged.emit()
    assert "9 / 10" in leads_row.value.text() and leads_row.level == "warn"
    usage_meter.meter_for(ctx.repo).add("leads_added", 1)
    ctx.plan.usageChanged.emit()
    assert "10 / 10" in leads_row.value.text() and leads_row.level == "full"
    assert not leads_row.note.isHidden() and "midnight" in leads_row.note.text()


def test_usage_chip_hides_when_unlimited(ctx):
    ctx.plan.refresh()
    chip = pw.UsageChip(ctx, ("leads_per_day", "searches_per_day"))
    assert chip.isHidden() and all(lb.isHidden() for lb in chip.labels.values())   # no limits: nothing to show


def test_usage_chip_colours_at_thresholds(ctx, monkeypatch):
    plan(monkeypatch, {"searches_per_day": 5})
    ctx.plan.refresh()
    chip = pw.UsageChip(ctx, ("searches_per_day",))
    assert not chip.isHidden()
    m = usage_meter.meter_for(ctx.repo)
    m.add("searches", 3)
    ctx.plan.usageChanged.emit()
    assert chip.labels["searches_per_day"].property("level") == "ok"
    m.add("searches", 1)
    ctx.plan.usageChanged.emit()
    assert chip.labels["searches_per_day"].property("level") == "warn"
    m.add("searches", 1)
    ctx.plan.usageChanged.emit()
    assert chip.labels["searches_per_day"].property("level") == "full"


# ---------------------------------------------------------------- locked features
def test_lock_widget_dims_and_restores_live(ctx, monkeypatch):
    from leadgen.ui.widgets.base import button

    plan(monkeypatch, features={"export": False})
    ctx.plan.refresh()
    b = button("Export")
    b.setEnabled(True)
    binder = pw.lock_widget(ctx, b, "export")
    assert not b.isEnabled() and binder.locked
    assert "Not included in your plan" in b.toolTip()
    b.setEnabled(True)                 # something else re-enables it: the binder must win
    from PySide6.QtCore import QEvent
    from PySide6.QtCore import QEvent as _QE
    b.event(_QE(QEvent.Type.EnabledChange))
    assert not b.isEnabled()
    plan(monkeypatch, features={"export": True})
    ctx.plan.refresh()
    assert b.isEnabled() and not binder.locked


def test_feature_gate_switches_between_inner_and_locked_notice(ctx, monkeypatch):
    from PySide6.QtWidgets import QWidget

    plan(monkeypatch, features={"campaigns": False})
    ctx.plan.refresh()
    inner = QWidget()
    inner.key = "campaigns"
    gate = pw.FeatureGate(ctx, "campaigns", inner)
    assert gate.locked and gate._stack.currentWidget() is not inner
    plan(monkeypatch, features={"campaigns": True})
    ctx.plan.refresh()
    assert not gate.locked and gate._stack.currentWidget() is inner


def test_require_toasts_when_locked(ctx, monkeypatch):
    seen = []
    ctx.toast = lambda msg, kind="info", **kw: seen.append((msg, kind))
    plan(monkeypatch, features={"import": False})
    ctx.plan.refresh()
    assert pw.require(ctx, "import") is False
    assert seen and seen[0][1] == "warning" and "Import" in seen[0][0]
    plan(monkeypatch, features={"import": True})
    ctx.plan.refresh()
    assert pw.require(ctx, "import") is True


# ---------------------------------------------------------------- pages wire the lock (no crash, correct state)
def test_dashboard_import_export_actions_lock_live(ctx, monkeypatch):
    from leadgen.devtools import populate
    from leadgen.ui.pages.dashboard import DashboardPage

    populate(ctx.repo, 5, seed=1)
    plan(monkeypatch, features={"import": False, "export": False})
    ctx.plan.refresh()
    page = DashboardPage(ctx)
    imp_btn = page.header_buttons[0]
    assert pw.is_locked(imp_btn)
    plan(monkeypatch, features={"import": True, "export": True})
    ctx.plan.refresh()
    assert not pw.is_locked(imp_btn)


def test_campaigns_page_is_locked_when_the_feature_is_off(ctx, monkeypatch):
    from leadgen.ui.pages import campaigns as campaigns_mod

    plan(monkeypatch, features={"campaigns": False})
    ctx.plan.refresh()
    page = campaigns_mod.create(ctx)
    assert isinstance(page, pw.FeatureGate) and page.locked
    assert page._stack.currentWidget() is not page.inner
    plan(monkeypatch, features={"campaigns": True})
    ctx.plan.refresh()
    assert not page.locked and page._stack.currentWidget() is page.inner


def test_outreach_schedules_section_and_button_lock(ctx, monkeypatch):
    from leadgen.ui.pages.outreach import ChannelView

    plan(monkeypatch, features={"schedules": False})
    ctx.plan.refresh()
    view = ChannelView(ctx, "whatsapp")
    assert pw.is_locked(view.sections._buttons["schedules"])
    gate = view.stack.widget(2)
    assert isinstance(gate, pw.FeatureGate) and gate.locked
    plan(monkeypatch, features={"schedules": True})
    ctx.plan.refresh()
    assert not pw.is_locked(view.sections._buttons["schedules"]) and not gate.locked


def test_rotation_checkbox_locks(ctx, monkeypatch):
    from leadgen.ui.widgets.account_chips import AccountChips

    plan(monkeypatch, features={"rotation": False})
    ctx.plan.refresh()
    chips = AccountChips(ctx, "whatsapp")
    assert pw.is_locked(chips.rotate)
    plan(monkeypatch, features={"rotation": True})
    ctx.plan.refresh()
    assert not pw.is_locked(chips.rotate)


def test_live_announcements_toggle_locks(ctx, monkeypatch):
    from leadgen.ui.widgets.live_toggle import LiveAnnouncementsToggle

    plan(monkeypatch, features={"live_announcements": False})
    ctx.plan.refresh()
    t = LiveAnnouncementsToggle(ctx)
    assert pw.is_locked(t.box)
    plan(monkeypatch, features={"live_announcements": True})
    ctx.plan.refresh()
    assert not pw.is_locked(t.box)


def test_google_signin_button_locks_smtp_stays_available(ctx, monkeypatch):
    from leadgen.ui.settings_email import EmailSettings

    plan(monkeypatch, features={"google_signin": False})
    ctx.plan.refresh()
    s = EmailSettings(ctx)
    assert pw.is_locked(s.panel.google_btn)
    assert s.panel.add_btn.isEnabled()                    # SMTP is still allowed
    plan(monkeypatch, features={"google_signin": True})
    ctx.plan.refresh()
    assert not pw.is_locked(s.panel.google_btn)


def test_whatsapp_add_account_over_limit_shows_a_friendly_dialog(ctx, monkeypatch):
    from leadgen.ui.widgets.whatsapp_panel import WhatsAppPanel

    plan(monkeypatch, {"whatsapp_accounts": 0})
    ctx.plan.refresh()
    panel = WhatsAppPanel(repo=ctx.repo)
    shown = []
    monkeypatch.setattr("leadgen.ui.widgets.dialogs.AlertDialog.show", staticmethod(
        lambda *a, **k: shown.append(a[2] if len(a) > 2 else k.get("body"))))
    monkeypatch.setattr("leadgen.ui.widgets.whatsapp_panel.PromptDialog.ask", staticmethod(lambda *a, **k: "Main"))
    panel.add_account()
    assert shown and "doesn't include WhatsApp" in shown[0]
    assert ctx.repo.list_wa_accounts() == []


def test_leads_page_import_export_buttons_lock(ctx, monkeypatch):
    from leadgen.ui.pages.leads import LeadsPage

    plan(monkeypatch, features={"export": False})
    ctx.plan.refresh()
    page = LeadsPage(ctx)
    assert pw.is_locked(page.export_btn)
    bulk_export = next(w for w, text in page.bulk._labelled if text == "Export")
    assert pw.is_locked(bulk_export)
    plan(monkeypatch, features={"export": True})
    ctx.plan.refresh()
    assert not pw.is_locked(page.export_btn) and not pw.is_locked(bulk_export)
