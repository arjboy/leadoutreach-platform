"""Client-side license key format check (see docs/LICENSE_API.md section 1)."""
from __future__ import annotations

import hashlib
import hmac

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
PREFIX = "LOUT"                     # prefix of newly issued keys
ACCEPTED_PREFIXES = ("LOUT", "LGEN")   # LGEN keys predate the rename and stay valid
_BODY_LEN = 16
_CHK_LEN = 4
_MAP = {"O": "0", "I": "1", "L": "1"}


def checksum(body: str) -> str:
    h = hashlib.sha256(b"lgen-key-v1:" + body.encode("ascii")).digest()
    n = int.from_bytes(h[:4], "big")
    return "".join(ALPHABET[(n >> (5 * i)) & 31] for i in range(_CHK_LEN))


def normalize_key(raw: str) -> str | None:
    """Canonical key, or None if the format/checksum is wrong (typo)."""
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
    if not hmac.compare_digest(checksum(body), chk):
        return None
    groups = [body[i:i + 4] for i in range(0, _BODY_LEN, 4)]
    return "-".join([prefix, *groups, chk])
