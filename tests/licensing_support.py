"""Shared helpers for the licensing tests (no real network: TestClient or localhost uvicorn)."""
from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

from leadgen.licensing.client import LicenseClient
from leadgen.licensing.fingerprint import Fingerprint
from leadgen.licensing.store import LicenseStore, MemoryMirror
from licensing_reference import tokens
from licensing_reference.app import create_app
from licensing_reference.config import Settings
from licensing_reference.storage import Storage  # noqa: F401

SEED = bytes([11]) * 32
HMAC = bytes([22]) * 32
ENGINE = bytes([33]) * 32
PUB = tokens.public_b64(SEED)


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def fake_fp(n: int = 1, **changed) -> Fingerprint:
    """Deterministic fake fingerprint for 'machine n'; `changed` swaps individual components."""
    parts = {k: h(f"{k}-{n}") for k in ("guid", "cpu", "disk", "board")}
    for k, v in changed.items():
        if v is None:
            parts.pop(k, None)
        else:
            parts[k] = h(f"{k}-{v}")
    return Fingerprint(id_hash=h("id|" + "|".join(f"{k}={parts[k]}" for k in sorted(parts))), parts=parts)


def make_settings(tmp_path, **kw) -> Settings:
    base = dict(db_path=str(tmp_path / "lic.db"), signing_key=SEED, hmac_secret=HMAC, engine_key=ENGINE,
                rate_ip_per_min=10_000, rate_key_per_min=10_000, fail_lock_per_hour=10_000)
    base.update(kw)
    return Settings(**base)


class Env:
    def __init__(self, tmp_path, **settings_kw):
        self.tmp = tmp_path
        self.clock = Clock()
        self.settings = make_settings(tmp_path, **settings_kw)
        self.app = create_app(self.settings, clock=self.clock)
        self.svc = self.app.state.service
        self.http = TestClient(self.app)
        self._n = 0

    def key(self, plan="year", notes="", term_seconds=None, transfers=None):
        return self.svc.generate(1, plan, notes, None, transfers, term_seconds)[0]  # (id, raw key)

    def post(self, path, body, ip=None):
        return self.http.post(path, json=body)

    def client(self, fp: Fingerprint | None = None, name="c", version="1.0.0", usage_provider=None):
        """A LicenseClient wired to the in-process server; own data dir + memory mirror."""
        fp = fp or fake_fp(1)
        d = self.tmp / f"client_{name}"
        store = LicenseStore(d, mirror=MemoryMirror())

        def http(url, body, timeout):
            r = self.http.post(url[url.index("/v1"):], json=body)
            return r.status_code, r.json()

        c = LicenseClient(store=store, server_url="http://test", fingerprint=lambda: fp, http=http,
                          clock=self.clock, app_version=version, public_key_b64=PUB,
                          usage_provider=usage_provider or (lambda: None), retries=1, sleep=lambda s: None)
        c.fp = fp
        return c

    def machine_body(self, fp: Fingerprint):
        return fp.as_machine()
