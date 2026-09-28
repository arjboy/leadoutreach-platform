"""Encrypted local storage for user-supplied ("BYOK") AI provider credentials.

ai_providers.dat : JSON list of provider configs (including raw api_key), sealed the same way
                    licensing/store.py seals license.dat -- Windows DPAPI (user scope, app entropy),
                    falling back to AES-GCM keyed off the OS username when DPAPI is unavailable
                    (non-Windows dev/test box). The raw key never touches disk unsealed and is
                    never logged; list() blanks it out so callers that only need to render provider
                    rows (e.g. a future Settings UI) never see it.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from .licensing.store import seal, unseal

MASK = "•" * 8  # "••••••••"


@dataclass
class AIProviderConfig:
    id: str                     # uuid4 hex, generated on add
    kind: str                   # "openai" | "anthropic" | "gemini" | "openrouter" | "custom"
    label: str                  # user-facing name, e.g. "My OpenAI"
    base_url: str                # provider default if kind != "custom"; user-supplied if kind == "custom"
    api_key: str                 # RAW key -- only ever exists inside the sealed blob / in-memory, never logged
    model: str                   # default model id for this provider
    created_at: str              # ISO8601
    last_tested_at: str | None = None
    last_test_ok: bool | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_provider_id() -> str:
    return uuid.uuid4().hex


class AIKeystore:
    def __init__(self, data_dir: str | Path | None = None):
        if data_dir is None:
            from . import paths
            data_dir = paths.data_dir()
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "ai_providers.dat"
        self._lock = threading.RLock()

    # ---- storage ----
    def _read_all(self) -> list[dict]:
        try:
            blob = self.path.read_bytes()
        except FileNotFoundError:
            return []
        if not blob:
            return []
        try:
            data = json.loads(unseal(blob))
        except Exception:
            return []
        if not isinstance(data, list):
            return []
        return data

    def _write_all(self, items: list[dict]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(seal(json.dumps(items).encode("utf-8")))
        os.replace(tmp, self.path)

    # ---- CRUD ----
    def list(self) -> list[AIProviderConfig]:
        """Provider configs with api_key stripped. Callers that need the raw key must call get(id)."""
        with self._lock:
            out = []
            for d in self._read_all():
                cfg = AIProviderConfig(**d)
                out.append(replace(cfg, api_key=""))
            return out

    def get(self, provider_id: str) -> AIProviderConfig | None:
        """Includes the raw api_key. For internal use only (the one place that calls the provider)."""
        with self._lock:
            for d in self._read_all():
                if d.get("id") == provider_id:
                    return AIProviderConfig(**d)
            return None

    def add(self, cfg: AIProviderConfig) -> None:
        """Stores cfg. If cfg.id / cfg.created_at are falsy they are filled in here (uuid4 hex / now)."""
        with self._lock:
            if not cfg.id:
                cfg = replace(cfg, id=new_provider_id())
            if not cfg.created_at:
                cfg = replace(cfg, created_at=_now_iso())
            items = self._read_all()
            items.append(asdict(cfg))
            self._write_all(items)

    def update(self, provider_id: str, **fields) -> None:
        with self._lock:
            items = self._read_all()
            for d in items:
                if d.get("id") == provider_id:
                    d.update(fields)
                    break
            else:
                return
            self._write_all(items)

    def remove(self, provider_id: str) -> None:
        with self._lock:
            items = [d for d in self._read_all() if d.get("id") != provider_id]
            self._write_all(items)

    def masked_key(self, provider_id: str) -> str:
        """e.g. 'sk-••••••••91A2' (provider prefix + last 4 chars); generic '••••••••XXXX' if the key
        is short/opaque. Never returns the full key."""
        cfg = self.get(provider_id)
        key = cfg.api_key if cfg else ""
        if len(key) < 8:
            # too short/opaque to safely reveal any of it
            return f"{MASK}XXXX"
        tail = key[-4:]
        prefix = ""
        if "-" in key[:8]:
            prefix = key.split("-", 1)[0] + "-"
        else:
            prefix = key[:3]
        return f"{prefix}{MASK}{tail}"
