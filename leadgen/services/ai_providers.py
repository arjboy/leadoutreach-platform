"""BYOK AI provider adapters (OpenAI, Anthropic, Gemini, OpenRouter, custom OpenAI-compatible).

Security: never print/log the api_key or any Authorization/x-api-key header value. A raised
exception from a provider call must never propagate to the caller -- every method returns an
AIResult. No UI, no entitlements/plan gating, no wiring into other features -- see task spec.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
OPENROUTER_DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"


@dataclass
class AIResult:
    text: str
    ok: bool
    error: str = ""   # human-readable, present when ok is False. NEVER the api_key or an Authorization header value.


class AIProvider:
    def complete(self, prompt: str, system: str | None = None, max_tokens: int = 300,
                 timeout: float = 20.0) -> AIResult:
        raise NotImplementedError

    def test(self) -> AIResult:
        """Cheapest possible round-trip to confirm the key/base_url work."""
        return self.complete("Say OK.", max_tokens=5)


def _http_error_message(exc: Exception) -> str:
    """Short, human-readable message. Never includes headers or the api_key."""
    if isinstance(exc, requests.Timeout):
        return "Request timed out."
    if isinstance(exc, requests.ConnectionError):
        return "Could not connect to the provider."
    if isinstance(exc, requests.RequestException):
        return f"Request failed: {exc.__class__.__name__}"
    return f"Unexpected error: {exc.__class__.__name__}"


def _status_error_message(resp: "requests.Response") -> str:
    detail = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or "")
            elif isinstance(err, str):
                detail = err
            elif "message" in data:
                detail = str(data.get("message") or "")
    except ValueError:
        pass
    msg = f"HTTP {resp.status_code}"
    if detail:
        msg += f": {detail[:200]}"
    return msg


class OpenAIProvider(AIProvider):
    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or OPENAI_DEFAULT_BASE_URL).rstrip("/")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _url(self) -> str:
        return f"{self.base_url}/chat/completions"

    def complete(self, prompt: str, system: str | None = None, max_tokens: int = 300,
                 timeout: float = 20.0) -> AIResult:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens}
        try:
            r = requests.post(self._url(), json=body, headers=self._headers(), timeout=timeout)
        except requests.RequestException as exc:
            return AIResult(text="", ok=False, error=_http_error_message(exc))
        if not (200 <= r.status_code < 300):
            return AIResult(text="", ok=False, error=_status_error_message(r))
        try:
            data = r.json()
            text = data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError):
            return AIResult(text="", ok=False, error="Unexpected response shape from provider.")
        return AIResult(text=text, ok=True)


class AnthropicProvider(AIProvider):
    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url or ANTHROPIC_BASE_URL

    def _headers(self) -> dict:
        return {"x-api-key": self.api_key, "anthropic-version": ANTHROPIC_VERSION}

    def complete(self, prompt: str, system: str | None = None, max_tokens: int = 300,
                 timeout: float = 20.0) -> AIResult:
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            body["system"] = system
        try:
            r = requests.post(self.base_url, json=body, headers=self._headers(), timeout=timeout)
        except requests.RequestException as exc:
            return AIResult(text="", ok=False, error=_http_error_message(exc))
        if not (200 <= r.status_code < 300):
            return AIResult(text="", ok=False, error=_status_error_message(r))
        try:
            data = r.json()
            parts = data.get("content") or []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        except (ValueError, AttributeError, TypeError):
            return AIResult(text="", ok=False, error="Unexpected response shape from provider.")
        return AIResult(text=text, ok=True)


class GeminiProvider(AIProvider):
    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or GEMINI_BASE_URL).rstrip("/")

    def _url(self) -> str:
        return f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"

    def complete(self, prompt: str, system: str | None = None, max_tokens: int = 300,
                 timeout: float = 20.0) -> AIResult:
        combined = (system + "\n\n" if system else "") + prompt
        body = {
            "contents": [{"parts": [{"text": combined}]}],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        try:
            r = requests.post(self._url(), json=body, timeout=timeout)
        except requests.RequestException as exc:
            return AIResult(text="", ok=False, error=_http_error_message(exc))
        if not (200 <= r.status_code < 300):
            return AIResult(text="", ok=False, error=_status_error_message(r))
        try:
            data = r.json()
            candidates = data.get("candidates") or []
            parts = candidates[0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        except (ValueError, KeyError, IndexError, TypeError):
            return AIResult(text="", ok=False, error="Unexpected response shape from provider.")
        return AIResult(text=text, ok=True)


class OpenRouterProvider(OpenAIProvider):
    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        super().__init__(api_key, model, base_url or OPENROUTER_DEFAULT_BASE_URL)

    def _headers(self) -> dict:
        h = super()._headers()
        h["HTTP-Referer"] = "https://leadoutreach.app"
        h["X-Title"] = "LeadOutreach"
        return h


class CustomOpenAIProvider(OpenAIProvider):
    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        if not base_url:
            raise ValueError("base_url is required for a custom OpenAI-compatible provider.")
        p = urlsplit(base_url)
        host = (p.hostname or "").lower()
        if p.scheme == "https":
            pass
        elif p.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
            pass
        else:
            raise ValueError(
                "Custom base_url must be https://, or http://localhost / 127.0.0.1 for a local server."
            )
        super().__init__(api_key, model, base_url)


_KIND_TO_CLASS = {
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    "openrouter": OpenRouterProvider,
    "custom": CustomOpenAIProvider,
}


def make_provider(cfg) -> AIProvider:
    """Factory: cfg.kind -> the right adapter, constructed from cfg.api_key/cfg.model/cfg.base_url."""
    cls = _KIND_TO_CLASS.get(cfg.kind)
    if cls is None:
        raise ValueError(f"Unknown AI provider kind: {cfg.kind!r}")
    base_url = cfg.base_url or None
    return cls(api_key=cfg.api_key, model=cfg.model, base_url=base_url)
