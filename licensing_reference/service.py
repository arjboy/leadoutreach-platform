"""Business logic implementing docs/LICENSE_API.md (reference/test double, NOT for production)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time

from . import keys, tokens
from .config import CUSTOM_MAX_SECONDS, CUSTOM_MIN_SECONDS, TERM_SECONDS, Settings
from .matching import machines_match
from .ratelimit import SlidingWindow
from .storage import Storage

log = logging.getLogger("licensing")

MESSAGES = {
    "bad_key_format": "That license key doesn't look right. Check for typos and try again.",
    "bad_request": "The request was not understood.",
    "bad_token": "The license token is not valid. Please activate again.",
    "key_not_found": "That license key was not recognised.",
    "key_already_used": "This license key has already been used on another computer.",
    "revoked": "This license has been revoked. Please contact support.",
    "expired": "This license has expired.",
    "machine_mismatch": "This license is not active on this computer. Please activate again.",
    "no_transfers_left": "This license has no transfers left. Contact support to move it to another computer.",
    "update_required": "Please update the app to activate a license.",
    "rate_limited": "Too many requests. Please wait a moment and try again.",
    "server_error": "Something went wrong on the license server. Please try again later.",
}
STATUS = {"bad_key_format": 400, "bad_request": 400, "bad_token": 400, "key_not_found": 404,
          "key_already_used": 403, "revoked": 403, "expired": 403, "machine_mismatch": 403,
          "no_transfers_left": 403, "update_required": 426, "rate_limited": 429, "server_error": 500}

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_PART = re.compile(r"^[a-z_]{1,16}$")
USAGE_INTS = ("launches_since_last active_days_30 leads_total leads_added_since_last "
              "messages_sent_since_last messages_failed_since_last projects_count "
              "whatsapp_accounts email_accounts").split()


LIMIT_KEYS = ("leads_per_day leads_per_month searches_per_day messages_per_day whatsapp_accounts "
              "email_accounts projects").split()
FEATURE_KEYS = "schedules rotation enrichment import export google_signin live_announcements campaigns".split()


def default_entitlements() -> dict:
    """docs/ENTITLEMENTS.md section 3: legacy keys are unlimited / everything on."""
    return {"v": 1, "limits": {k: None for k in LIMIT_KEYS}, "features": {k: True for k in FEATURE_KEYS},
            "policy": {"min_app_version": None, "offline_grace_days": None, "expiry_grace_days": 0}}


def normalize_entitlements(raw) -> dict:
    """Tolerant reader: bad or missing parts fall back to the defaults, numbers are clamped like the Worker does."""
    out = default_entitlements()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return out
    if not isinstance(raw, dict):
        return out
    lim, feat, pol = raw.get("limits") or {}, raw.get("features") or {}, raw.get("policy") or {}
    for k in LIMIT_KEYS:
        v = lim.get(k, "missing") if isinstance(lim, dict) else "missing"
        if v is None:
            out["limits"][k] = None
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out["limits"][k] = min(10**9, max(0, int(v)))
    for k in FEATURE_KEYS:
        if isinstance(feat, dict) and isinstance(feat.get(k), bool):
            out["features"][k] = feat[k]
    if isinstance(pol, dict):
        v = pol.get("min_app_version")
        if isinstance(v, str) and re.match(r"^\d{1,5}(\.\d{1,5}){0,3}$", v):
            out["policy"]["min_app_version"] = v
        v = pol.get("offline_grace_days")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out["policy"]["offline_grace_days"] = min(365, max(0, int(v)))
        v = pol.get("expiry_grace_days")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out["policy"]["expiry_grace_days"] = min(3650, max(0, int(v)))
    return out


class ApiError(Exception):
    def __init__(self, code: str, headers: dict | None = None):
        self.code = code
        self.status = STATUS[code]
        self.message = MESSAGES[code]
        self.headers = headers or {}


def ver_tuple(v) -> tuple:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except (ValueError, TypeError):
        return (0,)


def check_machine(m) -> tuple[str, dict]:
    if not isinstance(m, dict):
        raise ApiError("bad_request")
    idh, parts = m.get("id_hash"), m.get("parts")
    if not isinstance(idh, str) or not _HEX64.match(idh) or not isinstance(parts, dict) or not (1 <= len(parts) <= 8):
        raise ApiError("bad_request")
    for k, v in parts.items():
        if not isinstance(k, str) or not _PART.match(k) or not isinstance(v, str) or not _HEX64.match(v):
            raise ApiError("bad_request")
    return idh, dict(parts)


def clean_usage(u) -> dict | None:
    if not isinstance(u, dict):
        return None
    out = {}
    for k in USAGE_INTS:
        v = u.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10**9:
            out[k] = v
    for k in ("os", "app_version"):
        v = u.get(k)
        if isinstance(v, str):
            out[k] = v[:32]
    return out


class Service:
    def __init__(self, storage: Storage, settings: Settings, clock=time.time):
        self.db, self.s, self.clock = storage, settings, clock
        self.rl = SlidingWindow(clock=clock)

    def now(self) -> int:
        return int(self.clock())

    # ---------- helpers ----------
    def _rate(self, ip: str):
        wait = self.rl.check("ip:" + ip, self.s.rate_ip_per_min)
        if wait:
            raise ApiError("rate_limited", {"Retry-After": str(wait)})
        if self.db.count_failures("ip:" + ip, self.now() - 3600) >= self.s.fail_lock_per_hour:
            raise ApiError("rate_limited", {"Retry-After": "600"})

    def _key_rate(self, key_hash: str):
        wait = self.rl.check("key:" + key_hash, self.s.rate_key_per_min)
        if wait:
            raise ApiError("rate_limited", {"Retry-After": str(wait)})

    def _expire(self, lic: dict, now: int) -> dict:
        if lic["status"] == "active" and lic["expires_at"] is not None and lic["expires_at"] <= now:
            self.db.x("UPDATE licenses SET status='expired' WHERE id=? AND status='active'", (lic["id"],))
            lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lic["id"],))
        return lic

    def _ent(self, lic: dict) -> dict:
        return normalize_entitlements(lic.get("entitlements_json"))

    def _token_expiry(self, lic: dict, now: int) -> int:
        grace = self._ent(lic)["policy"]["offline_grace_days"]
        exp = now + int((self.s.grace_days if grace is None else grace) * 86400)
        if lic["plan"] == "custom" and lic["expires_at"] is not None:
            exp = min(exp, lic["expires_at"])  # offline grace never extends a custom license past its expiry
        return exp

    def _token(self, lic: dict, now: int) -> str:
        payload = {
            "v": 1, "license_id": f"lic_{lic['id']}", "plan": lic["plan"],
            "plan_name": lic.get("plan_name"), "ent": self._ent(lic),
            "machine_hash": lic["machine_hash"], "parts": json.loads(lic["machine_parts_json"] or "{}"),
            "issued_at": now, "token_expires_at": self._token_expiry(lic, now),
            "license_expires_at": lic["expires_at"], "features": list(self.s.features),
            "engine_key": __import__("base64").b64encode(self.s.engine_key).decode(),
            "offline_grace_days": self._ent(lic)["policy"]["offline_grace_days"] if self._ent(lic)["policy"]["offline_grace_days"] is not None else self.s.grace_days,
        }
        return tokens.sign_token(self.s.signing_key, payload)

    def _announcements(self, lic: dict, now: int, app_version: str) -> list:
        v = ver_tuple(app_version)
        out = []
        for a in self.db.q("SELECT * FROM announcements ORDER BY starts_at"):
            if a["starts_at"] is not None and a["starts_at"] > now:
                continue
            if a["expires_at"] is not None and a["expires_at"] <= now:
                continue
            if a["plan"] and a["plan"] != lic["plan"]:
                continue
            if a["min_version"] and v < ver_tuple(a["min_version"]):
                continue
            if a["max_version"] and v > ver_tuple(a["max_version"]):
                continue
            out.append({k: a[k] for k in ("id title body level url starts_at expires_at "
                                          "min_version max_version plan").split()})
        return out

    def _release(self, app_version: str):
        r = self.db.one("SELECT * FROM release WHERE id=1")
        if not r:
            return None
        return {"latest_version": r["latest_version"], "min_supported": r["min_supported"],
                "download_url": r["download_url"], "notes": r["notes"],
                "mandatory": bool(r["mandatory"]) or ver_tuple(app_version) < ver_tuple(r["min_supported"] or "0"),
                "enforce_after": r.get("enforce_after")}

    def _ok(self, lic: dict, now: int, app_version: str) -> dict:
        return {"token": self._token(lic, now),
                "license": {"plan": lic["plan"], "plan_name": lic.get("plan_name"), "entitlements": self._ent(lic),
                            "status": lic["status"],
                            "activated_at": lic["activated_at"], "expires_at": lic["expires_at"],
                            "transfers_remaining": lic["transfers_remaining"],
                            **({"term_seconds": lic["term_seconds"]} if lic["plan"] == "custom" else {})},
                "announcements": self._announcements(lic, now, app_version),
                "release": self._release(app_version),
                "check_interval_seconds": max(300, min(86400, int(getattr(self.s, "check_interval_seconds", 3600) or 3600))),
                "server_time": now}

    def _touch(self, lic, now, ip, machine_hash=None, parts=None, opt_in=None, usage=None, bump=False):
        sets, args = ["last_seen_at=?", "last_ip=?"], [now, ip]
        if machine_hash is not None:
            sets += ["machine_hash=?", "machine_parts_json=?"]
            args += [machine_hash, json.dumps(parts, sort_keys=True)]
        if opt_in is not None:
            sets.append("stats_opt_in=?")
            args.append(1 if opt_in else 0)
        if usage is not None:
            sets.append("usage_json=?")
            args.append(json.dumps(usage, sort_keys=True))
        if bump:
            sets.append("activation_count=activation_count+1")
        self.db.x(f"UPDATE licenses SET {', '.join(sets)} WHERE id=?", (*args, lic["id"]))

    def _fail(self, ip: str, event: str, lid, code: str, mh=None, ver=None):
        self.db.add_failure("ip:" + ip, self.now()) if code in ("bad_key_format", "key_not_found") else None
        self.db.log(lid, self.now(), event, mh, ip, ver, code)
        log.info("event=%s result=%s license_id=%s ip=%s", event, code, lid, ip)
        raise ApiError(code)

    def _judge(self, lic, now, ip, event, mh, parts, ver, opt_in, usage, mismatch_code, allow_bind):
        lic = self._expire(lic, now)
        if lic["status"] == "revoked":
            self._fail(ip, event, lic["id"], "revoked", mh, ver)
        if lic["status"] == "expired":
            self._fail(ip, event, lic["id"], "expired", mh, ver)
        if lic["status"] == "unused" and allow_bind:
            if lic["redeem_by"] is not None and lic["redeem_by"] < now:
                self._fail(ip, event, lic["id"], "expired", mh, ver)
            if ver:  # NEW activations from an app older than the minimum are refused (never validate)
                rel = self.db.one("SELECT min_supported FROM release WHERE id=1")
                floor = [m for m in ((rel or {}).get("min_supported"), self._ent(lic)["policy"]["min_app_version"]) if m]
                if any(ver_tuple(ver) < ver_tuple(m) for m in floor):
                    self._fail(ip, event, lic["id"], "update_required", mh, ver)
            activated = lic["activated_at"] if lic["activated_at"] is not None else now
            if lic["activated_at"] is not None and lic["expires_at"] is not None and lic["expires_at"] <= now:
                self.db.x("UPDATE licenses SET status='expired' WHERE id=?", (lic["id"],))
                self._fail(ip, event, lic["id"], "expired", mh, ver)
            if lic["activated_at"] is not None:
                expires = lic["expires_at"]  # admin-reset: keep the running term clock
            else:
                term = lic["term_seconds"] if lic["plan"] == "custom" else TERM_SECONDS[lic["plan"]]
                expires = now + term if term is not None else None
            n = self.db.x(
                "UPDATE licenses SET status='active', activated_at=?, expires_at=?, machine_hash=?, "
                "machine_parts_json=?, activation_count=activation_count+1 WHERE id=? AND status='unused'",
                (activated, expires, mh, json.dumps(parts, sort_keys=True), lic["id"]))
            lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lic["id"],))
            if n == 1:
                self._touch(lic, now, ip, opt_in=opt_in, usage=usage)
                self.db.log(lic["id"], now, event, mh, ip, ver, "ok:bound")
                lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lic["id"],))
                return self._ok(lic, now, ver)
            lic = self._expire(lic, now)  # lost a race; treat as active
        if lic["status"] != "active":
            self._fail(ip, event, lic["id"], mismatch_code, mh, ver)
        stored_parts = json.loads(lic["machine_parts_json"] or "{}")
        if not machines_match(lic["machine_hash"], stored_parts, mh, parts):
            self._fail(ip, event, lic["id"], mismatch_code, mh, ver)
        exact = lic["machine_hash"] == mh
        merged = {**stored_parts, **parts} if not exact else None
        self._touch(lic, now, ip, machine_hash=None if exact else mh, parts=merged, opt_in=opt_in,
                    usage=usage, bump=(event == "activate"))
        self.db.log(lic["id"], now, event, mh, ip, ver, "ok")
        lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lic["id"],))
        return self._ok(lic, now, ver)

    # ---------- public API ----------
    def activate(self, body: dict, ip: str) -> dict:
        self._rate(ip)
        if not isinstance(body, dict):
            raise ApiError("bad_request")
        ver = str(body.get("app_version", ""))[:32]
        mh, parts = check_machine(body.get("machine"))
        canon = keys.normalize_key(body.get("key")) if isinstance(body.get("key"), str) else None
        if canon is None:
            self._fail(ip, "activate", None, "bad_key_format", mh, ver)
        kh = keys.hash_key(canon, self.s.hmac_secret)
        self._key_rate(kh)
        lic = self.db.one("SELECT * FROM licenses WHERE key_hash=?", (kh,))
        if lic is None:
            self._fail(ip, "activate", None, "key_not_found", mh, ver)
        return self._judge(lic, self.now(), ip, "activate", mh, parts, ver,
                           bool(body.get("stats_opt_in")), None, "key_already_used", True)

    def validate(self, body: dict, ip: str) -> dict:
        self._rate(ip)
        if not isinstance(body, dict):
            raise ApiError("bad_request")
        ver = str(body.get("app_version", ""))[:32]
        mh, parts = check_machine(body.get("machine"))
        tok = body.get("token")
        payload = tokens.verify_token(self.s.signing_key, tok) if isinstance(tok, str) and len(tok) < 4096 else None
        if not payload or not str(payload.get("license_id", "")).startswith("lic_"):
            self._fail(ip, "validate", None, "bad_token", mh, ver)
        try:
            lid = int(payload["license_id"][4:])
        except ValueError:
            self._fail(ip, "validate", None, "bad_token", mh, ver)
        lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lid,))
        if lic is None:
            self._fail(ip, "validate", None, "bad_token", mh, ver)
        self._key_rate(hashlib.sha256(str(lid).encode()).hexdigest())
        usage = clean_usage(body.get("usage"))
        return self._judge(lic, self.now(), ip, "validate", mh, parts, ver, None, usage,
                           "machine_mismatch", False)

    def deactivate(self, body: dict, ip: str) -> dict:
        """Customer-initiated release of the machine binding; spends one transfer, keeps the term clock."""
        self._rate(ip)
        if not isinstance(body, dict):
            raise ApiError("bad_request")
        ver = str(body.get("app_version", ""))[:32]
        mh, parts = check_machine(body.get("machine"))
        tok = body.get("token")
        payload = tokens.verify_token(self.s.signing_key, tok) if isinstance(tok, str) and len(tok) < 4096 else None
        if not payload or not str(payload.get("license_id", "")).startswith("lic_"):
            self._fail(ip, "deactivate", None, "bad_token", mh, ver)
        try:
            lid = int(payload["license_id"][4:])
        except ValueError:
            self._fail(ip, "deactivate", None, "bad_token", mh, ver)
        lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lid,))
        if lic is None:
            self._fail(ip, "deactivate", None, "bad_token", mh, ver)
        self._key_rate(hashlib.sha256(str(lid).encode()).hexdigest())
        now = self.now()
        lic = self._expire(lic, now)
        if lic["status"] == "revoked":
            self._fail(ip, "deactivate", lid, "revoked", mh, ver)
        if lic["status"] == "expired":
            self._fail(ip, "deactivate", lid, "expired", mh, ver)
        if lic["status"] != "active" or not machines_match(
                lic["machine_hash"], json.loads(lic["machine_parts_json"] or "{}"), mh, parts):
            self._fail(ip, "deactivate", lid, "machine_mismatch", mh, ver)
        if lic["transfers_remaining"] <= 0:
            self._fail(ip, "deactivate", lid, "no_transfers_left", mh, ver)
        n = self.db.x(
            "UPDATE licenses SET status='unused', machine_hash=NULL, machine_parts_json=NULL, "
            "transfers_remaining=transfers_remaining-1, transfers_used=transfers_used+1 "
            "WHERE id=? AND status='active' AND machine_hash=? AND transfers_remaining>0", (lid, lic["machine_hash"]))
        if n != 1:
            self._fail(ip, "deactivate", lid, "machine_mismatch", mh, ver)
        self.db.log(lid, now, "deactivate", mh, ip, ver, "ok")
        return {"ok": True, "transfers_remaining": lic["transfers_remaining"] - 1}

    # ---------- admin (CLI only) ----------
    def set_transfers(self, lid: int, value: int):
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
            raise ValueError("value must be an integer 0-100")
        lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lid,))
        if not lic:
            raise ValueError("no such license")
        self.db.x("UPDATE licenses SET transfers_remaining=? WHERE id=?", (value, lid))
        self.db.log(lid, self.now(), "admin_set_transfers", None, "admin", None, f"ok:{lic['transfers_remaining']}->{value}")

    def generate(self, count: int, plan: str, notes: str = "", redeem_by: int | None = None,
                 transfers: int | None = None, term_seconds: int | None = None,
                 entitlements: dict | None = None, plan_name: str | None = None) -> list[tuple[int, str]]:
        if plan not in TERM_SECONDS:
            raise ValueError("plan must be week|year|lifetime|custom")
        if plan == "custom":
            if (not isinstance(term_seconds, int) or isinstance(term_seconds, bool)
                    or not CUSTOM_MIN_SECONDS <= term_seconds <= CUSTOM_MAX_SECONDS):
                raise ValueError("a custom plan needs term_seconds between 1 hour and 10 years")
        else:
            term_seconds = None
        if transfers is not None and (not isinstance(transfers, int) or not 0 <= transfers <= 100):
            raise ValueError("transfers must be an integer 0-100")
        ent_json = json.dumps(normalize_entitlements(entitlements), sort_keys=True) if entitlements is not None else None
        out = []
        for _ in range(count):
            while True:
                k = keys.generate_key()
                try:
                    lid = self.db.insert_license(keys.hash_key(k, self.s.hmac_secret), plan, redeem_by, notes, self.now(), transfers,
                                              term_seconds, ent_json, plan_name)
                    break
                except Exception:  # hash collision: astronomically unlikely
                    continue
            self.db.log(lid, self.now(), "admin_generate", None, "admin", None, "ok")
            out.append((lid, k))
        return out

    def find(self, ident: str) -> dict | None:
        if ident.isdigit():
            return self.db.one("SELECT * FROM licenses WHERE id=?", (int(ident),))
        k = keys.normalize_key(ident)
        return self.db.one("SELECT * FROM licenses WHERE key_hash=?", (keys.hash_key(k, self.s.hmac_secret),)) if k else None

    def revoke(self, lid: int, reason: str = ""):
        self.db.x("UPDATE licenses SET status='revoked' WHERE id=?", (lid,))
        self.db.log(lid, self.now(), "admin_revoke", None, "admin", None, "ok:" + reason)

    def reset_device(self, lid: int, reason: str = ""):
        lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lid,))
        if lic and lic["status"] == "active":
            self.db.x("UPDATE licenses SET status='unused', machine_hash=NULL, machine_parts_json=NULL WHERE id=?", (lid,))
        self.db.log(lid, self.now(), "admin_reset_device", lic and lic["machine_hash"], "admin", None, "ok:" + reason)

    def extend(self, lid: int, days: int):
        lic = self.db.one("SELECT * FROM licenses WHERE id=?", (lid,))
        if not lic or lic["plan"] == "lifetime":
            raise ValueError("cannot extend")
        now = self.now()
        base = max(lic["expires_at"] or now, now) if lic["status"] == "expired" else (lic["expires_at"] or now)
        status = lic["status"]
        if status == "expired":
            status = "active" if lic["machine_hash"] else "unused"
        self.db.x("UPDATE licenses SET expires_at=?, status=?, activated_at=COALESCE(activated_at, ?) WHERE id=?",
                  (base + days * 86400, status, now, lid))
        self.db.log(lid, now, "admin_extend", None, "admin", None, f"ok:{days}d")

    def stats(self) -> dict:
        rows = self.db.q("SELECT status, COUNT(*) AS n FROM licenses GROUP BY status")
        return {r["status"]: r["n"] for r in rows}

    def set_announcement(self, a: dict):
        cols = "id title body level url starts_at expires_at min_version max_version plan".split()
        self.db.x(f"INSERT OR REPLACE INTO announcements({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                  [a.get(c) for c in cols])

    def set_release(self, r: dict):
        self.db.x("INSERT OR REPLACE INTO release(id,latest_version,min_supported,download_url,notes,mandatory,enforce_after) "
                  "VALUES(1,?,?,?,?,?,?)", (r.get("latest_version"), r.get("min_supported"), r.get("download_url"),
                                            r.get("notes"), 1 if r.get("mandatory") else 0, r.get("enforce_after")))

    def set_entitlements(self, lid: int, ent: dict):
        """Admin edit: applies at the next validate (the Worker also pushes a live refresh)."""
        self.db.x("UPDATE licenses SET entitlements_json=? WHERE id=?",
                  (json.dumps(normalize_entitlements(ent), sort_keys=True), lid))
