"""E2E driver using the REAL desktop client (leadgen.licensing) against a local `wrangler dev`.
Env: E2E_URL, E2E_PUB, E2E_ADMIN, E2E_KEY (fresh unused key), E2E_TMP (scratch dir). Prints 'E2E-PY-OK' on success."""
import hashlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import requests  # noqa: E402
from leadgen.licensing.client import LicenseClient  # noqa: E402
from leadgen.licensing.errors import LicenseError  # noqa: E402
from leadgen.licensing.fingerprint import Fingerprint  # noqa: E402
from leadgen.licensing.store import LicenseStore, MemoryMirror  # noqa: E402

URL, PUB, ADMIN, KEY = (os.environ[k] for k in ("E2E_URL", "E2E_PUB", "E2E_ADMIN", "E2E_KEY"))
tmp = Path(os.environ.get("E2E_TMP") or tempfile.mkdtemp())
H = {"authorization": "Bearer " + ADMIN}


def h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def fp(n, **changed):
    parts = {k: h(f"{k}-{n}") for k in ("guid", "cpu", "disk", "board")}
    for k, v in changed.items():
        parts[k] = h(f"{k}-{v}")
    return Fingerprint(id_hash=h("id|" + "|".join(f"{k}={parts[k]}" for k in sorted(parts))), parts=parts)


def client(name, f, store=None):
    return LicenseClient(store=store or LicenseStore(tmp / name, mirror=MemoryMirror()), server_url=URL,
                         fingerprint=f, public_key_b64=PUB, app_version="1.2.3", retries=1)


def admin(method, path, body=None):
    r = requests.request(method, URL + "/admin/api" + path, headers=H, json=body, timeout=20)
    assert r.status_code < 300, (path, r.status_code, r.text)
    return r.json()


admin("POST", "/announcements", {"title": "E2E hello", "body": "Shown in the client", "level": "info"})
admin("PUT", "/releases", {"latest_version": "9.9.9", "min_supported": "1.0.0", "download_url": "https://example.com/dl"})

c1 = client("m1", fp(1))
st = c1.activate(KEY, stats_opt_in=False)
assert st.valid and st.plan == "week", st
print("activated:", st.summary())
assert any(a["title"] == "E2E hello" for a in c1.get_announcements()), c1.get_announcements()
ui = c1.update_info()
assert ui is not None and ui.is_update_available, ui
print("announcement + update notice visible in client")

# heartbeat from the same install after ONE hardware component changed (fuzzy 2-of-3)
c1b = client("m1", fp(1, disk="new"), store=c1.store)
assert c1b.refresh().valid
print("heartbeat with one changed hardware part OK")

c2 = client("m2", fp(2))
try:
    c2.activate(KEY, stats_opt_in=False)
    raise SystemExit("second machine was NOT refused")
except LicenseError as e:
    assert e.code == "key_already_used", e.code
print("second machine refused: key_already_used")

lic = next(x for x in admin("GET", "/licenses?limit=200")["licenses"] if x["key_hint"] == KEY[-4:])
admin("POST", f"/licenses/{lic['id']}/revoke")
try:
    c1.refresh()
    raise SystemExit("revoked license still validated")
except LicenseError as e:
    assert e.code == "revoked", e.code
assert not c1.status().valid
print("revoke -> refresh fails with 'revoked'")
print("E2E-PY-OK")
