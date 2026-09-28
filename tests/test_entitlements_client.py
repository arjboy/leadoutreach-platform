"""Client side of docs/ENTITLEMENTS.md: parsing, signature requirement, legacy default, expiry grace, 426, update floor."""
import base64
import json

import pytest

from leadgen import entitlements as E
from leadgen.licensing import updates
from leadgen.licensing.errors import LicenseError
from licensing_reference import tokens

from .licensing_support import PUB, SEED, Env, fake_fp


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(E.ENV_VAR, raising=False)
    E.set_provider(None)
    yield
    E.set_provider(None)


def _payload(token):
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def test_object_basics():
    e = E.Entitlements.from_dict({"limits": {"leads_per_day": 5, "projects": 0, "bogus": 1},
                                  "features": {"export": False, "nope": False}})
    assert e.limit("leads_per_day") == 5 and e.limit("projects") == 0 and e.limit("messages_per_day") is None
    assert e.remaining("leads_per_day", 3) == 2 and e.remaining("leads_per_day", 9) == 0
    assert e.remaining("messages_per_day", 99) is None
    assert e.allows("export") is False and e.allows("schedules") is True and e.allows("unknown_feature") is True
    assert e.blocked("projects") and not e.blocked("leads_per_day")
    assert E.Entitlements.from_dict(None).is_unlimited and E.Entitlements.from_dict("garbage").is_unlimited
    assert E.Entitlements.locked().limit("projects") == 0 and not E.Entitlements.locked().allows("export")


def test_ai_byok_entitlement_keys():
    e = E.Entitlements.from_dict({"features": {"ai_byok": False}, "limits": {"ai_generations_per_day": 5}})
    assert e.allows("ai_byok") is False
    assert e.limit("ai_generations_per_day") == 5


def test_legacy_token_without_ent_is_unlimited(tmp_path):
    env = Env(tmp_path)
    _, key = env.key("year")
    c = env.client()
    c.activate(key)
    ent = c.entitlements()
    assert ent.is_unlimited and ent.plan_name is None


def _limited_env(tmp_path):
    env = Env(tmp_path)
    _, key = env.svc.generate(1, "year", entitlements={
        "limits": {"leads_per_day": 10, "messages_per_day": 0, "projects": 2},
        "features": {"export": False, "campaigns": False},
        "policy": {"min_app_version": "1.0.0", "expiry_grace_days": 3}}, plan_name="Pro")[0]
    return env, key


def test_entitlements_come_from_the_signed_token(tmp_path):
    env, key = _limited_env(tmp_path)
    c = env.client()
    st = c.activate(key)
    ent = c.entitlements()
    assert ent.limit("leads_per_day") == 10 and ent.limit("messages_per_day") == 0 and ent.limit("projects") == 2
    assert ent.limit("searches_per_day") is None
    assert not ent.allows("export") and not ent.allows("campaigns") and ent.allows("schedules")
    assert ent.plan_name == "Pro" and st.plan_name == "Pro"
    assert ent.min_app_version == "1.0.0" and ent.expiry_grace_days == 3


def test_unsigned_response_copy_is_ignored(tmp_path):
    """A man in the middle who rewrites license.entitlements in the response cannot loosen the limits."""
    env, key = _limited_env(tmp_path)
    c = env.client()
    real_http = c.http

    def lying(url, body, timeout):
        code, data = real_http(url, body, timeout)
        if isinstance(data.get("license"), dict):
            data["license"]["entitlements"] = E.Entitlements.unlimited().to_dict()
        return code, data

    c.http = lying
    c.activate(key)
    assert c.entitlements().limit("leads_per_day") == 10


def test_tampered_or_stripped_token_is_not_trusted(tmp_path):
    env, key = _limited_env(tmp_path)
    c = env.client()
    c.activate(key)
    stored = c.store.load()
    body = _payload(stored.token)
    body["ent"] = E.Entitlements.unlimited().to_dict()             # edit the payload, keep the old signature
    new_body = base64.urlsafe_b64encode(json.dumps(body).encode()).rstrip(b"=").decode()
    prefix, _, sig = stored.token.split(".")
    c.store.save_token(f"{prefix}.{new_body}.{sig}", c.clock())
    c.invalidate_entitlements()
    st = c.status()
    assert not st.valid and st.reason == "tampered"
    ent = c.entitlements()
    assert ent.limit("projects") == 0 and not ent.allows("schedules")     # fail closed


def test_resigned_legacy_token_is_unlimited(tmp_path):
    env, key = _limited_env(tmp_path)
    c = env.client()
    c.activate(key)
    body = _payload(c.store.load().token)
    body.pop("ent")
    body.pop("plan_name", None)
    c.store.save_token(tokens.sign_token(SEED, body), c.clock())
    c.invalidate_entitlements()
    assert c.entitlements().is_unlimited


def test_not_activated_means_locked(tmp_path):
    env = Env(tmp_path)
    assert env.client().entitlements() == E.Entitlements.locked() or env.client().entitlements().limit("projects") == 0


def test_expiry_grace_keeps_working_then_locks(tmp_path):
    env, key = _limited_env(tmp_path)
    env.svc.set_release({"latest_version": "1.0.0", "min_supported": "0"})
    c = env.client(version="1.0.0")
    c.activate(key)
    exp = c.status().expires_at
    env.clock.t = exp + 86400                                     # one day past the end, grace is 3 days
    st, err = c.refresh_safe()                                    # server says expired: the plan's grace applies
    assert st.valid and st.in_expiry_grace and err is None        # nothing is locked, no error surfaced
    assert "grace" in st.summary()
    assert c.entitlements().limit("leads_per_day") == 10          # entitlements unchanged in grace
    env.clock.t = exp + 4 * 86400
    st = c.status()
    assert not st.valid and st.reason == "expired"


