"""Create the signed integrity manifest (Milestone L). Run AFTER the final source/bundle is assembled.

  python build/make_manifest.py --sign-key release_manifest.key [--root .] [--pattern "leadgen/**/*.py"]
The key file is base64 of a 32-byte Ed25519 seed (use `--new-key` to create one and print its PUBLIC key
for leadgen/licensing/pubkey.py MANIFEST_PUBKEY_B64). Output: leadgen/licensing/integrity_manifest.json.
"""
import argparse
import base64
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leadgen.licensing import integrity  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--sign-key", required=True)
    ap.add_argument("--new-key", action="store_true")
    ap.add_argument("--pattern", action="append")
    ap.add_argument("--out", default=str(integrity.default_manifest_path()))
    a = ap.parse_args()
    kf = Path(a.sign_key)
    if not kf.exists():
        if not a.new_key:
            print("sign key not found (use --new-key)", file=sys.stderr)
            return 2
        kf.write_text(base64.b64encode(secrets.token_bytes(32)).decode())
    priv = Ed25519PrivateKey.from_private_bytes(base64.b64decode(kf.read_text().strip()))
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print("MANIFEST_PUBKEY_B64 =", base64.b64encode(pub).decode())
    m = integrity.build_manifest(Path(a.root), tuple(a.pattern or integrity.DEFAULT_PATTERNS), priv.sign)
    import json
    Path(a.out).write_text(json.dumps(m, indent=1), encoding="utf-8")
    print(f"signed {len(m['files'])} files -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
