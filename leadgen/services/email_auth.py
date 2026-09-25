"""Email account management: Google OAuth (Gmail API) and generic SMTP.

Account *metadata* lives in repo settings (JSON list under ``email_accounts``).
Account *secrets* (OAuth refresh token / SMTP app password) live ONLY in the OS keyring
(service ``LeadGen``). If the keyring is unavailable the secrets are held in process
memory for the session and :func:`secure_storage_warning` explains it. Secrets are
never written to disk, the database or logs.
"""
from __future__ import annotations

import json
import logging
import smtplib
import socket
import ssl
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import paths

log = logging.getLogger(__name__)

KEYRING_SERVICE = "LeadGen"
SETTINGS_KEY = "email_accounts"
DEFAULT_KEY = "email_default_account"

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
]
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

STATUS_OK = "ok"
STATUS_REAUTH = "needs_reauth"

SMTP_PRESETS: dict[str, dict[str, Any]] = {
    "gmail": {"label": "Gmail (app password)", "host": "smtp.gmail.com", "port": 465, "security": "ssl",
              "hint": "Gmail needs an App Password (Google Account > Security > 2-Step Verification > App passwords)."},
    "outlook": {"label": "Outlook / Office 365", "host": "smtp.office365.com", "port": 587, "security": "starttls",
                "hint": "Use your full email as username. If sign-in fails, enable SMTP AUTH or use an app password."},
    "zoho": {"label": "Zoho Mail", "host": "smtp.zoho.com", "port": 465, "security": "ssl",
             "hint": "Create an application-specific password in Zoho Accounts > Security."},
    "yahoo": {"label": "Yahoo Mail", "host": "smtp.mail.yahoo.com", "port": 465, "security": "ssl",
              "hint": "Yahoo requires an app password (Account Security > Generate app password)."},
    "custom": {"label": "Custom SMTP", "host": "", "port": 587, "security": "starttls", "hint": ""},
}


class EmailAuthError(Exception):
    """Base class; str(e) is always safe to show to the user."""


class OAuthClientMissing(EmailAuthError):
    SETUP_STEPS = (
        "Google sign-in needs an OAuth client that has not been set up yet.\n"
        "1. Open console.cloud.google.com and create (or pick) a project.\n"
        "2. APIs & Services > Library: enable the Gmail API.\n"
        "3. OAuth consent screen: choose External, add yourself as a test user.\n"
        "4. Credentials > Create credentials > OAuth client ID > Application type: Desktop app.\n"
        "5. Download the JSON and save it as 'oauth_client.json' in the LeadGen data folder "
        "({data}).\n"
        "(Or use the 'Import OAuth client file...' button.)\n"
        "Or skip all of this: add an SMTP account with an app password, which needs no setup."
    )

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.SETUP_STEPS.format(data=paths.data_dir()))


class NeedsReauth(EmailAuthError):
    pass


class SignInCancelled(EmailAuthError):
    pass


@dataclass
class Account:
    id: str
    provider: str  # 'google' | 'smtp'
    email: str
    display_name: str = ""
    smtp_host: str = ""
    smtp_port: int = 0
    smtp_security: str = ""  # 'ssl' | 'starttls' | 'none'
    smtp_username: str = ""
    status: str = "ok"
    is_default: bool = field(default=False)

    @property
    def needs_reauth(self) -> bool:
        return self.status == STATUS_REAUTH

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("is_default", None)  # default is stored separately
        return d


def account_id(provider: str, email: str) -> str:
    return f"{provider}:{email.strip().lower()}"


# ---------------------------------------------------------------------------
# secrets
# ---------------------------------------------------------------------------
_MEMORY_SECRETS: dict[str, str] = {}
_state = {"keyring_ok": True}


