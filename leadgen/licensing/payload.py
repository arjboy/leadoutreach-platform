"""Protected payload: an encrypted archive (the WhatsApp engine bundle) that only opens with the
server-issued `engine_key`. AES-256-GCM, key = HKDF-SHA256(engine_key, salt, info=name).

Honest limits: once a licensed user unlocks it, the plaintext exists in a temp directory while the
app runs, and the engine_key is one secret per release: a paying user can extract and share it or the
decrypted engine. This makes cracking require a *valid activation* plus extra work, not impossible.
"""
from __future__ import annotations

import atexit
import io
import os
import secrets
import shutil
import sys
import zipfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .errors import LicenseError

MAGIC = b"LGPL1"
ENGINE_NAME = "wa_engine"
ARCHIVE_NAME = "wa_engine.lgp"
_EXCLUDE_DIRS = {"__pycache__", ".git"}
_EXCLUDE_FILES = {"test_helpers.test.mjs"}


class PayloadError(Exception):
    pass


def _derive(engine_key: bytes, salt: bytes, name: str) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt, b"leadgen-payload-v1|" + name.encode()).derive(engine_key)


def encrypt_payload(name: str, data: bytes, engine_key: bytes) -> bytes:
    salt, nonce = os.urandom(16), os.urandom(12)
    aad = MAGIC + name.encode()
    return MAGIC + salt + nonce + AESGCM(_derive(engine_key, salt, name)).encrypt(nonce, data, aad)


def decrypt_payload(name: str, blob: bytes, engine_key: bytes) -> bytes:
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28:
        raise PayloadError("not a LeadGen payload")
    salt, nonce, ct = blob[5:21], blob[21:33], blob[33:]
    try:
        return AESGCM(_derive(engine_key, salt, name)).decrypt(nonce, ct, MAGIC + name.encode())
    except InvalidTag:
        raise PayloadError("wrong key or corrupted payload")


def zip_dir(src: Path, exclude_dirs=_EXCLUDE_DIRS, exclude_files=_EXCLUDE_FILES) -> bytes:
    buf = io.BytesIO()
    src = Path(src)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(src.rglob("*")):
            rel = p.relative_to(src)
            if p.is_dir() or set(rel.parts) & exclude_dirs or p.name in exclude_files:
                continue
            z.write(p, rel.as_posix())
    return buf.getvalue()


def encrypt_folder(name: str, src: Path, out_file: Path, engine_key: bytes) -> int:
    blob = encrypt_payload(name, zip_dir(src), engine_key)
    out_file = Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_bytes(blob)
    return len(blob)


def extract_zip_safe(data: bytes, dest: Path) -> None:
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if dest != target and dest not in target.parents:
                raise PayloadError("unsafe path in archive")
        z.extractall(dest)


def decrypt_to_dir(name: str, archive: Path, engine_key: bytes, dest: Path) -> Path:
    extract_zip_safe(decrypt_payload(name, Path(archive).read_bytes(), engine_key), dest)
    return Path(dest)


# ---- runtime unlock ----
_unlocked: list[Path] = []


def _pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259    # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wipe_stale(run_root: Path) -> None:
    """Delete decrypted engines left behind by crashed/killed instances (dead PIDs only)."""
    if not run_root.exists():
        return
    for d in run_root.iterdir():
        try:
            pid = int(d.name.split("-")[0])
        except ValueError:
            continue
        if not _pid_alive(pid):
            shutil.rmtree(d, ignore_errors=True)


def wipe_unlocked() -> None:
    while _unlocked:
        shutil.rmtree(_unlocked.pop(), ignore_errors=True)


def default_archive() -> Path:
    from .integrity import app_root
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else app_root()
    return base / "engine" / ARCHIVE_NAME


def unlock_engine(client=None, archive: Path | None = None, run_root: Path | None = None) -> Path:
    """Decrypt the engine bundle into a private temp dir and return the extracted folder.

    Requires a valid activation (engine_key comes only from a verified, unexpired token). The folder is
    removed at process exit and stale folders from dead processes are removed on the next unlock.
    """
    from . import client as client_mod
    c = client or client_mod.get_client()
    key = c.engine_key()
    if key is None:
        st = c.status()
        raise LicenseError(st.reason if not st.valid else "tampered")
    archive = Path(archive) if archive else default_archive()
    if not archive.exists():
        raise LicenseError("integrity", "The protected engine file is missing. Please reinstall LeadGen.")
    if run_root is None:
        from leadgen import paths
        run_root = paths.data_dir() / ".engine_run"
    run_root = Path(run_root)
    wipe_stale(run_root)
    dest = run_root / f"{os.getpid()}-{secrets.token_hex(4)}" / ENGINE_NAME
    try:
        decrypt_to_dir(ENGINE_NAME, archive, key, dest)
    except PayloadError:
        raise LicenseError("tampered")
    _unlocked.append(dest.parent)
    if len(_unlocked) == 1:
        atexit.register(wipe_unlocked)
    return dest
