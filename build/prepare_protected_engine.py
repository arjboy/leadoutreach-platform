"""Pack leadgen/wa_engine into an encrypted archive at build time (Milestone L).

  python build/prepare_protected_engine.py --key-file engine.key --out dist/LeadOutreach/engine/wa_engine.lgp
  python build/prepare_protected_engine.py --new-key --key-file engine.key --out ...   (creates the key)

The key file holds base64 of 32 bytes. The SAME key must be configured on the license server
(ENGINE_KEY secret) so it can hand it to activated clients inside the signed token. Keep the key file
out of git and out of the shipped folder. node.exe and node_modules are packed as-is
(node_modules production install first, see build/prepare_engine.ps1).
"""
import argparse
import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leadgen.licensing import payload  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "leadgen" / "wa_engine"))
    ap.add_argument("--out", default=str(ROOT / "dist" / "LeadOutreach" / "engine" / payload.ARCHIVE_NAME))
    ap.add_argument("--key-file", required=True)
    ap.add_argument("--new-key", action="store_true", help="generate the key file if it does not exist")
    a = ap.parse_args()
    kf = Path(a.key_file)
    if not kf.exists():
        if not a.new_key:
            print(f"key file {kf} not found (use --new-key to create it)", file=sys.stderr)
            return 2
        kf.write_text(base64.b64encode(secrets.token_bytes(32)).decode())
        print(f"created {kf}: install it on the server as ENGINE_KEY")
    key = base64.b64decode(kf.read_text().strip())
    if len(key) != 32:
        print("engine key must be 32 bytes", file=sys.stderr)
        return 2
    n = payload.encrypt_folder(payload.ENGINE_NAME, Path(a.src), Path(a.out), key)
    print(f"wrote {a.out} ({n:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