def set_secret(acc_id: str, value: str) -> bool:
    """Store a secret. Returns True if persisted in the keyring, False if memory-only."""
    try:
        import keyring
        keyring.set_password(KEYRING_SERVICE, acc_id, value)
        _MEMORY_SECRETS.pop(acc_id, None)
        return True
    except Exception as e:  # noqa: BLE001 - any backend failure means fall back
        _state["keyring_ok"] = False
        _MEMORY_SECRETS[acc_id] = value
        log.warning("keyring unavailable (%s); secret kept in memory for this session only", type(e).__name__)
        return False


def get_secret(acc_id: str) -> str | None:
    try:
        import keyring
        v = keyring.get_password(KEYRING_SERVICE, acc_id)
        if v:
            return v
    except Exception:  # noqa: BLE001
        pass
    return _MEMORY_SECRETS.get(acc_id)


def delete_secret(acc_id: str) -> None:
    _MEMORY_SECRETS.pop(acc_id, None)
    try:
        import keyring
        keyring.delete_password(KEYRING_SERVICE, acc_id)
    except Exception:  # noqa: BLE001
        pass


def secure_storage_warning() -> str | None:
    """Non-None when any secret is only held in memory (keyring unavailable)."""
    if _MEMORY_SECRETS:
        return ("Secure credential storage (OS keyring) is unavailable. Your email login is kept in memory "
                "for this session only and you will be asked to sign in again next time.")
    return None


# ---------------------------------------------------------------------------
# account metadata (repo settings)
# ---------------------------------------------------------------------------
class _RepoCtx:
    def __init__(self, repo: Any) -> None:
        self._given = repo
        self.repo = repo

    def __enter__(self):
        if self.repo is None:
            from ..db.repo import Repo
            self.repo = Repo()
        return self.repo

    def __exit__(self, *a) -> None:
        if self._given is None and self.repo is not None:
            self.repo.close()


def _load(repo) -> list[Account]:
    raw = repo.get_setting(SETTINGS_KEY, "[]") or "[]"
    try:
        items = json.loads(raw)
    except ValueError:
        items = []
    default = repo.get_setting(DEFAULT_KEY, "") or ""
    out = []
    for d in items:
        try:
            known = {k: v for k, v in d.items() if k in Account.__dataclass_fields__ and k != "is_default"}
            a = Account(**known)
        except TypeError:
            continue
        a.is_default = a.id == default
        out.append(a)
    if out and not any(a.is_default for a in out):
        out[0].is_default = True
    return out


def _save(repo, accounts: list[Account]) -> None:
    repo.set_setting(SETTINGS_KEY, json.dumps([a.to_dict() for a in accounts]))


def list_accounts(repo=None) -> list[Account]:
    with _RepoCtx(repo) as r:
        return _load(r)


def get_account(acc_id: str, repo=None) -> Account | None:
    return next((a for a in list_accounts(repo) if a.id == acc_id), None)


def get_default_account(repo=None) -> Account | None:
    accs = list_accounts(repo)
    return next((a for a in accs if a.is_default), accs[0] if accs else None)


def check_can_add(acc_id: str, repo=None) -> None:
    """Refuse a NEW email account beyond the plan's `email_accounts` (signing in again to an existing one is fine)."""
    from .. import entitlements as ents
    lim = ents.current().limit("email_accounts")
    if lim is None:
        return
    with _RepoCtx(repo) as r:
        accs = _load(r)
    if all(a.id != acc_id for a in accs) and len(accs) >= lim:
        raise ents.PlanLimitError(ents.account_limit_message("email", lim), "plan_limit:email_accounts")


def _upsert(account: Account, repo) -> Account:
    with _RepoCtx(repo) as r:
        accs = [a for a in _load(r) if a.id != account.id]
        accs.append(account)
        _save(r, accs)
        if len(accs) == 1:
            r.set_setting(DEFAULT_KEY, account.id)
        account.is_default = (r.get_setting(DEFAULT_KEY, "") == account.id)
    return account


