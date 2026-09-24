"""Ed25519-signed license tokens: LGT1.<b64url(payload json)>.<b64url(signature)>"""
from __future__ import annotations

import base64
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PREFIX = "LGT1"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def b64u_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def private_from_seed(seed: bytes) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(seed)


def public_b64(seed: bytes) -> str:
    pub = private_from_seed(seed).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(pub).decode()


def sign_token(seed: bytes, payload: dict) -> str:
    body = b64u(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = private_from_seed(seed).sign(f"{PREFIX}.{body}".encode())
    return f"{PREFIX}.{body}.{b64u(sig)}"


def verify_token(seed: bytes, token: str) -> dict | None:
    """Server-side verification (signature only; expiry is judged by the caller)."""
    try:
        prefix, body, sig = token.split(".")
        if prefix != PREFIX:
            return None
        private_from_seed(seed).public_key().verify(b64u_dec(sig), f"{prefix}.{body}".encode())
        return json.loads(b64u_dec(body))
    except (ValueError, InvalidSignature, json.JSONDecodeError):
        return None
