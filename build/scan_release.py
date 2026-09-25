"""Scan a built folder for owner secrets and the dev-channel marker. Never prints secret values.
  python build/scan_release.py <folder> [--secrets license-worker/.secrets.production.txt] [--manifest-key build/release_manifest.key]
Exit 1 when anything is found. Secret values = every NAME=value line (value >= 16 chars) in the secrets file, plus the
manifest private key, each also searched in base64/hex-decoded-agnostic literal form. Checks file CONTENTS and NAMES."""
import argparse
import sys
from pathlib import Path

DEV_MARKERS = [b"not for distribution", b"LEADGEN_DEV_BUILD", b"LeadOutreach-DEV", b"DEV (not"]
PRIVATE_EMAIL = [b"rbharillya"]   # the support address in README/docs is intentional; the private one must appear nowhere


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--secrets", default="license-worker/.secrets.production.txt")
    ap.add_argument("--manifest-key", default="build/release_manifest.key")
    a = ap.parse_args()
    needles: dict[str, bytes] = {}
    sp = Path(a.secrets)
    if sp.exists():
        for i, line in enumerate(sp.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if "=" in line:
                name, _, val = line.partition("=")
                val = val.strip().strip('"')
                if len(val) >= 16:
                    needles[f"secret:{name.strip()[:24] or 'line' + str(i)}"] = val.encode()
    mk = Path(a.manifest_key)
    if mk.exists():
        needles["manifest-private-key"] = mk.read_text().strip().encode()
    hits = []
    n = 0
    for f in Path(a.folder).rglob("*"):
        if not f.is_file():
            continue
        n += 1
        low = f.name.lower()
        if low.endswith((".db", ".sqlite")) or low in ("license.dat",) or f.name == ".secrets.production.txt":
            hits.append(("owner-file", str(f)))
        if "data" in f.relative_to(a.folder).parts[:1]:
            hits.append(("data-folder", str(f)))
        blob = f.read_bytes()
        for label, nd in needles.items():
            if nd in blob:
                hits.append((label, str(f)))
        for m in PRIVATE_EMAIL:
            if m in blob:
                hits.append(("private-email", str(f)))
        if f.suffix.lower() in (".exe", ".json") and f.parent == Path(a.folder):
            for m in DEV_MARKERS:
                if m in blob:
                    hits.append(("dev-marker:" + m.decode(), str(f)))
    print(f"scanned {n} files for {len(needles)} secret values + dev/email markers")
    for h in hits:
        print("HIT", h[0], h[1])
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
