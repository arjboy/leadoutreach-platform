"""Integrity self-check: hash critical files against a manifest signed by the release build.

Detects casual patching (editing a .py, swapping licensing modules). It does NOT stop an attacker who
patches the checker itself or replaces the embedded public key together with the manifest; see
docs/LICENSING.md ("what each layer does and does not stop").
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import pubkey

MANIFEST_NAME = "integrity_manifest.json"
DEFAULT_PATTERNS = ("leadgen/licensing/*.py", "leadgen/__main__.py", "leadgen/paths.py")


@dataclass
class IntegrityResult:
    ok: bool
    reason: str = "ok"      # ok | no_manifest_dev | no_manifest | bad_signature | modified | missing
    bad_files: list = field(default_factory=list)


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def frozen_patterns() -> tuple:
    """What a PyInstaller build can hash: our modules live as bytecode INSIDE the exe (no loose .py files), so the
    exe itself is the critical file, plus the Python runtime DLL and stdlib zip it loads. Paths relative to the exe dir."""
    return (Path(sys.executable).name, "_internal/python*.dll", "_internal/base_library.zip")


def app_root() -> Path:
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def default_manifest_path() -> Path:
    if _is_frozen():
        return app_root() / MANIFEST_NAME
    return Path(__file__).resolve().parent / MANIFEST_NAME


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical(files: dict) -> bytes:
    return json.dumps(files, sort_keys=True, separators=(",", ":")).encode()


def build_manifest(root: Path, patterns=DEFAULT_PATTERNS, sign=None) -> dict:
    """Used by build/make_manifest.py. `sign(bytes)->bytes` produces the Ed25519 signature."""
    root = Path(root)
    files = {}
    for pat in patterns:
        for p in sorted(root.glob(pat)):
            if p.is_file():
                files[p.relative_to(root).as_posix()] = sha256_file(p)
    m = {"v": 1, "files": files}
    if sign:
        m["sig"] = base64.b64encode(sign(canonical(files))).decode()
    return m


def verify_integrity(root: Path | None = None, manifest_path: Path | None = None,
                     pubkey_b64: str | None = None, frozen: bool | None = None) -> IntegrityResult:
    root = Path(root) if root else app_root()
    mp = Path(manifest_path) if manifest_path else default_manifest_path()
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    if not mp.exists():
        return IntegrityResult(True, "no_manifest_dev") if not frozen else IntegrityResult(False, "no_manifest")
    try:
        m = json.loads(mp.read_text(encoding="utf-8"))
        files = m["files"]
        key = pubkey_b64 if pubkey_b64 is not None else pubkey.manifest_pubkey_b64()
        Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(base64.b64decode(m["sig"]), canonical(files))
    except (KeyError, ValueError, TypeError, InvalidSignature):
        return IntegrityResult(False, "bad_signature")
    bad = []
    for rel, digest in files.items():
        p = root / rel
        if not p.is_file():
            bad.append(rel)
        elif sha256_file(p) != digest:
            bad.append(rel)
    if bad:
        return IntegrityResult(False, "modified", bad)
    return IntegrityResult(True)
