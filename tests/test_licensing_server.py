"""Reference license server tests (docs/LICENSE_API.md). Offline: FastAPI TestClient + temp SQLite."""
import base64
import json
import logging
import sqlite3

import pytest

from leadgen.licensing import keyformat
from licensing_reference import keys, tokens
from licensing_reference.matching import machines_match

from .licensing_support import ENGINE, HMAC, PUB, SEED, Env, fake_fp, h


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def activate(env, key, fp=None, **extra):
    fp = fp or fake_fp(1)
    body = {"key": key, "machine": fp.as_machine(), "app_version": "1.0.0", "stats_opt_in": False, **extra}
    return env.http.post("/v1/activate", json=body)


def validate(env, token, fp=None, **extra):
    fp = fp or fake_fp(1)
    return env.http.post("/v1/validate", json={"token": token, "machine": fp.as_machine(),
                                               "app_version": "1.0.0", **extra})


def code(r):
    return r.json()["error"]["code"]


# ---------- keys ----------
def test_key_format_and_checksum():
    k = keys.generate_key()
    assert k.startswith("LOUT-") and len(k) == len("LOUT-XXXX-XXXX-XXXX-XXXX-CCCC")
    assert keys.normalize_key(k) == k
    assert keys.normalize_key(k.lower().replace("-", " ")) == k
    body = k.replace("-", "")[4:]
    typo = "LGEN-" + ("1" if body[0] != "1" else "2") + k[6:]
    assert keys.normalize_key(typo) is None
    assert keys.normalize_key("nonsense") is None and keys.normalize_key("") is None


def test_key_vector_matches_contract():
    k = "LGEN-0123-4567-89AB-CDEF-SHS4"
    assert keys.normalize_key(k) == k
    assert keys.hash_key(k, bytes(range(32))) == "b437257b41c56dfc38e68a16a06c7b48d9b943468c1c4c499cab900004ac6b2b"


def test_client_and_server_key_logic_agree():
    for _ in range(50):
        k = keys.generate_key()
        assert keyformat.normalize_key(k) == keys.normalize_key(k) == k
        bad = k[:-1] + ("0" if k[-1] != "0" else "1")
        assert keyformat.normalize_key(bad) is None and keys.normalize_key(bad) is None


def test_keys_are_unique_80_bits():
    ks = {keys.generate_key() for _ in range(500)}
    assert len(ks) == 500


def test_raw_key_never_stored_or_logged(env, caplog):
    lid, key = env.key()
    caplog.set_level(logging.DEBUG)
    activate(env, key)
    activate(env, key, fp=fake_fp(2))       # refused: also logged
    raw_no_dash = key.replace("-", "")
    dump = open(env.settings.db_path, "rb").read()
    con = sqlite3.connect(env.settings.db_path)
    text = " ".join(str(v) for t in ("licenses", "activation_log", "failures")
                    for row in con.execute(f"select * from {t}") for v in row)
    con.close()
    for needle in (key, raw_no_dash, key[5:]):
        assert needle not in text
        assert needle.encode() not in dump
    assert key not in caplog.text and raw_no_dash not in caplog.text
    row = env.svc.db.one("select key_hash from licenses where id=?", (lid,))
    assert row["key_hash"] == keys.hash_key(key, HMAC) and len(row["key_hash"]) == 64


def test_log_filter_redacts_keys(caplog):
    caplog.set_level(logging.INFO)
    import licensing_reference.app  # noqa: F401  (installs filter)
    logging.getLogger("licensing").info("oops LGEN-ABCD-EFGH-JKMN-PQRS-TVWX leaked")
    assert "LGEN-ABCD" not in caplog.text and "LGEN-****" in caplog.text


# ---------- activation ----------
def test_activation_happy_path_and_response_shape(env):
    lid, key = env.key("year")
    r = activate(env, key, stats_opt_in=True)
    assert r.status_code == 200
    d = r.json()
    assert set(d) == {"token", "license", "announcements", "release", "server_time", "check_interval_seconds"}
    assert d["license"]["plan"] == "year" and d["license"]["status"] == "active"
    assert d["license"]["activated_at"] == int(env.clock())
    assert d["license"]["expires_at"] == int(env.clock()) + 365 * 86400
    p = json.loads(tokens.b64u_dec(d["token"].split(".")[1]))
    assert p["license_id"] == f"lic_{lid}" and p["plan"] == "year" and p["engine_key"] == base64.b64encode(ENGINE).decode()
    assert p["token_expires_at"] == p["issued_at"] + 7 * 86400 and p["offline_grace_days"] == 7
    row = env.svc.db.one("select * from licenses where id=?", (lid,))
    assert row["status"] == "active" and row["activation_count"] == 1 and row["stats_opt_in"] == 1


