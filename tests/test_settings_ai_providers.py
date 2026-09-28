"""Offscreen tests for Settings > AI Providers (no network: make_provider is monkeypatched to a fake provider)."""
import json
import time

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from leadgen import entitlements as E
from leadgen.ai_keystore import AIKeystore, AIProviderConfig
from leadgen.services import ai_routing
from leadgen.services.ai_providers import AIResult
from leadgen.ui.app import create_app
from leadgen.ui.context import AppContext
from leadgen.ui.pages import settings_ai_providers as sap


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


def plan_env(monkeypatch, limits=None, features=None):
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"limits": limits or {}, "features": features or {}}))


def section(ctx) -> sap.AIProvidersSection:
    return sap.AIProvidersSection(ctx)


def _cfg(**overrides) -> AIProviderConfig:
    fields = dict(id="", kind="openai", label="My OpenAI", base_url="", api_key="sk-super-secret-TESTKEY91A2",
                 model="gpt-4o-mini", created_at="", last_tested_at=None, last_test_ok=None)
    fields.update(overrides)
    return AIProviderConfig(**fields)


def _all_texts(widget) -> str:
    return " ".join(lb.text() for lb in widget.findChildren(QLabel))


class FakeProvider:
    def __init__(self, ok=True, error=""):
        self._ok, self._error = ok, error

    def test(self):
        return AIResult(text="OK" if self._ok else "", ok=self._ok, error=self._error)


# ---------------- locked state ----------------

def test_locked_state_renders_no_form_when_ai_byok_is_off(ctx, monkeypatch):
    plan_env(monkeypatch, features={"ai_byok": False})
    s = section(ctx)
    assert not hasattr(s, "add_btn")
    assert not hasattr(s, "keystore") or not hasattr(s, "rows_box")


def test_unlocked_shows_the_form(ctx, monkeypatch):
    plan_env(monkeypatch, features={"ai_byok": True})
    s = section(ctx)
    assert hasattr(s, "add_btn")
    assert hasattr(s, "rows_box")
    assert hasattr(s, "default_combo")


# ---------------- dialog: test-before-save gating ----------------

def test_save_disabled_until_test_connection_succeeds(ctx, monkeypatch):
    monkeypatch.setattr(sap, "make_provider", lambda cfg: FakeProvider(ok=True))
    d = sap.ProviderDialog(None, ctx)
    assert not d.save_btn.isEnabled()
    QTest.keyClicks(d.label_edit, "My OpenAI")
    QTest.keyClicks(d.key_edit, "sk-test-key-ABCD")
    assert not d.save_btn.isEnabled()          # typing alone never enables Save
    d.test_connection()
    wait_for(lambda: d.save_btn.isEnabled())


def test_save_stays_disabled_after_a_failed_test(ctx, monkeypatch):
    monkeypatch.setattr(sap, "make_provider", lambda cfg: FakeProvider(ok=False, error="invalid api key"))
    d = sap.ProviderDialog(None, ctx)
    QTest.keyClicks(d.label_edit, "My OpenAI")
    QTest.keyClicks(d.key_edit, "sk-bad-key")
    d.test_connection()
    wait_for(lambda: d.status_label.text() == "invalid api key")
    assert not d.save_btn.isEnabled()
    assert "sk-bad-key" not in d.status_label.text()   # the raw key is never echoed back in an error


def test_editing_a_field_after_a_successful_test_disables_save_again(ctx, monkeypatch):
    monkeypatch.setattr(sap, "make_provider", lambda cfg: FakeProvider(ok=True))
    d = sap.ProviderDialog(None, ctx)
    QTest.keyClicks(d.label_edit, "My OpenAI")
    QTest.keyClicks(d.key_edit, "sk-test-key-ABCD")
    d.test_connection()
    wait_for(lambda: d.save_btn.isEnabled())
    QTest.keyClicks(d.key_edit, "-changed")
    assert not d.save_btn.isEnabled()


def test_key_field_is_password_masked(ctx):
    from PySide6.QtWidgets import QLineEdit
    d = sap.ProviderDialog(None, ctx)
    assert d.key_edit.echoMode() == QLineEdit.EchoMode.Password


# ---------------- add / save wiring ----------------

def test_add_provider_calls_keystore_add_with_right_fields(ctx, monkeypatch):
    cfg = AIProviderConfig(id="new-id-123", kind="openai", label="My OpenAI", base_url="",
                           api_key="sk-super-secret-TESTKEY91A2", model="gpt-4o-mini", created_at="now",
                           last_tested_at="now", last_test_ok=True)
    monkeypatch.setattr(sap.ProviderDialog, "ask", classmethod(lambda cls, parent, ctx, existing=None: cfg))
    s = section(ctx)
    calls = []
    monkeypatch.setattr(s.keystore, "add", lambda c: calls.append(c))
    s.add_provider()
    assert len(calls) == 1
    added = calls[0]
    assert (added.kind, added.label, added.model, added.base_url) == ("openai", "My OpenAI", "gpt-4o-mini", "")