def set_default_account(acc_id: str, repo=None) -> None:
    with _RepoCtx(repo) as r:
        if not any(a.id == acc_id for a in _load(r)):
            raise EmailAuthError("That account is not connected.")
        r.set_setting(DEFAULT_KEY, acc_id)


def remove_account(acc_id: str, repo=None) -> None:
    with _RepoCtx(repo) as r:
        accs = _load(r)
        was_default = any(a.id == acc_id and a.is_default for a in accs)
        rest = [a for a in accs if a.id != acc_id]
        _save(r, rest)
        if was_default:
            r.set_setting(DEFAULT_KEY, rest[0].id if rest else "")
    delete_secret(acc_id)


def set_status(acc_id: str, status: str, repo=None) -> None:
    with _RepoCtx(repo) as r:
        accs = _load(r)
        for a in accs:
            if a.id == acc_id:
                a.status = status
        _save(r, accs)


# ---------------------------------------------------------------------------
# Google OAuth
# ---------------------------------------------------------------------------
def oauth_client_paths() -> list[Path]:
    return [paths.data_dir() / "oauth_client.json",
            Path(__file__).resolve().parent.parent / "resources" / "oauth_client.json"]


def validate_client_json(text: str) -> dict[str, Any]:
    """Validate Google OAuth client JSON text; return {'installed': {...}} or raise EmailAuthError.

    Messages never contain the client secret or any part of the file content.
    """
    try:
        cfg = json.loads(text)
    except ValueError as e:
        raise EmailAuthError("That file is not valid JSON. Download the OAuth client JSON again from "
                             "Google Cloud Console.") from e
    if not isinstance(cfg, dict):
        raise EmailAuthError("That file does not look like a Google OAuth client file.")
    if "web" in cfg and "installed" not in cfg:
        raise EmailAuthError("This is a 'Web application' client. LeadGen needs a 'Desktop app' client: in Google "
                             "Cloud Console create a new OAuth client ID with application type 'Desktop app' and "
                             "download that JSON.")
    inner = cfg.get("installed")
    if not isinstance(inner, dict):
        raise EmailAuthError("That file does not look like a Google OAuth client file. Create a 'Desktop app' "
                             "OAuth client and download its JSON.")
    missing = [k for k in ("client_id", "auth_uri", "token_uri", "redirect_uris")
               if not inner.get(k) or (k == "redirect_uris" and not isinstance(inner.get(k), list))]
    if missing:
        raise EmailAuthError("The client file is missing required fields: " + ", ".join(missing) + ".")
    return {"installed": inner}


def import_client_file(src: str | Path) -> Path:
    """Validate a downloaded client JSON and copy it to <data dir>/oauth_client.json."""
    try:
        text = Path(src).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise EmailAuthError(f"That file could not be read ({type(e).__name__}).") from e
    cfg = validate_client_json(text)
    dest = paths.data_dir() / "oauth_client.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    log.info("Google OAuth client file imported")
    return dest


def client_available() -> bool:
    try:
        load_client_config()
        return True
    except EmailAuthError:
        return False


def load_client_config() -> dict[str, Any]:
    """Return the Google client config ({'installed': {...}}) or raise OAuthClientMissing."""
    for p in oauth_client_paths():
        if p.is_file():
            try:
                cfg = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise OAuthClientMissing(f"{p.name} could not be read ({type(e).__name__}). "
                                         "Re-download it from Google Cloud Console.") from e
            inner = cfg.get("installed") or cfg.get("web")
            if not inner or not inner.get("client_id"):
                raise OAuthClientMissing(f"{p.name} does not look like a Google OAuth client file. "
                                         "Create a 'Desktop app' OAuth client and download its JSON.")
            if "installed" not in cfg:
                cfg = {"installed": inner}
            return cfg
    raise OAuthClientMissing()


def _fetch_userinfo(creds) -> dict[str, Any]:
    import requests
    r = requests.get(USERINFO_URL, headers={"Authorization": f"Bearer {creds.token}"}, timeout=20)
    r.raise_for_status()
    return r.json()


