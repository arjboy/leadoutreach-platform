"""'Start with Windows' (opt-in): one value under HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run.

Nothing is written at install time or first run - only when the user switches the option on, and it is removed when
they switch it off. ``winreg`` is injectable so the logic is unit-tested without touching the real registry.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "LeadGen"
ARG = "--minimized"


def supported() -> bool:
    return os.name == "nt"


def command_line() -> str:
    """The command Windows should run at sign-in (starts minimized to the tray when the tray option is on)."""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}" {ARG}'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return f'"{pyw if pyw.is_file() else exe}" -m leadgen {ARG}'


def _winreg(mod: Any = None) -> Any:
    if mod is not None:
        return mod
    import winreg  # Windows only
    return winreg


def is_enabled(winreg_mod: Any = None) -> bool:
    if not supported() and winreg_mod is None:
        return False
    w = _winreg(winreg_mod)
    try:
        with w.OpenKey(w.HKEY_CURRENT_USER, RUN_KEY, 0, w.KEY_READ) as k:
            value, _ = w.QueryValueEx(k, VALUE_NAME)
            return bool(value)
    except OSError:
        return False


def set_enabled(on: bool, winreg_mod: Any = None, command: str | None = None) -> bool:
    """Turn the Run-key value on/off. Returns True when the requested state was reached."""
    if not supported() and winreg_mod is None:
        return False
    w = _winreg(winreg_mod)
    try:
        if on:
            with w.CreateKey(w.HKEY_CURRENT_USER, RUN_KEY) as k:
                w.SetValueEx(k, VALUE_NAME, 0, w.REG_SZ, command or command_line())
        else:
            try:
                with w.OpenKey(w.HKEY_CURRENT_USER, RUN_KEY, 0, w.KEY_SET_VALUE) as k:
                    w.DeleteValue(k, VALUE_NAME)
            except FileNotFoundError:
                pass
        return is_enabled(w) == bool(on)
    except OSError:
        return False