def test_add_provider_declined_dialog_does_nothing(ctx, monkeypatch):
    monkeypatch.setattr(sap.ProviderDialog, "ask", classmethod(lambda cls, parent, ctx, existing=None: None))
    s = section(ctx)
    calls = []
    monkeypatch.setattr(s.keystore, "add", lambda c: calls.append(c))
    s.add_provider()
    assert calls == []


def test_saved_provider_row_never_shows_the_raw_key(ctx):
    ks = AIKeystore()
    ks.add(_cfg(label="My OpenAI", api_key="sk-super-secret-TESTKEY91A2"))
    s = section(ctx)
    s.reload()
    assert s.rows_box.count() == 1
    row = s.rows_box.itemAt(0).widget()
    combined = _all_texts(row)
    assert "sk-super-secret-TESTKEY91A2" not in combined
    assert "My OpenAI" in combined
    assert ks.masked_key(ks.list()[0].id) in combined


def test_full_dialog_flow_through_ask_never_exposes_the_key_and_saves(ctx, monkeypatch):
    """Drives ProviderDialog.ask end-to-end (typing, test, save) without a blocking modal loop, and checks the
    resulting row text never contains the raw key."""
    monkeypatch.setattr(sap, "make_provider", lambda cfg: FakeProvider(ok=True))

    def fake_exec(self):
        QTest.keyClicks(self.label_edit, "My OpenAI")
        QTest.keyClicks(self.key_edit, "sk-super-secret-TESTKEY91A2")
        self.test_connection()
        wait_for(lambda: self.save_btn.isEnabled())
        self.save()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(sap.ProviderDialog, "exec", fake_exec)
    s = section(ctx)
    s.add_provider()
    assert s.rows_box.count() == 1
    combined = _all_texts(s.rows_box.itemAt(0).widget())
    assert "sk-super-secret-TESTKEY91A2" not in combined
    assert "My OpenAI" in combined


# ---------------- remove ----------------

def test_remove_calls_keystore_remove_and_clears_routing(ctx, monkeypatch):
    ks = AIKeystore()
    ks.add(_cfg())
    pid = ks.list()[0].id
    ai_routing.set_default_provider_id(ctx.repo, pid)
    ai_routing.set_task_route(ctx.repo, next(iter(ai_routing.TASK_TITLES)), pid)
    monkeypatch.setattr(sap.ConfirmDialog, "ask", classmethod(lambda cls, *a, **k: True))
    s = section(ctx)
    s.reload()
    s._remove(pid)
    assert ks.get(pid) is None
    assert ai_routing.get_default_provider_id(ctx.repo) is None
    assert ai_routing.get_task_route(ctx.repo, next(iter(ai_routing.TASK_TITLES))) is None


def test_remove_cancelled_keeps_the_provider(ctx, monkeypatch):
    ks = AIKeystore()
    ks.add(_cfg())
    pid = ks.list()[0].id
    monkeypatch.setattr(sap.ConfirmDialog, "ask", classmethod(lambda cls, *a, **k: False))
    s = section(ctx)
    s.reload()
    s._remove(pid)
    assert ks.get(pid) is not None


# ---------------- routing round-trip ----------------

def test_default_provider_dropdown_round_trips_through_ai_routing(ctx):
    ks = AIKeystore()
    ks.add(_cfg(label="Prov A"))
    pid = ks.list()[0].id
    s = section(ctx)
    s.reload()
    i = s.default_combo.findData(pid)
    assert i >= 0
    s.default_combo.setCurrentIndex(i)
    assert ai_routing.get_default_provider_id(ctx.repo) == pid
    none_i = s.default_combo.findData(None)
    s.default_combo.setCurrentIndex(none_i)
    assert ai_routing.get_default_provider_id(ctx.repo) is None


def test_task_routing_dropdown_round_trips_through_ai_routing(ctx):
    ks = AIKeystore()
    ks.add(_cfg(label="Prov A"))
    pid = ks.list()[0].id
    s = section(ctx)
    s.reload()
    task_key = next(iter(ai_routing.TASK_TITLES))
    cb = s.task_combos[task_key]
    j = cb.findData(pid)
    assert j >= 0
    cb.setCurrentIndex(j)
    assert ai_routing.get_task_route(ctx.repo, task_key) == pid
    use_default_i = cb.findData(None)
    cb.setCurrentIndex(use_default_i)
    assert ai_routing.get_task_route(ctx.repo, task_key) is None


def test_routing_dropdowns_prefill_from_existing_settings(ctx):
    ks = AIKeystore()
    ks.add(_cfg(label="Prov A"))
    pid = ks.list()[0].id
    ai_routing.set_default_provider_id(ctx.repo, pid)
    s = section(ctx)
    assert s.default_combo.currentData() == pid