def _default_flow_factory(client_config: dict[str, Any]):
    from google_auth_oauthlib.flow import InstalledAppFlow
    return InstalledAppFlow.from_client_config(client_config, GOOGLE_SCOPES)


def google_sign_in(open_browser: bool = True, timeout_seconds: int | None = 240, repo=None,
                   flow_factory: Callable[[dict], Any] | None = None) -> Account:
    """Run the installed-app loopback OAuth flow (blocking; call from a worker thread)."""
    from .. import entitlements as ents
    ents.require_feature("google_signin")
    cfg = load_client_config()
    flow = (flow_factory or _default_flow_factory)(cfg)
    try:
        creds = flow.run_local_server(host="localhost", port=0, open_browser=open_browser,
                                      timeout_seconds=timeout_seconds,
                                      authorization_prompt_message="",
                                      success_message="LeadGen is connected. You can close this tab.")
    except Exception as e:  # noqa: BLE001
        raise EmailAuthError(_friendly_oauth_error(e)) from e
    if creds is None:
        raise SignInCancelled("Google sign-in was cancelled or timed out.")
    if not getattr(creds, "refresh_token", None):
        raise EmailAuthError("Google did not return a long-lived login. Remove LeadGen from "
                             "myaccount.google.com/permissions and sign in again.")
    try:
        info = _fetch_userinfo(creds)
    except Exception as e:  # noqa: BLE001
        raise EmailAuthError("Signed in, but could not read your email address from Google "
                             f"({type(e).__name__}). Check your internet connection and try again.") from e
    email = (info.get("email") or "").strip().lower()
    if not email:
        raise EmailAuthError("Google did not share your email address; make sure the email scope is granted.")
    acc = Account(id=account_id("google", email), provider="google", email=email,
                  display_name=info.get("name") or "", status=STATUS_OK)
    check_can_add(acc.id, repo)
    set_secret(acc.id, creds.refresh_token)
    return _upsert(acc, repo)


def _friendly_oauth_error(e: Exception) -> str:
    msg = str(e).lower()
    if "access_denied" in msg:
        return "Google sign-in was denied. If the app shows 'access blocked', add your address as a test user."
    if isinstance(e, (socket.timeout, TimeoutError)) or "timed out" in msg:
        return "Google sign-in timed out. Try again and finish the browser step within a few minutes."
    if isinstance(e, OSError):
        return "Could not reach Google or open the local sign-in port. Check your internet/firewall."
    return f"Google sign-in failed ({type(e).__name__})."


def _make_credentials(refresh_token: str, client: dict[str, Any]):
    from google.oauth2.credentials import Credentials
    return Credentials(token=None, refresh_token=refresh_token, token_uri=client.get("token_uri", GOOGLE_TOKEN_URI),
                       client_id=client["client_id"], client_secret=client.get("client_secret", ""),
                       scopes=GOOGLE_SCOPES)


def _refresh(creds) -> None:
    from google.auth.transport.requests import Request
    creds.refresh(Request())


def get_credentials(account: Account, repo=None):
    """Return refreshed Google credentials; marks the account needs_reauth if the token is revoked."""
    if account.provider != "google":
        raise EmailAuthError("Not a Google account.")
    token = get_secret(account.id)
    if not token:
        set_status(account.id, STATUS_REAUTH, repo)
        account.status = STATUS_REAUTH
        raise NeedsReauth(f"Sign in with Google again for {account.email}.")
    client = load_client_config()["installed"]
    creds = _make_credentials(token, client)
    try:
        _refresh(creds)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "RefreshError" or "invalid_grant" in str(e):
            set_status(account.id, STATUS_REAUTH, repo)
            account.status = STATUS_REAUTH
            raise NeedsReauth(f"Google access for {account.email} was revoked or expired. "
                              "Sign in with Google again.") from e
        raise EmailAuthError("Could not refresh Google login (network problem?). Try again shortly.") from e
    if account.status != STATUS_OK:
        set_status(account.id, STATUS_OK, repo)
        account.status = STATUS_OK
    return creds