def test_no_grace_means_locked_at_expiry(tmp_path):
    env = Env(tmp_path)
    _, key = env.key("week")
    c = env.client()
    c.activate(key)
    env.clock.t = c.status().expires_at + 5
    assert c.status().reason == "expired"


def test_426_update_required_on_activation(tmp_path):
    env = Env(tmp_path)
    env.svc.set_release({"latest_version": "2.0.0", "min_supported": "1.5.0", "mandatory": True})
    _, key = env.key("year")
    c = env.client(version="1.4.0")
    with pytest.raises(LicenseError) as ei:
        c.activate(key)
    assert ei.value.code == "update_required"
    assert "update" in str(ei.value).lower() and "LeadOutreach" in str(ei.value)


def test_426_without_error_body_is_still_update_required(tmp_path):
    env = Env(tmp_path)
    c = env.client()
    c.http = lambda url, body, timeout: (426, {})
    with pytest.raises(LicenseError) as ei:
        c.activate("LOUT-AAAA-AAAA-AAAA-AAAA-AAAA") if False else c._post("/v1/activate", {})
    assert ei.value.code == "update_required"


def test_release_enforce_after_is_persisted_and_evaluated_with_server_clock(tmp_path):
    env = Env(tmp_path)
    t0 = env.clock.t
    env.svc.set_release({"latest_version": "2.0.0", "min_supported": "1.0.0", "mandatory": True,
                         "enforce_after": int(t0 + 3 * 86400 + 4 * 3600)})
    _, key = env.key("year")
    c = env.client(version="1.2.0")
    c.activate(key)
    info = c.update_info()
    assert info.state == "countdown" and info.enforce_after == int(t0 + 3 * 86400 + 4 * 3600)
    assert abs(info.seconds_left - (3 * 86400 + 4 * 3600)) < 5
    env.clock.advance(3 * 86400 + 4 * 3600 + 1)
    assert c.update_info().state == "blocked" and c.update_info().is_mandatory
    # turning the PC clock back after that does not undo the block (last-seen high-water mark)
    c.status()                                                     # records the time
    env.clock.t = t0
    assert c.update_info().state == "blocked"


def test_policy_min_app_version_blocks_without_release_info(tmp_path):
    env = Env(tmp_path)
    _, key = env.svc.generate(1, "year", entitlements={"policy": {"min_app_version": "1.5.0"}})[0]
    c = env.client(version="1.5.0")
    c.activate(key)
    assert c.update_info().state == "ok"
    c.app_version = "1.4.9"
    info = c.update_info()
    assert info.state == "blocked" and info.below_floor


def _info(**kw):
    base = dict(latest_version="2.0.0", min_supported="0", download_url="", notes="", mandatory=False,
                app_version="1.0.0", clock=lambda: 1000.0)
    base.update(kw)
    return updates.UpdateInfo(**base)


def test_update_states():
    assert _info(latest_version="1.0.0").state == "ok"
    assert _info().state == "available"
    assert _info(mandatory=True).state == "blocked"                       # legacy: no enforce_after
    assert _info(mandatory=True, enforce_after=5000.0).state == "countdown"
    assert _info(mandatory=True, enforce_after=900.0).state == "blocked"
    assert _info(min_supported="1.1.0", mandatory=True, enforce_after=5000.0).state == "blocked"   # never softened
    assert _info(policy_min="1.0.1", enforce_after=5000.0).state == "blocked"
    assert _info(min_supported="1.0.0").state == "available"


def test_version_comparison_is_numeric_not_lexical():
    v = updates.ver_tuple
    assert v("1.10.0") > v("1.9.0") and v("1.2") == v("1.2.0") and v("v1.2.3") == v("1.2.3")
    assert v("1.2.3-beta") == v("1.2.3") and v("junk") == (0,) and v(None) == (0,)
    assert _info(app_version="1.9.0", min_supported="1.10.0").below_floor
    assert not _info(app_version="1.10.0", min_supported="1.9.0").below_floor


def test_enforce_after_iso_string_is_accepted():
    assert updates.parse_epoch("2026-10-01T00:00:00Z") == 1790812800.0
    assert updates.parse_epoch(1790000000) == 1790000000.0
    assert updates.parse_epoch("nonsense") is None and updates.parse_epoch(None) is None


def test_dev_channel_is_unlimited_and_env_override(monkeypatch):
    assert E.current().is_unlimited                                     # no provider: dev / tests
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"limits": {"leads_per_day": 3}, "features": {"export": False}}))
    cur = E.current()
    assert cur.limit("leads_per_day") == 3 and not cur.allows("export") and cur.source == "env"
    monkeypatch.setenv(E.ENV_VAR, "not json")
    assert E.current().is_unlimited


def test_frozen_release_build_ignores_the_env(monkeypatch):
    import sys
    monkeypatch.setenv(E.ENV_VAR, json.dumps({"limits": {"leads_per_day": 3}}))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\LeadOutreach.exe")
    assert E.current().is_unlimited
    monkeypatch.setattr(sys, "executable", r"C:\Apps\LeadGen-DEV.exe")
    assert E.current().limit("leads_per_day") == 3


def test_provider_and_listener(monkeypatch):
    E.set_provider(lambda: E.Entitlements({"projects": 1}))
    assert E.current().limit("projects") == 1
    E.set_provider(lambda: 1 / 0)
    assert E.current().limit("projects") == 0                            # a broken provider fails closed
    seen = []
    E.add_listener(lambda: seen.append(1))
    E.notify_changed()
    assert seen == [1]
