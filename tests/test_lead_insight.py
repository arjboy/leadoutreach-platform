"""Read-only BYOK AI insight for a lead (services/lead_insight.py): the three block conditions, a successful
generation (usage +1, provider's text returned), and a failed generation (usage untouched)."""
import json

import pytest

from leadgen import entitlements as E
from leadgen.ai_keystore import AIKeystore, AIProviderConfig
from leadgen.services import ai_routing, lead_insight
from leadgen.services.ai_providers import AIResult


def plan(monkeypatch, limits=None, features=None):
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"limits": limits or {}, "features": features or {}}))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(E.ENV_VAR, raising=False)
    E.set_provider(None)


LEAD = {"id": 1, "name": "Joe's Plumbing", "niche": "plumber", "city": "Bhopal", "website": "",
        "rating": 3.2, "reviews": 14, "score": "High"}


def _add_provider(repo) -> str:
    ks = AIKeystore()
    ks.add(AIProviderConfig(id="", kind="openai", label="Test", base_url="", api_key="sk-test-key",
                            model="gpt-4o-mini", created_at=""))
    provider_id = ks.list()[0].id
    ai_routing.set_task_route(repo, "lead_insight", provider_id)
    return provider_id


def test_blocked_when_not_entitled(repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": False})
    _add_provider(repo)
    result = lead_insight.generate_insight(repo, LEAD)
    assert not result.ok and result.blocked_reason == "not_entitled"


def test_blocked_when_limit_reached(repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True}, limits={"ai_generations_per_day": 0})
    _add_provider(repo)
    result = lead_insight.generate_insight(repo, LEAD)
    assert not result.ok and result.blocked_reason == "limit_reached"


def test_blocked_when_no_provider_routed(repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    # no ai_routing.set_task_route call at all: nothing routed
    result = lead_insight.generate_insight(repo, LEAD)
    assert not result.ok and result.blocked_reason == "no_provider"


def test_blocked_when_routed_provider_no_longer_exists_in_keystore(repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    ai_routing.set_task_route(repo, "lead_insight", "does-not-exist")
    result = lead_insight.generate_insight(repo, LEAD)
    assert not result.ok and result.blocked_reason == "no_provider"


def test_successful_generation_increments_usage_and_returns_text(repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    _add_provider(repo)

    class FakeProvider:
        def complete(self, prompt, system=None, max_tokens=300, timeout=20.0):
            assert "Joe's Plumbing" in prompt
            assert "phone" not in prompt.lower() and "email" not in prompt.lower()
            return AIResult(text="Looks like a solid lead.", ok=True)

    monkeypatch.setattr(lead_insight, "make_provider", lambda cfg: FakeProvider())

    from leadgen.services import usage_meter
    meter = usage_meter.meter_for(repo)
    assert meter.used("ai_generations") == 0

    result = lead_insight.generate_insight(repo, LEAD)
    assert result.ok and result.text == "Looks like a solid lead." and result.blocked_reason is None
    assert meter.used("ai_generations") == 1


def test_failed_generation_does_not_increment_usage(repo, monkeypatch):
    plan(monkeypatch, features={"ai_byok": True})
    _add_provider(repo)

    class FailingProvider:
        def complete(self, prompt, system=None, max_tokens=300, timeout=20.0):
            return AIResult(text="", ok=False, error="Request timed out.")

    monkeypatch.setattr(lead_insight, "make_provider", lambda cfg: FailingProvider())

    from leadgen.services import usage_meter
    meter = usage_meter.meter_for(repo)

    result = lead_insight.generate_insight(repo, LEAD)
    assert not result.ok and result.blocked_reason is None and result.error == "Request timed out."
    assert meter.used("ai_generations") == 0
