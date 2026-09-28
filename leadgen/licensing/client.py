"""License client: activate / refresh (heartbeat) / status. No Qt, no UI."""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field

from leadgen import entitlements as ents_mod
from leadgen.entitlements import Entitlements

from . import pubkey, usage, updates
from .errors import LicenseError, message_for
from .fingerprint import Fingerprint, get_fingerprint
from .keyformat import normalize_key
from .store import LicenseStore
from .token import TokenPayload, parse_token, verify_token

CLOCK_TOLERANCE = 900.0            # seconds the clock may appear to go backwards
HEARTBEAT_INTERVAL = 6 * 3600      # a token older than this is flagged needs_online_check (offline grace is unchanged)
ANNOUNCEMENT_MIN_GAP = 30.0        # refresh_announcements() calls the server at most this often
SERVER_CODES = {"bad_key_format", "bad_request", "bad_token", "key_not_found", "key_already_used", "revoked",
                "expired", "machine_mismatch", "no_transfers_left", "rate_limited", "server_error", "update_required"}
DENY_CODES = {"revoked", "expired", "machine_mismatch", "key_already_used", "bad_token"}


@dataclass
class LicenseStatus:
    valid: bool
    reason: str = "ok"              # 'ok' or an error code (see errors.MESSAGES)
    message: str = ""
    plan: str | None = None
    expires_at: int | None = None   # None => lifetime (when valid) / unknown
    days_left: float | None = None  # None => lifetime / unknown
    offline_grace_left: float = 0.0   # days
    needs_online_check: bool = False
    features: tuple = ()
    license_id: str | None = None
    plan_name: str | None = None        # the human plan/template name ("Pro"), when the server sent one
    in_expiry_grace: bool = False       # past expires_at but inside policy.expiry_grace_days: works, with a warning
    expiry_grace_left: float | None = None   # days until the grace period ends

    @property
    def is_lifetime(self) -> bool:
        return self.valid and self.plan == "lifetime"

    @property
    def is_custom(self) -> bool:
        return self.plan == "custom"

    def remaining_text(self) -> str:
        """'3 days', '1 day', '5 hours', '1 hour': hours are used when less than 24 hours remain (custom terms)."""
        left = max(0.0, self.days_left or 0.0)
        if self.is_custom and left < 1:
            h = max(1, math.ceil(left * 24 - 1e-9)) if left > 0 else 0
            return f"{h} hour{'s' if h != 1 else ''}"
        d = int(left)
        return f"{d} day{'s' if d != 1 else ''}"

    def summary(self) -> str:
        """Plain-language one-liner for the UI."""
        if not self.valid:
            return self.message or message_for(self.reason)
        if self.in_expiry_grace:
            d = max(0, math.ceil((self.expiry_grace_left or 0) - 1e-9))
            return f"License expired, {d} day{'s' if d != 1 else ''} of grace left"
        name = self.plan_name or (self.plan or "").capitalize()
        if self.is_lifetime:
            return f"{name} license, lifetime" if self.plan_name else "Lifetime license"
        return f"{name} license, {self.remaining_text()} left"


def check_server_url(url: str) -> str:
    """The license key and hardware hashes travel in these requests: https only (plain http just for a server on this
    computer, used by dev/tests). Raises LicenseError('network') otherwise."""
    from urllib.parse import urlsplit
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if p.scheme == "https" and host:
        return url
    if p.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return url
    raise LicenseError("network", "The license server address is not a secure (https) address.")


def _default_http(url: str, body: dict, timeout: float):
    import requests
    check_server_url(url)
    # no redirects: a 307/308 would replay the POST (with the license key) to wherever the server points
    r = requests.post(url, json=body, timeout=timeout, allow_redirects=False)
    try:
        data = r.json()
    except ValueError:
        data = {}
    return r.status_code, data


