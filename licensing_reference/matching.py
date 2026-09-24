from __future__ import annotations

import hmac


def machines_match(stored_hash: str | None, stored_parts: dict, new_hash: str, new_parts: dict) -> bool:
    """Same machine if the combined id matches exactly, or >=2 hashed components are equal.

    Components missing on either side are ignored (never counted as equal), so a machine
    that can only read one component must match on the combined id.
    """
    if stored_hash and hmac.compare_digest(stored_hash, new_hash):
        return True
    eq = 0
    for k, v in (stored_parts or {}).items():
        other = (new_parts or {}).get(k)
        if v and other and hmac.compare_digest(str(v), str(other)):
            eq += 1
    return eq >= 2
