"""A small per-install secret key, kept next to the database and sealed with Windows DPAPI (user scope).

Used to authenticate the local plan-usage counters (services/usage_meter.py). It reuses the sealing helper of the
license store (DPAPI, or an obfuscated file where DPAPI does not exist), so a copy on another computer or user
cannot be read. This module touches only local files: it never opens a network connection.
"""
from __future__ import annotations

import os
import secrets
import threading
from pathlib import Path

from .licensing.errors import LicenseError
from .licensing.store import seal, unseal

FILE_NAME = ".usage_key"
_lock = threading.Lock()
_cache: dict[str, bytes] = {}


def install_key(directory: str | Path) -> bytes:
    """The 32-byte key for this data directory. Created on first use. If the file is unreadable or was copied from
    another user/computer a NEW key is made: rows signed by the old key then fail verification (they count as "limit
    reached", never as zero)."""
    path = Path(directory) / FILE_NAME
    ck = str(path.resolve()).lower()
    with _lock:
        key = _cache.get(ck)
        if key is not None and path.exists():
            return key
        key = None
        try:
            blob = path.read_bytes()
        except OSError:
            blob = None
        if blob:
            try:
                k = unseal(blob)
                key = k if len(k) == 32 else None
            except LicenseError:
                key = None
        if key is None:
            key = secrets.token_bytes(32)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(seal(key))
            os.replace(tmp, path)
        _cache[ck] = key
        return key