@pytest.mark.parametrize("plan,term", [("week", 7 * 86400), ("year", 365 * 86400), ("lifetime", None)])
def test_plan_terms_start_at_activation(env, plan, term):
    lid, key = env.key(plan)
    env.clock.advance(30 * 86400)           # key sat unused for 30 days: term starts NOW
    d = activate(env, key).json()
    exp = d["license"]["expires_at"]
    assert exp == (None if term is None else int(env.clock()) + term)


def test_second_machine_refused(env):
    _, key = env.key()
    assert activate(env, key, fake_fp(1)).status_code == 200
    r = activate(env, key, fake_fp(2))
    assert r.status_code == 403 and code(r) == "key_already_used"
    assert "token" not in r.text


def test_same_machine_reactivation_and_fuzzy_match(env):
    lid, key = env.key()
    assert activate(env, key, fake_fp(1)).status_code == 200
    assert activate(env, key, fake_fp(1)).status_code == 200            # identical
    changed = fake_fp(1, disk=99)                                        # one component changed
    r = activate(env, key, changed)
    assert r.status_code == 200
    # drift is tracked: the changed machine is now the reference, and the OLD disk still matches 3/4 parts
    assert activate(env, key, changed).status_code == 200
    two_changed = fake_fp(1, disk=98, board=98)                          # 2 of 4 still equal to stored? cpu+guid yes
    assert activate(env, key, two_changed).status_code == 200
    three_changed = fake_fp(1, cpu=55, disk=56, board=57)                # only guid equal -> refused
    r = activate(env, key, three_changed)
    assert r.status_code == 403 and code(r) == "key_already_used"
    assert env.svc.db.one("select activation_count n from licenses where id=?", (lid,))["n"] == 5


def test_missing_components_never_count_as_equal():
    a = {"guid": "x", "cpu": "y"}
    assert not machines_match("h1", a, "h2", {"guid": "x"})              # only one common part
    assert machines_match("h1", a, "h2", {"guid": "x", "cpu": "y"})
    assert machines_match("h1", {}, "h1", {})                            # exact combined id


def test_two_activations_race_only_one_wins(env):
    _, key = env.key()
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda n: activate(env, key, fake_fp(n)).status_code, range(1, 9)))
    assert res.count(200) == 1 and res.count(403) == 7


def test_revoked_and_expired(env):
    lid, key = env.key("week")
    d = activate(env, key).json()
    env.svc.revoke(lid, "chargeback")
    r = activate(env, key)
    assert r.status_code == 403 and code(r) == "revoked"
    r = validate(env, d["token"])
    assert r.status_code == 403 and code(r) == "revoked"

    lid2, key2 = env.key("week")
    d2 = activate(env, key2).json()
    env.clock.advance(7 * 86400 + 1)
    r = validate(env, d2["token"])
    assert r.status_code == 403 and code(r) == "expired"
    assert code(activate(env, key2)) == "expired"
    assert env.svc.db.one("select status from licenses where id=?", (lid2,))["status"] == "expired"


def test_term_expiry_counts_from_activation_not_creation(env):
    lid, key = env.key("week")
    env.clock.advance(20 * 86400)
    d = activate(env, key).json()
    env.clock.advance(6 * 86400)
    assert validate(env, d["token"]).status_code == 200
    env.clock.advance(2 * 86400)
    assert code(validate(env, d["token"])) == "expired"


def test_redeem_by(env):
    lid, key = env.svc.generate(1, "year", redeem_by=int(env.clock()) + 100)[0]
    env.clock.advance(101)
    r = activate(env, key)
    assert r.status_code == 403 and code(r) == "expired"


def test_validate_refreshes_token_and_checks_machine(env):
    _, key = env.key()
    d = activate(env, key).json()
    env.clock.advance(3 * 86400)
    r = validate(env, d["token"])
    assert r.status_code == 200
    p1 = json.loads(tokens.b64u_dec(d["token"].split(".")[1]))
    p2 = json.loads(tokens.b64u_dec(r.json()["token"].split(".")[1]))
    assert p2["issued_at"] == p1["issued_at"] + 3 * 86400
    r = validate(env, d["token"], fake_fp(2))
    assert r.status_code == 403 and code(r) == "machine_mismatch"
    # even an EXPIRED token is refreshable while the license is valid
    env.clock.advance(30 * 86400)
    assert validate(env, d["token"]).status_code == 200


