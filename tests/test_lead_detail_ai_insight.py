"""Offscreen tests for the read-only AI insight area on Lead Detail (leadgen/ui/pages/lead_detail.py).

Covers the button states described in the AI insight task: hidden when not entitled, a muted hint when entitled
but no provider is routed, the button + successful result + Regenerate affordance, and a blocked state message.
Does not hit a real network -- ``lead_insight.generate_insight`` is monkeypatched.
"""
import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop  # noqa: E402

from leadgen import entitlements as E  # noqa: E402
from leadgen.devtools import populate  # noqa: E402
from leadgen.services import lead_insight  # noqa: E402
from leadgen.services.lead_insight import InsightResult  # noqa: E402
from leadgen.ui.app import create_app  # noqa: E402
from leadgen.ui.context import AppContext  # noqa: E402
from leadgen.ui.pages import lead_detail as ld  # noqa: E402
from leadgen.ui.pages.leads import LeadsPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return create_app([])


@pytest.fixture
def ctx(qapp, repo):
    c = AppContext(repo)
    yield c
    c.wait_all(3000)


def pump(ms=30):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.002)


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(20)
        if cond():
            return True
    raise AssertionError("condition not met in time")


def plan(monkeypatch, features=None, limits=None):
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"features": features or {}, "limits": limits or {}}))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(E.ENV_VAR, raising=False)
    E.set_provider(None)


class _FakeKS:
    """Stands in for AIKeystore(): any provider id 'looks up' to a truthy config."""

    def get(self, provider_id):
        return object() if provider_id else None


def _route_provider(monkeypatch, provider_id="prov-1"):
    monkeypatch.setattr(ld.ai_routing, "provider_id_for_task", lambda repo, task: provider_id)
    monkeypatch.setattr(ld, "AIKeystore", _FakeKS)


def _open_detail(ctx, repo):
    populate(repo, 1)
    page = LeadsPage(ctx)
    wait_for(lambda: not ctx._workers)
    lid = page.model.ids[0]
    return page.open_detail(lid)


def test_nothing_shown_when_not_entitled(qapp, ctx, repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": False})
    d = _open_detail(ctx, repo)
    assert d._ai_box.count() == 0


def test_hint_shown_when_entitled_but_no_provider_routed(qapp, ctx, repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    monkeypatch.setattr(ld.ai_routing, "provider_id_for_task", lambda repo, task: None)
    d = _open_detail(ctx, repo)
    assert d._ai_box.count() == 1
    hint = d._ai_box.itemAt(0).widget()
    assert "Settings" in hint.text()


def test_button_shown_when_provider_routed(qapp, ctx, repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    _route_provider(monkeypatch)
    d = _open_detail(ctx, repo)
    assert d._ai_box.count() == 1
    btn = d._ai_box.itemAt(0).widget()
    assert btn.text() == "Get AI insight"


def test_click_shows_result_then_regenerate(qapp, ctx, repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    _route_provider(monkeypatch)
    monkeypatch.setattr(lead_insight, "generate_insight",
                        lambda repo, lead: InsightResult(ok=True, text="Great lead because of X."))
    d = _open_detail(ctx, repo)
    btn = d._ai_box.itemAt(0).widget()
    btn.click()
    wait_for(lambda: d._ai_box.count() == 2)
    text_label = d._ai_box.itemAt(0).widget()
    assert "Great lead because of X." in text_label.text()
    regen = d._ai_box.itemAt(1).widget()
    assert regen.text() == "Regenerate"


def test_click_shows_limit_reached_message(qapp, ctx, repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True}, limits={"ai_generations_per_day": 3})
    _route_provider(monkeypatch)
    monkeypatch.setattr(lead_insight, "generate_insight",
                        lambda repo, lead: InsightResult(ok=False, blocked_reason="limit_reached"))
    d = _open_detail(ctx, repo)
    btn = d._ai_box.itemAt(0).widget()
    btn.click()
    wait_for(lambda: d._ai_box.count() == 2)
    msg_label = d._ai_box.itemAt(0).widget()
    assert "3" in msg_label.text() and "AI insight" in msg_label.text()
    retry = d._ai_box.itemAt(1).widget()
    assert retry.text() == "Try again"


def test_click_shows_provider_error_verbatim(qapp, ctx, repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    _route_provider(monkeypatch)
    monkeypatch.setattr(lead_insight, "generate_insight",
                        lambda repo, lead: InsightResult(ok=False, error="Request timed out."))
    d = _open_detail(ctx, repo)
    btn = d._ai_box.itemAt(0).widget()
    btn.click()
    wait_for(lambda: d._ai_box.count() == 2)
    msg_label = d._ai_box.itemAt(0).widget()
    assert msg_label.text() == "Request timed out."
