"""Entry points the app calls: require_license() at startup, is_licensed()/feature_enabled()/checkpoint()
in several unrelated code paths.

Design note: none of these is "the" check. Together with the integrity self-check and the protected
engine payload (which needs the server-issued engine_key), an attacker has to defeat several
independent places, not flip one `if`. See docs/LICENSING.md for what this does and does not stop.
"""
from __future__ import annotations

import random
import threading
import time

from . import client as client_mod
from . import integrity
from .client import LicenseStatus
from .errors import LicenseError, message_for

CACHE_SECONDS = 30.0
INTEGRITY_PROBABILITY = 0.02      # per checkpoint() call
INTEGRITY_MIN_INTERVAL = 120.0

_lock = threading.Lock()
_cache: tuple[float, LicenseStatus] | None = None
_integrity_failed: integrity.IntegrityResult | None = None
_last_integrity = 0.0
_integrity_kwargs: dict = {}


def configure(client: client_mod.LicenseClient | None = None, integrity_kwargs: dict | None = None) -> None:
    """Testing/embedding hook: set the client and integrity arguments and reset caches."""
    global _cache, _integrity_failed, _last_integrity, _integrity_kwargs
    if client is not None:
        client_mod.set_client(client)
    with _lock:
        _cache = None
        _integrity_failed = None
        _last_integrity = 0.0
        _integrity_kwargs = integrity_kwargs or {}


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def run_integrity_check() -> integrity.IntegrityResult:
    global _integrity_failed, _last_integrity, _cache
    res = integrity.verify_integrity(**_integrity_kwargs)
    with _lock:
        _last_integrity = time.monotonic()
        if not res.ok:
            _integrity_failed = res
            _cache = None
    return res


def _status(force: bool = False) -> LicenseStatus:
    global _cache
    now = time.monotonic()
    with _lock:
        if not force and _cache and now - _cache[0] < CACHE_SECONDS:
            return _cache[1]
    st = client_mod.get_client().status()
    if _integrity_failed is not None:
        st = LicenseStatus(valid=False, reason="integrity", message=message_for("integrity"))
    with _lock:
        _cache = (now, st)
    return st


def status(force: bool = False) -> LicenseStatus:
    return _status(force)


def is_licensed() -> bool:
    return _status().valid


def require_license(check_integrity: bool = True) -> LicenseStatus:
    """Call once at startup. Raises LicenseError (plain-language) when the app must not run."""
    if check_integrity:
        res = run_integrity_check()
        if not res.ok:
            raise LicenseError("integrity")
    st = _status(force=True)
    if not st.valid:
        raise LicenseError(st.reason, st.message)
    return st


def feature_enabled(name: str) -> bool:
    st = _status()
    return st.valid and name in st.features


def checkpoint(where: str = "") -> bool:
    """Cheap, sprinkle-anywhere check; occasionally re-runs the integrity check. Returns validity."""
    global _last_integrity
    if (random.random() < INTEGRITY_PROBABILITY
            and time.monotonic() - _last_integrity > INTEGRITY_MIN_INTERVAL):
        run_integrity_check()
    return is_licensed()


def licensed(fn):
    """Decorator: raise LicenseError unless licensed (for long-running actions such as starting a send run)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        st = _status()
        if not st.valid:
            raise LicenseError(st.reason, st.message)
        return fn(*a, **kw)
    return wrapper