def test_validate_rejects_forged_tokens(env):
    _, key = env.key()
    d = activate(env, key).json()
    pre, body, sig = d["token"].split(".")
    forged = json.loads(tokens.b64u_dec(body))
    forged["license_id"] = "lic_999"
    bad = ".".join([pre, tokens.b64u(json.dumps(forged).encode()), sig])
    assert code(validate(env, bad)) == "bad_token"
    other = tokens.sign_token(bytes([1]) * 32, forged)
    assert code(validate(env, other)) == "bad_token"
    assert code(validate(env, "garbage")) == "bad_token"


def test_admin_reset_flow_and_audit_log(env):
    lid, key = env.key("year")
    d = activate(env, key, fake_fp(1)).json()
    assert code(activate(env, key, fake_fp(2))) == "key_already_used"
    env.clock.advance(10 * 86400)
    env.svc.reset_device(lid, "customer replaced PC (ticket 42)")
    row = env.svc.db.one("select * from licenses where id=?", (lid,))
    assert row["status"] == "unused" and row["machine_hash"] is None
    # old machine's token can no longer validate
    assert code(validate(env, d["token"], fake_fp(1))) == "machine_mismatch"
    r = activate(env, key, fake_fp(2))
    assert r.status_code == 200
    # the term clock did NOT restart
    assert r.json()["license"]["expires_at"] == d["license"]["expires_at"]
    events = [(x["event"], x["result"]) for x in env.svc.db.q("select * from activation_log where license_id=?", (lid,))]
    assert ("admin_reset_device", "ok:customer replaced PC (ticket 42)") in events
    assert ("activate", "key_already_used") in events


def test_extend_revives_expired(env):
    lid, key = env.key("week")
    activate(env, key)
    env.clock.advance(8 * 86400)
    assert code(activate(env, key)) == "expired"
    env.svc.extend(lid, 30)
    assert activate(env, key).status_code == 200


# ---------- uniform errors / validation ----------
def test_unknown_and_bad_keys_uniform(env):
    r1 = activate(env, keys.generate_key())                 # well-formed, never issued
    r2 = activate(env, "LGEN-AAAA-AAAA-AAAA-AAAA-AAAA")     # bad checksum
    r3 = activate(env, "not a key")
    assert r1.status_code == 404 and code(r1) == "key_not_found"
    assert code(r2) == code(r3) == "bad_key_format" and r2.status_code == r3.status_code == 400
    r1b = activate(env, keys.generate_key())
    assert r1.json() == r1b.json()                          # identical body for any unknown key


def test_input_validation(env):
    _, key = env.key()
    good = fake_fp(1).as_machine()
    for body in ({}, {"key": key}, {"key": key, "machine": {"id_hash": "xyz", "parts": {}}},
                 {"key": key, "machine": {"id_hash": good["id_hash"], "parts": {"Bad Key": "a" * 64}}},
                 {"key": key, "machine": {"id_hash": good["id_hash"], "parts": {"guid": "nothex"}}},
                 {"key": 5, "machine": good}, [1, 2]):
        r = env.http.post("/v1/activate", json=body)
        assert r.status_code == 400 and code(r) in ("bad_request", "bad_key_format")
    assert env.http.post("/v1/activate", content=b"{not json").status_code == 400
    assert env.http.post("/v1/activate", content=b"x" * 20000).status_code == 400
    assert env.svc.db.one("select status from licenses")["status"] == "unused"


def test_rate_limiting(tmp_path):
    e = Env(tmp_path, rate_ip_per_min=5, fail_lock_per_hour=10_000)
    codes = [activate(e, keys.generate_key()).status_code for _ in range(7)]
    assert codes[:5] == [404] * 5 and codes[5:] == [429, 429]
    r = activate(e, keys.generate_key())
    assert code(r) == "rate_limited" and int(r.headers["Retry-After"]) >= 1
    e.clock.advance(61)
    assert activate(e, keys.generate_key()).status_code == 404


def test_per_key_rate_limit(tmp_path):
    e = Env(tmp_path, rate_key_per_min=3)
    _, key = e.key()
    res = [activate(e, key).status_code for _ in range(5)]
    assert res == [200, 200, 200, 429, 429]


def test_failure_counter_lockout_persists(tmp_path):
    e = Env(tmp_path, fail_lock_per_hour=4)
    for _ in range(4):
        assert code(activate(e, keys.generate_key())) == "key_not_found"
    assert code(activate(e, keys.generate_key())) == "rate_limited"
    _, key = e.key()
    assert code(activate(e, key)) == "rate_limited"          # even a valid key: this IP is locked
    e.clock.advance(3601)
    assert activate(e, key).status_code == 200


