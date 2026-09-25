"""License key format: LOUT-XXXX-XXXX-XXXX-XXXX-CCCC (older LGEN- keys are still accepted).

16 random Crockford-base32 characters (80 bits from `secrets`) plus a 4-character
checksum group so typos are caught client-side. The checksum is NOT a secret and adds no
security; the 80 random bits do. The server stores only HMAC-SHA256(server_secret, key).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
PREFIX = "LOUT"                     # prefix of newly generated keys
ACCEPTED_PREFIXES = ("LOUT", "LGEN")   # LGEN keys predate the rename and stay valid
_BODY_LEN = 16
_CHK_LEN = 4
_MAP = {"O": "0", "I": "1", "L": "1"}


def _checksum(body: str) -> str:
    h = hashlib.sha256(b"lgen-key-v1:" + body.encode("ascii")).digest()
    n = int.from_bytes(h[:4], "big")
    return "".join(ALPHABET[(n >> (5 * i)) & 31] for i in range(_CHK_LEN))


def _format(body: str, chk: str, prefix: str = PREFIX) -> str:
    groups = [body[i:i + 4] for i in range(0, _BODY_LEN, 4)]
    return "-".join([prefix, *groups, chk])


def generate_key() -> str:
    body = "".join(ALPHABET[secrets.randbelow(32)] for _ in range(_BODY_LEN))
    return _format(body, _checksum(body))


def normalize_key(raw: str) -> str | None:
    """Canonicalize user input (case, separators, Crockford look-alikes).

    Returns the canonical key, or None when the format or checksum is invalid.
    """
    if not isinstance(raw, str) or len(raw) > 64:
        return None
    s = "".join(ch for ch in raw.upper() if ch not in "- \t\r\n")
    prefix = next((p for p in ACCEPTED_PREFIXES if s.startswith(p)), None)
    if prefix is None:
        return None
    rest = "".join(_MAP.get(ch, ch) for ch in s[len(prefix):])
    if len(rest) != _BODY_LEN + _CHK_LEN or any(ch not in ALPHABET for ch in rest):
        return None
    body, chk = rest[:_BODY_LEN], rest[_BODY_LEN:]
    if not hmac.compare_digest(_checksum(body), chk):
        return None
    return _format(body, chk, prefix)


def hash_key(canonical_key: str, secret: bytes) -> str:
    return hmac.new(secret, canonical_key.encode("ascii"), hashlib.sha256).hexdigest()
