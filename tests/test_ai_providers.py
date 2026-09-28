import pytest
import requests

from leadgen.services import ai_providers as aip
from leadgen.services.ai_providers import (
    AIResult,
    AnthropicProvider,
    CustomOpenAIProvider,
    GeminiProvider,
    OpenAIProvider,
    OpenRouterProvider,
    make_provider,
)
from leadgen.ai_keystore import AIProviderConfig


class FakeResponse:
    def __init__(self, status_code=200, json_data=None):
        self.status_code = status_code
        self._json_data = json_data or {}

    def json(self):
        return self._json_data


def _capture_post(monkeypatch, response):
    calls = {}

    def fake_post(url, json=None, headers=None, timeout=None, **kw):
        calls["url"] = url
        calls["json"] = json
        calls["headers"] = headers or {}
        calls["timeout"] = timeout
        return response

    monkeypatch.setattr(aip.requests, "post", fake_post)
    return calls


# ---------------- OpenAI ----------------

def test_openai_success(monkeypatch):
    resp = FakeResponse(200, {"choices": [{"message": {"content": "hello there"}}]})
    calls = _capture_post(monkeypatch, resp)

    p = OpenAIProvider(api_key="sk-abc123", model="gpt-4o-mini")
    result = p.complete("hi", system="be nice")

    assert result.ok is True
    assert result.text == "hello there"
    assert calls["headers"]["Authorization"] == "Bearer sk-abc123"
    assert "chat/completions" in calls["url"]


def test_openai_http_error(monkeypatch):
    resp = FakeResponse(401, {"error": {"message": "invalid api key"}})
    _capture_post(monkeypatch, resp)

    p = OpenAIProvider(api_key="sk-bad", model="gpt-4o-mini")
    result = p.complete("hi")

    assert result.ok is False
    assert result.text == ""
    assert "401" in result.error
    assert "sk-bad" not in result.error


def test_openai_network_exception(monkeypatch):
    def raise_conn(*a, **kw):
        raise requests.ConnectionError("boom")

    monkeypatch.setattr(aip.requests, "post", raise_conn)
    p = OpenAIProvider(api_key="sk-abc", model="gpt-4o-mini")
    result = p.complete("hi")
    assert result.ok is False
    assert "sk-abc" not in result.error


# ---------------- Anthropic ----------------

def test_anthropic_success(monkeypatch):
    resp = FakeResponse(200, {"content": [{"type": "text", "text": "hi back"}]})
    calls = _capture_post(monkeypatch, resp)

    p = AnthropicProvider(api_key="anthropic-key-xyz", model="claude-3-5-sonnet")
    result = p.complete("hi", system="sys")

    assert result.ok is True
    assert result.text == "hi back"
    assert calls["headers"]["x-api-key"] == "anthropic-key-xyz"
    assert calls["headers"]["anthropic-version"] == "2023-06-01"


def test_anthropic_http_error(monkeypatch):
    resp = FakeResponse(429, {"error": {"message": "rate limited"}})
    _capture_post(monkeypatch, resp)

    p = AnthropicProvider(api_key="anthropic-key-xyz", model="claude-3-5-sonnet")
    result = p.complete("hi")

    assert result.ok is False
    assert "429" in result.error
    assert "anthropic-key-xyz" not in result.error


# ---------------- Gemini ----------------

def test_gemini_success(monkeypatch):
    resp = FakeResponse(200, {"candidates": [{"content": {"parts": [{"text": "gem reply"}]}}]})
    calls = _capture_post(monkeypatch, resp)

    p = GeminiProvider(api_key="gemini-key-123", model="gemini-1.5-flash")
    result = p.complete("hi")

    assert result.ok is True
    assert result.text == "gem reply"
    assert "key=gemini-key-123" in calls["url"]
    assert "gemini-1.5-flash" in calls["url"]


def test_gemini_http_error(monkeypatch):
    resp = FakeResponse(400, {"error": {"message": "bad request"}})
    _capture_post(monkeypatch, resp)

    p = GeminiProvider(api_key="gemini-key-123", model="gemini-1.5-flash")
    result = p.complete("hi")

    assert result.ok is False
    assert "400" in result.error


