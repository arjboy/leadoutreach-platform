"""Windows DPAPI (CryptProtectData / CryptUnprotectData) via ctypes, no extra dependency."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes


class DpapiUnavailable(RuntimeError):
    pass


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def available() -> bool:
    return sys.platform == "win32"


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _call(fn_name: str, data: bytes, entropy: bytes) -> bytes:
    if not available():
        raise DpapiUnavailable("DPAPI is Windows-only")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = getattr(crypt32, fn_name)
    fn.argtypes = [ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.POINTER(_BLOB), ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    inb, keep1 = _blob(data)
    ent, keep2 = _blob(entropy)
    out = _BLOB()
    if not fn(ctypes.byref(inb), None, ctypes.byref(ent), None, None, 0, ctypes.byref(out)):
        raise DpapiUnavailable(f"{fn_name} failed (error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))
        del keep1, keep2


def protect(data: bytes, entropy: bytes = b"") -> bytes:
    return _call("CryptProtectData", data, entropy)


def unprotect(data: bytes, entropy: bytes = b"") -> bytes:
    return _call("CryptUnprotectData", data, entropy)