# ---------- tokens ----------
def test_token_signature_tamper_and_expiry():
    from leadgen.licensing.errors import LicenseError
    from leadgen.licensing.token import parse_token, verify_token
    payload = {"v": 1, "license_id": "lic_1", "plan": "week", "machine_hash": "a" * 64, "parts": {"guid": "b" * 64},
               "issued_at": 1700000000, "token_expires_at": 1700604800, "license_expires_at": None,
               "features": ["core"], "engine_key": base64.b64encode(bytes([9]) * 32).decode(), "offline_grace_days": 7}
    tok = tokens.sign_token(bytes([7]) * 32, payload)
    # contract test vector (docs/LICENSE_API.md section 5)
    assert tok.startswith("LGT1.eyJlbmdpbmVfa2V5IjoiQ1FrSkNRa0pDUWtK") and tok.endswith("K5h8--OBw")
    pub = tokens.public_b64(bytes([7]) * 32)
    assert pub == "6kpsY+KcUgq+9VB7Ey7F+ZVHdq6+vnuSQh7qaRRG0iw="
    t = parse_token(tok, pub)
    assert t.plan == "week" and t.engine_key == bytes([9]) * 32 and t.license_expires_at is None
    pre, body, sig = tok.split(".")
    tampered = json.loads(tokens.b64u_dec(body))
    tampered["plan"] = "lifetime"
    with pytest.raises(LicenseError) as e:
        parse_token(".".join([pre, tokens.b64u(json.dumps(tampered).encode()), sig]), pub)
    assert e.value.code == "tampered"
    with pytest.raises(LicenseError):
        parse_token(tok, PUB)                                # wrong public key
    fp = fake_fp(1)
    with pytest.raises(LicenseError) as e:
        verify_token(tok, fp, 1700000100, pub)               # different machine
    assert e.value.code == "machine_mismatch"
    ok = dict(payload, machine_hash=fp.id_hash, parts=fp.parts)
    tok2 = tokens.sign_token(bytes([7]) * 32, ok)
    assert verify_token(tok2, fp, 1700000100, pub)
    with pytest.raises(LicenseError) as e:
        verify_token(tok2, fp, 1700604801, pub)
    assert e.value.code == "offline_expired"


def test_engine_key_roundtrip_through_token(env, tmp_path):
    from leadgen.licensing import payload
    src = tmp_path / "eng"
    (src / "sub").mkdir(parents=True)
    (src / "bridge.js").write_text("console.log('hi')")
    (src / "sub" / "x.txt").write_text("data")
    arc = tmp_path / "wa_engine.lgp"
    payload.encrypt_folder(payload.ENGINE_NAME, src, arc, ENGINE)   # build time, uses server's ENGINE_KEY
    _, key = env.key()
    c = env.client()
    c.activate(key)
    ek = c.engine_key()
    assert ek == ENGINE
    out = payload.decrypt_to_dir(payload.ENGINE_NAME, arc, ek, tmp_path / "out")
    assert (out / "bridge.js").read_text() == "console.log('hi')" and (out / "sub" / "x.txt").exists()


# ---------- announcements / release / usage ----------
def test_announcements_and_release_filtering(env):
    _, key = env.key("year")
    now = int(env.clock())
    for a in ({"id": "a-all", "title": "Hello", "level": "info", "starts_at": now - 5},
              {"id": "a-future", "title": "Later", "level": "info", "starts_at": now + 1000},
              {"id": "a-expired", "title": "Old", "level": "info", "starts_at": now - 100, "expires_at": now - 1},
              {"id": "a-new-only", "title": "2.0 only", "level": "warning", "starts_at": now - 5, "min_version": "2.0.0"},
              {"id": "a-week", "title": "week only", "level": "info", "starts_at": now - 5, "plan": "week"},
              {"id": "a-crit", "title": "Critical", "level": "critical", "starts_at": now - 5, "max_version": "1.5.0",
               "url": "https://example.com"}):
        env.svc.set_announcement(a)
    d = activate(env, key).json()
    assert sorted(a["id"] for a in d["announcements"]) == ["a-all", "a-crit"]
    env.svc.set_release({"latest_version": "1.3.0", "min_supported": "1.1.0", "download_url": "https://x/dl",
                         "notes": "n", "mandatory": False})
    # app 1.0.0 < min_supported 1.1.0 -> the server marks the update mandatory (validate is never refused)
    d = validate(env, d["token"]).json()
    assert d["release"] == {"latest_version": "1.3.0", "min_supported": "1.1.0", "download_url": "https://x/dl",
                            "notes": "n", "mandatory": True, "enforce_after": None}
    ok = env.http.post("/v1/validate", json={"token": d["token"], "machine": fake_fp(1).as_machine(),
                                             "app_version": "1.2.0"}).json()
    assert ok["release"]["mandatory"] is False and ok["server_time"] == int(env.clock())


