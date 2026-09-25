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

# --- sign_out (local only) vs deregister (server release) + transfer flow, on a fresh year key
yk = admin("POST", "/licenses/generate", {"plan": "year", "count": 1})["keys"][0]
assert yk["transfers"] == 1
ya = client("ya", fp(11))
sta = ya.activate(yk["key"], stats_opt_in=False)
assert sta.valid and sta.plan == "year"
ya.sign_out()
assert ya.status().reason == "not_activated"
ya.sign_out()  # already signed out: safe
try:
    client("yb", fp(12)).activate(yk["key"], stats_opt_in=False)
    raise SystemExit("sign_out must NOT release the key")
except LicenseError as e:
    assert e.code == "key_already_used", e.code
assert ya.activate(yk["key"], stats_opt_in=False).valid  # same PC re-enters the key
print("sign_out is local only: key stays bound to this PC")
assert ya.deregister() == 0
assert ya.deregister() is None  # already signed out
yb = client("yb2", fp(12))
stb = yb.activate(yk["key"], stats_opt_in=False)
assert stb.valid and stb.expires_at == sta.expires_at, (stb.expires_at, sta.expires_at)
try:
    client("ya2", fp(11)).activate(yk["key"], stats_opt_in=False)
    raise SystemExit("old machine must be refused after re-bind")
except LicenseError as e:
    assert e.code == "key_already_used", e.code
try:
    yb.deregister()
    raise SystemExit("second transfer must be refused")
except LicenseError as e:
    assert e.code == "no_transfers_left", e.code
assert yb.status().valid
ylic = next(x for x in admin("GET", "/licenses?limit=200")["licenses"] if x["key_hint"] == yk["key"][-4:])
assert ylic["transfers_used"] == 1 and ylic["transfers_remaining"] == 0
admin("POST", f"/licenses/{ylic['id']}/transfers", {"value": 1})
assert yb.deregister() == 0
print("deregister + transfer flow OK (same expiry, old PC refused, exhausted, admin adjust)")
print("E2E-PY-OK")