# ---------------------------------------------------------------------------
# SMTP
# ---------------------------------------------------------------------------
def friendly_smtp_error(e: BaseException, host: str = "", provider_hint: str = "") -> str:
    if isinstance(e, EmailAuthError):
        return str(e)
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return ("The server rejected the username or password. Most providers (Gmail, Yahoo, Outlook with 2FA) "
                "need an app password instead of your normal password; enable 2-step verification and "
                "create one. " + provider_hint).strip()
    if isinstance(e, (socket.timeout, TimeoutError)):
        return f"Timed out connecting to {host or 'the mail server'}. Check the host, port and your internet."
    if isinstance(e, (ssl.SSLError, smtplib.SMTPNotSupportedError)):
        return ("Secure connection failed. Try the other security option (SSL for port 465, STARTTLS for "
                "port 587) or check the port.")
    if isinstance(e, socket.gaierror):
        return f"Could not find the server '{host}'. Check the host name."
    if isinstance(e, ConnectionRefusedError):
        return f"{host or 'The server'} refused the connection. Check the port number."
    if isinstance(e, (smtplib.SMTPServerDisconnected, ConnectionError)):
        return "The server closed the connection. The port or security option is probably wrong."
    if isinstance(e, OSError):
        return "Network error while contacting the mail server. Check your internet connection."
    return f"SMTP error ({type(e).__name__})."


_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1", "[::1]")


def open_smtp(host: str, port: int, security: str, timeout: float = 20.0) -> smtplib.SMTP:
    if security not in ("ssl", "starttls") and (host or "").strip().lower() not in _LOOPBACK_HOSTS:
        # Never log in / send over an unencrypted connection to a remote server: the password and the message would
        # cross the network in clear text. Plain SMTP is only allowed to this computer (local relays, test servers).
        raise EmailAuthError("Unencrypted SMTP is only allowed for a server on this computer. "
                             "Choose SSL or STARTTLS for " + (host or "this server") + ".")
    if security == "ssl":
        return smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context())
    s = smtplib.SMTP(host, port, timeout=timeout)
    try:
        if security == "starttls":
            s.ehlo()
            s.starttls(context=ssl.create_default_context())
            s.ehlo()
    except Exception:
        s.close()
        raise
    return s


def smtp_test_connection(host: str, port: int, security: str, username: str, password: str,
                         timeout: float = 20.0) -> tuple[bool, str | None]:
    """Connect + login only. Never sends a message."""
    try:
        s = open_smtp(host, int(port), security, timeout)
        try:
            if username or password:
                s.login(username, password)
            else:
                s.noop()
        finally:
            try:
                s.quit()
            except Exception:  # noqa: BLE001
                s.close()
        return True, None
    except Exception as e:  # noqa: BLE001
        return False, friendly_smtp_error(e, host)


test_connection = smtp_test_connection


def smtp_add_account(email: str, host: str, port: int, security: str, username: str, password: str,
                     display_name: str = "", verify: bool = True, repo=None) -> Account:
    email = email.strip().lower()
    if "@" not in email:
        raise EmailAuthError("Enter a valid email address.")
    if security not in ("ssl", "starttls", "none"):
        raise EmailAuthError("Security must be 'ssl' or 'starttls'.")
    if not host or not port:
        raise EmailAuthError("Enter the SMTP host and port.")
    username = username or email
    check_can_add(account_id("smtp", email), repo)
    if verify:
        ok, err = smtp_test_connection(host, port, security, username, password)
        if not ok:
            raise EmailAuthError(err or "Could not connect.")
    acc = Account(id=account_id("smtp", email), provider="smtp", email=email, display_name=display_name,
                  smtp_host=host, smtp_port=int(port), smtp_security=security, smtp_username=username)
    set_secret(acc.id, password)
    return _upsert(acc, repo)
