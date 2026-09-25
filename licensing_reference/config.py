from __future__ import annotations

import base64
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent

FEATURES = ["core", "whatsapp", "email", "scheduler", "multi_account"]
TERM_SECONDS = {"week": 7 * 86400, "year": 365 * 86400, "lifetime": None, "custom": None}  # custom: per-key term_seconds
CUSTOM_MIN_SECONDS = 3600              # 1 hour
CUSTOM_MAX_SECONDS = 3650 * 86400      # 10 years


def data_dir() -> Path:
    return Path(os.environ.get("LICENSING_DATA_DIR") or HERE / "data")


@dataclass
class Settings:
    db_path: str
    signing_key: bytes           # Ed25519 private seed (32 bytes)
    hmac_secret: bytes           # key-hash secret (32 bytes)
    engine_key: bytes            # protected-engine key (32 bytes)
    grace_days: float = 7.0      # token lifetime == offline grace
    rate_ip_per_min: int = 30
    rate_key_per_min: int = 10
    fail_lock_per_hour: int = 20
    trust_proxy: bool = False
    check_interval_seconds: int = 3600   # sent to clients; they clamp it to 300..86400
    features: list = field(default_factory=lambda: list(FEATURES))

    @classmethod
    def from_dir(cls, d: Path | None = None) -> "Settings":
        d = Path(d or data_dir())
        s = d / "secrets"

        def rd(name: str) -> bytes:
            raw = base64.b64decode((s / name).read_text().strip())
            if len(raw) != 32:
                raise RuntimeError(f"{name} must be 32 bytes")
            return raw

        try:
            return cls(db_path=str(d / "licensing.db"), signing_key=rd("signing.key"),
                       hmac_secret=rd("hmac.key"), engine_key=rd("engine.key"),
                       grace_days=float(os.environ.get("OFFLINE_GRACE_DAYS", "7")),
                       trust_proxy=os.environ.get("TRUST_PROXY", "0") == "1")
        except FileNotFoundError:
            raise RuntimeError("secrets missing: run `python -m licensing_reference.admin init`")


def init_secrets(d: Path | None = None, force: bool = False) -> list[str]:
    """Create signing/hmac/engine secrets under <dir>/secrets. Returns the files created."""
    d = Path(d or data_dir())
    (d / "secrets").mkdir(parents=True, exist_ok=True)
    made = []
    for name in ("signing.key", "hmac.key", "engine.key"):
        p = d / "secrets" / name
        if p.exists() and not force:
            continue
        p.write_text(base64.b64encode(secrets.token_bytes(32)).decode())
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        made.append(name)
    return made
