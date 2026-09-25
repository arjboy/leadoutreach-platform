"""Persistent license state.

license.dat  : {token, last_seen, denied} JSON, encrypted with Windows DPAPI (user scope, app entropy),
               so a copy on another machine/user is undecryptable. Only if DPAPI is unavailable
               (non-Windows dev/test box) it falls back to an OBFUSCATED file (AES-GCM under a key
               derived from public constants + the OS user name): that only stops casual editing.
last_seen    : monotonic "latest time this app ever saw" also mirrored to HKCU (best effort) so
               restoring an old license.dat cannot roll the clock back.
license_meta.json (plain, non-secret): announcements, release info, dismissed announcement ids,
               launch counters for usage stats.
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import json
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import dpapi
from .errors import LicenseError

ENTROPY = b"LeadGen.license.v1|e3b5"
MAGIC_DPAPI = b"LGD1"
MAGIC_OBF = b"LGO1"
_OBF_SALT = b"leadgen-obf-v1-9d41"


@dataclass
class StoredLicense:
    token: str
    last_seen: float
    denied: str | None = None       # server-declared code (revoked/expired/...) or None


class MemoryMirror:
    def __init__(self):
        self.value = 0.0

    def get(self) -> float:
        return self.value

    def set(self, v: float) -> None:
        self.value = max(self.value, v)


class RegistryMirror:
    """HKCU\\Software\\LeadGen: last_seen value named by a hash of the data dir (best effort)."""

    def __init__(self, data_dir: Path):
        self.name = "s" + hashlib.sha1(str(data_dir).lower().encode()).hexdigest()[:12]

    def get(self) -> float:
        if sys.platform != "win32":
            return 0.0
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\LeadGen") as k:
                return float(winreg.QueryValueEx(k, self.name)[0])
        except Exception:
            return 0.0

    def set(self, v: float) -> None:
        if sys.platform != "win32":
            return
        try:
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\LeadGen") as k:
                winreg.SetValueEx(k, self.name, 0, winreg.REG_SZ, repr(max(v, self.get())))
        except Exception:
            pass


def _obf_key() -> bytes:
    return hashlib.sha256(_OBF_SALT + getpass.getuser().encode("utf-8", "ignore")).digest()


def seal(data: bytes, use_dpapi: bool | None = None) -> bytes:
    if use_dpapi is None:
        use_dpapi = dpapi.available()
    if use_dpapi:
        try:
            return MAGIC_DPAPI + dpapi.protect(data, ENTROPY)
        except dpapi.DpapiUnavailable:
            pass
    nonce = os.urandom(12)
    return MAGIC_OBF + nonce + AESGCM(_obf_key()).encrypt(nonce, data, MAGIC_OBF)


def unseal(blob: bytes) -> bytes:
    try:
        if blob.startswith(MAGIC_DPAPI):
            return dpapi.unprotect(blob[4:], ENTROPY)
        if blob.startswith(MAGIC_OBF):
            return AESGCM(_obf_key()).decrypt(blob[4:16], blob[16:], MAGIC_OBF)
    except Exception:
        pass
    raise LicenseError("tampered")


class LicenseStore:
    def __init__(self, data_dir: Path | str | None = None, mirror=None):
        if data_dir is None:
            from leadgen import paths
            data_dir = paths.data_dir()
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "license.dat"
        self.meta_path = self.dir / "license_meta.json"
        self.mirror = mirror if mirror is not None else RegistryMirror(self.dir)
        self._lock = threading.RLock()

    # ---- license.dat ----
    def _read(self) -> dict | None:
        try:
            blob = self.path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            return json.loads(unseal(blob))
        except ValueError:
            raise LicenseError("tampered")

    def _write(self, d: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(seal(json.dumps(d).encode()))
        os.replace(tmp, self.path)

    def load(self) -> StoredLicense | None:
        with self._lock:
            d = self._read()
            if d is None:
                return None
            return StoredLicense(token=d.get("token", ""), last_seen=float(d.get("last_seen", 0)),
                                 denied=d.get("denied"))

    def save_token(self, token: str, now: float) -> None:
        with self._lock:
            self._write({"token": token, "last_seen": max(now, self.last_seen()), "denied": None})
            self.mirror.set(now)

    def mark_denied(self, code: str) -> None:
        with self._lock:
            d = self._read()
            if d is not None:
                d["denied"] = code
                self._write(d)

    def clear(self) -> None:
        with self._lock:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass

    # Cached, license-related metadata only. Never touches user leads/data (those live elsewhere).
    LICENSE_META_KEYS = ("announcements", "release", "dismissed", "server_time", "fetched_at",
                         "last_heartbeat", "launches_since_last", "launch_days", "activated_at",
                         "transfers_remaining", "check_interval_seconds")

    def clear_all(self) -> None:
        """Remove the stored license/token and cached announcements, release info and dismissals.
        Safe to call when nothing is stored. The monotonic-clock mirror is kept on purpose."""
        with self._lock:
            self.clear()
            m = self.meta()
            if any(k in m for k in self.LICENSE_META_KEYS):
                for k in self.LICENSE_META_KEYS:
                    m.pop(k, None)
                tmp = self.meta_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(m), encoding="utf-8")
                os.replace(tmp, self.meta_path)

    # ---- monotonic clock guard ----
    def last_seen(self) -> float:
        with self._lock:
            try:
                d = self._read()
            except LicenseError:
                d = None
            return max(float(d.get("last_seen", 0)) if d else 0.0, self.mirror.get())

    def record_seen(self, now: float, min_step: float = 60.0) -> None:
        """Advance the stored high-water mark (throttled to limit writes)."""
        with self._lock:
            prev = self.last_seen()
            if now <= prev + min_step:
                return
            d = self._read()
            if d is not None:
                d["last_seen"] = now
                self._write(d)
            self.mirror.set(now)

    def check_clock(self, now: float, tolerance: float = 900.0) -> None:
        if now < self.last_seen() - tolerance:
            raise LicenseError("clock_tampered")

    # ---- non-secret metadata ----
    def meta(self) -> dict:
        try:
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def update_meta(self, **kv) -> dict:
        with self._lock:
            m = self.meta()
            m.update(kv)
            tmp = self.meta_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(m), encoding="utf-8")
            os.replace(tmp, self.meta_path)
            return m

    def dismiss_announcement(self, ann_id: str) -> None:
        m = self.meta()
        ids = set(m.get("dismissed", []))
        ids.add(str(ann_id))
        self.update_meta(dismissed=sorted(ids))