# ---------------- OpenRouter ----------------

def test_openrouter_success(monkeypatch):
    resp = FakeResponse(200, {"choices": [{"message": {"content": "router reply"}}]})
    calls = _capture_post(monkeypatch, resp)

    p = OpenRouterProvider(api_key="or-key-1", model="openrouter/some-model")
    result = p.complete("hi")

    assert result.ok is True
    assert result.text == "router reply"
    assert calls["headers"]["Authorization"] == "Bearer or-key-1"
    assert calls["headers"]["HTTP-Referer"] == "https://leadoutreach.app"
    assert calls["headers"]["X-Title"] == "LeadOutreach"
    assert "openrouter.ai" in calls["url"]


def test_openrouter_http_error(monkeypatch):
    resp = FakeResponse(500, {})
    _capture_post(monkeypatch, resp)

    p = OpenRouterProvider(api_key="or-key-1", model="openrouter/some-model")
    result = p.complete("hi")

    assert result.ok is False
    assert "500" in result.error


# ---------------- Custom OpenAI-compatible ----------------

def test_custom_rejects_non_localhost_http():
    with pytest.raises(ValueError):
        CustomOpenAIProvider(api_key="k", model="m", base_url="http://example.com/v1")


def test_custom_accepts_https():
    p = CustomOpenAIProvider(api_key="k", model="m", base_url="https://my-llm.example.com/v1")
    assert p.base_url == "https://my-llm.example.com/v1"


def test_custom_accepts_localhost_http():
    p = CustomOpenAIProvider(api_key="k", model="m", base_url="http://localhost:1234/v1")
    assert p.base_url == "http://localhost:1234/v1"


def test_custom_accepts_loopback_ip_http():
    p = CustomOpenAIProvider(api_key="k", model="m", base_url="http://127.0.0.1:1234/v1")
    assert p.base_url == "http://127.0.0.1:1234/v1"


def test_custom_requires_base_url():
    with pytest.raises(ValueError):
        CustomOpenAIProvider(api_key="k", model="m", base_url="")


def test_custom_success(monkeypatch):
    resp = FakeResponse(200, {"choices": [{"message": {"content": "local reply"}}]})
    calls = _capture_post(monkeypatch, resp)

    p = CustomOpenAIProvider(api_key="local-key", model="llama3", base_url="http://localhost:1234/v1")
    result = p.complete("hi")

    assert result.ok is True
    assert result.text == "local reply"
    assert calls["headers"]["Authorization"] == "Bearer local-key"


def test_custom_http_error(monkeypatch):
    resp = FakeResponse(503, {})
    _capture_post(monkeypatch, resp)

    p = CustomOpenAIProvider(api_key="local-key", model="llama3", base_url="http://localhost:1234/v1")
    result = p.complete("hi")

    assert result.ok is False
    assert "503" in result.error


# ---------------- test() default + factory ----------------

def test_default_test_method_calls_complete(monkeypatch):
    resp = FakeResponse(200, {"choices": [{"message": {"content": "OK"}}]})
    calls = _capture_post(monkeypatch, resp)

    p = OpenAIProvider(api_key="sk-abc", model="gpt-4o-mini")
    result = p.test()

    assert result.ok is True
    assert calls["json"]["max_tokens"] == 5


def test_make_provider_dispatches_by_kind():
    cfg = AIProviderConfig(
        id="1", kind="anthropic", label="L", base_url="", api_key="k", model="claude-3-5-sonnet",
        created_at="now",
    )
    provider = make_provider(cfg)
    assert isinstance(provider, AnthropicProvider)


def test_make_provider_unknown_kind_raises():
    cfg = AIProviderConfig(
        id="1", kind="not-a-kind", label="L", base_url="", api_key="k", model="m", created_at="now",
    )
    with pytest.raises(ValueError):
        make_provider(cfg)


def test_result_dataclass_defaults():
    r = AIResult(text="x", ok=True)
    assert r.error == ""
