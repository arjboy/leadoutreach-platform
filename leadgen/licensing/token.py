"""Verify Ed25519-signed license tokens (docs/LICENSE_API.md section 5)."""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import pubkey
from .errors import LicenseError
from .fingerprint import Fingerprint, same_machine

PREFIX = "LGT1"


def _b64u_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@dataclass(frozen=True)
class TokenPayload:
    license_id: str
    plan: str
    machine_hash: str
    parts: dict
    issued_at: int
    token_expires_at: int
    license_expires_at: int | None
    features: tuple
    engine_key: bytes
    offline_grace_days: float
    raw: dict
    ent: dict | None = None            # entitlements (docs/ENTITLEMENTS.md); None = a legacy token: unlimited
    plan_name: str | None = None


def parse_token(token: str, public_key_b64: str | None = None) -> TokenPayload:
    """Signature check only. Raises LicenseError('tampered') on any problem."""
    key_b64 = public_key_b64 if public_key_b64 is not None else pubkey.public_key_b64()
    try:
        prefix, body, sig = token.split(".")
        if prefix != PREFIX:
            raise ValueError("prefix")
        pk = Ed25519PublicKey.from_public_bytes(base64.b64decode(key_b64))
        pk.verify(_b64u_dec(sig), f"{prefix}.{body}".encode())
        d = json.loads(_b64u_dec(body))
        if d.get("v") != 1:
            raise ValueError("version")
        return TokenPayload(
            license_id=str(d["license_id"]), plan=str(d["plan"]), machine_hash=str(d["machine_hash"]),
            parts=dict(d.get("parts") or {}), issued_at=int(d["issued_at"]),
            token_expires_at=int(d["token_expires_at"]),
            license_expires_at=None if d.get("license_expires_at") is None else int(d["license_expires_at"]),
            features=tuple(d.get("features") or ()), engine_key=base64.b64decode(d.get("engine_key") or ""),
            offline_grace_days=float(d.get("offline_grace_days", 7)), raw=d,
            ent=d.get("ent") if isinstance(d.get("ent"), dict) else None,
            plan_name=d.get("plan_name") if isinstance(d.get("plan_name"), str) else None)
    except (ValueError, KeyError, TypeError, InvalidSignature, json.JSONDecodeError):
        raise LicenseError("tampered")


def verify_token(token: str, fp: Fingerprint, now: float, public_key_b64: str | None = None,
                 check_expiry: bool = True) -> TokenPayload:
    """Signature + this-machine check (+ token expiry). Raises LicenseError with a plain code."""
    t = parse_token(token, public_key_b64)
    if not same_machine(t.machine_hash, t.parts, fp):
        raise LicenseError("machine_mismatch")
    if check_expiry and now > t.token_expires_at:
        raise LicenseError("offline_expired")
    return t
