import os
import sys
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("LEADGEN_DATA_DIR")
    if env:
        base = Path(env)
    elif getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent / "data"
    else:
        base = Path(__file__).resolve().parent.parent / "data"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sub(name: str) -> Path:
    p = data_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "leadgen.db"


def logs_dir() -> Path:
    return _sub("logs")


def exports_dir() -> Path:
    return _sub("exports")


def backups_dir() -> Path:
    return _sub("backups")


def wa_profile_dir() -> Path:
    return _sub("wa_profile")


def wa_accounts_dir() -> Path:
    """Parent of every WhatsApp account's Baileys auth folder: <data>/wa_accounts/<account id>/."""
    return _sub("wa_accounts")


def wa_account_dir(account_id: int | str) -> Path:
    """One account's auth folder (created on demand). Removing an account deletes ONLY this folder."""
    p = wa_accounts_dir() / str(int(account_id))
    p.mkdir(parents=True, exist_ok=True)
    return p