class LicenseClient:
    def __init__(self, store: LicenseStore | None = None, server_url: str | None = None, fingerprint=None,
                 http=None, clock=time.time, app_version: str | None = None, public_key_b64: str | None = None,
                 usage_provider=None, retries: int = 3, backoff: float = 0.5, timeout: float = 15.0,
                 sleep=time.sleep, monotonic=time.monotonic):
        self.store = store or LicenseStore()
        self._server_url = server_url
        self._fp = fingerprint
        self.http = http or _default_http
        self.clock = clock
        if app_version is None:
            from leadgen import __version__ as app_version
        self.app_version = app_version
        self._pub = public_key_b64
        self.usage_provider = usage_provider
        self.retries, self.backoff, self.timeout, self.sleep = retries, backoff, timeout, sleep
        self.monotonic = monotonic
        self._ann_lock = threading.Lock()
        self._last_ann_refresh: float | None = None
        self.last_announcement_error: str | None = None
        self._ent_cache: tuple[float, Entitlements] | None = None
        self._deny_listeners: list = []

    # ---- plumbing ----
    @property
    def server_url(self) -> str:
        return (self._server_url or pubkey.server_url()).rstrip("/")

    def fingerprint(self) -> Fingerprint:
        fp = self._fp() if callable(self._fp) else self._fp
        return fp or get_fingerprint()

    def _pubkey(self) -> str:
        return self._pub if self._pub is not None else pubkey.public_key_b64()

    def _post(self, path: str, body: dict) -> dict:
        url = self.server_url + path
        last = "network"
        for attempt in range(self.retries):
            try:
                status, data = self.http(url, body, self.timeout)
            except Exception:
                status, data, last = None, None, "network"
            else:
                if status == 200 and isinstance(data, dict):
                    return data
                err = (data or {}).get("error") if isinstance(data, dict) else None
                code = err.get("code") if isinstance(err, dict) else None
                if status and status >= 500 and status != 501:
                    last = "server_error"
                elif status == 429:
                    raise LicenseError("rate_limited")
                elif status == 426:
                    raise LicenseError("update_required")
                else:
                    raise LicenseError(code if code in SERVER_CODES else "server_error")
            if attempt + 1 < self.retries:
                self.sleep(self.backoff * (2 ** attempt))
        raise LicenseError(last)

    def _accept(self, data: dict, fp: Fingerprint, now: float) -> TokenPayload:
        tok = data.get("token")
        if not isinstance(tok, str):
            raise LicenseError("bad_token")
        t = verify_token(tok, fp, now, self._pubkey(), check_expiry=False)
        self.store.save_token(tok, now)
        updates.store_response_extras(self.store, data, now)
        self._ent_cache = None
        ents_mod.notify_changed()          # limits / features may have changed: running UI re-reads them at once
        return t

    # ---- public API ----
    def activate(self, key: str, stats_opt_in: bool | None = None) -> LicenseStatus:
        canon = normalize_key(key)
        if canon is None:
            raise LicenseError("bad_key_format")
        now = self.clock()
        self.store.check_clock(now, CLOCK_TOLERANCE)
        fp = self.fingerprint()
        if stats_opt_in is None:
            stats_opt_in = usage.is_sharing_enabled()
        data = self._post("/v1/activate", {"key": canon, "machine": fp.as_machine(),
                                            "app_version": self.app_version, "stats_opt_in": bool(stats_opt_in)})
        self._accept(data, fp, now)
        usage.after_heartbeat(self.store, now)
        return self.status()

    def refresh(self) -> LicenseStatus:
        """Heartbeat: exchange the current token for a fresh one. Raises LicenseError on failure."""
        stored = self.store.load()
        if stored is None or not stored.token:
            raise LicenseError("not_activated")
        now = self.clock()
        fp = self.fingerprint()
        body = {"token": stored.token, "machine": fp.as_machine(), "app_version": self.app_version}
        if usage.is_sharing_enabled():
            try:
                u = (self.usage_provider or (lambda: usage.collect(self.store, self.app_version)))()
            except Exception:
                u = None
            if u:
                body["usage"] = u
        try:
            data = self._post("/v1/validate", body)
        except LicenseError as e:
            if e.code == "expired" and self._in_expiry_grace(stored.token, now):
                return self.status()          # past the end date but inside the plan's grace days: keep working
            if e.code in DENY_CODES:
                self.store.mark_denied(e.code)
                self._notify_denied(e.code, str(e))
            self._ent_cache = None
            ents_mod.notify_changed()
            raise
        self._accept(data, fp, now)
        usage.after_heartbeat(self.store, now)
        return self.status()

    def _in_expiry_grace(self, token: str, now: float) -> bool:
        try:
            t = parse_token(token, self._pubkey())
        except LicenseError:
            return False
        if t.license_expires_at is None or now < t.license_expires_at:
            return False
        days = Entitlements.from_dict(t.ent).expiry_grace_days
        return days > 0 and now < t.license_expires_at + days * 86400

    def sign_out(self) -> None:
        """Local-only sign-out: forget the stored license/token and cached announcements. No server call, so the
        key stays bound to this computer and can be re-entered here. Never touches user leads/data. Safe to call
        when already signed out."""
        self._ent_cache = None
        self.store.clear_all()
        ents_mod.notify_changed()

    def deregister(self) -> int | None:
        """Release this computer's binding on the server (uses one transfer), then sign out locally.

        Returns the transfers remaining after the release, or None when there was nothing to release (already
        signed out, or the server says the key is no longer bound to this computer). Raises LicenseError with
        code 'no_transfers_left', 'network', 'revoked', 'expired' (or another plain-language code); on any error the
        local license is left untouched so the user can retry or sign out locally."""
        try:
            stored = self.store.load()
        except LicenseError:
            stored = None  # damaged local file: nothing usable to release
            self._ent_cache = None
            self.store.clear_all()
        if stored is None or not stored.token:
            self.store.clear_all()
            return None
        fp = self.fingerprint()
        try:
            data = self._post("/v1/deactivate", {"token": stored.token, "machine": fp.as_machine(),
                                                  "app_version": self.app_version})
        except LicenseError as e:
            if e.code in ("machine_mismatch", "bad_token"):
                # Not bound to this computer any more: nothing to release, just finish signing out.
                self.store.clear_all()
                return None
            if e.code == "revoked":
                raise LicenseError("revoked", "This license has been revoked, so it can't be moved to another "
                                              "computer. Please contact support.")
            if e.code == "expired":
                raise LicenseError("expired", "This license has expired, so it can't be moved to another computer.")
            raise
        left = data.get("transfers_remaining")
        self.store.clear_all()
        return left if isinstance(left, int) and not isinstance(left, bool) else 0

    def refresh_safe(self) -> tuple[LicenseStatus, str | None]:
        """Like refresh() but never raises: returns (status, error_code or None)."""
        try:
            return self.refresh(), None
        except LicenseError as e:
            return self.status(), e.code

    # ---- immediate-denial notifications -------------------------------------------------------------------
    # Fired synchronously from *whatever thread* learns of a hard denial (revoked / expired / machine_mismatch /
    # key_already_used / bad_token) — the periodic BackgroundRefresher's own tick, an on-demand announcements
    # refresh triggered by the live-announcements socket, or any other caller of refresh()/refresh_safe(). A
    # listener must not block and must marshal to its own thread (e.g. a Qt queued signal) before touching UI.
    # Plain network trouble (network/server_error/rate_limited) never fires this.
    def add_deny_listener(self, cb) -> None:
        if cb not in self._deny_listeners:
            self._deny_listeners.append(cb)

    def remove_deny_listener(self, cb) -> None:
        try:
            self._deny_listeners.remove(cb)
        except ValueError:
            pass

    def _notify_denied(self, code: str, message: str) -> None:
        for cb in list(self._deny_listeners):
            try:
                cb(code, message)
            except Exception:  # noqa: BLE001 - a broken listener must not break the license check
                pass

    def status(self) -> LicenseStatus:
        def bad(code: str, **kw) -> LicenseStatus:
            return LicenseStatus(valid=False, reason=code, message=message_for(code), **kw)

        try:
            stored = self.store.load()
        except LicenseError as e:
            return bad(e.code)
        if stored is None or not stored.token:
            return bad("not_activated")
        now = self.clock()
        try:
            self.store.check_clock(now, CLOCK_TOLERANCE)
        except LicenseError as e:
            return bad(e.code)
        try:
            t = verify_token(stored.token, self.fingerprint(), now, self._pubkey(), check_expiry=False)
        except LicenseError as e:
            return bad(e.code)
        common = dict(plan=t.plan, expires_at=t.license_expires_at, features=t.features, license_id=t.license_id,
                      plan_name=t.plan_name)
        if now < t.issued_at - CLOCK_TOLERANCE:
            return bad("clock_tampered", **common)
        grace_days = Entitlements.from_dict(t.ent).expiry_grace_days
        expired = t.license_expires_at is not None and now >= t.license_expires_at
        in_grace = expired and grace_days > 0 and now < t.license_expires_at + grace_days * 86400
        if stored.denied and not (stored.denied == "expired" and in_grace):
            return bad(stored.denied, **common)
        days_left = None if t.license_expires_at is None else max(0.0, (t.license_expires_at - now) / 86400)
        if expired and not in_grace:
            return bad("expired", **common, days_left=0.0)
        if in_grace:
            self.store.record_seen(now)
            return LicenseStatus(valid=True, reason="ok", message="", days_left=0.0, offline_grace_left=0.0,
                                 needs_online_check=(now - t.issued_at) > HEARTBEAT_INTERVAL, in_expiry_grace=True,
                                 expiry_grace_left=(t.license_expires_at + grace_days * 86400 - now) / 86400,
                                 **common)
        grace_left = (t.token_expires_at - now) / 86400
        if grace_left <= 0:
            return bad("offline_expired", **common, days_left=days_left, needs_online_check=True)
        self.store.record_seen(now)
        return LicenseStatus(valid=True, reason="ok", message="", days_left=days_left,
                             offline_grace_left=grace_left,
                             needs_online_check=(now - t.issued_at) > HEARTBEAT_INTERVAL, **common)

    def details(self) -> dict:
        """Facts for Settings > License (all optional): activated_at, last_check (epoch seconds), transfers_remaining
        (None = not known yet: older server / never reported)."""
        m = self.store.meta()

        def num(k):
            v = m.get(k)
            return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        tr = num("transfers_remaining")
        return {"activated_at": num("activated_at"), "last_check": num("last_heartbeat"),
                "transfers_remaining": None if tr is None else int(tr)}

    def engine_key(self) -> bytes | None:
        """The payload key from a currently valid token, else None."""
        if not self.status().valid:
            return None
        stored = self.store.load()
        try:
            t = parse_token(stored.token, self._pubkey())
        except LicenseError:
            return None
        return t.engine_key or None

    # ---- announcements / updates ----
    def check_interval(self) -> int:
        """Seconds between background checks: the server's `check_interval_seconds` (bounded 300..86400), else 1 h."""
        try:
            v = self.store.meta().get("check_interval_seconds")
        except Exception:
            v = None
        return updates.clamp_interval(v) if isinstance(v, (int, float)) and not isinstance(v, bool)             else updates.CHECK_DEFAULT

    def refresh_announcements(self, force: bool = False) -> list[dict]:
        """Light on-demand check (e.g. when the notification bell opens): reuses /v1/validate, at most once per
        ANNOUNCEMENT_MIN_GAP seconds (a rate-limited call just returns the cached list). Without `force` it is also
        skipped while the last check is younger than the server's check interval. Never raises; the error code (or
        None) is left in `last_announcement_error`."""
        now = self.monotonic()
        with self._ann_lock:
            last = self._last_ann_refresh
            gap = ANNOUNCEMENT_MIN_GAP if force else max(ANNOUNCEMENT_MIN_GAP, self.check_interval())
            if last is not None and now - last < gap:
                return self.get_announcements()
            self._last_ann_refresh = now
        _, err = self.refresh_safe()
        self.last_announcement_error = err
        return self.get_announcements()

    def get_announcements(self) -> list[dict]:
        st = self.status()
        return updates.get_announcements(self.store, self.app_version, st.plan, self.clock())

    def update_info(self) -> updates.UpdateInfo | None:
        """Release info judged with the server's clock (see UpdateInfo). Also carries the plan's version floor."""
        return updates.update_info(self.store, self.app_version, self._policy_min(), self.server_now)

    def server_now(self) -> float:
        """'Now' in the server's time frame (its `server_time` at the last check as reference), never earlier than the
        latest time this app has seen: a PC clock turned back does not postpone an enforced update."""
        m = self.store.meta()
        st, ft = m.get("server_time"), m.get("fetched_at")
        ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (st, ft))
        now = self.clock() + ((st - ft) if ok else 0.0)
        try:
            return max(now, self.store.last_seen())
        except Exception:  # noqa: BLE001
            return now

    def _token_payload(self) -> TokenPayload | None:
        try:
            stored = self.store.load()
            if stored is None or not stored.token:
                return None
            return verify_token(stored.token, self.fingerprint(), self.clock(), self._pubkey(), check_expiry=False)
        except LicenseError:
            return None

    def _policy_min(self) -> str | None:
        t = self._token_payload()
        return Entitlements.from_dict(t.ent).min_app_version if t is not None else None

    # ---- entitlements (docs/ENTITLEMENTS.md) ----
    ENT_CACHE_SECONDS = 5.0

    def entitlements(self) -> Entitlements:
        """What the license allows, read ONLY from the signed token (a response copy is display-only and ignored
        here). A legacy token without `ent` is unlimited. Not licensed / denied / tampered: everything blocked."""
        mono = self.monotonic()
        c = self._ent_cache
        if c is not None and mono - c[0] < self.ENT_CACHE_SECONDS:
            return c[1]
        st = self.status()
        t = self._token_payload() if st.valid else None
        ent = Entitlements.locked() if t is None else Entitlements.from_dict(t.ent, plan_name=t.plan_name)
        self._ent_cache = (mono, ent)
        return ent

    def invalidate_entitlements(self) -> None:
        self._ent_cache = None


# ---- module-level convenience (default client) ----
_default: LicenseClient | None = None


def get_client() -> LicenseClient:
    global _default
    if _default is None:
        _default = LicenseClient()
    return _default


def set_client(c: LicenseClient | None) -> None:
    global _default
    _default = c


def activate(key: str) -> LicenseStatus:
    return get_client().activate(key)


def refresh() -> LicenseStatus:
    return get_client().refresh()


def status() -> LicenseStatus:
    return get_client().status()


def sign_out() -> None:
    get_client().sign_out()


def deregister() -> int | None:
    return get_client().deregister()
