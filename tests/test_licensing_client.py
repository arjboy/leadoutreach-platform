"""Client-side licensing tests: fingerprint, store/DPAPI, clock guard, grace period, payload, integrity, guard."""
import base64
import json
import os
import subprocess
import sys
import time

import pytest

from leadgen.licensing import dpapi, fingerprint, guard, integrity, payload, store as store_mod, updates, usage
from leadgen.licensing.client import HEARTBEAT_INTERVAL, LicenseClient
from leadgen.licensing.errors import LicenseError
from leadgen.licensing.keyformat import normalize_key
from leadgen.licensing.refresher import BackgroundRefresher
from leadgen.licensing.store import LicenseStore, MemoryMirror, seal, unseal
from licensing_reference import keys

from .licensing_support import ENGINE, PUB, Env, fake_fp

DAY = 86400


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# ---------- fingerprint ----------
RAW = {"guid": "GUID-AAAA", "cpu": "BFEBFBFF000906EA", "disk": "S3Z9NB0K123456", "board_serial": "BSN123", "uuid": "UUID-1234"}


def test_fingerprint_stable_and_hashed():
    a, b = fingerprint.compute(RAW), fingerprint.compute(dict(RAW))
    assert a == b and len(a.id_hash) == 64 and set(a.parts) == {"guid", "cpu", "disk", "board"}
    blob = json.dumps(a.as_machine())
    for raw in ("GUID-AAAA", "BFEBFBFF", "S3Z9NB0K", "BSN123", "UUID-1234"):
        assert raw not in blob                                    # no raw identifiers leave the module
    assert fingerprint.compute({**RAW, "disk": "OTHER"}).id_hash != a.id_hash


def test_fingerprint_ignores_hostname_and_reboots(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "PC-ONE")
    x = fingerprint.compute(RAW)
    monkeypatch.setenv("COMPUTERNAME", "RENAMED-PC")
    assert fingerprint.compute(RAW) == x


def test_fingerprint_degrades_when_parts_missing_or_junk():
    fp = fingerprint.compute({"guid": "G", "cpu": "To Be Filled By O.E.M.", "disk": None, "board_serial": "Default string",
                              "uuid": "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF"})
    assert set(fp.parts) == {"guid"} and fp.weak
    empty = fingerprint.compute({})
    assert empty.parts == {} and len(empty.id_hash) == 64


def test_get_fingerprint_uses_mocked_os_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(fingerprint, "read_raw", lambda: calls.append(1) or RAW)
    monkeypatch.setattr(fingerprint, "_cache", None)
    f1 = fingerprint.get_fingerprint()
    f2 = fingerprint.get_fingerprint()
    assert f1 is f2 and len(calls) == 1
    fingerprint.get_fingerprint(refresh=True)
    assert len(calls) == 2
    monkeypatch.setattr(fingerprint, "_cache", None)


