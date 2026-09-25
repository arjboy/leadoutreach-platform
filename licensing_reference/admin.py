"""Admin CLI for the reference server: python -m licensing_reference.admin <command>"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import tokens
from .config import Settings, init_secrets
from .service import Service
from .storage import Storage


def _service(dir_: str | None) -> Service:
    s = Settings.from_dir(Path(dir_) if dir_ else None)
    return Service(Storage(s.db_path), s)


def _ts(v):
    return "" if v is None else datetime.fromtimestamp(v, timezone.utc).strftime("%Y-%m-%d %H:%M")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="licensing_reference.admin")
    ap.add_argument("--dir", help="data dir (default licensing_reference/data or $LICENSING_DATA_DIR)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create signing/hmac/engine secrets and print the PUBLIC key")
    sub.add_parser("pubkey", help="print the public signing key (embed in leadgen/licensing/pubkey.py)")
    g = sub.add_parser("generate", help="create keys; raw keys are printed ONCE as CSV")
    g.add_argument("--count", type=int, default=1)
    g.add_argument("--plan", default="year", choices=["week", "year", "lifetime", "custom"])
    g.add_argument("--term-hours", type=float, help="custom plan: term in hours (1 hour .. 10 years)")
    g.add_argument("--term-days", type=float, help="custom plan: term in days")
    g.add_argument("--notes", default="")
    g.add_argument("--redeem-by-days", type=int)
    g.add_argument("--transfers", type=int, help="allowed customer transfers (default: 0 for week and custom terms up to 30 days, else 1)")
    g.add_argument("--out", help="write CSV to this file instead of stdout")
    ls = sub.add_parser("list")
    ls.add_argument("--status")
    sh = sub.add_parser("show"); sh.add_argument("ident", help="license id or raw key")
    for name in ("revoke", "reset-device"):
        p = sub.add_parser(name); p.add_argument("id", type=int); p.add_argument("--reason", default="")
    se = sub.add_parser("set-entitlements"); se.add_argument("id", type=int); se.add_argument("json", help="entitlements JSON")
    ex = sub.add_parser("extend"); ex.add_argument("id", type=int); ex.add_argument("--days", type=int, required=True)
    st = sub.add_parser("set-transfers"); st.add_argument("id", type=int); st.add_argument("value", type=int)
    sub.add_parser("stats")
    an = sub.add_parser("announce"); an.add_argument("--id", required=True); an.add_argument("--title", required=True)
    an.add_argument("--body", default=""); an.add_argument("--level", default="info", choices=["info", "warning", "critical"])
    an.add_argument("--url"); an.add_argument("--min-version"); an.add_argument("--max-version"); an.add_argument("--plan")
    rl = sub.add_parser("release"); rl.add_argument("--latest", required=True); rl.add_argument("--min-supported", default="0"); rl.add_argument("--enforce-after", type=int, default=None)
    rl.add_argument("--url", default=""); rl.add_argument("--notes", default=""); rl.add_argument("--mandatory", action="store_true")
    a = ap.parse_args(argv)

    d = Path(a.dir) if a.dir else None
    if a.cmd == "init":
        made = init_secrets(d)
        print("created:", ", ".join(made) or "(nothing; already present)")
        print("PUBLIC signing key (embed in the client):", tokens.public_b64(Settings.from_dir(d).signing_key))
        return 0
    if a.cmd == "pubkey":
        print(tokens.public_b64(Settings.from_dir(d).signing_key))
        return 0
    svc = _service(a.dir)
    if a.cmd == "generate":
        import time
        rb = int(time.time()) + a.redeem_by_days * 86400 if a.redeem_by_days else None
        term = None
        if a.term_hours is not None:
            term = round(a.term_hours * 3600)
        elif a.term_days is not None:
            term = round(a.term_days * 86400)
        rows = svc.generate(a.count, a.plan, a.notes, rb, a.transfers, term)
        out = open(a.out, "w", newline="") if a.out else sys.stdout
        w = csv.writer(out)
        w.writerow(["id", "key", "plan", "notes"])
        for lid, key in rows:
            w.writerow([lid, key, a.plan, a.notes])
        if a.out:
            out.close()
            print(f"wrote {len(rows)} keys to {a.out} (raw keys are not stored anywhere else)", file=sys.stderr)
        return 0
    if a.cmd == "list":
        q = "SELECT * FROM licenses" + (" WHERE status=?" if a.status else "") + " ORDER BY id"
        for r in svc.db.q(q, (a.status,) if a.status else ()):
            print(r["id"], r["plan"], r["status"], _ts(r["activated_at"]), _ts(r["expires_at"]), r["notes"] or "")
        return 0
    if a.cmd == "show":
        r = svc.find(a.ident)
        if not r:
            print("not found"); return 1
        r.pop("key_hash")
        print(json.dumps(r, indent=2))
        for l in svc.db.q("SELECT * FROM activation_log WHERE license_id=? ORDER BY id DESC LIMIT 20", (r["id"],)):
            print(_ts(l["ts"]), l["event"], l["result"], l["ip"])
        return 0
    if a.cmd == "revoke":
        svc.revoke(a.id, a.reason); print("revoked"); return 0
    if a.cmd == "reset-device":
        svc.reset_device(a.id, a.reason); print("device binding reset (term clock kept; audit-logged)"); return 0
    if a.cmd == "set-entitlements":
        svc.set_entitlements(a.id, json.loads(a.json)); print("entitlements updated"); return 0
    if a.cmd == "extend":
        svc.extend(a.id, a.days); print("extended"); return 0
    if a.cmd == "set-transfers":
        svc.set_transfers(a.id, a.value); print("transfers updated (audit-logged)"); return 0
    if a.cmd == "stats":
        print(json.dumps(svc.stats())); return 0
    if a.cmd == "announce":
        import time
        svc.set_announcement({"id": a.id, "title": a.title, "body": a.body, "level": a.level, "url": a.url,
                              "starts_at": int(time.time()), "min_version": a.min_version,
                              "max_version": a.max_version, "plan": a.plan})
        print("ok"); return 0
    if a.cmd == "release":
        svc.set_release({"latest_version": a.latest, "min_supported": a.min_supported, "download_url": a.url,
                         "notes": a.notes, "mandatory": a.mandatory, "enforce_after": a.enforce_after})
        print("ok"); return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
