"""Embedded verification keys and server constants.

PUBLIC_KEY_B64 is the Ed25519 public key that verifies license tokens. It is EMPTY until the
release build embeds it (`python -m licensing_reference.admin pubkey`, or the production
server's public key). While empty, every token fails verification: the app fails CLOSED.

Dev overrides (env) only apply to a non-frozen (source) run, so a shipped exe cannot be
pointed at an attacker's key: LEADGEN_LICENSE_PUBKEY.
LEADGEN_LICENSE_URL (server URL) is honoured always: a fake server cannot sign tokens.
"""
from __future__ import annotations

import os
import sys

PUBLIC_KEY_B64 = "CmACA8N/esvefIELQYmfy/4tJc+56VZjeVs3c70xVbY="   # production Ed25519 public key (safe to publish)
MANIFEST_PUBKEY_B64 = "YqLpfQNitvpzYNs6paTeFdcw/4NpnInGiMmu1KGmHWE="   # release-manifest verify key (private half: build/release_manifest.key, never committed)
SERVER_URL = "https://leadgen-license.leadgen-license-worker.workers.dev"


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def public_key_b64() -> str:
    if not _frozen():
        env = os.environ.get("LEADGEN_LICENSE_PUBKEY")
        if env:
            return env
    return PUBLIC_KEY_B64


def manifest_pubkey_b64() -> str:
    if not _frozen():
        env = os.environ.get("LEADGEN_MANIFEST_PUBKEY")
        if env:
            return env
    return MANIFEST_PUBKEY_B64 or public_key_b64()


def server_url() -> str:
    return (os.environ.get("LEADGEN_LICENSE_URL") or SERVER_URL).rstrip("/")