def test_cim_failure_and_timeout_are_graceful(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("powershell", 1)
    monkeypatch.setattr(fingerprint.subprocess, "run", boom)
    assert fingerprint._read_cim() == {}


def test_read_raw_real_machine_shapes_up():
    if sys.platform != "win32":
        pytest.skip("Windows only")
    raw = fingerprint.read_raw()
    assert raw.get("guid")                                        # MachineGuid always readable
    fp = fingerprint.compute(raw)
    assert "guid" in fp.parts and len(fp.id_hash) == 64


def test_fuzzy_same_machine_rules():
    fp = fake_fp(1)
    assert fingerprint.same_machine(fp.id_hash, fp.parts, fp)
    one = fake_fp(1, disk=5)
    assert fingerprint.same_machine(fp.id_hash, fp.parts, one)
    three = fake_fp(1, cpu=7, disk=8, board=9)
    assert not fingerprint.same_machine(fp.id_hash, fp.parts, three)


# ---------- key format ----------
def test_checksum_catches_typos():
    for _ in range(200):
        k = keys.generate_key()
        raw = k.replace("-", "")
        i = 6 + (hash(k) % 16)
        ch = "0" if raw[i] != "0" else "1"
        typo = raw[:i] + ch + raw[i + 1:]
        assert normalize_key(k) == k
        assert normalize_key(typo) is None


def test_look_alike_and_case_tolerance():
    k = "LGEN-0123-4567-89AB-CDEF-SHS4"
    assert normalize_key("lgen 0123 4567 89ab cdef shs4") == k
    assert normalize_key("LGEN-O123-4567-89AB-CDEF-SHS4") == k      # O -> 0


# ---------- DPAPI / store ----------
@pytest.mark.skipif(not dpapi.available(), reason="DPAPI only on Windows")
def test_dpapi_roundtrip_and_entropy():
    blob = dpapi.protect(b"secret payload", b"e1")
    assert b"secret payload" not in blob
    assert dpapi.unprotect(blob, b"e1") == b"secret payload"
    with pytest.raises(dpapi.DpapiUnavailable):
        dpapi.unprotect(blob, b"other")


def test_seal_unseal_both_modes_and_corruption():
    for use in ([True, False] if dpapi.available() else [False]):
        b = seal(b'{"a":1}', use_dpapi=use)
        assert unseal(b) == b'{"a":1}'
        bad = b[:-3] + bytes([b[-3] ^ 1]) + b[-2:]
        with pytest.raises(LicenseError):
            unseal(bad)
    with pytest.raises(LicenseError):
        unseal(b"garbage")


def test_store_roundtrip_is_encrypted_on_disk(tmp_path):
    s = LicenseStore(tmp_path / "d", mirror=MemoryMirror())
    assert s.load() is None
    s.save_token("LGT1.x.y", 1000.0)
    raw = s.path.read_bytes()
    assert b"LGT1" not in raw[4:] and raw[:4] in (b"LGD1", b"LGO1")
    loaded = s.load()
    assert loaded.token == "LGT1.x.y" and loaded.denied is None
    s.mark_denied("revoked")
    assert s.load().denied == "revoked"
    s.path.write_bytes(raw[:10] + b"tampered")
    with pytest.raises(LicenseError) as e:
        s.load()
    assert e.value.code == "tampered"


# ---------- clock rollback ----------
def test_clock_rollback_detected(tmp_path):
    s = LicenseStore(tmp_path / "d", mirror=MemoryMirror())
    s.save_token("t", 1_000_000.0)
    s.record_seen(1_000_000.0 + 10 * DAY)
    s.check_clock(1_000_000.0 + 10 * DAY - 600)                  # within tolerance
    with pytest.raises(LicenseError) as e:
        s.check_clock(1_000_000.0 + 10 * DAY - 3600)
    assert e.value.code == "clock_tampered"


def test_restoring_old_license_file_does_not_reset_high_water_mark(tmp_path):
    s = LicenseStore(tmp_path / "d", mirror=MemoryMirror())
    s.save_token("t", 1000.0)
    old_file = s.path.read_bytes()
    s.record_seen(1000.0 + 5 * DAY)
    s.path.write_bytes(old_file)                                   # attacker restores the older file
    with pytest.raises(LicenseError):
        s.check_clock(1000.0 + DAY)                                # mirror still remembers day 5


def test_client_reports_clock_tampered(env):
    _, key = env.key()
    c = env.client()
    assert c.activate(key).valid
    env.clock.advance(5 * DAY)
    assert c.status().valid                                        # records last_seen (day 5)
    env.clock.advance(-3 * DAY)
    st = c.status()
    assert not st.valid and st.reason == "clock_tampered" and "clock" in st.message.lower()


# ---------- activation / status / grace ----------
def test_activate_status_fields(env):
    _, key = env.key("year")
    c = env.client()
    st = c.activate(key)
    assert st.valid and st.reason == "ok" and st.plan == "year"
    assert st.days_left == pytest.approx(365) and st.offline_grace_left == pytest.approx(7)
    assert not st.needs_online_check and "core" in st.features
    assert "Year license, 365 days left" == st.summary()
    _, key2 = env.key("lifetime")
    c2 = env.client(fake_fp(2), name="b")
    st2 = c2.activate(key2)
    assert st2.is_lifetime and st2.days_left is None and st2.summary() == "Lifetime license"


def test_bad_key_format_is_caught_before_network(env):
    calls = []
    c = env.client()
    c.http = lambda *a: calls.append(a) or (200, {})
    with pytest.raises(LicenseError) as e:
        c.activate("LGEN-AAAA-AAAA-AAAA-AAAA-AAAA")
    assert e.value.code == "bad_key_format" and not calls


def test_not_activated_and_error_messages(env):
    c = env.client()
    st = c.status()
    assert not st.valid and st.reason == "not_activated" and st.message
    _, key = env.key()
    with pytest.raises(LicenseError) as e:
        c.activate(keys.generate_key())
    assert e.value.code == "key_not_found"


def test_key_already_used_message(env):
    _, key = env.key()
    env.client(fake_fp(1), name="a").activate(key)
    with pytest.raises(LicenseError) as e:
        env.client(fake_fp(2), name="b").activate(key)
    assert e.value.code == "key_already_used" and "another computer" in e.value.message


def test_reactivation_same_machine_after_reinstall(env):
    _, key = env.key()
    env.client(fake_fp(1), name="a").activate(key)
    assert env.client(fake_fp(1, disk=42), name="fresh_install").activate(key).valid


def test_offline_grace_boundaries(env):
    _, key = env.key("year")
    c = env.client()
    c.activate(key)
    t0 = env.clock()
    env.clock.t = t0 + 5 * 3600
    st = c.status()
    assert st.valid and not st.needs_online_check
    env.clock.t = t0 + HEARTBEAT_INTERVAL + 1
    st = c.status()
    assert st.valid and st.needs_online_check                      # heartbeat due, still inside grace
    env.clock.t = t0 + 7 * DAY - 5
    st = c.status()
    assert st.valid and 0 < st.offline_grace_left < 0.001
    env.clock.t = t0 + 7 * DAY + 5
    st = c.status()
    assert not st.valid and st.reason == "offline_expired" and st.needs_online_check
    assert "internet" in st.message
    st, err = c.refresh_safe()                                     # back online: server re-issues
    assert err is None and st.valid and st.offline_grace_left == pytest.approx(7)


def test_license_expiry_shows_expired_and_refresh_denies(env):
    _, key = env.key("week")
    c = env.client()
    c.activate(key)
    env.clock.advance(6 * DAY)
    assert c.refresh().valid
    env.clock.advance(2 * DAY)
    assert c.status().reason == "expired"
    with pytest.raises(LicenseError) as e:
        c.refresh()
    assert e.value.code == "expired"


def test_revoked_takes_effect_on_next_heartbeat_and_sticks(env):
    lid, key = env.key()
    c = env.client()
    c.activate(key)
    env.svc.revoke(lid)
    assert c.status().valid                                        # not yet known offline
    with pytest.raises(LicenseError) as e:
        c.refresh()
    assert e.value.code == "revoked"
    st = c.status()
    assert not st.valid and st.reason == "revoked"
    lid2, key2 = env.key()
    assert env.client(fake_fp(1), name="c").activate(key2).valid   # a new key on a fresh state works
    assert c.activate(key2).valid and c.status().valid             # ...and clears the denial


def test_network_errors_retry_with_backoff_and_plain_message(env):
    sleeps = []

    def down(url, body, timeout):
        raise ConnectionError("no route")

    c = env.client()
    c.http, c.retries, c.backoff, c.sleep = down, 3, 0.5, sleeps.append
    _, key = env.key()
    with pytest.raises(LicenseError) as e:
        c.activate(key)
    assert e.value.code == "network" and "internet" in e.value.message
    assert sleeps == [0.5, 1.0]
    c.http = lambda u, b, t: (503, {})
    sleeps.clear()
    with pytest.raises(LicenseError) as e:
        c.activate(key)
    assert e.value.code == "server_error" and len(sleeps) == 2
    c.http = lambda u, b, t: (429, {"error": {"code": "rate_limited"}})
    with pytest.raises(LicenseError) as e:
        c.activate(key)
    assert e.value.code == "rate_limited"


def test_network_failure_during_refresh_keeps_working_within_grace(env):
    _, key = env.key()
    c = env.client()
    c.activate(key)
    c.http = lambda u, b, t: (_ for _ in ()).throw(ConnectionError())
    c.retries = 1
    st, err = c.refresh_safe()
    assert err == "network" and st.valid


def test_fake_server_cannot_forge_a_token(env):
    _, key = env.key()
    c = env.client()
    from licensing_reference import tokens
    real = c.http

    def evil(url, body, timeout):
        s, d = real(url, body, timeout)
        pre, b, sig = d["token"].split(".")
        p = json.loads(tokens.b64u_dec(b))
        p["plan"] = "lifetime"
        d["token"] = ".".join([pre, tokens.b64u(json.dumps(p).encode()), sig])
        return s, d

    c.http = evil
    with pytest.raises(LicenseError) as e:
        c.activate(key)
    assert e.value.code == "tampered"
    assert c.store.load() is None


def test_copied_license_data_useless_on_other_machine(env):
    _, key = env.key()
    a = env.client(fake_fp(1), name="a")
    a.activate(key)
    b = env.client(fake_fp(2), name="b")
    b.store.path.write_bytes(a.store.path.read_bytes())            # obfuscated-mode copy (same user)
    st = b.status()
    if not dpapi.available():
        assert not st.valid
    assert not st.valid and st.reason in ("machine_mismatch", "tampered")


def test_wrong_public_key_rejects(env):
    _, key = env.key()
    c = env.client()
    c._pub = "6kpsY+KcUgq+9VB7Ey7F+ZVHdq6+vnuSQh7qaRRG0iw="
    with pytest.raises(LicenseError) as e:
        c.activate(key)
    assert e.value.code == "tampered"


def test_empty_embedded_pubkey_fails_closed(env, monkeypatch):
    _, key = env.key()
    c = env.client()
    c._pub = None
    monkeypatch.delenv("LEADGEN_LICENSE_PUBKEY", raising=False)
    with pytest.raises(LicenseError):
        c.activate(key)


# ---------- announcements / release / usage ----------
def test_announcements_dismiss_and_update_info(env):
    _, key = env.key()
    now = int(env.clock())
    env.svc.set_announcement({"id": "n1", "title": "Info", "level": "info", "starts_at": now - 1})
    env.svc.set_announcement({"id": "n2", "title": "Crit", "level": "critical", "starts_at": now - 1})
    env.svc.set_release({"latest_version": "2.0.0", "min_supported": "1.0.0", "download_url": "https://x", "notes": "new", "mandatory": False})
    c = env.client(version="1.0.0")
    c.activate(key)
    anns = c.get_announcements()
    assert [a["id"] for a in anns] == ["n2", "n1"]                 # critical first
    c.store.dismiss_announcement("n2")
    assert [a["id"] for a in c.get_announcements()] == ["n1"]
    assert c.store.meta()["dismissed"] == ["n2"]
    u = c.update_info()
    assert u.is_update_available and not u.is_mandatory and u.latest_version == "2.0.0"
    assert updates.UpdateInfo("2.0.0", "1.5.0", "", "", False, "1.0.0").is_mandatory      # below min_supported
    assert updates.UpdateInfo("2.0.0", "1.0.0", "", "", True, "1.0.0").is_mandatory
    assert not updates.UpdateInfo("2.0.0", "1.0.0", "", "", True, "2.0.0").is_update_available
    env.clock.advance(3 * DAY)
    assert updates.get_announcements(c.store, "1.0.0", "year", env.clock(), include_dismissed=True)


def _seed_app_db(repo):
    c = repo.db.conn()
    c.execute("INSERT INTO leads(name, phone, created_at, updated_at) VALUES ('Joe''s Pizza','+15551234567', datetime('now'), datetime('now'))")
    return c


def test_usage_counts_only_and_respects_setting(env, repo):
    _seed_app_db(repo)
    seen = []
    c = env.client()
    real = c.http

    def spy(url, body, timeout):
        seen.append(body)
        return real(url, body, timeout)

    c.http = spy
    c.usage_provider = None
    _, key = env.key()
    c.activate(key)
    usage.note_launch(c.store, env.clock())
    c.refresh()
    body = seen[-1]
    assert "usage" in body                                        # default ON (disclosed)
    u = body["usage"]
    assert u["leads_total"] == 1 and u["launches_since_last"] == 1 and u["active_days_30"] == 1
    flat = json.dumps(body)
    for secret in ("Joe", "5551234567", "Pizza"):
        assert secret not in flat
    assert set(u) <= {"launches_since_last", "active_days_30", "leads_total", "leads_added_since_last",
                      "messages_sent_since_last", "messages_failed_since_last", "projects_count",
                      "whatsapp_accounts", "email_accounts", "os", "app_version"}
    repo.set_setting("share_usage_stats", "0")
    c.refresh()
    assert "usage" not in seen[-1]
    assert usage.SHARE_USAGE_DEFAULT is True


def test_usage_default_flag_flip(env, monkeypatch, repo):
    monkeypatch.setattr(usage, "SHARE_USAGE_DEFAULT", False)
    assert usage.is_sharing_enabled() is False
    repo.set_setting("share_usage_stats", "1")
    assert usage.is_sharing_enabled() is True


# ---------- payload ----------
def test_payload_roundtrip_wrong_key_and_tamper(tmp_path):
    blob = payload.encrypt_payload("wa_engine", b"hello world" * 100, ENGINE)
    assert b"hello world" not in blob
    assert payload.decrypt_payload("wa_engine", blob, ENGINE) == b"hello world" * 100
    with pytest.raises(payload.PayloadError):
        payload.decrypt_payload("wa_engine", blob, bytes([1]) * 32)
    with pytest.raises(payload.PayloadError):
        payload.decrypt_payload("other_name", blob, ENGINE)
    bad = bytearray(blob)
    bad[-1] ^= 1
    with pytest.raises(payload.PayloadError):
        payload.decrypt_payload("wa_engine", bytes(bad), ENGINE)
    with pytest.raises(payload.PayloadError):
        payload.decrypt_payload("wa_engine", b"nope", ENGINE)
    assert blob != payload.encrypt_payload("wa_engine", b"hello world" * 100, ENGINE)   # fresh salt/nonce


def test_zip_slip_rejected(tmp_path):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(payload.PayloadError):
        payload.extract_zip_safe(buf.getvalue(), tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def _make_archive(tmp_path):
    src = tmp_path / "eng"
    (src / "node_modules").mkdir(parents=True)
    (src / "bridge.js").write_text("// bridge")
    (src / "node_modules" / "m.js").write_text("m")
    (src / "test_helpers.test.mjs").write_text("tests excluded")
    arc = tmp_path / "engine" / "wa_engine.lgp"
    payload.encrypt_folder("wa_engine", src, arc, ENGINE)
    return arc


def test_unlock_engine_requires_valid_activation_and_wipes(env, tmp_path):
    arc = _make_archive(tmp_path)
    run = tmp_path / "run"
    c = env.client()
    with pytest.raises(LicenseError) as e:
        payload.unlock_engine(c, arc, run)
    assert e.value.code == "not_activated" and not run.exists()
    lid, key = env.key()
    c.activate(key)
    p = payload.unlock_engine(c, arc, run)
    assert (p / "bridge.js").read_text() == "// bridge" and (p / "node_modules" / "m.js").exists()
    assert not (p / "test_helpers.test.mjs").exists()
    payload.wipe_unlocked()
    assert not p.exists()
    env.svc.revoke(lid)
    c.refresh_safe()
    with pytest.raises(LicenseError):
        payload.unlock_engine(c, arc, run)                         # revoked: no key, no engine


def test_unlock_engine_fails_with_wrong_archive_key(env, tmp_path):
    arc = tmp_path / "wa_engine.lgp"
    src = tmp_path / "e"
    src.mkdir()
    (src / "a.js").write_text("a")
    payload.encrypt_folder("wa_engine", src, arc, bytes([5]) * 32)   # built with a different key than the server's
    _, key = env.key()
    c = env.client()
    c.activate(key)
    with pytest.raises(LicenseError) as e:
        payload.unlock_engine(c, arc, tmp_path / "run")
    assert e.value.code == "tampered"


def test_stale_engine_dirs_from_dead_processes_are_wiped(tmp_path):
    run = tmp_path / "run"
    dead = run / "99999999-abcd" / "wa_engine"
    live = run / f"{os.getpid()}-live" / "wa_engine"
    dead.mkdir(parents=True)
    live.mkdir(parents=True)
    payload.wipe_stale(run)
    assert not dead.parent.exists() and live.exists()


# ---------- integrity ----------
def _signed_manifest(tmp_path, files):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    priv = Ed25519PrivateKey.from_private_bytes(bytes([3]) * 32)
    pub = base64.b64encode(priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    root = tmp_path / "app"
    for rel, txt in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(txt)
    m = integrity.build_manifest(root, ("pkg/*.py",), priv.sign)
    mp = tmp_path / "manifest.json"
    mp.write_text(json.dumps(m))
    return root, mp, pub


def test_integrity_detects_modification_missing_and_bad_signature(tmp_path):
    root, mp, pub = _signed_manifest(tmp_path, {"pkg/a.py": "print(1)", "pkg/b.py": "print(2)"})
    assert integrity.verify_integrity(root, mp, pub).ok
    (root / "pkg/a.py").write_text("print('patched')")
    r = integrity.verify_integrity(root, mp, pub)
    assert not r.ok and r.reason == "modified" and r.bad_files == ["pkg/a.py"]
    (root / "pkg/a.py").write_text("print(1)")
    (root / "pkg/b.py").unlink()
    assert integrity.verify_integrity(root, mp, pub).bad_files == ["pkg/b.py"]
    (root / "pkg/b.py").write_text("print(2)")
    m = json.loads(mp.read_text())
    m["files"]["pkg/a.py"] = "0" * 64                              # attacker edits the manifest
    mp.write_text(json.dumps(m))
    assert integrity.verify_integrity(root, mp, pub).reason == "bad_signature"


def test_integrity_missing_manifest_dev_vs_frozen(tmp_path):
    missing = tmp_path / "nope.json"
    assert integrity.verify_integrity(tmp_path, missing, "x", frozen=False).ok
    r = integrity.verify_integrity(tmp_path, missing, "x", frozen=True)
    assert not r.ok and r.reason == "no_manifest"


def test_build_scripts_produce_verifiable_output(tmp_path):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    key = tmp_path / "m.key"
    out = tmp_path / "manifest.json"
    r = subprocess.run([sys.executable, os.path.join(root, "build", "make_manifest.py"), "--sign-key", str(key),
                        "--new-key", "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    pub = r.stdout.split("MANIFEST_PUBKEY_B64 =")[1].split()[0]
    assert integrity.verify_integrity(integrity.app_root(), out, pub).ok
    ek = tmp_path / "e.key"
    arc = tmp_path / "wa_engine.lgp"
    r = subprocess.run([sys.executable, os.path.join(root, "build", "prepare_protected_engine.py"), "--key-file", str(ek),
                        "--new-key", "--out", str(arc)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    key = base64.b64decode(ek.read_text())
    d = payload.decrypt_to_dir("wa_engine", arc, key, tmp_path / "x")
    assert (d / "bridge.js").exists() and not (d / "test_helpers.test.mjs").exists()


# ---------- guard ----------
@pytest.fixture
def guarded(env, tmp_path):
    root, mp, pub = _signed_manifest(tmp_path, {"pkg/a.py": "1"})
    c = env.client()
    guard.configure(c, {"root": root, "manifest_path": mp, "pubkey_b64": pub})
    yield env, c, root
    guard.configure(None, {})
    from leadgen.licensing import client as cm
    cm.set_client(None)


def test_guard_flow(guarded):
    env, c, root = guarded
    assert not guard.is_licensed() and not guard.feature_enabled("core")
    with pytest.raises(LicenseError) as e:
        guard.require_license()
    assert e.value.code == "not_activated"
    lid, key = env.key("year")
    c.activate(key)
    guard.invalidate()
    st = guard.require_license()
    assert st.valid and guard.is_licensed() and guard.feature_enabled("scheduler")
    assert not guard.feature_enabled("nonexistent")
    assert guard.checkpoint("somewhere")

    @guard.licensed
    def action():
        return 7

    assert action() == 7
    env.svc.revoke(lid)
    c.refresh_safe()
    guard.invalidate()
    assert not guard.is_licensed()
    with pytest.raises(LicenseError):
        action()


def test_guard_integrity_failure_blocks_even_when_licensed(guarded, monkeypatch):
    env, c, root = guarded
    _, key = env.key()
    c.activate(key)
    guard.invalidate()
    assert guard.require_license().valid
    (root / "pkg/a.py").write_text("patched")
    with pytest.raises(LicenseError) as e:
        guard.require_license()
    assert e.value.code == "integrity"
    assert not guard.is_licensed()                                 # sticky for the process


def test_guard_random_checkpoint_runs_integrity(guarded, monkeypatch):
    env, c, root = guarded
    _, key = env.key()
    c.activate(key)
    guard.invalidate()
    assert guard.require_license().valid
    (root / "pkg/a.py").write_text("patched")
    monkeypatch.setattr(guard.random, "random", lambda: 0.0)
    monkeypatch.setattr(guard, "_last_integrity", -1e9)
    assert guard.checkpoint("x") is False


# ---------- background refresher ----------
def test_background_refresher_heartbeats_and_stops():
    class FakeClient:
        n = 0

        def refresh_safe(self):
            FakeClient.n += 1
            return object(), ("network" if FakeClient.n == 1 else None)

    got = []
    r = BackgroundRefresher(FakeClient(), on_status=lambda s, e: got.append(e), interval=0.05, retry=0.05)
    r.start()
    deadline = time.time() + 3
    while len(got) < 3 and time.time() < deadline:
        time.sleep(0.02)
    r.stop()
    assert got[:2] == ["network", None] and len(got) >= 3
    n = FakeClient.n
    time.sleep(0.15)
    assert FakeClient.n == n


# ---------- sign_out / deregister ----------
def _leads_file(c):
    p = c.store.dir / "leads.db"
    p.write_text("user data")
    return p


def test_sign_out_is_local_only_and_idempotent(env):
    lid, key = env.key("year")
    c = env.client(fake_fp(1))
    assert c.activate(key).valid
    c.store.dismiss_announcement("x")
    leads = _leads_file(c)
    c.sign_out()
    assert c.status().reason == "not_activated"
    assert "dismissed" not in c.store.meta() and "announcements" not in c.store.meta()
    assert leads.read_text() == "user data"
    row = env.svc.db.one("select * from licenses where id=?", (lid,))
    assert row["status"] == "active" and row["transfers_remaining"] == 1      # server untouched: still bound here
    with pytest.raises(LicenseError) as e:
        env.client(fake_fp(2), name="other").activate(key)
    assert e.value.code == "key_already_used"
    c.sign_out()                                                                # already signed out: no error
    assert c.activate(key).valid                                               # same PC can re-enter the key


def test_deregister_releases_then_new_machine_activates(env):
    lid, key = env.key("year")
    a = env.client(fake_fp(1), name="a")
    st = a.activate(key)
    leads = _leads_file(a)
    env.clock.advance(3 * DAY)
    assert a.deregister() == 0
    assert a.status().reason == "not_activated" and leads.read_text() == "user data"
    b = env.client(fake_fp(2), name="b")
    stb = b.activate(key)
    assert stb.valid and stb.expires_at == st.expires_at                       # term not restarted
    assert a.deregister() is None                                              # already signed out: safe no-op
    with pytest.raises(LicenseError) as e:
        env.client(fake_fp(1), name="a2").activate(key)
    assert e.value.code == "key_already_used"
    with pytest.raises(LicenseError) as e:
        b.deregister()
    assert e.value.code == "no_transfers_left" and b.status().valid            # local license kept on error
    assert "transfers left" in e.value.message


def test_deregister_errors_are_plain_and_keep_local_license(env):
    lid, key = env.key("year")
    c = env.client(fake_fp(1))
    c.activate(key)
    real = c.http
    c.http = lambda url, body, timeout: (_ for _ in ()).throw(OSError("offline"))
    with pytest.raises(LicenseError) as e:
        c.deregister()
    assert e.value.code == "network" and c.status().valid
    c.http = real
    env.svc.revoke(lid)
    with pytest.raises(LicenseError) as e:
        c.deregister()
    assert e.value.code == "revoked" and "can't be moved" in e.value.message
    lid2, key2 = env.key("year")
    c2 = env.client(fake_fp(1), name="c2")
    c2.activate(key2)
    env.clock.advance(400 * DAY)
    with pytest.raises(LicenseError) as e:
        c2.deregister()
    assert e.value.code == "expired"


def test_deregister_when_server_already_released_signs_out(env):
    lid, key = env.key("year")
    c = env.client(fake_fp(1))
    c.activate(key)
    env.svc.reset_device(lid, "admin")
    assert c.deregister() is None and c.status().reason == "not_activated"
    assert env.svc.db.one("select * from licenses where id=?", (lid,))["transfers_remaining"] == 1


# ----------------------------------------------------------------- custom-term keys
HOUR = 3600


def test_custom_activation_reports_plan_and_summary(env):
    _, key = env.key("custom", term_seconds=DAY)
    c = env.client()
    st = c.activate(key)
    assert st.valid and st.plan == "custom" and st.expires_at == int(env.clock()) + DAY
    assert st.summary() == "Custom license, 1 day left"
    assert env.client(fake_fp(1), name="b").status().reason == "not_activated"
    _, k3 = env.key("custom", term_seconds=3 * DAY)
    assert env.client(fake_fp(2), name="d").activate(k3).summary() == "Custom license, 3 days left"


def test_custom_summary_uses_hours_under_24h(env):
    _, key = env.key("custom", term_seconds=5 * HOUR)
    c = env.client()
    assert c.activate(key).summary() == "Custom license, 5 hours left"
    env.clock.advance(4 * HOUR + 30 * 60)
    assert c.status().summary() == "Custom license, 1 hour left"
    _, k2 = env.key("custom", term_seconds=HOUR)
    assert env.client(fake_fp(2), name="b").activate(k2).summary() == "Custom license, 1 hour left"
    _, k3 = env.key("custom", term_seconds=36 * HOUR)
    assert env.client(fake_fp(3), name="c").activate(k3).summary() == "Custom license, 1 day left"


def test_custom_expiry_boundaries_one_hour_and_one_day(env):
    for n, secs in enumerate((HOUR, DAY), start=1):
        _, key = env.key("custom", term_seconds=secs)
        c = env.client(fake_fp(n), name=f"x{n}")
        c.activate(key)
        t0 = env.clock()
        env.clock.t = t0 + secs - 1
        assert c.status().valid
        env.clock.t = t0 + secs
        st = c.status()
        assert not st.valid and st.reason == "expired"
        with pytest.raises(LicenseError) as e:
            c.refresh()
        assert e.value.code == "expired"


def test_custom_offline_grace_never_extends_past_expiry(env):
    _, key = env.key("custom", term_seconds=HOUR)
    c = env.client()
    c.activate(key)
    t0 = env.clock()
    tok = c.store.load().token
    from leadgen.licensing.token import parse_token
    p = parse_token(tok, PUB)
    assert p.token_expires_at == p.license_expires_at == int(t0) + HOUR    # grace capped, not t0 + 7 days
    env.clock.t = t0 + HOUR + 5                                            # inside the 7 day "grace", past the term
    assert c.status().reason == "expired"
    _, k2 = env.key("custom", term_seconds=30 * DAY)
    c2 = env.client(fake_fp(2), name="b")
    c2.activate(k2)
    assert parse_token(c2.store.load().token, PUB).token_expires_at == int(env.clock()) + 7 * DAY


def test_custom_term_starts_at_first_activation_and_revoke(env):
    lid, key = env.key("custom", term_seconds=DAY)
    env.clock.advance(10 * DAY)                                            # key sat unused
    c = env.client()
    assert c.activate(key).valid
    env.svc.revoke(lid)
    with pytest.raises(LicenseError) as e:
        c.refresh()
    assert e.value.code == "revoked" and not c.status().valid


def test_custom_transfers_default_and_term_clock_kept(env):
    lid, key = env.key("custom", term_seconds=DAY)
    assert env.svc.db.one("select * from licenses where id=?", (lid,))["transfers_remaining"] == 0
    lid2, _ = env.key("custom", term_seconds=60 * DAY)
    assert env.svc.db.one("select * from licenses where id=?", (lid2,))["transfers_remaining"] == 1
    lid3, key3 = env.key("custom", term_seconds=DAY, transfers=1)
    c = env.client(fake_fp(1))
    c.activate(key3)
    exp = c.status().expires_at
    assert c.deregister() == 0
    assert env.client(fake_fp(2), name="b").activate(key3).expires_at == exp   # transfer keeps the clock
    c0 = env.client(fake_fp(3), name="z")
    c0.activate(key)
    with pytest.raises(LicenseError) as e:
        c0.deregister()
    assert e.value.code == "no_transfers_left"


def test_custom_term_validation_in_reference_server(env):
    for bad in (None, 0, HOUR - 1, 3650 * DAY + 1, 1.5 * HOUR, True):
        with pytest.raises(ValueError):
            env.svc.generate(1, "custom", "", None, None, bad)
    env.svc.generate(1, "custom", "", None, None, HOUR)
    env.svc.generate(1, "custom", "", None, None, 3650 * DAY)