def test_usage_stored_only_from_whitelisted_counts(env):
    lid, key = env.key()
    d = activate(env, key).json()
    usage = {"launches_since_last": 3, "leads_total": 1500, "os": "Windows 11", "app_version": "1.0.0",
             "lead_names": ["Joe's Pizza"], "phone": "+123", "leads_added_since_last": -5, "projects_count": "many"}
    assert validate(env, d["token"], usage=usage).status_code == 200
    stored = json.loads(env.svc.db.one("select usage_json from licenses where id=?", (lid,))["usage_json"])
    assert stored == {"launches_since_last": 3, "leads_total": 1500, "os": "Windows 11", "app_version": "1.0.0"}


# ---------- customer-initiated deregistration (transfers) ----------
def deactivate(env, token, fp=None, **extra):
    fp = fp or fake_fp(1)
    return env.http.post("/v1/deactivate", json={"token": token, "machine": fp.as_machine(),
                                                 "app_version": "1.0.0", **extra})


def test_transfer_defaults_and_override(env):
    rows = {p: env.svc.db.one("select * from licenses where id=?", (env.key(p)[0],)) for p in ("week", "year", "lifetime")}
    assert [rows[p]["transfers_remaining"] for p in ("week", "year", "lifetime")] == [0, 1, 1]
    lid = env.svc.generate(1, "week", transfers=3)[0][0]
    assert env.svc.db.one("select * from licenses where id=?", (lid,))["transfers_remaining"] == 3
    with pytest.raises(ValueError):
        env.svc.generate(1, "year", transfers=-1)


def test_deactivate_transfer_flow_keeps_term(env):
    lid, key = env.key("year")
    d = activate(env, key, fake_fp(1)).json()
    env.clock.advance(20 * 86400)
    r = deactivate(env, d["token"], fake_fp(1))
    assert r.status_code == 200 and r.json() == {"ok": True, "transfers_remaining": 0}
    row = env.svc.db.one("select * from licenses where id=?", (lid,))
    assert row["status"] == "unused" and row["machine_hash"] is None and row["transfers_used"] == 1
    assert code(validate(env, d["token"], fake_fp(1))) == "machine_mismatch"
    env.clock.advance(86400)
    b = activate(env, key, fake_fp(2))
    assert b.status_code == 200 and b.json()["license"]["expires_at"] == d["license"]["expires_at"]
    assert code(activate(env, key, fake_fp(1))) == "key_already_used"     # old machine locked out after re-bind
    assert code(deactivate(env, b.json()["token"], fake_fp(2))) == "no_transfers_left"
    events = [(x["event"], x["result"]) for x in env.svc.db.q("select * from activation_log where license_id=?", (lid,))]
    assert ("deactivate", "ok") in events and ("deactivate", "no_transfers_left") in events


def test_deactivate_refusals(env):
    _, wk = env.key("week")
    d = activate(env, wk, fake_fp(1)).json()
    r = deactivate(env, d["token"], fake_fp(1))
    assert r.status_code == 403 and code(r) == "no_transfers_left"
    assert code(deactivate(env, d["token"], fake_fp(2))) == "machine_mismatch"
    assert code(deactivate(env, "garbage", fake_fp(1))) == "bad_token"
    assert code(deactivate(env, d["token"], fake_fp(1), machine="x")) == "bad_request"
    lid, key = env.key("year")
    y = activate(env, key, fake_fp(1)).json()
    env.svc.revoke(lid)
    assert code(deactivate(env, y["token"], fake_fp(1))) == "revoked"
    lid2, key2 = env.key("year")
    y2 = activate(env, key2, fake_fp(1)).json()
    env.clock.advance(400 * 86400)
    assert code(deactivate(env, y2["token"], fake_fp(1))) == "expired"
    assert env.svc.db.one("select * from licenses where id=?", (lid2,))["transfers_remaining"] == 1


def test_admin_set_transfers_is_logged(env):
    lid, key = env.key("week")
    env.svc.set_transfers(lid, 2)
    assert env.svc.db.one("select * from licenses where id=?", (lid,))["transfers_remaining"] == 2
    assert any(x["event"] == "admin_set_transfers" for x in env.svc.db.q("select * from activation_log"))
    with pytest.raises(ValueError):
        env.svc.set_transfers(lid, 101)
