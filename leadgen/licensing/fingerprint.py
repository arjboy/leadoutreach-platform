"""Windows machine fingerprint.

Sources (each optional; missing parts are simply omitted):
  guid  HKLM\\SOFTWARE\\Microsoft\\Cryptography\\MachineGuid (winreg)
  cpu   Win32_Processor.ProcessorId          (PowerShell Get-CimInstance, no wmic)
  disk  first physical disk serial           (Win32_DiskDrive index 0)
  board Win32_BaseBoard serial + Win32_ComputerSystemProduct UUID

Every value is hashed with an app-specific salt (SHA-256) before it leaves this module;
raw hardware identifiers are never returned, logged or sent. Stable across reboots and
computer renames (none of the sources involve the hostname).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field

APP_SALT = b"leadgen/fp/v1/7c1f5b2e9a"
PART_NAMES = ("guid", "cpu", "disk", "board")

_JUNK = {"", "none", "n/a", "na", "default string", "to be filled by o.e.m.", "to be filled by oem",
         "system serial number", "system product name", "not specified", "unknown", "0", "null",
         "0000000000000000", "ffffffff-ffff-ffff-ffff-ffffffffffff", "00000000-0000-0000-0000-000000000000",
         "123456789", "serial number", "not applicable"}

_PS = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$o=[ordered]@{"
    "cpu=(Get-CimInstance Win32_Processor | Select-Object -First 1).ProcessorId;"
    "disk=(Get-CimInstance Win32_DiskDrive | Sort-Object Index | Select-Object -First 1).SerialNumber;"
    "board_serial=(Get-CimInstance Win32_BaseBoard | Select-Object -First 1).SerialNumber;"
    "uuid=(Get-CimInstance Win32_ComputerSystemProduct | Select-Object -First 1).UUID};"
    "$o | ConvertTo-Json -Compress"
)


@dataclass(frozen=True)
class Fingerprint:
    id_hash: str
    parts: dict = field(default_factory=dict)

    def as_machine(self) -> dict:
        return {"id_hash": self.id_hash, "parts": dict(self.parts)}

    @property
    def weak(self) -> bool:
        """True when fewer than 2 components could be read (fuzzy matching is then impossible)."""
        return len(self.parts) < 2


def _clean(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return None if s.lower() in _JUNK else s


def _read_guid() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return winreg.QueryValueEx(k, "MachineGuid")[0]
    except Exception:
        return None


def _powershell_exe() -> str:
    """Absolute path: a bare 'powershell' is searched in the app folder first on Windows, and a portable install
    lives in a user-writable folder."""
    root = os.environ.get("SystemRoot", "C:/Windows")
    p = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return p if os.path.isfile(p) else "powershell"


def _read_cim(timeout: float = 10.0) -> dict:
    if sys.platform != "win32":
        return {}
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        r = subprocess.run(
            [_powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _PS],
            capture_output=True, text=True, timeout=timeout, startupinfo=si,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = r.stdout.strip()
        return json.loads(out) if out else {}
    except Exception:
        return {}


def read_raw() -> dict:
    """Raw identifiers {guid, cpu, disk, board_serial, uuid}; values may be missing. Never leaves this module."""
    raw = {"guid": _read_guid()}
    raw.update(_read_cim())
    return raw


def _h(name: str, value: str) -> str:
    return hashlib.sha256(APP_SALT + name.encode() + b"\0" + value.encode("utf-8")).hexdigest()


def compute(raw: dict) -> Fingerprint:
    guid, cpu, disk = _clean(raw.get("guid")), _clean(raw.get("cpu")), _clean(raw.get("disk"))
    board = "|".join(x for x in (_clean(raw.get("board_serial")), _clean(raw.get("uuid"))) if x) or None
    parts = {n: _h(n, v) for n, v in (("guid", guid), ("cpu", cpu), ("disk", disk), ("board", board)) if v}
    combined = "|".join(f"{k}={parts[k]}" for k in sorted(parts)) or "none"
    return Fingerprint(id_hash=_h("id", combined), parts=parts)


_cache: Fingerprint | None = None


def get_fingerprint(refresh: bool = False) -> Fingerprint:
    global _cache
    if _cache is None or refresh:
        _cache = compute(read_raw())
    return _cache


def parts_match(a: dict, b: dict, need: int = 2) -> bool:
    """>= `need` components equal (components missing on either side never count)."""
    eq = sum(1 for k, v in (a or {}).items() if v and (b or {}).get(k) == v)
    return eq >= need


def same_machine(token_hash: str, token_parts: dict, fp: Fingerprint) -> bool:
    return token_hash == fp.id_hash or parts_match(token_parts, fp.parts)
