"""End-to-end: real uvicorn on localhost + admin CLI subprocesses + real HTTP client (offline, no internet)."""
import csv
import os
import socket
import subprocess
import sys
import threading
import time

import pytest
import uvicorn

from leadgen.licensing.client import LicenseClient
from leadgen.licensing.errors import LicenseError
from leadgen.licensing.store import LicenseStore, MemoryMirror
from licensing_reference.app import create_app
from licensing_reference.config import Settings

from .licensing_support import fake_fp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def admin(datadir, *args):
    r = subprocess.run([sys.executable, "-m", "licensing_reference.admin", "--dir", str(datadir), *args],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.fixture
def live(tmp_path):
    d = tmp_path / "srv"
    out = admin(d, "init")
    pub = out.strip().splitlines()[-1].split()[-1]
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(create_app(Settings.from_dir(d)), host="127.0.0.1", port=port,
                                           log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield {"dir": d, "url": f"http://127.0.0.1:{port}", "pub": pub}
    server.should_exit = True
    t.join(5)


def client_for(live, tmp_path, name, fp):
    return LicenseClient(store=LicenseStore(tmp_path / name, mirror=MemoryMirror()), server_url=live["url"],
                         fingerprint=lambda: fp, app_version="1.0.0", public_key_b64=live["pub"],
                         usage_provider=lambda: None, timeout=10)


def test_full_lifecycle(live, tmp_path):
    d = live["dir"]
    # 1. admin generates a key via the CLI (raw key printed ONCE in the CSV)
    csv_path = tmp_path / "keys.csv"
    admin(d, "generate", "--count", "2", "--plan", "week", "--notes", "e2e", "--out", str(csv_path))
    rows = list(csv.DictReader(open(csv_path)))
    key, lid = rows[0]["key"], rows[0]["id"]
    assert key.startswith("LGEN-") and len(rows) == 2
    assert key not in admin(d, "show", lid) and key not in admin(d, "list")   # raw key not retrievable later
    admin(d, "announce", "--id", "hello", "--title", "Welcome", "--body", "hi")
    admin(d, "release", "--latest", "1.2.0", "--min-supported", "1.0.0", "--url", "https://example.com/dl")

    # 2. activate from machine A over real HTTP; token verified with the embedded (here: passed) public key
    a = client_for(live, tmp_path, "A", fake_fp(1))
    st = a.activate(key)
    assert st.valid and st.plan == "week" and 6.9 < st.days_left <= 7
    assert [x["id"] for x in a.get_announcements()] == ["hello"]
    assert a.update_info().is_update_available and a.engine_key() is not None

    # 3. a second machine is refused
    b = client_for(live, tmp_path, "B", fake_fp(2))
    with pytest.raises(LicenseError) as e:
        b.activate(key)
    assert e.value.code == "key_already_used"
    assert not b.status().valid

    # 4. heartbeat works; the same machine may re-activate (e.g. after a reinstall) but not a stranger
    assert a.refresh().valid
    assert client_for(live, tmp_path, "A2", fake_fp(1, cpu=9)).activate(key).valid

    # 5. admin revokes; next heartbeat fails and the app stops
    admin(d, "revoke", lid, "--reason", "e2e test")
    with pytest.raises(LicenseError) as e:
        a.refresh()
    assert e.value.code == "revoked"
    st = a.status()
    assert not st.valid and st.reason == "revoked" and a.engine_key() is None
    with pytest.raises(LicenseError):
        client_for(live, tmp_path, "A3", fake_fp(1)).activate(key)

    # 6. the second key: admin reset-device lets machine B take it over (audit-logged), old machine is out
    key2, lid2 = rows[1]["key"], rows[1]["id"]
    c = client_for(live, tmp_path, "C", fake_fp(3))
    assert c.activate(key2).valid
    admin(d, "reset-device", lid2, "--reason", "support ticket 7")
    with pytest.raises(LicenseError) as e:
        c.refresh()
    assert e.value.code == "machine_mismatch"
    assert client_for(live, tmp_path, "D", fake_fp(4)).activate(key2).valid
    assert "admin_reset_device" in admin(d, "show", lid2)
    assert "revoked" in admin(d, "stats") and "active" in admin(d, "stats")
