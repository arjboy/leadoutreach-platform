"""Entitlements contract (docs/ENTITLEMENTS.md) on the reference server: the Worker must behave the same."""
import base64
import json

from licensing_reference import tokens

from .licensing_support import Env, fake_fp


def _activate(env, key, version="1.2.3", fp=None):
    fp = fp or fake_fp(1)
    return env.http.post("/v1/activate", json={"key": key, "machine": fp.as_machine(), "app_version": version})


def _payload(token: str) -> dict:
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def test_legacy_key_is_unlimited_in_token_and_response(tmp_path):
    env = Env(tmp_path)
    _, key = env.key("lifetime")
    r = _activate(env, key)
    assert r.status_code == 200
    ent = r.json()["license"]["entitlements"]
    assert ent["v"] == 1
    assert all(v is None for v in ent["limits"].values())
    assert all(v is True for v in ent["features"].values())
    assert ent["policy"] == {"min_app_version": None, "offline_grace_days": None, "expiry_grace_days": 0}
    assert _payload(r.json()["token"])["ent"] == ent
    assert r.json()["license"]["plan_name"] is None


def test_plan_entitlements_are_signed_and_edits_apply_at_next_validate(tmp_path):
    env = Env(tmp_path)
    lid, key = env.svc.generate(1, "week", entitlements={"limits": {"leads_per_day": 10, "messages_per_day": 0},
                                                         "features": {"export": False},
                                                         "policy": {"offline_grace_days": 2}}, plan_name="Test")[0]
    r = _activate(env, key)
    ent = r.json()["license"]["entitlements"]
    assert ent["limits"]["leads_per_day"] == 10 and ent["limits"]["messages_per_day"] == 0
    assert ent["limits"]["projects"] is None and ent["features"]["export"] is False
    assert r.json()["license"]["plan_name"] == "Test"
    payload = _payload(r.json()["token"])
    assert payload["ent"] == ent
    assert payload["token_expires_at"] - payload["issued_at"] == 2 * 86400
    assert tokens.verify_token(env.settings.signing_key, r.json()["token"]) is not None
    env.svc.set_entitlements(lid, {"limits": {"leads_per_day": 99}})
    v = env.http.post("/v1/validate", json={"token": r.json()["token"], "machine": fake_fp(1).as_machine(),
                                            "app_version": "1.2.3"})
    assert v.json()["license"]["entitlements"]["limits"]["leads_per_day"] == 99
    assert v.json()["license"]["entitlements"]["limits"]["messages_per_day"] is None


def test_update_required_refuses_new_activations_only(tmp_path):
    env = Env(tmp_path)
    env.svc.set_release({"latest_version": "2.0.0", "min_supported": "1.5.0", "mandatory": True,
                         "enforce_after": 1_800_086_400})
    _, key = env.key("year")
    old = _activate(env, key, "1.4.0")
    assert old.status_code == 426 and old.json()["error"]["code"] == "update_required"
    ok = _activate(env, key, "1.6.0")
    assert ok.status_code == 200
    rel = ok.json()["release"]
    assert rel["enforce_after"] == 1_800_086_400 and rel["mandatory"] is True
    v = env.http.post("/v1/validate", json={"token": ok.json()["token"], "machine": fake_fp(1).as_machine(),
                                            "app_version": "1.4.0"})
    assert v.status_code == 200  # validate is never refused

    _, key2 = env.svc.generate(1, "year", entitlements={"policy": {"min_app_version": "3.0.0"}})[0]
    assert _activate(env, key2, "2.9.9", fake_fp(2)).json()["error"]["code"] == "update_required"
    assert _activate(env, key2, "3.0.0", fake_fp(2)).status_code == 200


def test_bad_stored_entitlements_fall_back_to_defaults(tmp_path):
    from licensing_reference.service import normalize_entitlements
    e = normalize_entitlements({"limits": {"projects": -4, "leads_per_day": "x"}, "features": {"export": "no"},
                                "policy": {"offline_grace_days": 99999, "min_app_version": "bad"}})
    assert e["limits"]["projects"] == 0 and e["limits"]["leads_per_day"] is None
    assert e["features"]["export"] is True
    assert e["policy"]["offline_grace_days"] == 365 and e["policy"]["min_app_version"] is None


def test_entitlements_token_vector_matches_the_worker_fixture():
    """Same bytes as the Worker: canonical JSON with nested `ent` signed with the shared test seed."""
    path = __import__("pathlib").Path(__file__).resolve().parents[1] / "license-worker" / "test" / "fixtures" / "contract_vectors.json"
    vec = json.loads(path.read_text(encoding="utf-8"))["entitlements_token_vector"]
    seed = base64.b64decode(vec["seed_b64"])
    assert tokens.sign_token(seed, vec["payload"]) == vec["token"]
    assert tokens.verify_token(seed, vec["token"])["ent"] == vec["payload"]["ent"]
